import logging
import asyncio
import secrets
import time
from datetime import timedelta
from typing import Dict, Any, Optional
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import UpdateFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_send

from .ssl_client import SSLClient
from .lan import GatewayManager, LanControlAdapter
from .capabilities import TransportMode, lan_state_allowed, capability_for
from .https_client import HttpsClient
from .device_types import (
    DeviceCategory,
    classify_device,
)
from .redact import fingerprint, mask_id
from .models import AccountCredentials
from .cloud import CHINA_CLOUD, CloudEndpoint, cloud_candidates
from .state_store import StateSource, StateStore
from .parsers import get_state_parser
from .lock_manager import LockEventManager
from .status_dispatcher import StatusUpdateDispatcher
from .scene_key_events import (
    build_local_key_event,
    debounce_allowed,
    key_binding_actions,
    target_onoff_state,
)
from .lock_media_manager import LockMediaManager
from .temp_password_manager import TempPasswordManager
from .device_inventory import DeviceInventory
from .control_executor import ControlExecutor
from .const import (
    DOMAIN,
    SSL_PORT,
    UPDATE_INTERVAL,
    DEFAULT_KEY,
    CLOUD_RECORD_STALE_SECONDS,
    CLOUD_ONLY_ONLINE_WINDOW_SECONDS,
    SCENE_KEY_EVENT,
    SCENE_KEY_SIGNAL,
    SCENE_MEMBER_CONCURRENCY,
    SCENE_BATCH_COOLDOWN_SECONDS,
    KEY_INTENT_TTL_SECONDS,
)

_LOGGER = logging.getLogger(__name__)


class OrviboMeshCoordinator(DataUpdateCoordinator[Dict[str, Any]]):
    MOTION_RESET_DELAY = 30  # 人体传感器触发后恢复延时（秒）
    EMERGENCY_RESET_DELAY = 180  # 紧急按钮触发后恢复延时（秒），3分钟
    LOCK_RESET_DELAY = 5  # 门锁门铃/开锁事件触发后恢复延时（秒）
    LOCK_DOOR_OPEN_WINDOW = 30  # 开锁 → 开门 的归属窗口（秒）
    KEY_ACTION_LOG_LIMIT = 50  # 按键动作下发诊断缓冲条数
    
    def __init__(
        self,
        hass: HomeAssistant,
        credentials: AccountCredentials,
        lock_user_names: Optional[Dict[str, str]] = None,
        cloud: CloudEndpoint = CHINA_CLOUD,
        transport_mode: TransportMode = TransportMode.AUTO,
        lan_credentials: AccountCredentials | None = None,
        poll_interval: timedelta | None = UPDATE_INTERVAL,
    ):
        self.credentials = credentials
        self.username = credentials.username
        self.password_hash = credentials.password_hash
        self.family_id = credentials.family_id
        self.hass = hass
        self._transport_mode = transport_mode
        self.lan_credentials = lan_credentials or credentials

        self.https_client = HttpsClient(
            username=credentials.username,
            password_hash=credentials.password_hash,
            session=async_get_clientsession(hass),
            cloud=cloud,
        )
        self.https_client.family_id = credentials.family_id or None
        self.ssl_client = None
        self.gateway_manager: Optional[GatewayManager] = None
        self.lan_adapter: Optional[LanControlAdapter] = None
        self._lan_discover_task: Optional[asyncio.Task] = None
        self._lan_closed = False
        
        self._motion_reset_tasks: Dict[str, asyncio.Task] = {}  # 人体传感器重置任务
        self._emergency_reset_tasks: Dict[str, asyncio.Task] = {}  # 紧急按钮重置任务
        self._lock_reset_tasks: Dict[tuple, asyncio.Task] = {}  # 门锁事件复位任务
        self._lock_user_names: Dict[str, Dict[str, str]] = {}  # device_id -> {user_id: 名称}
        self._lock_user_names_shared: Dict[str, str] = dict(lock_user_names or {})  # 持久化映射（entry 级）
        self.lock_events = LockEventManager(
            self.lock_user_name,
            door_open_window=self.LOCK_DOOR_OPEN_WINDOW,
        )
        
        # 调试信息：记录最近收到的原始状态推送（仅内存，日志/诊断均脱敏）
        self._cmd42_log: list[dict] = []
        # 按键动作下发诊断缓冲：按下 → 复现动作 → 结果 → 耗时 → 通道。
        # 与 _cmd42_log（入站帧）互补，用于定位"键按下后到底有没有下发、
        # 走了哪条通道、耗时多久"。仅内存，导出时 ID 指纹化。
        self._key_action_log: list[dict] = []
        # 场景成员批量下发的协调器级并发闸门：多个按键/场景同时触发也共享，
        # 保证同一时刻在飞的 LAN 控制请求不超过 SCENE_MEMBER_CONCURRENCY。
        self._scene_concurrency = asyncio.Semaphore(SCENE_MEMBER_CONCURRENCY)
        # 场景批次冷却起点：上一批结束后到该时刻之前不再开新批，
        # 避免"零间隔连发两批"把网关请求队列打满（真机 12 台全超时的成因）。
        self._scene_cooldown_until: float = 0.0
        # 本地按键代理：同键去抖时间表 + 后台动作任务表（同一键只留一个在跑）。
        self._local_key_press_times: Dict[tuple, float] = {}
        self._key_action_tasks: Dict[tuple, asyncio.Task] = {}
        # 按键动作工厂表 + "最后一击"标记：动作在跑时又按下不丢弃，结束后补跑一次。
        self._key_action_factories: Dict[tuple, Any] = {}
        self._key_action_rerun: set[tuple] = set()
        # 本地按键 toggle 的"已下发意图"：target_id -> (desired_on, 时间戳)。
        # cmd=42 回填有 0.17~0.7s（个别更久），反馈没到就再按会读到旧状态、
        # 重发同一条指令；窗口内以最近一次下发意图作为取反基准。
        self._key_target_intents: Dict[str, tuple[bool, float]] = {}
        self._redaction_salt = secrets.token_bytes(32)
        self._last_update_time: Dict[str, float] = {}  # 设备最后实时推送时间戳
        self.OFFLINE_TIMEOUT = 600  # 实时推送"新鲜"窗口（秒）
        # 云端 deviceStatus 记录的可信窗口：超过该时长未更新的 online 视为陈旧，
        # 不据此判离线（LAN 通道推送的设备云端记录可能长期不刷新）。
        self.CLOUD_RECORD_STALE_SECONDS = CLOUD_RECORD_STALE_SECONDS
        self.CLOUD_ONLY_ONLINE_WINDOW_SECONDS = CLOUD_ONLY_ONLINE_WINDOW_SECONDS

        super().__init__(
            hass,
            _LOGGER,
            name="Orvibo Mesh Coordinator",
            update_interval=(
                None
                if transport_mode == TransportMode.LAN_ONLY
                else poll_interval
            ),
        )

        self.devices: Dict[str, Any] = {}
        self.device_states: Dict[str, Any] = {}
        self.state_store = StateStore(self.device_states)
        self.inventory = DeviceInventory(
            self.https_client,
            self.devices,
            self.device_states,
            self.state_store,
            self.lock_events.remove,
        )
        self.control = ControlExecutor(
            self.devices,
            self.device_states,
            self.state_store,
            lambda: self.ssl_client,
            lambda: self,
            self.get_device_state,
            lambda: self.async_set_updated_data(self.device_states),
            lambda: self.lan_adapter,
            self._lan_gateway_connected,
            transport_mode,
        )
        self.lock_media = LockMediaManager(
            self.hass, self.devices, self._redaction_salt
        )
        self.temp_passwords = TempPasswordManager(
            self.hass,
            self.devices,
            self.device_states,
            self.https_client,
            lambda: self.ssl_client,
            lambda: self.async_set_updated_data(self.device_states),
            self._redaction_salt,
        )
        self.status_dispatcher = StatusUpdateDispatcher(
            self.devices,
            self.device_states,
            self.state_store,
            self._last_update_time,
            self._cmd42_log,
            on_motion=self._apply_motion_state_parser,
            on_emergency=self._apply_emergency_state_parser,
            on_lock_transient=lambda state, raw, device_id: self._apply_lock_transient_event(
                device_id, state, raw
            ),
            on_lock_message=self._publish_lock_message,
            on_lock_event=self._publish_lock_event,
            on_scene_key=self._publish_scene_key_event,
            on_updated=lambda: self.hass.add_job(
                self.async_set_updated_data, self.device_states
            ),
            device_label=lambda device_id: fingerprint(
                device_id, self._redaction_salt
            ),
        )

    @property
    def transport_mode(self) -> TransportMode:
        """Return the configured transport mode for diagnostic entities."""

        return self._transport_mode

    def lan_gateway_connected(self, device_id: str) -> bool:
        """Return whether the device's owning gateway has an active LAN session."""

        device = self.devices.get(device_id) or {}
        return self._lan_gateway_connected(str(device.get("uid") or ""))

    def _apply_registered_state_parser(
        self, category: DeviceCategory, dev_state: dict, raw_status: dict
    ) -> bool:
        """Apply a pure state parser registered for the device category."""

        parser = get_state_parser(category)
        if parser is None:
            return False
        parser(dev_state, raw_status).apply_to(dev_state)
        return True

    def _apply_motion_state_parser(
        self, dev_state: dict, raw_status: dict, device_id: Optional[str]
    ) -> None:
        """Parse motion state, then own its coordinator-level reset lifecycle."""

        self._apply_registered_state_parser(
            DeviceCategory.MOTION_SENSOR, dev_state, raw_status
        )
        value3 = raw_status.get("value3")
        reset_key = device_id or raw_status.get("deviceId", "")
        if value3 is None or not reset_key:
            return
        try:
            detected = int(value3) == 1
        except (TypeError, ValueError):
            return
        if detected:
            asyncio.create_task(self._schedule_motion_reset(reset_key))
        else:
            self._cancel_motion_reset(reset_key)

    def _apply_emergency_state_parser(
        self, dev_state: dict, raw_status: dict, device_id: Optional[str]
    ) -> None:
        """Parse an emergency button, then own its reset-task lifecycle."""

        self._apply_registered_state_parser(
            DeviceCategory.EMERGENCY_BUTTON, dev_state, raw_status
        )
        value1 = raw_status.get("value1")
        if value1 is None or not device_id:
            return
        try:
            triggered = int(value1) == 1
        except (TypeError, ValueError):
            return
        if triggered:
            asyncio.create_task(self._schedule_emergency_reset(device_id))
        else:
            self._cancel_emergency_reset(device_id)

    async def _schedule_motion_reset(self, device_id: str) -> None:
        """安排人体传感器状态重置"""
        self._cancel_motion_reset(device_id)
        
        async def reset_motion():
            await asyncio.sleep(self.MOTION_RESET_DELAY)
            state = self.device_states.get(device_id)
            if state and state.get("motion_detected"):
                state["motion_detected"] = False
                _LOGGER.debug("[人体传感器] %s 延时%s秒后恢复为未触发", mask_id(device_id), self.MOTION_RESET_DELAY)
                self.async_update_listeners()
        
        self._motion_reset_tasks[device_id] = asyncio.create_task(reset_motion())

    def _cancel_motion_reset(self, device_id: str) -> None:
        """取消人体传感器状态重置任务"""
        task = self._motion_reset_tasks.pop(device_id, None)
        if task and not task.done():
            task.cancel()

    async def _schedule_emergency_reset(self, device_id: str) -> None:
        """安排紧急按钮状态重置（3分钟后自动恢复为正常）"""
        self._cancel_emergency_reset(device_id)

        async def reset_emergency():
            await asyncio.sleep(self.EMERGENCY_RESET_DELAY)
            state = self.device_states.get(device_id)
            if state and state.get("emergency_state"):
                state["emergency_state"] = False
                _LOGGER.debug("[紧急按钮] %s 延时%s秒后恢复为正常", mask_id(device_id), self.EMERGENCY_RESET_DELAY)
                self.async_update_listeners()

        self._emergency_reset_tasks[device_id] = asyncio.create_task(reset_emergency())

    def _cancel_emergency_reset(self, device_id: str) -> None:
        """取消紧急按钮状态重置任务"""
        task = self._emergency_reset_tasks.pop(device_id, None)
        if task and not task.done():
            task.cancel()

    def _apply_lock_transient_event(
        self, device_id: str, dev_state: dict, raw_status: dict
    ) -> None:
        """Apply transient cmd=352 flags and schedule their reset."""

        update = self.lock_events.transient_update(raw_status)
        update.patch.apply_to(dev_state)
        if update.reset_kind:
            self._schedule_lock_reset(device_id, update.reset_kind)

    def _schedule_lock_reset(self, device_id: str, kind: str) -> None:
        """安排门锁事件状态复位（默认5秒后恢复为未触发），同设备同类型只保留一个任务。"""
        key = (device_id, kind)
        task = self._lock_reset_tasks.pop(key, None)
        if task and not task.done():
            task.cancel()

        async def reset_lock():
            try:
                await asyncio.sleep(self.LOCK_RESET_DELAY)
            except asyncio.CancelledError:
                return
            state = self.device_states.get(device_id)
            if not state:
                return
            if kind == "doorbell" and state.get("doorbell_ring"):
                state["doorbell_ring"] = False
            elif kind == "unlock" and state.get("unlock_event"):
                state["unlock_event"] = False
            self.async_set_updated_data(self.device_states)

        self._lock_reset_tasks[key] = asyncio.create_task(reset_lock())

    def _publish_lock_event(self, device_id: str, raw_status: dict) -> None:
        """把归一化后的门锁状态/事件发布到 HA 事件总线（日志脱敏）。"""
        from .const import LOCK_EVENT

        data = self.lock_events.build_event(device_id, raw_status)
        if data is None:
            return
        data["source"] = raw_status.get("source", "ssl")
        if data.get("kind"):
            data.update(self.lock_media.attach_urls(device_id, raw_status, data))
        self.hass.bus.async_fire(LOCK_EVENT, data)
        _LOGGER.debug(
            "[门锁事件总线] device=%s locked=%s door=%s kind=%s",
            fingerprint(device_id, self._redaction_salt),
            data.get("locked"),
            data.get("door_open"),
            data.get("kind"),
        )

    def _publish_scene_key_event(
        self, device_id: str, raw_status: dict, payload: dict
    ) -> None:
        """把无线场景开关的一次按键发布到 HA 事件总线与 event 实体。

        两条消费路径：
        - hass.bus.async_fire(SCENE_KEY_EVENT)：自动化可直接用 event 触发器；
        - dispatcher 信号：驱动该设备的 EventEntity 产生可回溯的事件状态。
        载荷由 scene_key_events.extract_scene_key_event 构造，不含凭据。
        """
        data = dict(payload)
        data["device_id"] = device_id
        self.hass.bus.async_fire(SCENE_KEY_EVENT, data)
        async_dispatcher_send(
            self.hass, f"{SCENE_KEY_SIGNAL}_{device_id}", data
        )
        _LOGGER.debug(
            "[场景按键事件] device=%s key=%s type=%s source=%s",
            fingerprint(device_id, self._redaction_salt),
            data.get("key_no"),
            data.get("event_type"),
            data.get("source"),
        )

    def register_lock_camera(self, device_id: str, camera: Any) -> None:
        """Compatibility facade for the camera platform."""

        self.lock_media.register_camera(device_id, camera)

    async def async_fetch_video(
        self,
        device_id: str,
        object_key: str,
        device_uid: str = "",
    ) -> Dict[str, Any]:
        """Compatibility facade for the fetch-video service."""

        return await self.lock_media.fetch_video(
            device_id, object_key, device_uid
        )

    async def async_list_events(
        self,
        device_id: str = "",
        limit: int = 100,
    ) -> list[dict[str, str]]:
        return await self.lock_media.list_events(device_id, limit)

    def start_history_cleanup(self) -> None:
        self.lock_media.start_cleanup()

    def stop_history_cleanup(self) -> None:
        self.lock_media.stop_cleanup()

    async def async_cleanup_history(
        self,
        keep_days: int = 7,
        device_id: str = "",
        max_entries: Optional[int] = None,
    ) -> int:
        return await self.lock_media.cleanup_history(
            keep_days, device_id, max_entries
        )

    async def async_grant_temp_password(
        self,
        device_id: str,
        auth_type: int = 2,
        minutes: int = 1440,
        number: int = 1,
        name: str = "",
        phone: str = "",
        start_time: Optional[int] = None,
        end_time: Optional[int] = None,
        device_uid: str = "",
    ) -> Dict[str, Any]:
        """下发临时密码并返回归一化结果。"""
        return await self.temp_passwords.grant(
            device_id,
            auth_type,
            minutes,
            number,
            name,
            phone,
            start_time,
            end_time,
            device_uid,
        )

    async def async_revoke_temp_password(
        self,
        device_id: str,
        authorized_id: int,
        device_uid: str = "",
    ) -> Dict[str, Any]:
        """删除临时密码（cmd=247）。"""
        return await self.temp_passwords.revoke(
            device_id, authorized_id, device_uid
        )

    async def async_list_temp_passwords(self, device_id: str = "") -> Dict[str, Any]:
        """列出服务器端全部临时密码（readtable authorizedUnlock，含过期状态）。"""
        return await self.temp_passwords.list(device_id)

    async def async_fetch_server_temp_passwords(self) -> list[dict]:
        """从 readtable（REST 全量同步）拉取 authorizedUnlock 表。"""
        return await self.temp_passwords.fetch_server_records()

    def temp_password_state(self, device_id: str) -> Optional[dict]:
        """给传感器用：返回最近一条有效临时密码的展示信息。"""
        return self.temp_passwords.state(device_id)

    def start_temp_password_cleanup(self) -> None:
        """启动临时密码自动回收：每 6 小时清理过期/次数用尽的密码。"""
        self.temp_passwords.start_cleanup()

    def stop_temp_password_cleanup(self) -> None:
        """取消临时密码回收定时任务（集成卸载时调用）。"""
        self.temp_passwords.stop_cleanup()

    def lock_user_name(self, device_id: str, user_id: object) -> Optional[str]:
        """返回门锁 userId 配置的显示名称（无配置返回 None）。"""
        if not isinstance(user_id, (str, int)):
            return None
        key = str(user_id)
        name = self._lock_user_names.get(device_id, {}).get(key)
        if name is None:
            name = self._lock_user_names_shared.get(key)
        return name if isinstance(name, str) and name else None

    def set_lock_user_name(self, device_id: str, user_id: str, name: str) -> bool:
        """为门锁 userId 设置/清除显示名称。"""
        device_id = str(device_id or "")
        user_id = str(user_id or "")
        if not device_id or not user_id:
            return False
        names = self._lock_user_names.setdefault(device_id, {})
        if name:
            names[user_id] = str(name)
            self._lock_user_names_shared[user_id] = str(name)
        else:
            names.pop(user_id, None)
            self._lock_user_names_shared.pop(user_id, None)
        return True

    def _publish_lock_message(self, device_id: str, raw_status: dict) -> None:
        """发布 cmd=82 推送消息事件（门锁文本消息/告警，日志脱敏）。"""
        from .const import LOCK_EVENT

        event = self.lock_events.build_message(device_id, raw_status)
        if event is None:
            return
        event["source"] = raw_status.get("source", "ssl")
        event.update(self.lock_media.attach_urls(device_id, raw_status, event))
        self.hass.bus.async_fire(LOCK_EVENT, event)
        _LOGGER.debug(
            "[门锁消息] device=%s kind=%s is_alarm=%s text=%s",
            fingerprint(device_id, self._redaction_salt),
            event.get("kind"),
            event.get("is_alarm"),
            event.get("text"),
        )

    async def _discover_devices(self):
        """拉取并解析设备列表：readtable → getDeviceDesc → queryHomepageData 三层回退"""
        return await self.inventory.discover()

    async def _async_setup(self):
        try:
            if self.family_id:
                self.https_client.family_id = self.family_id
                self.https_client.family_name = None

            if not await self.https_client.async_detect_cloud(self.family_id):
                raise ConfigEntryAuthFailed("HTTPS登录失败")

            _LOGGER.debug("第一步：拉取设备列表（三层回退）...")
            device_status_data, devices = await self._discover_devices()

            if not devices:
                fallback_cloud = cloud_candidates(self.https_client.cloud)[1]
                _LOGGER.warning(
                    "%s 云端未发现设备，尝试 %s 云端 ...",
                    self.https_client.cloud.region.value,
                    fallback_cloud.region.value,
                )
                await self.https_client.switch_cloud(
                    fallback_cloud,
                    family_id=self.family_id or None,
                )
                if await self.https_client.ensure_login():
                    device_status_data, devices = await self._discover_devices()
                    if devices:
                        _LOGGER.warning(
                            "%s 云端发现 %s 个设备，本实例将使用该区域",
                            fallback_cloud.region.value,
                            len(devices),
                        )
                else:
                    _LOGGER.error("%s 云端登录失败", fallback_cloud.region.value)

            if device_status_data is None and not devices:
                raise UpdateFailed("获取设备列表失败")

            self.inventory.initialize(devices)

            _LOGGER.info(f"设备列表拉取完成，共 {len(self.devices)} 个设备")

            if self._transport_mode != TransportMode.LAN_ONLY:
                await self._init_ssl_client()

            if self.ssl_client is not None:
                ssl_ok = await self.ssl_client.connect_and_login()
                login_status = getattr(self.ssl_client, "_login_status", None)
                if not ssl_ok and login_status is not None and login_status != 0:
                    # 服务器明确拒绝了登录（如密码错误 status=12），触发 HA 重新认证
                    raise ConfigEntryAuthFailed(
                        f"SSL 登录被服务器拒绝 (status={login_status})"
                    )
                if ssl_ok:
                    await self._query_clothes_horse_initial_status()
                    # 后台预热门锁 COS 媒体凭证，事件到达时可直接签名出 URL
                    self.hass.async_create_task(self._prewarm_cos_credentials())
                else:
                    _LOGGER.warning(
                        "SSL 连接/登录未就绪（非认证拒绝），将在后台重试"
                    )

            if self._transport_mode != TransportMode.CLOUD_ONLY:
                try:
                    await self._init_lan_gateways()
                except Exception as e:  # noqa: BLE001
                    _LOGGER.warning("LAN 网关初始化失败: %s", e)

            _LOGGER.info(f"初始化完成，共 {len(self.devices)} 个设备")
            for device_id, dev in self.devices.items():
                state = self.device_states.get(device_id, {})
                category = classify_device(dev)
                
                if category == DeviceCategory.TEMP_HUMIDITY_SENSOR:
                    self._apply_registered_state_parser(category, state, {"properties": state.get("properties", {}), "value3": state.get("value3"), "value4": state.get("value4")})
                elif category == DeviceCategory.DOOR_WINDOW_SENSOR:
                    self._apply_registered_state_parser(category, state, {"value3": state.get("value3"), "value4": state.get("value4")})
                elif category == DeviceCategory.MOTION_SENSOR:
                    self._apply_motion_state_parser(state, {"value3": state.get("value3"), "value4": state.get("value4")}, device_id)
                elif category == DeviceCategory.SMOKE_SENSOR:
                    self._apply_registered_state_parser(category, state, {"value3": state.get("value3"), "value4": state.get("value4")})
                elif category == DeviceCategory.EMERGENCY_BUTTON:
                    self._apply_emergency_state_parser(state, {"value1": state.get("value1"), "value4": state.get("value4")}, device_id)
                elif category == DeviceCategory.WATER_LEAK_SENSOR:
                    self._apply_registered_state_parser(category, state, {"value1": state.get("value1"), "value4": state.get("value4")})
                elif category == DeviceCategory.GAS_SENSOR:
                    self._apply_registered_state_parser(category, state, {"value1": state.get("value1"), "value4": state.get("value4")})
                elif category == DeviceCategory.DOOR_LOCK:
                    self._apply_registered_state_parser(
                        category, state, {"properties": state.get("properties", {})}
                    )
                elif category == DeviceCategory.VENTILATION_SYSTEM:
                    self._apply_registered_state_parser(category, state, {"properties": state.get("properties", {}), "value1": state.get("value1")})
                elif category == DeviceCategory.BATH_HEATER:
                    self._apply_registered_state_parser(category, state, {"properties": state.get("properties", {})})
                elif category == DeviceCategory.BATH_HEATER_LIGHT:
                    # 浴霸自带照明：用 onoff 属性解析初始 state，避免云端显示"开"时
                    # HA 启动阶段误显示为关（首次推送前一直错）。
                    self._apply_registered_state_parser(
                        category,
                        state,
                        {"properties": state.get("properties", {})},
                    )

                _LOGGER.debug(
                    f"  设备: name={dev.get('device_name')}, device_id={device_id}, "
                    f"deviceType={dev.get('device_type_raw')}, uid={dev.get('uid')}, "
                    f"online={state.get('online')}, state={state.get('state')}"
                )

            self.async_set_updated_data(self.device_states)
        except ConfigEntryAuthFailed:
            raise
        except Exception as e:
            raise UpdateFailed(f"初始化失败: {str(e)}") from e

    async def _async_update_data(self) -> Dict[str, Any]:
        _LOGGER.debug("正在更新设备数据...")
        if self._transport_mode == TransportMode.LAN_ONLY:
            return self.device_states
        try:
            device_status_data = await self.https_client.fetch_device_status()
            if device_status_data:
                devices = self.https_client.parse_device_status_list(device_status_data)
                self.inventory.merge_cloud(devices)
            if self.gateway_manager is not None:
                await self.gateway_manager.async_update_cloud_gateways(
                    self.https_client.gateway_ips
                )
            # SSL 通道看门狗：云推送连接意外死亡（心跳失败/重连中断）时，
            # 由周期轮询兜底拉起，避免推送通道永久离线直到用户重载。
            if (
                self.ssl_client is not None
                and not self.ssl_client.connected
            ):
                self.hass.async_create_task(self._ensure_ssl_connected())
            return self.device_states
        except Exception as e:
            raise UpdateFailed(f"更新失败: {str(e)}") from e

    async def _ensure_ssl_connected(self) -> None:
        """后台确保 SSL 云推送连接在线（看门狗）。"""
        if self.ssl_client is None or self.ssl_client.connected:
            return
        _LOGGER.warning("检测到 SSL 云推送连接未就绪，后台尝试重连")
        try:
            await asyncio.wait_for(
                self.ssl_client.connect_and_login(), timeout=30
            )
        except asyncio.TimeoutError:
            _LOGGER.error("SSL 后台重连超时")
        except Exception as error:  # noqa: BLE001
            _LOGGER.error("SSL 后台重连失败: %s", error)

    def _on_ssl_reconnected(self) -> None:
        """SSL 重连成功：主动触发一次云端全量状态同步，补回断线期间的丢失推送。"""
        _LOGGER.info("SSL 云推送已重连，触发全量状态重同步")
        self.hass.async_create_task(self._resync_device_states())

    def _on_settings_changed(self) -> None:
        """App 改灯设置（cmd=113/update deviceSetting）：重同步云端 deviceSetting。

        cmd=113 只通知"配置变了"不带参数值，必须重新拉一次 readtable 才能拿到
        缓亮/缓灭/渐变/断电记忆的新值。App 连改多项会连发多条，这里做节流：
        已有同步任务在跑就不再重复创建，任务结束后再收到通知会正常新建。
        """
        pending = getattr(self, "_settings_resync_task", None)
        if pending is not None and not pending.done():
            return
        _LOGGER.debug("deviceSetting 变更，触发云端重同步")
        self._settings_resync_task = self.hass.async_create_task(
            self._resync_device_states()
        )

    async def _resync_device_states(self) -> None:
        """拉取一次 readtable 全量状态并合并（CLOUD 源，字段级 guard 防回滚）。"""
        try:
            device_status_data = await self.https_client.fetch_device_status()
            if device_status_data:
                devices = self.https_client.parse_device_status_list(
                    device_status_data
                )
                self.inventory.merge_cloud(devices)
                self.async_set_updated_data(self.device_states)
        except Exception as error:  # noqa: BLE001
            _LOGGER.debug("SSL 重连后的状态重同步失败: %s", error)

    async def _init_ssl_client(self):
        if self.ssl_client is not None:
            return

        while not self.https_client.family_id:
            _LOGGER.debug("等待family_id...")
            await asyncio.sleep(1)

        def on_session_id_obtained(session_id: str):
            _LOGGER.debug("设置session_id: %s", session_id)
            self.https_client.set_session_id(session_id)

        # SSL 控制通道跟随当前客户端的云端区域，不依赖模块级全局状态。
        ssl_host = self.https_client.cloud.ssl_host
        self.ssl_client = SSLClient(
            hass=self.hass,
            ssl_host=ssl_host,
            ssl_port=SSL_PORT,
            username=self.username,
            password_hash=self.password_hash,
            family_id=self.https_client.family_id,
            on_status_update=self.status_dispatcher.dispatch,
            on_session_id_obtained=on_session_id_obtained,
            on_reconnected=self._on_ssl_reconnected,
            on_settings_changed=self._on_settings_changed,
        )
        self.lock_media.configure(
            self.ssl_client,
            self.https_client.user_id or "",
            self.https_client.family_id or "",
        )

    async def _init_lan_gateways(self) -> None:
        """发现并连接局域网 MixPad 网关，接入 LAN 实时状态推送。"""
        if self.gateway_manager is not None:
            return
        lan_credentials = self.lan_credentials
        self.gateway_manager = GatewayManager(
            lan_credentials.username,
            lan_credentials.password_hash,
            self.https_client.gateway_ips,
            push_callback=self._on_lan_status_update,
            password_is_hash=True,
        )
        self.lan_adapter = LanControlAdapter(
            lan_credentials.username,
            self.gateway_manager,
        )
        await self._connect_all_lan_gateways()
        self._lan_discover_task = self.hass.async_create_background_task(
            self._lan_discover_loop(),
            name=f"{DOMAIN}_lan_gateway_discovery",
        )

    async def _connect_all_lan_gateways(self) -> None:
        if self.gateway_manager is None:
            return
        hosts = dict(self.gateway_manager.gateway_hosts)
        if not hosts:
            return
        results = await asyncio.gather(
            *(self.gateway_manager.ensure(uid) for uid in hosts),
            return_exceptions=True,
        )
        for uid, result in zip(hosts, results):
            if isinstance(result, BaseException):
                reason = (
                    result.reason
                    if isinstance(result, Exception) and hasattr(result, "reason")
                    else type(result).__name__
                )
                _LOGGER.debug("LAN 网关 %s 未就绪: %s", uid, reason)

    def _lan_gateway_connected(self, device_uid: str) -> bool:
        if self.gateway_manager is None:
            return False
        return self.gateway_manager.is_connected(device_uid)

    async def _lan_discover_loop(self) -> None:
        """周期刷新网关端点并保持连接（与 lan-control 的 5 分钟节奏一致）。"""
        while not self._lan_closed:
            await asyncio.sleep(300)
            if self._lan_closed or self.gateway_manager is None:
                return
            try:
                await self.gateway_manager.discover()
                await self._connect_all_lan_gateways()
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                _LOGGER.debug("LAN 网关发现失败: %s", e)

    @staticmethod
    def _lan_payload_device_id(payload: dict) -> Optional[str]:
        """兼容 deviceId / deviceID / device_id 三种推送字段。"""
        for field in ("deviceId", "deviceID", "device_id"):
            value = payload.get(field)
            if isinstance(value, bool) or not isinstance(value, (str, int)):
                continue
            device_id = str(value).strip()
            if device_id:
                return device_id
        return None

    @staticmethod
    def _lan_payload_gateway_uid(payload: dict) -> Optional[str]:
        for field in ("gatewayUid", "gatewayUID", "uid"):
            value = payload.get(field)
            if isinstance(value, str) and value.strip():
                return value.strip()
        return None

    @staticmethod
    def _lan_valid_state_payload(payload: dict) -> bool:
        """拒绝畸形状态值，避免污染实体状态。"""
        properties = payload.get("properties")
        if properties is not None and not isinstance(properties, dict):
            return False
        derived = {
            "battery",
            "door_state",
            "motion_detected",
            "smoke_detected",
            "gas_detected",
            "water_leak_detected",
            "emergency_state",
            "temperature",
            "humidity",
        }
        if derived.intersection(payload):
            return False
        for field in ("value1", "value2", "value3", "value4"):
            if field not in payload:
                continue
            value = payload[field]
            if isinstance(value, bool) or not isinstance(value, (str, int)):
                return False
            try:
                int(str(value).strip())
            except (TypeError, ValueError):
                return False
        return True

    def _on_lan_status_update(self, gateway_uid: str, payload: dict) -> None:
        """网关推送 → 校验 → 与云端同一条解析链（StateSource.LAN 优先）。"""
        device_id = self._lan_payload_device_id(payload)
        if device_id is None or not self._lan_valid_state_payload(payload):
            return
        device = self.devices.get(device_id)
        if not lan_state_allowed(device or {}, self._transport_mode):
            return
        expected_gateway = device.get("uid") if device is not None else None
        if isinstance(expected_gateway, str) and expected_gateway != gateway_uid:
            return
        payload_gateway = self._lan_payload_gateway_uid(payload)
        if payload_gateway is not None and payload_gateway != gateway_uid:
            return
        raw_status = {
            "raw_data": payload,
            "properties": payload.get("properties", {}),
            "value1": payload.get("value1"),
            "value2": payload.get("value2"),
            "value3": payload.get("value3"),
            "value4": payload.get("value4"),
            "statusType": payload.get("statusType"),
            "subDeviceType": payload.get("subDeviceType"),
            "cmd": payload.get("cmd"),
            "action": payload.get("action"),
            "event": payload.get("event"),
            "deviceId": device_id,
            "uid": payload.get("uid", ""),
            "online": True,
        }
        self.status_dispatcher.dispatch(
            device_id,
            raw_status,
            source=StateSource.LAN,
        )

    async def _prewarm_cos_credentials(self) -> None:
        await self.lock_media.prewarm()

    async def _query_clothes_horse_initial_status(self) -> None:
        """SSL 登录成功后，对所有晾衣架设备下发 cmd=100 查询初始状态。"""
        if not self.ssl_client:
            return
        for device_id, device in self.devices.items():
            category = classify_device(device)
            if category != DeviceCategory.CLOTHES_HORSE:
                continue
            try:
                await self.ssl_client.send_clothes_horse_query(device_id=device_id)
                _LOGGER.debug("[晾衣架初始查询] 已下发 cmd=100 device=%s", mask_id(device_id))
            except Exception as e:
                _LOGGER.warning("[晾衣架初始查询] %s 失败: %s", mask_id(device_id), e)

    async def _wait_for_control_response(self, device_id: str) -> dict | None:
        """发送控制后等待设备返回状态，3秒超时兜底。"""
        return await self.control.wait_for_response(device_id)

    def _apply_optimistic_state(
        self,
        device_id: str,
        values: Dict[str, Any],
    ) -> None:
        """Apply a local command fallback until SSL/cloud confirms it."""
        self.control.apply_optimistic(device_id, values)

    async def async_turn_on(self, device_id: str, brightness: int = None, color_temp: int = None) -> bool:
        """打开设备（基于 category 路由控制命令）。

        可选参数 brightness/color_temp 用于灯光一次性下发。
        """
        return await self.control.turn_on(
            device_id, brightness, color_temp
        )

    async def async_turn_off(self, device_id: str) -> bool:
        """关闭设备（基于 category 路由控制命令）。"""
        return await self.control.turn_off(device_id)

    async def async_trigger_scene(self, device_id: str, scene_no: str) -> bool:
        """触发面板按键绑定的场景（全开/全关）。

        场景目标状态由 scene.type 决定（1=全开→on，2=全关→off），绝不使用
        sceneBind.value1（它是 toggle 语义，真机实测与最终状态相反）。成员来自
        sceneBind 表，逐台走已验证的 turn_on/turn_off 链路；value1=-1 的非 onoff
        设备（如窗帘灯带）在解析层已过滤。

        这是复现 App 场景"批量开关灯"的效果，不是官方场景执行 API——日志证明
        App 点全开/全关就是把这些成员批量置 on/off。返回是否有任一成员下发成功。
        """
        import asyncio

        started = time.monotonic()
        device = self.devices.get(device_id) or {}
        binding = None
        for item in (device.get("scene_bindings") or []):
            if isinstance(item, dict) and item.get("bound_device_id") == scene_no:
                binding = item
                break
        if binding is None:
            _LOGGER.warning("场景键 %s 在设备 %s 上不存在，无法触发", mask_id(scene_no), mask_id(device_id))
            self._record_key_action(kind="scene", scene_no=scene_no, ok=False,
                                    elapsed_ms=(time.monotonic() - started) * 1000,
                                    detail="binding_not_found")
            return False

        target = binding.get("scene_target_state")
        if target not in ("on", "off"):
            _LOGGER.warning(
                "场景 %s 类型未知(type=%s)，不臆造触发指令",
                binding.get("bound_scene_name", scene_no),
                binding.get("bound_scene_type"),
            )
            self._record_key_action(kind="scene", scene_no=scene_no, ok=False,
                                    elapsed_ms=(time.monotonic() - started) * 1000,
                                    detail="unknown_scene_type")
            return False

        members = binding.get("scene_members") or []
        if not members:
            _LOGGER.warning("场景 %s 无成员设备，无法触发", mask_id(scene_no))
            self._record_key_action(kind="scene", scene_no=scene_no, ok=False,
                                    elapsed_ms=(time.monotonic() - started) * 1000,
                                    detail="no_members")
            return False

        # 批间冷却：上一批刚结束就立刻发下一批是网关被打满的直接成因
        # （真机：第一批 11 台 2.7s 成功，2.7s 后第二批 12 台全部
        # request_timeout 并连带心跳失败）。这里只挡住"紧接着"的下一批，
        # 间隔足够长的正常点按完全不受影响。
        loop = asyncio.get_running_loop()
        wait = float(getattr(self, "_scene_cooldown_until", 0.0)) - loop.time()
        if wait > 0:
            _LOGGER.debug("场景 %s 等待批次冷却 %.2fs", mask_id(scene_no), wait)
            await asyncio.sleep(wait)

        async def _apply(member_id: str) -> bool:
            # 并发闸门：一次场景 11~12 台全并发会打满网关请求队列（真机实测
            # 12 台全部 request_timeout 并连带心跳失败）。限制在飞数量，
            # 完成一台立即补一台，既保护网关又不改变返回的成功台数语义。
            async with self._scene_concurrency:
                try:
                    if target == "on":
                        return bool(await self.async_turn_on(member_id))
                    return bool(await self.async_turn_off(member_id))
                except Exception as err:  # noqa: BLE001 - 单成员失败不影响其它成员
                    _LOGGER.warning("场景成员 %s 下发失败: %s", member_id, err)
                    return False

        results = await asyncio.gather(
            *(_apply(m.get("device_id")) for m in members if m.get("device_id")),
            return_exceptions=True,
        )
        ok = sum(1 for r in results if r is True)
        _LOGGER.info(
            "触发场景 %s(%s)：成员 %d 台，成功 %d 台",
            binding.get("bound_scene_name") or mask_id(scene_no), target, len(members), ok,
        )
        # 本批结束即开始冷却，下一次场景触发会等满窗口再下发
        self._scene_cooldown_until = loop.time() + SCENE_BATCH_COOLDOWN_SECONDS
        _transport = getattr(self.control, "last_transport", None)
        channel = None
        if _transport is not None:
            channel = next(
                (v for m in members
                 if (v := _transport(m.get("device_id")))),
                None,
            )
        self._record_key_action(
            kind="scene", scene_no=scene_no, key_no=binding.get("key_no"),
            ok=ok > 0, elapsed_ms=(time.monotonic() - started) * 1000,
            channel=channel, detail=f"{ok}/{len(members)}",
        )
        return ok > 0

    async def async_publish_local_key(
        self, device_id: str, key_no: int, action: str = "press"
    ) -> dict:
        """发布一次"本地按键代理"事件（事件总线 + event 实体）。

        物理按键上报协议尚未抓到，HA 侧点按 button 时同样发按键事件，
        使自动化可以先按键号驱动，而不必等待真机上报格式。
        """
        device = self.devices.get(device_id) or {}
        payload = build_local_key_event(device, key_no, action, "local")
        self._publish_scene_key_event(device_id, {}, payload)
        self._record_key_action(kind="local_event", key_no=key_no, ok=True,
                                detail=action)
        return payload

    def local_key_debounced(self, device_id: str, key_no: int) -> bool:
        """同键去抖：返回 True 表示窗口内的重复按下应被忽略。

        按钮无反馈时用户容易连点，若每次都排一个后台场景任务会互相叠加
        （真机日志：16s 内连点 13 次、灯反复全开/全关）。去抖只影响"复现
        绑定动作"，事件发布仍在 button 侧即时完成。
        """
        allowed, times = debounce_allowed(
            self._local_key_press_times, (device_id, key_no), time.monotonic()
        )
        self._local_key_press_times = times
        if not allowed:
            _LOGGER.debug("按键 %s 在去抖窗口内重复按下，忽略绑定动作", key_no)
            self._record_key_action(kind="debounced", key_no=key_no,
                                    detail="duplicate_in_window")
        return not allowed

    def _spawn_key_task(self, key: tuple, job: Any) -> bool:
        """同一 (设备, 键/场景) 只保留一个在跑的后台任务；返回是否新建。

        去抖只能挡住短时连点；若上一个动作仍在跑（13 台场景批量实测 3~4.7s），
        旧实现直接丢弃这次点击——用户连点两下只生效一下，手感就是"不灵敏"。
        现在改为记一次"最后一击"：当前任务结束后补跑一次，多次连点合并成一次，
        既不堆积任务也不吞掉用户最后的意图。

        ``job`` 是工厂（无参可调用、返回协程），需要时为补跑再造一个协程。
        """
        self._key_action_factories[key] = job
        existing = self._key_action_tasks.get(key)
        if existing is not None and not existing.done():
            self._key_action_rerun.add(key)
            _LOGGER.debug("按键动作 %s 仍在执行，记为最后一击待补跑", key)
            return False
        self._start_key_task(key)
        return True

    def _start_key_task(self, key: tuple) -> None:
        """按已登记的工厂真正启动一个后台任务。"""
        factory = self._key_action_factories.get(key)
        if factory is None:
            return
        coro = factory()
        if coro is None:
            return
        task = self.hass.async_create_task(coro)
        self._key_action_tasks[key] = task
        task.add_done_callback(lambda finished: self._on_key_task_done(key, finished))

    def _on_key_task_done(self, key: tuple, finished: asyncio.Task) -> None:
        if self._key_action_tasks.get(key) is finished:
            self._key_action_tasks.pop(key, None)
        if key in self._key_action_rerun:
            self._key_action_rerun.discard(key)
            if not getattr(self.hass, "is_stopping", False):
                _LOGGER.debug("按键动作 %s 结束，补跑最后一次点击", key)
                self._start_key_task(key)
                return
        self._key_action_factories.pop(key, None)

    def _record_key_action(
        self,
        *,
        kind: str,
        key_no: int | None = None,
        scene_no: str | None = None,
        target_id: str | None = None,
        ok: bool = False,
        elapsed_ms: float | None = None,
        channel: str | None = None,
        detail: str = "",
    ) -> None:
        """记一条按键动作下发诊断（仅内存，ID 在导出时统一指纹化）。

        kind: local_event / scene / toggle / unsupported / debounced。
        channel 取控制执行器记录的最近一次下发通道（lan/cloud）。
        """
        self._key_action_log.append({
            "ts": time.time(),
            "kind": kind,
            "key_no": key_no,
            # 下面几个 ID 字段先原样存内存，诊断导出时经指纹化函数处理，
            # 保证与 devices / scene_key_packets 使用同一套盐可关联。
            "scene_no": scene_no,
            "target_id": target_id,
            "ok": bool(ok),
            "elapsed_ms": round(elapsed_ms, 1) if elapsed_ms is not None else None,
            "channel": channel,
            "detail": detail,
        })
        overflow = len(self._key_action_log) - self.KEY_ACTION_LOG_LIMIT
        if overflow > 0:
            del self._key_action_log[:overflow]

    def schedule_key_bindings(self, device_id: str, key_no: int) -> bool:
        """把按键绑定动作放到后台执行，让 button 的 async_press 立即返回。"""
        def _job():
            async def _run() -> None:
                try:
                    await self.async_run_key_bindings(device_id, key_no)
                except Exception as err:  # noqa: BLE001 - 后台任务不能抛出未捕获异常
                    _LOGGER.warning("按键 %s 后台绑定动作失败: %s", key_no, err)

            return _run()

        return self._spawn_key_task((device_id, key_no), _job)

    def schedule_scene_trigger(self, device_id: str, scene_no: str) -> bool:
        """面板情景键同样后台化：批量下发可能耗时数秒，不应卡住按钮 UI。"""
        def _job():
            async def _run() -> None:
                try:
                    await self.async_trigger_scene(device_id, scene_no)
                except Exception as err:  # noqa: BLE001
                    _LOGGER.warning("情景键后台触发失败: %s", err)

            return _run()

        return self._spawn_key_task((device_id, f"scene:{scene_no}"), _job)

    def _effective_onoff_state(self, device_id: str) -> bool | None:
        """按键 toggle 的目标状态：真实状态优先，本地刚下发且未回填时用意图。

        cmd=42 回填实测 0.17~0.7s（负载高时更久），而按键去抖只有 1s。反馈没到
        就再按一次会读到旧状态、重发同一条指令，表现为"第二下点了没反应"。
        这里在 ``KEY_INTENT_TTL_SECONDS`` 窗口内、且最后一次推送早于本地下发时，
        以"已下发意图"作为取反基准；一旦反馈回填（推送时间晚于下发时间），
        立刻回落到真实状态，不会长期自我欺骗。
        """
        confirmed = target_onoff_state(self.get_device_state(device_id))
        intent = self._key_target_intents.get(device_id)
        if intent is None:
            return confirmed
        desired, intent_ts = intent
        if time.time() - intent_ts > KEY_INTENT_TTL_SECONDS:
            self._key_target_intents.pop(device_id, None)
            return confirmed
        last_push = self._last_update_time.get(device_id) or 0.0
        if last_push >= intent_ts:
            self._key_target_intents.pop(device_id, None)
            return confirmed
        return desired

    async def async_run_key_bindings(self, device_id: str, key_no: int) -> bool:
        """按 remoteBind 拓扑复现某键的绑定动作，只走已验证下发链路。

        - scene：async_trigger_scene（按 scene.type 批量 on/off）；
        - toggle：读目标设备明确状态后取反，走 async_turn_on/off；
        - 未验证的 payload / 缺失目标：只发事件，不下发任何指令。
        """
        device = self.devices.get(device_id) or {}
        actions = key_binding_actions(device, key_no)
        ok = False
        for action in actions:
            kind = action.get("kind")
            if kind == "scene":
                result = await self.async_trigger_scene(
                    device_id, str(action.get("scene_no") or "")
                )
                ok = bool(result) or ok
            elif kind == "toggle":
                target = str(action.get("target_id") or "")
                current = self._effective_onoff_state(target)
                if current is None:
                    _LOGGER.warning(
                        "按键 %s 绑定到 %s 的开关状态未知，不下发 toggle",
                        key_no, fingerprint(target, self._redaction_salt),
                    )
                    continue
                _LOGGER.debug(
                    "按键 %s 复现绑定动作: target=%s evidence=%s current=%s",
                    key_no, fingerprint(target, self._redaction_salt),
                    action.get("evidence"), "on" if current else "off",
                )
                t0 = time.monotonic()
                result = (
                    await self.async_turn_off(target)
                    if current
                    else await self.async_turn_on(target)
                )
                self._record_key_action(
                    kind="toggle", key_no=key_no, target_id=target,
                    ok=bool(result), elapsed_ms=(time.monotonic() - t0) * 1000,
                    channel=self.control.last_transport(target),
                    detail=f"evidence={action.get('evidence')}",
                )
                if result:
                    # 记下意图：反馈没回填前以它为准，避免下一次按下读到旧状态
                    self._key_target_intents[target] = (not current, time.time())
                ok = bool(result) or ok
            else:
                _LOGGER.debug(
                    "按键 %s 的绑定动作未验证(%s)，仅发布按键事件",
                    key_no, action.get("reason"),
                )
                self._record_key_action(
                    kind="unsupported", key_no=key_no,
                    target_id=str(action.get("target_id") or "") or None,
                    ok=False, detail=str(action.get("reason") or ""),
                )
        return ok

    async def async_set_cover_position(self, device_id: str, position: int) -> bool:
        return await self.control.set_cover_position(device_id, position)

    async def async_stop_cover(self, device_id: str) -> bool:
        """停止窗帘电机。"""
        return await self.control.stop_cover(device_id)

    async def async_dream_curtain_action(self, device_id: str, action: str) -> bool:
        return await self.control.dream_curtain_action(device_id, action)

    async def async_set_dream_curtain_angle(self, device_id: str, angle: int) -> bool:
        return await self.control.set_dream_curtain_angle(device_id, angle)

    async def async_set_bath_heater_temperature(self, device_id: str, temperature: int) -> bool:
        return await self.control.set_bath_heater_temperature(device_id, temperature)

    async def async_set_bath_heater_run_mode(self, device_id: str, run_mode: str) -> bool:
        return await self.control.set_bath_heater_run_mode(device_id, run_mode)

    async def async_set_floor_heating_temperature(self, device_id: str, temperature: int) -> bool:
        return await self.control.set_floor_heating_temperature(device_id, temperature)

    async def async_set_brightness(self, device_id: str, brightness: int) -> bool:
        """设置亮度（HA LightEntity 使用 0-255 范围）。"""
        return await self.control.set_brightness(device_id, brightness)

    async def async_set_color_temp(self, device_id: str, color_temp_k: int) -> bool:
        """单独设置色温（Kelvin）"""
        return await self.control.set_color_temp(device_id, color_temp_k)

    async def async_set_light_param(self, device_id: str, brightness: Optional[int], color_temp_k: Optional[int]) -> bool:
        """一次性下发亮度+色温（合并单条cmd15指令，避免两次请求不同步）"""
        return await self.control.set_light_param(
            device_id, brightness, color_temp_k
        )

    # ------------------------------------------------------------------
    # 空调控制（deviceType=36，cmd=15 set property）
    # ------------------------------------------------------------------
    async def _async_ac_control_raw(self, device_id: str, device_uid: str,
                                    value1=None, value2=None, value3=None, value4=None,
                                    order: str = "set property") -> bool:
        """下发空调原始指令（value1~value4）。

        根据智家365 App 抓包实测（2026-07-17），AC 控制使用以下 order：
          - 开机:     order="on",               value1=0, value2=模式, value3=风速, value4=温度<<16
          - 关机:     order="off",              value1=1, value2=模式, value3=风速, value4=温度<<16
          - 切模式:   order="mode setting",     value1=0, value2=模式
          - 设温度:   order="temperature setting",  value1=0, value2=模式, value3=风速, value4=(temp*100)<<16
          - 设风速:   order="wind setting",     value1=0, value2=模式, value3=风速, value4=温度<<16
        """
        from .packet import HomemateJsonData

        owner, scope = self.control._transport(device_id)
        if owner is None:
            _LOGGER.error("控制通道未初始化，无法下发空调指令")
            return False

        _LOGGER.debug(
            "下发空调控制 %s scope=%s order=%s v1=%s, v2=%s, v3=%s, v4=%s",
            mask_id(device_id), scope, order, value1, value2, value3, value4,
        )
        if scope == "lan":
            try:
                ok = bool(
                    await owner.send_ac_control(
                        device_id,
                        device_uid,
                        order=order,
                        value1=value1,
                        value2=value2,
                        value3=value3,
                        value4=value4,
                    )
                )
            except Exception as error:  # noqa: BLE001 - cloud fallback is intentional
                _LOGGER.debug(
                    "LAN 空调控制失败，回退云端: device=%s error=%s",
                    mask_id(device_id),
                    type(error).__name__,
                )
                ok = False
            if ok:
                self._apply_ac_optimistic(device_id, value1, value2, value3, value4)
                return ok
            _LOGGER.debug("LAN 空调控制未确认，回退 SSL: device=%s", mask_id(device_id))

        if (
            not self.ssl_client
            or not self.ssl_client.session_key
            or self.ssl_client.session_key == DEFAULT_KEY.encode("utf-8")
        ):
            _LOGGER.warning("会话密钥无效，无法下发空调指令")
            return False

        payload = HomemateJsonData.ssl_control_ac(
            self.username,
            device_id,
            device_uid,
            order=order,
            value1=value1,
            value2=value2,
            value3=value3,
            value4=value4,
        )
        await self.ssl_client._send_packet(payload, self.ssl_client.session_key)

        # ★ 等待空调设备响应
        response = await self._wait_for_control_response(device_id)
        if not response:
            # 超时，保留乐观更新兜底
            self._apply_ac_optimistic(device_id, value1, value2, value3, value4)
        else:
            # 有响应就触发 coordinator 更新（SSL 推送会回调 on_status_update）
            dev_state = self.get_device_state(device_id)
            if dev_state:
                self.async_set_updated_data(self.device_states)
        return True

    def _apply_ac_optimistic(
        self,
        device_id: str,
        value1,
        value2,
        value3,
        value4,
    ) -> None:
        """空调控制后的乐观状态回写（等待回显超时时使用）。"""
        dev_state = self.get_device_state(device_id)
        if not dev_state:
            return
        optimistic_fields = set()
        if value1 is not None:
            dev_state["state"] = value1 == 0
            optimistic_fields.add("state")
        if value2 is not None:
            ac_mode_map = {2: "dehumidify", 3: "cool", 4: "heat", 7: "fan_only"}
            dev_state["ac_mode"] = ac_mode_map.get(value2, f"unknown({value2})")
            dev_state["ac_mode_raw"] = value2
            optimistic_fields.update(("ac_mode", "ac_mode_raw"))
        if value3 is not None:
            fan_speed_map = {1: "low", 2: "medium", 3: "high"}
            dev_state["fan_speed"] = fan_speed_map.get(value3, f"unknown({value3})")
            dev_state["fan_speed_raw"] = value3
            optimistic_fields.update(("fan_speed", "fan_speed_raw"))
        if value4 is not None:
            try:
                temp_raw = value4 >> 16
                dev_state["temperature"] = (
                    round(temp_raw / 100.0, 1) if temp_raw else 0
                )
            except (TypeError, ValueError):
                dev_state["temperature"] = value4
            optimistic_fields.add("temperature")
        if optimistic_fields:
            self.state_store.mark(
                device_id,
                optimistic_fields,
                StateSource.OPTIMISTIC,
            )
        self.async_set_updated_data(self.device_states)

    async def async_set_ac_mode(self, device_id: str, ac_mode: str) -> bool:
        """控制空调模式（cool/dehumidify/heat/fan_only）"""
        device = self.devices.get(device_id)
        if not device:
            return False
        mode_map = {"dehumidify": 2, "cool": 3, "heat": 4, "fan_only": 7}
        mode_value = mode_map.get(ac_mode.lower())
        if mode_value is None:
            _LOGGER.error(f"无效的空调模式: {ac_mode}")
            return False
        # 切模式：order="mode setting", value1=0, value2=模式码
        # 并继承当前温度
        dev_state = self.get_device_state(device_id) or {}
        cur_v4 = dev_state.get("value4", 0)
        if not cur_v4:
            cur_v4 = 2500 << 16
        return await self._async_ac_control_raw(device_id, device.get("uid", ""),
                                                value1=0, value2=mode_value,
                                                value4=cur_v4,
                                                order="mode setting")

    async def async_set_ac_temperature(self, device_id: str, temperature: float) -> bool:
        """控制空调温度（摄氏度）"""
        device = self.devices.get(device_id)
        if not device:
            return False
        
        # 温度设定：order="temperature setting", value2=当前模式, value3=当前风速, value4=(temp*100)<<16
        dev_state = self.get_device_state(device_id) or {}
        cur_v2 = dev_state.get("ac_mode_raw", 3)
        cur_v3 = dev_state.get("fan_speed_raw", 1)
        
        target_temp_scaled = int(temperature * 100)
        value4 = target_temp_scaled << 16
        
        return await self._async_ac_control_raw(device_id, device.get("uid", ""),
                                                value1=0, value2=cur_v2,
                                                value3=cur_v3, value4=value4,
                                                order="temperature setting")

    async def async_set_ac_fan_speed(self, device_id: str, fan_speed: str) -> bool:
        """控制空调风速（low/medium/high）"""
        device = self.devices.get(device_id)
        if not device:
            return False
        speed_map = {"low": 1, "medium": 2, "high": 3}
        speed_value = speed_map.get(fan_speed.lower())
        if speed_value is None:
            _LOGGER.error(f"无效的风速: {fan_speed}")
            return False
        # 风速设定：order="wind setting", value2=当前模式, value3=风速, value4=当前温度<<16
        dev_state = self.get_device_state(device_id) or {}
        cur_v2 = dev_state.get("ac_mode_raw", 3)
        cur_v4 = dev_state.get("value4", 0)
        if not cur_v4:
            cur_v4 = 2500 << 16
        return await self._async_ac_control_raw(device_id, device.get("uid", ""),
                                                value1=0, value2=cur_v2,
                                                value3=speed_value, value4=cur_v4,
                                                order="wind setting")

    # ------------------------------------------------------------------
    # 新风系统控制（deviceType=516, cmd=15 set property）
    # ------------------------------------------------------------------
    async def async_ventilation_state_update(self, device_id: str, value1: int) -> bool:
        """新风系统控制（value1 格式）。
        value1: 0=慢, 50=停, 100=快
        """
        return await self.control.ventilation_state_update(device_id, value1)

    async def async_set_ventilation_preset_mode(self, device_id: str, preset_mode: str) -> bool:
        """设置新风系统预设模式（停/慢/快）"""
        return await self.control.set_ventilation_preset_mode(
            device_id, preset_mode
        )

    # ------------------------------------------------------------------
    # 晾衣架控制（cmd=98）
    # ------------------------------------------------------------------
    async def async_clothes_horse_control(self, device_id: str, feature: str, value: str) -> bool:
        """晾衣架控制。

        feature: lighting/sterilizing/wind_drying/heat_drying/main_switch/motor
        value: on/off (开关类) 或 up/down/stop (电机类)
        """
        return await self.control.clothes_horse_control(
            device_id, feature, value
        )

    def get_device(self, device_id: str) -> Optional[Dict[str, Any]]:
        return self.devices.get(device_id)

    def get_device_state(self, device_id: str) -> Optional[Dict[str, Any]]:
        state = self.device_states.get(device_id)
        if state is None:
            return None
        online = self._derive_online(device_id, state)
        if online != state.get("online", False):
            derived = dict(state)
            derived["online"] = online
            return derived
        return state

    def _derive_online(self, device_id: str, state: dict) -> bool:
        """正向证据判定可用性：不因"推送安静"而判离线。

        - 实时推送新鲜（OFFLINE_TIMEOUT 内）→ 在线；
        - 所属 LAN 网关会话活跃 → 在线（Zigbee 设备静默是常态，网关可达即视为设备可达）；
        - 否则云端 deviceStatus 记录新鲜（updateTimeSec 在 CLOUD_RECORD_STALE_SECONDS 内）
          → 以云端 online 为准（云端明确 0 才离线）；
        - 否则（无任何新鲜证据）→ 保持最后已知在线状态，不臆断离线。
        """
        now = time.time()
        last_push = self._last_update_time.get(device_id)
        push_fresh = (
            last_push is not None and (now - last_push) <= self.OFFLINE_TIMEOUT
        )
        if push_fresh:
            return True
        if self.lan_gateway_connected(device_id):
            return True
        cloud_online = state.get("cloud_online")
        cloud_time = state.get("cloud_online_time")
        has_cloud_time = isinstance(cloud_time, (int, float))

        # cloud_only 设备（WiFi 直连门锁 522 / 晾衣机 52）不走 LAN 网关，
        # 其 deviceStatus.online 在休眠/节能时恒报 0，记录也只在刷卡/开门时更新——
        # 数天不刷新是常态。真机观察：门锁 online_time 超出通用 2h 窗口且
        # online=0，但电量/锁状态/摄像头属性齐全、设备显然可达。
        # 对这类设备用宽松窗口（7 天）：有云端记录时间且在窗口内即判在线，
        # 不再被瞬时休眠的 online=0 或 2h 阈值误判离线。按设备能力判定，非房间/型号定制。
        device = self.devices.get(device_id)
        is_cloud_only = False
        if device is not None:
            try:
                is_cloud_only = capability_for(device).cloud_only
            except Exception:  # noqa: BLE001 - 能力解析异常不应影响可用性判定
                is_cloud_only = False
        if is_cloud_only and has_cloud_time:
            if (now - cloud_time) <= self.CLOUD_ONLY_ONLINE_WINDOW_SECONDS:
                return True

        # 非 cloud_only：云端记录新鲜（2h 内）才以云端 online 为准。
        cloud_fresh = (
            cloud_online is not None
            and has_cloud_time
            and (now - cloud_time) <= self.CLOUD_RECORD_STALE_SECONDS
        )
        if cloud_fresh:
            return bool(cloud_online)
        return bool(state.get("online", False))

    async def async_cleanup(self):
        self._lan_closed = True
        if self._lan_discover_task is not None:
            self._lan_discover_task.cancel()
            self._lan_discover_task = None
        if self.gateway_manager is not None:
            await self.gateway_manager.close()
            self.gateway_manager = None
            _LOGGER.debug("LAN 网关已清理")
        if self.ssl_client:
            await self.ssl_client._disconnect()
            _LOGGER.debug("SSL连接已断开清理")
        if self.https_client:
            await self.https_client.close()
            _LOGGER.debug("HTTPS客户端已清理")

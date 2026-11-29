"""Device discovery and cloud inventory reconciliation."""

from __future__ import annotations

import logging
import time
from typing import Any, Callable, MutableMapping

from .device_types import DeviceCategory, classify_device, is_hidden_category
from .device_identity import resolve_hubs
from .device_display import build_product_name_index


def _backfill_product_name_display(devices: list[dict[str, Any]]) -> None:
    """把同 pid 的 PDI 产品名回填到缺属性的双通道设备（仅展示字段）。

    type=38 的灯与 type=503 同 pid，但 properties 为空、没有 PhysicalDevInfo，
    显示名会落到 category 兜底（"调光调色灯"），与 type=503 的"色温灯"不一致。
    这里只在设备字典上加一个 ``product_name_display`` 展示字段，不改 category、
    device_type_raw、properties、控制协议或 unique_id。
    """
    index = build_product_name_index(devices)
    if not index:
        return
    for device in devices:
        if not isinstance(device, dict):
            continue
        pid = str(device.get("model") or "").strip()
        name = index.get(pid)
        if not name:
            continue
        props = device.get("properties")
        pdi = props.get("PhysicalDevInfo") if isinstance(props, dict) else None
        # 已有自身产品名的设备不覆盖（真机 PDI 优先）。
        if isinstance(pdi, dict) and str(
            pdi.get("pruductName") or pdi.get("productName") or ""
        ).strip():
            continue
        device["product_name_display"] = name
from .lock_status import normalize_battery_properties
from .parsers import get_state_parser
from .state_store import StateSource, StateStore
from .const import CLOUD_RECORD_STALE_SECONDS


_LOGGER = logging.getLogger(__name__)

_BATTERY_FIELDS = (
    "dry_battery_level",
    "dry_battery_setup",
    "lithium_battery_level",
    "lithium_battery_setup",
)


class DeviceInventory:
    """Own device discovery, initial state construction, and cloud merges."""

    def __init__(
        self,
        client: Any,
        devices: MutableMapping[str, dict[str, Any]],
        states: MutableMapping[str, dict[str, Any]],
        state_store: StateStore,
        on_removed: Callable[[str], None],
    ) -> None:
        self.client = client
        self.devices = devices
        self.states = states
        self.state_store = state_store
        self._on_removed = on_removed
        # 全量设备（含被隐藏的父面板/网关），用于解析 hub 身份与名称
        self.all_devices: dict[str, dict[str, Any]] = {}
        # 最近一次 readtable 原始记录，仅用于诊断（输出时脱敏）
        self.last_raw_devices: list[dict[str, Any]] = []

    async def discover(self) -> tuple[Any, list[dict[str, Any]]]:
        """Discover devices via readtable, description, then homepage data."""
        status_data = await self.client.fetch_device_status()
        if not status_data:
            return None, []

        raw_devices = status_data.get("device", []) if isinstance(status_data, dict) else []
        self.last_raw_devices = [d for d in raw_devices if isinstance(d, dict)]
        devices = self.client.parse_device_status_list(status_data)
        if not devices:
            _LOGGER.warning(
                "readtable 未解析到设备，回退到 getDeviceDesc 构建设备列表..."
            )
            description = await self.client.fetch_device_desc(last_update_time=0)
            if description:
                described = description.get(
                    "deviceDescList", description.get("devices", [])
                )
                if isinstance(described, list) and described:
                    devices = self.client.parse_device_status_list(
                        {"device": described, "deviceStatus": {}}
                    )
                    _LOGGER.info("getDeviceDesc 回退解析到 %s 个设备", len(devices))

        if not devices:
            _LOGGER.warning(
                "getDeviceDesc 未构建到设备，回退到 queryHomepageData..."
            )
            homepage = await self.client.fetch_homepage_data()
            if isinstance(homepage, dict):
                homepage_devices = homepage.get(
                    "deviceList", homepage.get("device", [])
                ) or []
                if isinstance(homepage_devices, list) and homepage_devices:
                    devices = self.client.parse_device_status_list(
                        {"device": homepage_devices, "deviceStatus": {}}
                    )
                    _LOGGER.info(
                        "queryHomepageData 回退解析到 %s 个设备", len(devices)
                    )

        return status_data, devices

    def initialize(self, discovered: list[dict[str, Any]]) -> None:
        """Populate visible devices and their category-specific initial state."""
        self.all_devices = {
            d["device_id"]: d for d in discovered if isinstance(d, dict) and d.get("device_id")
        }
        _backfill_product_name_display(discovered)
        hub_map = resolve_hubs(discovered)
        for device in discovered:
            device_id = device["device_id"]
            category = classify_device(device)
            _LOGGER.info(
                "设备分类: deviceId=%s, name=%s, deviceType=%s, subType=%s, "
                "classId=%s, parentUid=%s, appDeviceId=%s, endpoint=%s, "
                "model=%s, category=%s",
                device_id,
                device.get("device_name", ""),
                device.get("device_type_raw", ""),
                device.get("sub_device_type", ""),
                device.get("class_id", ""),
                device.get("parent_uid", ""),
                device.get("app_device_id", ""),
                device.get("endpoint", ""),
                device.get("model", ""),
                category.name,
            )
            if is_hidden_category(category):
                _LOGGER.debug(
                    "[过滤] 跳过隐藏类别设备: %s category=%s",
                    device_id,
                    category.name,
                )
                continue

            device.update(hub_map.get(device_id, {}))
            self.devices[device_id] = device
            seed_values = self._cloud_values_allowed(device, category)
            state = self._initial_state(device, seed_values=seed_values)
            parser = get_state_parser(category)
            # 参数字段（brightness/color_temp/properties/温湿度等）与开关 state 分开处理：
            # 云端 deviceStatus 的 updateTimeSec 常是 2023 年的历史快照，会被判为陈旧。
            # 陈旧记录的"开关状态"不可信（nan_nan 场景：云端说开、实际已关），所以 state
            # 保持门控为 False；但亮度/色温/温湿度等"属性值"即使陈旧也远优于 null，
            # 且不会造成"误显开"。因此 parser 始终运行以填充这些参数，随后只对
            # 陈旧记录回写 state=False。
            if parser is not None:
                parser(
                    state,
                    {
                        "properties": device.get("properties", {}),
                        "value1": device.get("value1"),
                        "value2": device.get("value2"),
                        "value3": device.get("value3"),
                        "value4": device.get("value4"),
                    },
                ).apply_to(state)
            if not seed_values:
                # 陈旧云端快照的"开关位"不可信（nan_nan 场景：云端说开、实际关）。
                # 但若设备在线且 parser 已按 value1 优先解析出开状态，这是"灯确实开着"
                # 的正向证据，不应被门控为关。此前一律门控为关会导致 HA 显示"关"、
                # 亮度/色温空白、开关命令看起来失效。
                # 条件收敛到"在线 + 灯类 + parser 判开"，nan_nan（陈旧且无明确开关位）
                # 仍被门控；亮度仅由 parser 兜底使用，不单独作为开状态证据。
                if self._has_positive_light_evidence(category, state):
                    pass  # 信任 parser 依据亮度解析出的开状态
                else:
                    state["state"] = False
            if category == DeviceCategory.DOOR_LOCK:
                state.update(self._battery_state(device))
            elif category == DeviceCategory.CLOTHES_HORSE:
                state.update(
                    {
                        "motor_state": "stop",
                        "lighting_state": False,
                        "heat_drying_state": False,
                        "wind_drying_state": False,
                        "sterilizing_state": False,
                        "main_switch_state": False,
                    }
                )
            elif category == DeviceCategory.VENTILATION_SYSTEM:
                state.update(
                    {
                        "fan_speed": device.get("fan_speed", "停"),
                        "temperature": device.get("temperature"),
                    }
                )
            self.states[device_id] = state

        _LOGGER.info(
            "[关系诊断] 共 %s 台设备: 含 parentUid %s 台, 含 appDeviceId %s 台, "
            "含 endpoint %s 台, 原始 readtable %s 条",
            len(discovered),
            sum(1 for d in discovered if d.get("parent_uid")),
            sum(1 for d in discovered if d.get("app_device_id")),
            sum(1 for d in discovered if d.get("endpoint")),
            len(self.last_raw_devices),
        )

    @staticmethod
    def _has_positive_light_evidence(category: DeviceCategory, state: dict) -> bool:
        """陈旧云端快照是否带有可信的"灯开着"证据。

        判定完全基于设备自身语义，不按房间名 / deviceId / 具体型号定制：
        * 是灯具类别（有可调亮度语义）；
        * 设备在线（网关会话活跃，非离线的陈旧残影）；
        * parser 已按 value1 优先解析出开状态（亮度仅作兜底）。

        与 parsers/light.py 使用同一口径：关灯后亮度值仍可能保留，仅凭
        brightness>0 判断开会与 value1=1（关）冲突。
        """
        light_categories = (
            DeviceCategory.DIM_COLOR_LIGHT,
            DeviceCategory.DIMMABLE_LIGHT,
            DeviceCategory.CCT_LIGHT,
            DeviceCategory.CCT_LIGHT_STRIP,
            DeviceCategory.ZIGBEE_DIMMABLE_LIGHT,
            DeviceCategory.FAST_MOVE_DIM_COLOR_LIGHT,
            DeviceCategory.MONO_LIGHT,
            DeviceCategory.LEGACY_LIGHT,
            DeviceCategory.SIMPLE_ZIGBEE_LIGHT,
        )
        if category not in light_categories:
            return False
        if not state.get("online"):
            return False
        return bool(state.get("state"))

    def _cloud_record_fresh(self, device: dict) -> bool:
        """云端 deviceStatus 记录是否新鲜（updateTimeSec 在可信窗口内）。

        陈旧记录说明设备近期没有通过云端上报（LAN 通道推送的设备常见），
        其值字段不可信，不应覆盖运行时状态（否则会把"实际已关"显示成"开"）。
        """
        online_time = device.get("online_time")
        if not isinstance(online_time, (int, float)):
            return False
        return (time.time() - online_time) <= CLOUD_RECORD_STALE_SECONDS

    def _cloud_values_allowed(self, device: dict, category) -> bool:
        """云端值字段是否允许合并/播种。

        云端记录新鲜 → 允许；cloud_only 设备（晾衣机等，云端记录是唯一值来源）
        → 即使陈旧也允许；其余（LAN 通道设备，如灯光/窗帘）陈旧记录不可信。
        """
        if category == DeviceCategory.CLOTHES_HORSE:
            return True
        return self._cloud_record_fresh(device)

    def merge_cloud(self, discovered: list[dict[str, Any]]) -> None:
        """Merge a periodic cloud snapshot without overwriting fresh SSL fields."""
        _backfill_product_name_display(discovered)
        hub_map = resolve_hubs(discovered)
        for device in discovered:
            device_id = device["device_id"]
            category = classify_device(device)
            if is_hidden_category(category):
                self._remove(device_id)
                continue

            device.update(hub_map.get(device_id, {}))
            self.all_devices[device_id] = device
            self.devices[device_id] = device
            seed_values = self._cloud_values_allowed(device, category)
            if device_id not in self.states:
                self.states[device_id] = self._periodic_initial_state(
                    device, seed_values=seed_values
                )

            # 云端快照合并：
            # - 不再把云端 online 直接写进运行时 "online"（readtable 的 online 可能陈旧，
            #   会把"实际在线但长时间无推送"的设备误判为离线）。改为独立字段
            #   cloud_online / cloud_online_time，由 coordinator 按记录新鲜度决定可用性。
            # - online 缺失保持 None，不强制写 False（未知 ≠ 离线）。
            # - 值字段（state/position/brightness/color_temp 等）仅允许播种云端值时合并：
            #   陈旧记录且非 cloud_only（设备走 LAN 推送、云端长期未更新）不覆盖运行时
            #   真实状态，避免"实际已关"的设备被陈旧的云端快照重新显示为"开"。
            cloud_state = {
                field: device[field]
                for field in (
                    "state",
                    "position",
                    "brightness",
                    "color_temp",
                    "temperature",
                    "humidity",
                )
                if field in device and device[field] is not None
            }
            if not seed_values:
                # 陈旧云端快照只剔除"开关/位置"，不动亮度/色温/温湿度等属性参数。
                cloud_state.pop("state", None)
                cloud_state.pop("position", None)
            cloud_online = device.get("online")
            cloud_online_time = device.get("online_time")
            if cloud_online is not None:
                cloud_state["cloud_online"] = bool(cloud_online)
            if cloud_online_time is not None:
                cloud_state["cloud_online_time"] = cloud_online_time
            status = device.get("status", {})
            if isinstance(status, dict):
                cloud_state.update(status)
            # 灯设置参数（缓亮/缓灭/渐变/断电记忆）来自 deviceSetting 表，
            # 每次云端快照都刷新；cmd=113 触发的 readtable 重同步即靠这里更新。
            if isinstance(device.get("settings"), dict):
                cloud_state["settings"] = dict(device["settings"])
            if cloud_state:
                self.state_store.merge(
                    device_id, cloud_state, StateSource.CLOUD
                )
            if category == DeviceCategory.DOOR_LOCK:
                self.state_store.merge(
                    device_id,
                    self._battery_state(device),
                    StateSource.CLOUD,
                )
                # 门锁为 cloud_only：周期云端快照需覆盖门磁/锁状态字段，
                # 仅靠 SSL 推送维护会在推送丢失/重启后残留旧值。
                # StateStore guard 保证 30s 内新的 SSL 值不被覆盖。
                # 仅当云端记录新鲜时才用快照值（陈旧记录的值不可信，
                # 避免把"实际已解锁"的门锁重新显示成"上锁"）。
                if not seed_values:
                    continue
                lock_state: dict[str, Any] = {}
                parser = get_state_parser(category)
                if parser is not None:
                    parser(
                        lock_state,
                        {
                            "properties": device.get("properties", {}),
                            "value1": device.get("value1"),
                            "value2": device.get("value2"),
                            "value3": device.get("value3"),
                            "value4": device.get("value4"),
                        },
                    ).apply_to(lock_state)
                if lock_state:
                    self.state_store.merge(
                        device_id, lock_state, StateSource.CLOUD
                    )

    def _remove(self, device_id: str) -> None:
        self.all_devices.pop(device_id, None)
        self.devices.pop(device_id, None)
        self.states.pop(device_id, None)
        self.state_store.remove(device_id)
        self._on_removed(device_id)

    def _initial_state(
        self, device: dict[str, Any], *, seed_values: bool = True
    ) -> dict[str, Any]:
        online = device.get("online", False)
        if isinstance(online, str):
            online = online.strip().lower() in ("online", "1", "true", "yes")
        # cloud_online / cloud_online_time：云端原始在线位与记录时间。
        # 必须在初始化时就写入，否则 _derive_online 读不到、门锁等 cloud_only
        # 设备会被判离线（早期版本门锁全部实体 unavailable 即此因）。
        # 与 merge_cloud 的写入保持一致，由 coordinator 按记录新鲜度决定可用性。
        cloud_online_time = device.get("online_time")
        state = {
            "state": device.get("state", False),
            "online": bool(online),
            "cloud_online": bool(online) if online is not None else None,
            "cloud_online_time": cloud_online_time,
            "position": device.get("position", 0),
            "brightness": device.get("brightness"),
            "color_temp": device.get("color_temp"),
            "uid": device.get("uid", ""),
            "status_id": device.get("status_id", ""),
            "app_device_id": device.get("app_device_id", ""),
            "gateway_id": device.get("gateway_id", ""),
            "ext_addr": device.get("ext_addr"),
            "properties": dict(device.get("properties") or {}),
            "settings": dict(device.get("settings") or {}),
            "raw_value1": device.get("value1"),
            "raw_value2": device.get("value2"),
            "raw_value3": device.get("value3"),
            "raw_value4": device.get("value4"),
        }
        if not seed_values:
            # 云端记录陈旧且设备非 cloud_only：仅门控"开关状态"默认关，
            # 等真实推送/控制纠正；避免陈旧快照把"实际已关"的设备显示成"开"
            # （nan_nan 场景）。cloud_only 设备（晾衣机/门锁）豁免。
            #
            # 注意：不能再清空 brightness/color_temp/properties——它们是属性参数，
            # 陈旧快照里的值（如 value2=亮度、value3=色温、PhysicalDevInfo）仍然
            # 是展示与控制回退的唯一依据，清空会让筒灯/射灯/灯带在 HA 里显示
            # 亮度/色温=null 且无法正确控制（早期版本部分灯具受影响）。
            # 解析器会在 initialize() 中依据这些字段补齐参数。
            state["state"] = False
            state["position"] = None
        return state

    def _periodic_initial_state(
        self, device: dict[str, Any], *, seed_values: bool = True
    ) -> dict[str, Any]:
        state = {
            "state": device.get("state", False),
            "online": device.get("online", False),
            "cloud_online": device.get("online"),
            "cloud_online_time": device.get("online_time"),
            "position": device.get("position", 0),
            "brightness": device.get("brightness"),
            "color_temp": device.get("color_temp"),
            "properties": dict(device.get("properties") or {}),
            "settings": dict(device.get("settings") or {}),
        }
        if not seed_values:
            # 同 _initial_state：只门控开关状态，保留亮度/色温/属性参数。
            state["state"] = False
            state["position"] = None
        return state

    @staticmethod
    def _battery_state(device: dict[str, Any]) -> dict[str, Any]:
        normalized = normalize_battery_properties(device.get("properties") or {})
        return {
            field: normalized[field]
            for field in _BATTERY_FIELDS
            if field in normalized
        }

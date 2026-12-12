"""按键类 button 平台：面板情景键 + 无线场景开关的本地按键代理。

协议依据（真机 App 点动日志实证）：
- App 点"全开/全关"时，面板 remoteBind 的 keyNo=5/6（deviceIdType=2）绑定
  sceneNo；sceneBind 表列出该场景的成员设备，全开把成员批量置 on、全关置 off。
- 目标状态按 scene.type 决定（1=全开→on，2=全关→off），绝不用 sceneBind.value1
  （它是 toggle 语义，真机实测与最终状态相反）。
- 复现的是"批量开关灯"效果，复用已验证的 onoff 下发链路；不是官方场景执行 API，
  也不臆造任何未抓到的场景触发协议。

情景键纯下发、无持续状态，故用 button（瞬时动作）而非 switch。

电池版无线场景开关（type=132）另按 remoteBind 拓扑生成 6 个"按键代理"：
每个键对应一个 button，按下时发布 orvibo_home_scene_key_event 供自动化
消费，并复现该键已登记的绑定动作（场景 / onoff toggle）。未登记的键也
生成实体以便本地自动化补逻辑，但不会下发任何指令。真机物理按键上报
格式尚未抓到，这里不臆造协议，只复用已验证的下发链路。

批量下发可能耗时数秒（LAN 超时/云端排队），因此 async_press 只做即时的
事件发布 + 后台任务调度，不 await 整个动作；并加同键去抖与"同键已有任务
在跑则忽略"，避免按钮无反馈时连点造成场景任务堆积、灯反复开关。
"""
import logging

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER
from .coordinator import OrviboMeshCoordinator
from .device_display import resolve_firmware_version, resolve_model_display
from .selection import device_selected_for_entity, selected_device_ids
from .scene_key_events import is_scene_key_device, local_key_buttons

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: OrviboMeshCoordinator = hass.data[DOMAIN][config_entry.entry_id]
    selected_ids = selected_device_ids(config_entry.options, coordinator.devices)

    entities = []
    for device_id, device in coordinator.devices.items():
        if not device_selected_for_entity(device, selected_ids):
            continue
        if is_scene_key_device(device):
            # 无线场景开关：按 remoteBind 拓扑生成 6 个按键代理，
            # 其场景绑定也由按键代理统一复现，避免与情景键实体重复。
            for key in local_key_buttons(device):
                entities.append(OrviboLocalKeyButton(coordinator, device, key))
            continue
        for binding in (device.get("scene_bindings") or []):
            if not isinstance(binding, dict):
                continue
            if binding.get("bound_target_kind") != "scene":
                continue
            target = binding.get("scene_target_state")
            if target not in ("on", "off"):
                continue
            entities.append(
                OrviboSceneButton(coordinator, device, binding, target)
            )

    async_add_entities(entities)


class OrviboSceneButton(CoordinatorEntity, ButtonEntity):
    """面板情景键（全开/全关），触发场景成员批量 onoff。"""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: OrviboMeshCoordinator,
        device: dict,
        binding: dict,
        target: str,
    ):
        super().__init__(coordinator)
        self._device = device
        self._device_id = device["device_id"]
        self._binding = binding
        self._target = target
        self._scene_no = binding.get("bound_device_id") or ""
        scene_name = binding.get("bound_scene_name") or ("全开" if target == "on" else "全关")
        key_no = binding.get("key_no")
        # 一个面板可能有多个同型场景键，用 sceneNo 保证 unique_id 唯一。
        self._attr_unique_id = f"orvibo_home_scene_btn_{self._device_id}_{self._scene_no}"
        self._attr_name = f"{scene_name}（键{key_no}）" if key_no is not None else scene_name
        self._attr_icon = "mdi:lightbulb-group" if target == "on" else "mdi:lightbulb-off"

    @property
    def device_info(self):
        return {
            "identifiers": {
                (DOMAIN, self._device.get("hub_device_id") or self._device_id)
            },
            "name": self._device.get("hub_name")
            or self._device.get("device_name", self._device_id),
            "manufacturer": MANUFACTURER,
            "model": self._device.get("hub_model_display")
            or resolve_model_display(self._device),
            "sw_version": self._device.get("hub_sw_version")
            or resolve_firmware_version(self._device),
        }

    @property
    def extra_state_attributes(self) -> dict:
        members = self._binding.get("scene_members") or []
        return {
            "scene_name": self._binding.get("bound_scene_name", ""),
            "scene_no": self._scene_no,
            "scene_type": self._binding.get("bound_scene_type"),
            "key_no": self._binding.get("key_no"),
            "target_state": self._target,
            "member_count": len(members),
            "member_device_ids": [m.get("device_id") for m in members],
            "note": "复现场景的批量开关效果（已验证onoff链路），非官方场景执行API",
        }

    async def async_press(self) -> None:
        self.coordinator.schedule_scene_trigger(self._device_id, self._scene_no)


class OrviboLocalKeyButton(CoordinatorEntity, ButtonEntity):
    """无线场景开关的一个物理按键在 HA 中的"按键代理"。

    按下时：即时发布按键事件（事件总线 + event 实体），随后把 remoteBind
    绑定动作的复现放到后台任务；同键去抖且同键已有任务在跑时不再排队。
    实体属性不携带真实设备 ID。
    """

    _attr_has_entity_name = True
    _attr_icon = "mdi:gesture-tap-button"

    def __init__(
        self,
        coordinator: OrviboMeshCoordinator,
        device: dict,
        key: dict,
    ):
        super().__init__(coordinator)
        self._device = device
        self._device_id = device["device_id"]
        self._key_no = key["key_no"]
        self._key = key
        self._attr_unique_id = (
            f"orvibo_home_local_key_{self._device_id}_{self._key_no}"
        )
        self._attr_name = key.get("label") or f"按键{self._key_no}"

    @property
    def device_info(self):
        return {
            "identifiers": {
                (DOMAIN, self._device.get("hub_device_id") or self._device_id)
            },
            "name": self._device.get("hub_name")
            or self._device.get("device_name", self._device_id),
            "manufacturer": MANUFACTURER,
            "model": self._device.get("hub_model_display")
            or resolve_model_display(self._device),
            "sw_version": self._device.get("hub_sw_version")
            or resolve_firmware_version(self._device),
        }

    @property
    def extra_state_attributes(self) -> dict:
        return {
            "key_no": self._key_no,
            "binding_count": len(self._key.get("bindings") or ()),
            "bound_target_kinds": list(self._key.get("bound_target_kinds") or ()),
            "action_names": list(self._key.get("action_names") or ()),
            "scene_names": list(self._key.get("scene_names") or ()),
            "note": (
                "本地按键代理：按下发布 orvibo_home_scene_key_event 并复现"
                "remoteBind 已验证动作；未登记绑定不下发控制指令"
            ),
        }

    async def async_press(self) -> None:
        if self.coordinator.local_key_debounced(self._device_id, self._key_no):
            return
        await self.coordinator.async_publish_local_key(self._device_id, self._key_no)
        self.coordinator.schedule_key_bindings(self._device_id, self._key_no)

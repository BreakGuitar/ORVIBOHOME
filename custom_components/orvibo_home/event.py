"""无线场景开关按键事件实体（event 平台）。

用途：把"某个物理按键被按下"变成 HA 可消费的事件，从而驱动自动化。
两条消费路径同时存在：
- 事件实体：状态为最近一次事件类型，可用设备触发器 / state 触发器；
- 事件总线：coordinator 会 async_fire(SCENE_KEY_EVENT)，可用 event 触发器
  并在 payload 里拿到 key_no / event_type / action / bound_* 等字段。

协议状态（重要）：真机按键推送样本尚未抓到。按键识别由
scene_key_events.extract_scene_key_event 保守完成——只认显式携带 keyNo
且编号合法的帧；未识别的入站帧不会被当成按键，但会保留在诊断
scene_key_packets 样本池里，待真机按几个键后核对字段再校正，不臆造协议。
"""
import logging

from homeassistant.components.event import EventDeviceClass, EventEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER, SCENE_KEY_SIGNAL
from .coordinator import OrviboMeshCoordinator
from .device_display import resolve_firmware_version, resolve_model_display
from .scene_key_events import (
    DEFAULT_KEY_COUNT,
    SCENE_KEY_EVENT_TYPES,
    allowed_key_numbers,
    is_scene_key_device,
)
from .selection import device_selected_for_entity, selected_device_ids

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
        if not is_scene_key_device(device):
            continue
        entities.append(OrviboSceneKeyEventEntity(coordinator, device))

    async_add_entities(entities)


class OrviboSceneKeyEventEntity(CoordinatorEntity, EventEntity):
    """一台电池版无线场景开关对应一个按键事件实体。"""

    _attr_has_entity_name = True
    _attr_device_class = EventDeviceClass.BUTTON
    _attr_event_types = list(SCENE_KEY_EVENT_TYPES)
    _attr_icon = "mdi:gesture-tap-button"

    def __init__(
        self,
        coordinator: OrviboMeshCoordinator,
        device: dict,
    ):
        super().__init__(coordinator)
        self._device = device
        self._device_id = device["device_id"]
        self._attr_unique_id = f"orvibo_home_scene_key_event_{self._device_id}"
        self._attr_name = "按键事件"
        self._signal = f"{SCENE_KEY_SIGNAL}_{self._device_id}"
        self._last_event: dict | None = None
        self._press_count = 0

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
        bindings = [
            b for b in (self._device.get("scene_bindings") or [])
            if isinstance(b, dict)
        ]
        return {
            "event_types": list(SCENE_KEY_EVENT_TYPES),
            "available_key_numbers": sorted(allowed_key_numbers(self._device)),
            "key_count": max(DEFAULT_KEY_COUNT, len(bindings)),
            "bound_keys": [
                b.get("key_no") for b in bindings if b.get("key_no") is not None
            ],
            "binding_count": len(bindings),
            "press_count": self._press_count,
            "last_event": self._last_event,
            "note": (
                "按键事件按显式 keyNo 保守识别；真机样本未抓到，"
                "未识别帧保留在诊断 scene_key_packets 中"
            ),
        }

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, self._signal, self._handle_scene_key_event
            )
        )

    @callback
    def _handle_scene_key_event(self, data: dict) -> None:
        """接收 coordinator 发布的一次按键，转成 EventEntity 事件。"""
        if not isinstance(data, dict):
            return
        event_type = str(data.get("event_type") or "press")
        if event_type not in self._attr_event_types:
            event_type = "press"
        # 实体属性不携带内部设备标识，避免真实 ID 进入 recorder / UI
        self._last_event = {
            key: value
            for key, value in data.items()
            if key not in ("device_id", "cmd")
        }
        self._press_count += 1
        self._trigger_event(
            event_type,
            {
                "key_no": data.get("key_no"),
                "action": data.get("action"),
                "source": data.get("source"),
                "bound_target_kind": data.get("bound_target_kind"),
                "bound_scene_name": data.get("bound_scene_name"),
            },
        )
        self.async_write_ha_state()

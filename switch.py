import logging

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER
from .coordinator import OrviboMeshCoordinator
from .device_display import resolve_firmware_version, resolve_model_display
from .capabilities import capability_for
from .device_types import DeviceCategory, classify_device
from .selection import device_selected_for_entity, selected_device_ids
from .bath_heater import OrviboBathHeaterBase, is_bath_heater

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
        if "switch" not in capability_for(device).platforms:
            continue
        if classify_device(device) == DeviceCategory.CLOTHES_HORSE:
            # 晾衣架：主开关 / 消毒 / 风干 / 热干
            entities.append(OrviboClothesHorseSwitch(coordinator, device, "main_switch", "主开关", "mdi:power"))
            entities.append(OrviboClothesHorseSwitch(coordinator, device, "sterilizing", "消毒", "mdi:shield-sun"))
            entities.append(OrviboClothesHorseSwitch(coordinator, device, "wind_drying", "风干", "mdi:fan"))
            entities.append(OrviboClothesHorseSwitch(coordinator, device, "heat_drying", "热干", "mdi:heat-wave"))
        if is_bath_heater(device):
            # 智能浴霸：智能恒温开关（smart ↔ off），温度走 number 滑块。
            entities.append(OrviboBathHeaterSmartSwitch(coordinator, device))

    async_add_entities(entities)


class OrviboClothesHorseSwitch(CoordinatorEntity, SwitchEntity):
    """晾衣架的一个开关子实体（主开关/消毒/风干/热干）。"""
    _attr_has_entity_name = True

    def __init__(self, coordinator: OrviboMeshCoordinator, device: dict, feature: str, name: str, icon: str):
        super().__init__(coordinator)
        self._device = device
        self._device_id = device["device_id"]
        self._feature = feature
        self._state_key = f"{feature}_state"
        self._attr_unique_id = f"orvibo_home_ch_switch_{feature}_{self._device_id}"
        self._attr_name = name
        self._attr_icon = icon

    @property
    def is_on(self) -> bool:
        state = self.coordinator.get_device_state(self._device_id)
        return state.get(self._state_key, False) if state else False

    @property
    def available(self) -> bool:
        state = self.coordinator.get_device_state(self._device_id)
        if not state or not state.get("online", False):
            return False
        # 消毒开关只有在电机在顶部时才可用（已开启时保持可用，允许关闭）
        if self._feature == "sterilizing":
            position = state.get("position", 0)
            is_on = self.is_on
            return position == 0 or is_on
        return True

    @property
    def device_info(self):
        return {
            "identifiers": {(DOMAIN, self._device.get("hub_device_id") or self._device_id)},
            "name": self._device.get("hub_name") or self._device.get("device_name", self._device_id),
            "manufacturer": MANUFACTURER,
            "model": self._device.get("hub_model_display") or resolve_model_display(self._device),
            "sw_version": self._device.get("hub_sw_version") or resolve_firmware_version(self._device) or "1.0",
        }

    async def async_turn_on(self, **kwargs) -> None:
        await self.coordinator.async_clothes_horse_control(self._device_id, self._feature, "on")

    async def async_turn_off(self, **kwargs) -> None:
        await self.coordinator.async_clothes_horse_control(self._device_id, self._feature, "off")


class OrviboBathHeaterSmartSwitch(OrviboBathHeaterBase, SwitchEntity):
    """智能浴霸"智能恒温"开关：runMode 在 smart ↔ off 之间切换。

    App 行为：打开后可用温度滑块设置需求温度（thermostat.targetTemp）。
    """

    def __init__(self, coordinator: OrviboMeshCoordinator, device: dict):
        super().__init__(coordinator, device)
        self._attr_unique_id = f"orvibo_home_bath_smart_{self._device_id}"
        self._attr_name = "智能恒温"
        self._attr_icon = "mdi:thermostat"

    @property
    def is_on(self) -> bool:
        return self.current_run_mode == "smart"

    @property
    def extra_state_attributes(self) -> dict:
        return {
            "run_mode_raw": self.current_run_mode,
            "run_mode_label": self.current_mode_label,
            "target_temperature": self.target_temperature,
        }

    async def async_turn_on(self, **kwargs) -> None:
        await self.coordinator.async_set_bath_heater_run_mode(self._device_id, "smart")

    async def async_turn_off(self, **kwargs) -> None:
        await self.coordinator.async_set_bath_heater_run_mode(self._device_id, "off")
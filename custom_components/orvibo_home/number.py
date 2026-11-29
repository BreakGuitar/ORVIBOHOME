"""智能浴霸恒温目标温度滑块（type=520/sub=456）。

App 行为：打开"智能恒温"开关后，滑块设置需求温度，对应云端
thermostat.targetTemp（16-35℃，日志实测恒为 30）。下发走 cmd=15 set property，
与 App 及现有 packet.ssl_control_bath_heater_temperature 一致。
"""
import logging

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .bath_heater import OrviboBathHeaterBase, is_bath_heater
from .coordinator import OrviboMeshCoordinator
from .selection import device_selected_for_entity, selected_device_ids

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: OrviboMeshCoordinator = hass.data["orvibo_home"][config_entry.entry_id]
    selected_ids = selected_device_ids(config_entry.options, coordinator.devices)

    entities = []
    for device_id, device in coordinator.devices.items():
        if not device_selected_for_entity(device, selected_ids):
            continue
        if not is_bath_heater(device):
            continue
        entities.append(OrviboBathHeaterTargetTempNumber(coordinator, device))

    async_add_entities(entities)


class OrviboBathHeaterTargetTempNumber(OrviboBathHeaterBase, NumberEntity):
    """浴霸智能恒温目标温度滑块。"""

    def __init__(self, coordinator: OrviboMeshCoordinator, device: dict):
        super().__init__(coordinator, device)
        self._attr_unique_id = f"orvibo_home_bath_target_temp_{self._device_id}"
        self._attr_name = "恒温目标温度"
        self._attr_icon = "mdi:thermometer"
        self._attr_mode = NumberMode.SLIDER
        self._attr_native_min_value = 16
        self._attr_native_max_value = 35
        self._attr_native_step = 1
        self._attr_native_unit_of_measurement = "°C"

    @property
    def native_value(self) -> Optional[float]:
        return self.target_temperature

    @property
    def extra_state_attributes(self) -> dict:
        return {
            "run_mode_raw": self.current_run_mode,
            "run_mode_label": self.current_mode_label,
            "note": "智能恒温开关开启后生效（thermostat.targetTemp）",
        }

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_set_bath_heater_temperature(
            self._device_id, int(round(value))
        )

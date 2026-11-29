"""智能浴霸运行模式选择（type=520/sub=456）。

真机 thermostat.runMode 协议值实测确证：warmer/air/fan/dry/bath/smart/off。
本实体统一提供全部 7 个主机模式（含智能恒温与关闭），
照明走独立灯实体；不再依赖 climate 的"制热/关闭"二元 HVACMode。
"""
import logging

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .bath_heater import OrviboBathHeaterBase, is_bath_heater, runmode_for_mode
from .const import BATH_HEATER_SELECT_MODES
from .coordinator import OrviboMeshCoordinator
from .device_attributes import extract_attributes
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
        entities.append(OrviboBathHeaterModeSelect(coordinator, device))

    async_add_entities(entities)


class OrviboBathHeaterModeSelect(OrviboBathHeaterBase, SelectEntity):
    """浴霸 7 个主机模式的统一 select 实体。"""

    def __init__(self, coordinator: OrviboMeshCoordinator, device: dict):
        super().__init__(coordinator, device)
        self._attr_unique_id = f"orvibo_home_bath_mode_select_{self._device_id}"
        self._attr_name = "运行模式"
        self._attr_icon = "mdi:hvac"
        self._attr_options = list(BATH_HEATER_SELECT_MODES)

    @property
    def current_option(self) -> Optional[str]:
        label = self.current_mode_label
        if label in self._attr_options:
            return label
        # 智能恒温/关闭等不在互斥选项内，返回 None 表示无有效选择。
        return None

    @property
    def extra_state_attributes(self) -> dict:
        attrs = extract_attributes({"properties": self._state().get("properties") or {}})
        attrs.update(
            {
                "run_mode_raw": self.current_run_mode,
                "run_mode_label": self.current_mode_label,
                "all_modes": list(BATH_HEATER_SELECT_MODES),
            }
        )
        return attrs

    async def async_select_option(self, option: str) -> None:
        if option not in self._attr_options:
            return
        run_mode = runmode_for_mode(option)
        if not run_mode:
            return
        await self.coordinator.async_set_bath_heater_run_mode(self._device_id, run_mode)

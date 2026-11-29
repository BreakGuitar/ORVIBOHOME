"""智能浴霸（type=520/sub=456）控制实体混用基类。

真机 thermostat.runMode 协议值经 App 点动日志实测确证（2026-11-29）：
  warmer=取暖  air=换气  fan=吹风  dry=干燥  bath=沐浴  smart=智能恒温  off=关
照明为独立子设备（501/428，走 onoff.status），不占用 runMode。
本模块只提供共享基类，具体实体在 select.py / switch.py / number.py 注册。
"""

from __future__ import annotations

from typing import Optional

from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    DOMAIN,
    MANUFACTURER,
    BATH_HEATER_RUNMODE_TO_MODE,
    BATH_HEATER_MODE_TO_RUNMODE,
)
from .coordinator import OrviboMeshCoordinator
from .device_display import resolve_firmware_version, resolve_model_display
from .device_types import DeviceCategory, classify_device


class OrviboBathHeaterBase(CoordinatorEntity):
    """浴霸控制实体的公共基类：状态读取、可用性与设备信息。"""

    _attr_has_entity_name = True

    def __init__(self, coordinator: OrviboMeshCoordinator, device: dict):
        super().__init__(coordinator)
        self._device = device
        self._device_id = device["device_id"]

    def _state(self) -> dict:
        return self.coordinator.get_device_state(self._device_id) or {}

    @property
    def available(self) -> bool:
        return bool(self._state().get("online"))

    @property
    def current_run_mode(self) -> Optional[str]:
        """返回真机 runMode 协议原值（小写），无则不返回。"""
        raw = self._state().get("run_mode")
        if raw is None or str(raw) == "":
            return None
        return str(raw).lower()

    @property
    def current_mode_label(self) -> Optional[str]:
        """把 runMode 协议值翻译成中文模式标签。"""
        raw = self.current_run_mode
        if raw is None:
            return None
        return BATH_HEATER_RUNMODE_TO_MODE.get(raw)

    @property
    def target_temperature(self) -> Optional[int]:
        value = self._state().get("target_temperature")
        if value is None:
            return None
        try:
            return int(round(float(value)))
        except (TypeError, ValueError):
            return None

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
            or resolve_firmware_version(self._device)
            or "1.0",
        }


def is_bath_heater(device: dict) -> bool:
    """判定一个设备是否为智能浴霸主机（通用分类，不按房间定制）。"""
    return classify_device(device) == DeviceCategory.BATH_HEATER


def runmode_for_mode(label: str) -> Optional[str]:
    """中文模式标签 → runMode 协议值。"""
    return BATH_HEATER_MODE_TO_RUNMODE.get(label)

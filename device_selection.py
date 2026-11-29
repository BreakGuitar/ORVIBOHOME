"""Group devices into broad categories for config-flow selection."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from .capabilities import capability_for
from .device_display import (
    FAMILY_BATH_HEATER,
    FAMILY_CURTAIN,
    FAMILY_MIXPAD,
    FAMILY_MIXSWITCH,
    device_family,
)
from .device_types import DeviceCategory, classify_device
from .selection import CONF_SELECTED_DEVICE_IDS

GROUP_FIELD_PREFIX = "device_group_"
GROUP_ALL_VALUE_PREFIX = "__all__:"

GROUPS: tuple[tuple[str, str], ...] = (
    ("mixpad", "MixPad 中控面板"),
    ("mixswitch", "MixSwitch 超级开关"),
    ("bath_heater", "智能浴霸"),
    ("scene_switch", "无线场景开关"),
    ("lights", "灯光"),
    ("covers", "智能窗帘"),
    ("climate", "空调"),
    ("sensors", "传感器"),
    ("locks", "门锁"),
    ("other", "其他"),
)


@dataclass(frozen=True, slots=True)
class DeviceSelectionGroup:
    key: str
    label: str
    devices: tuple[Mapping[str, Any], ...]

    @property
    def field(self) -> str:
        return f"{GROUP_FIELD_PREFIX}{self.key}"

    @property
    def all_value(self) -> str:
        return f"{GROUP_ALL_VALUE_PREFIX}{self.key}"

    @property
    def device_ids(self) -> tuple[str, ...]:
        return tuple(str(device.get("device_id") or "") for device in self.devices)


def infer_group(device: Mapping[str, Any]) -> str:
    """Classify a device into one of the user-facing groups.

    MixPad 与 MixSwitch 家族优先归入各自独立分组，即使它们的通道设备落在
    light/switch/sensor 平台——这样用户在配置页能按"是哪台设备"而不是
    "是什么平台"来勾选。
    """

    family = device_family(device)
    if family == FAMILY_MIXPAD:
        return "mixpad"
    if family == FAMILY_MIXSWITCH:
        return "mixswitch"
    if family == FAMILY_BATH_HEATER:
        return "bath_heater"
    if family == FAMILY_CURTAIN:
        return "covers"

    category = classify_device(device)
    if category == DeviceCategory.DOOR_LOCK:
        return "locks"
    if category == DeviceCategory.WIRELESS_SCENE_SWITCH:
        return "scene_switch"

    platforms = capability_for(device).platforms
    if platforms & {"light", "switch"}:
        return "lights"
    if "cover" in platforms:
        return "covers"
    if platforms & {"climate", "fan"}:
        return "climate"
    if platforms & {"sensor", "binary_sensor"}:
        return "sensors"
    return "other"


def device_selection_groups(
    devices: Iterable[Mapping[str, Any]],
) -> tuple[DeviceSelectionGroup, ...]:
    buckets: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for device in devices:
        buckets[infer_group(device)].append(device)
    return tuple(
        DeviceSelectionGroup(key, label, tuple(buckets[key]))
        for key, label in GROUPS
        if buckets[key]
    )


def merge_grouped_selection(
    user_input: Mapping[str, Any],
    devices: Iterable[Mapping[str, Any]],
) -> list[str]:
    """Flatten grouped fields, keeping group-all and individuals mutually exclusive."""

    ordered = list(devices)
    available = {str(device.get("device_id") or "") for device in ordered}
    if CONF_SELECTED_DEVICE_IDS in user_input:
        values = user_input.get(CONF_SELECTED_DEVICE_IDS, [])
        requested = {str(value) for value in values} if isinstance(
            values, (list, tuple, set)
        ) else set()
    else:
        requested: set[str] = set()
        for group in device_selection_groups(ordered):
            values = user_input.get(group.field, [])
            selected = {str(value) for value in values} if isinstance(
                values, (list, tuple, set)
            ) else set()
            individuals = selected & set(group.device_ids)
            # Individual selections win when the UI submits both forms. This
            # makes the persisted state mutually exclusive after submission.
            if individuals:
                requested.update(individuals)
            elif group.all_value in selected:
                requested.update(group.device_ids)

    requested &= available
    return [
        str(device.get("device_id") or "")
        for device in ordered
        if str(device.get("device_id") or "") in requested
    ]


__all__ = [
    "DeviceSelectionGroup",
    "device_selection_groups",
    "infer_group",
    "merge_grouped_selection",
]

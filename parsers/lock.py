"""Pure parser for normalized smart-lock state."""

from __future__ import annotations

from typing import Any, Mapping, Optional

from ..lock_status import (
    derive_lock_status,
    normalize_battery_properties,
    normalize_door_lock_properties,
)
from .base import StatePatch


def _as_mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _as_bool(value: Any) -> Optional[bool]:
    """把 on/off、0/1、布尔归一化为 bool；未知返回 None（不覆盖）。"""
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in ("on", "open", "1", "true", "yes"):
            return True
        if normalized in ("off", "closed", "0", "false", "no"):
            return False
    return None


def parse_door_lock(
    current_state: Mapping[str, Any], raw_status: Mapping[str, Any]
) -> StatePatch:
    """Parse partial lock properties without resetting absent fields."""

    properties = raw_status.get("properties")
    lock = normalize_door_lock_properties(properties)
    updates: dict[str, Any] = {}
    if lock["locked"] is not None:
        updates["locked"] = lock["locked"]
        updates["lock_state"] = not lock["locked"]
    if lock["door_open"] is not None:
        updates["door_state"] = lock["door_open"]
    if lock["inside_locked"] is not None:
        updates["inside_lock_state"] = lock["inside_locked"]
    if lock["child_locked"] is not None:
        updates["child_lock_state"] = lock["child_locked"]
    if lock["leave_home_armed"] is not None:
        updates["leave_home_armed"] = lock["leave_home_armed"]

    battery = normalize_battery_properties(properties)
    for key in (
        "dry_battery_level",
        "dry_battery_setup",
        "lithium_battery_level",
        "lithium_battery_setup",
    ):
        if key in battery:
            updates[key] = battery[key]

    # --- 门锁富属性（真机 properties 中存在但此前未解析）---
    # 全部为只读状态/配置，纯解析、不下发控制。字段名保留协议语义，
    # 缺失时不写入（避免把未知覆盖成 False/0）。
    door_lock = _as_mapping(properties.get("doorLock"))
    for src, dst in (
        ("volume", "lock_volume"),
        ("unlockSrc", "unlock_src"),
        ("faceUnlockType", "face_unlock_type"),
        ("faceUnlockDisableTime", "face_unlock_disable_time"),
    ):
        if src in door_lock:
            updates[dst] = door_lock[src]
    for src, dst in (
        ("faceUnlockCfg", "face_unlock_enabled"),
        ("unclosedAlarmCfg", "unclosed_alarm_enabled"),
    ):
        value = _as_bool(door_lock.get(src))
        if value is not None:
            updates[dst] = value

    proximity = _as_mapping(properties.get("proximityDetection"))
    for src, dst in (
        ("distance", "proximity_distance"),
        ("stayTimeThreshold", "proximity_stay_threshold"),
    ):
        if src in proximity:
            updates[dst] = proximity[src]
    stay_alarm = _as_bool(proximity.get("stayingAlarmCfg"))
    if stay_alarm is not None:
        updates["proximity_stay_alarm"] = stay_alarm

    camera = _as_mapping(properties.get("camera"))
    if camera.get("state") not in (None, ""):
        updates["camera_state"] = camera["state"]
    for src, dst in (
        ("commType", "camera_comm_type"),
        ("liveViewCfg", "camera_live_view"),
        ("connectId", "camera_connect_id"),
        ("screenCfg", "camera_screen_cfg"),
    ):
        if src in camera:
            updates[dst] = camera[src]

    # 电池类型（dryBattery / lithiumBattery）：真机属性存在但此前未解析。
    for src, dst in (
        ("batteryManager", "dry_battery_type"),
        ("batteryManager1", "lithium_battery_type"),
    ):
        battery_type = _as_mapping(properties.get(src)).get("type")
        if battery_type not in (None, ""):
            updates[dst] = battery_type

    # onoff.status：部分固件在此字段上报锁的开关态，作为补充。
    onoff = _as_mapping(properties.get("onoff"))
    if onoff.get("status") not in (None, ""):
        updates["onoff_status"] = onoff["status"]

    effective = dict(current_state)
    effective.update(updates)
    updates["lock_status"] = derive_lock_status(
        effective.get("locked"),
        effective.get("door_state"),
        effective.get("inside_lock_state"),
    )
    updates["state"] = effective.get("lock_state", False)
    return StatePatch(updates)

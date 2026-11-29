"""Diagnostics support for orvibo_home.

在 HA 设备页面 → 三个点 → 诊断信息 中查看原始数据。
包含：设备列表、状态、最近 50 条 MQTT 推送原始记录。
"""

from __future__ import annotations
import time
from typing import Any
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntry

from .const import DOMAIN
from .device_types import get_device_profile
from .device_attributes import extract_attributes
from .device_display import resolve_firmware_version, resolve_model_display
from .redact import redact_packet


_RELATIONSHIP_FIELDS = (
    "device_type_raw",
    "sub_device_type",
    "class_id",
    "model",
    "ui_model",
    "parent_uid",
    "app_device_id",
    "gateway_id",
    "ext_addr",
    "endpoint",
    "room_id",
    "room_name",
)

_RAW_FIELDS = (
    "deviceId",
    "deviceName",
    "deviceType",
    "subDeviceType",
    "classId",
    "model",
    "ui",
    "parentUid",
    "parentId",
    "parentID",
    "gatewayUid",
    "hubUid",
    "appDeviceId",
    "gatewayId",
    "endpoint",
    "extAddr",
    "roomId",
    "roomName",
    "statusId",
    "className",
)


def _relationship_rows(coordinator: Any) -> dict[str, Any]:
    """全量设备（含隐藏父面板）的层级字段，用于定位父子归并键。"""
    inventory = getattr(coordinator, "inventory", None)
    all_devices = getattr(inventory, "all_devices", None) or coordinator.devices
    rows: dict[str, Any] = {}
    for dev_id, dev in all_devices.items():
        row = {field: dev.get(field) for field in _RELATIONSHIP_FIELDS}
        row["device_name"] = dev.get("device_name")
        row["device_id"] = dev_id
        row["hub_device_id"] = dev.get("hub_device_id") or dev_id
        row["category"] = get_device_profile(dev).category.value
        row["visible"] = dev_id in coordinator.devices
        rows[dev_id] = row
    return rows


def _raw_readtable_rows(
    coordinator: Any, limit: int | None = 60, *, types: set[int] | None = None
) -> list[dict[str, Any]]:
    """readtable 原始记录的关键字段，用于确认云端实际使用的字段名。

    types 不为空时只保留指定 deviceType，且不受 limit 截断（用于 MixPad
    面板这类数量少但必须完整采集的设备）。
    """
    inventory = getattr(coordinator, "inventory", None)
    raw = getattr(inventory, "last_raw_devices", None) or []
    result = []
    for item in raw:
        if types is not None:
            try:
                if int(item.get("deviceType")) not in types:
                    continue
            except (TypeError, ValueError):
                continue
        elif limit is not None and len(result) >= limit:
            break
        result.append({field: item[field] for field in _RAW_FIELDS if field in item})
    return result


# MixPad 面板相关类型：主控/底壳/音乐/开关主设备/回路。
_MIXPAD_TYPES = {114, 45, 590, 300, 128, 135, 136, 137, 143, 1}


def _diagnostics_redact(value: Any, salt: bytes) -> Any:
    """诊断导出：保留全部条目，但仍做凭据打码与标识指纹化。"""
    return redact_packet(value, salt, strict=False, max_items=None)


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    """返回配置条目的诊断信息。"""
    coordinator = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    if not coordinator:
        return {"error": "coordinator not found"}

    now = time.time()
    salt = getattr(coordinator, "_redaction_salt", b"") or b"orvibo_home"

    # 整理设备列表
    devices_raw = {}
    for dev_id, dev in coordinator.devices.items():
        profile = get_device_profile(dev)
        devices_raw[dev_id] = {
            "device_name": dev.get("device_name"),
            "device_type": dev.get("device_type"),
            "device_type_raw": dev.get("device_type_raw"),
            "model": dev.get("model"),
            "model_display": resolve_model_display(dev),
            "firmware_version": resolve_firmware_version(dev),
            "recognized_as": profile.info.label,
            "category": profile.category.value,
            "hardware_verified": profile.hardware_verified,
            "registration_only": profile.registration_only,
            "uid": dev.get("uid"),
            "online": dev.get("online"),
            # 设备侧参数（硬件/软件/OTA 等），按属性结构归一化且已过滤隐私字段。
            # settings 来自 deviceSetting 表（灯缓亮/缓灭/断电记忆），一并纳入。
            "attributes": extract_attributes({
                "properties": dev.get("properties") or {},
                "settings": dev.get("settings") or {},
            }),
        }

    # 整理当前状态
    states_raw = {}
    for dev_id, st in coordinator.device_states.items():
        states_raw[dev_id] = dict(st)
        # online 用协调器派生值（与实体 available 一致）。cloud_only 休眠设备
        # （门锁/晾衣机）的 deviceStatus.online 常报 0，但按 7 天窗口判在线，
        # 直接导出原始值会让诊断显示"离线"而实体其实可用，误导排障。
        derived = coordinator.get_device_state(dev_id)
        if derived is not None:
            states_raw[dev_id]["online"] = derived.get("online")
        # 原始 properties 可能含 SSID/BSSID 等隐私与超长字段：用归一化属性
        # 替代后再删除原始块，既保留可读的硬件/软件/OTA/灯/门锁/浴霸参数，
        # 又不外泄隐私。
        props = st.get("properties") or {}
        states_raw[dev_id]["attributes"] = extract_attributes(
            {
                "properties": props,
                "settings": st.get("settings") or {},
            }
        )
        states_raw[dev_id].pop("properties", None)
        # settings 无隐私字段，保留原始 {paramId: paramValue} 便于排查灯设置。
        # （pop 后仍保留 settings，供下次诊断直接确认缓亮/缓灭/通电状态值。）

    # 整理最近50条cmd42推送
    cmd42_entries = []
    for entry_ in getattr(coordinator, "_cmd42_log", [])[-50:]:
        cmd42_entries.append({
            "ago_s": round(now - entry_["ts"], 1) if entry_.get("ts") else None,
            "device_id": entry_["device_id"],
            "raw": redact_packet(entry_.get("raw", {}), salt, strict=False),
        })

    relationships = _relationship_rows(coordinator)
    # 面板类设备完整采集（不受默认 50/60 条截断），用于确认 MixPad X / M2 / Mini
    # 的真实 deviceType/model/roomId，避免诊断样本缺失导致误判。
    panel_rows = {
        did: row
        for did, row in relationships.items()
        if row.get("device_type_raw") in _MIXPAD_TYPES
    }
    info = {
        "device_count": len(devices_raw),
        "devices": _diagnostics_redact(devices_raw, salt),
        "device_relationships": _diagnostics_redact(relationships, salt),
        "mixpad_relationships": _diagnostics_redact(panel_rows, salt),
        "raw_readtable_devices": _diagnostics_redact(
            _raw_readtable_rows(coordinator, limit=None), salt
        ),
        "mixpad_raw_readtable": _diagnostics_redact(
            _raw_readtable_rows(coordinator, types=_MIXPAD_TYPES), salt
        ),
        "states": _diagnostics_redact(states_raw, salt),
        "recent_cmd42_push": cmd42_entries,
    }
    return info


async def async_get_device_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry, device: DeviceEntry
) -> dict[str, Any]:
    """返回某个设备专有的诊断信息。"""
    coordinator = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    if not coordinator:
        return {"error": "coordinator not found"}

    # 从 device identifier 反查 device_id
    device_id = None
    for domain, identifier in device.identifiers:
        if domain == DOMAIN:
            device_id = identifier
            break

    now = time.time()
    salt = getattr(coordinator, "_redaction_salt", b"") or b"orvibo_home"

    result: dict[str, Any] = {}

    # 设备原始信息
    if device_id and device_id in coordinator.devices:
        result["device_info"] = redact_packet(
            coordinator.devices[device_id], salt, strict=False
        )
    else:
        result["device_info"] = {"error": f"device {device_id} not found in coordinator"}

    relationships = _relationship_rows(coordinator)
    result["device_relationship"] = (
        redact_packet({device_id: relationships[device_id]}, salt, strict=False)
        if device_id in relationships
        else None
    )

    raw_for_device = [
        {field: item[field] for field in _RAW_FIELDS if field in item}
        for item in (getattr(
            getattr(coordinator, "inventory", None), "last_raw_devices", None
        ) or [])
        if str(item.get("deviceId") or item.get("uid") or "") == device_id
    ]
    result["raw_readtable_record"] = (
        redact_packet(raw_for_device[:5], salt, strict=False)
        if raw_for_device
        else None
    )

    # 当前状态
    if device_id and device_id in coordinator.device_states:
        dev_state = coordinator.device_states[device_id]
        result["current_state"] = redact_packet(
            dict(dev_state), salt, strict=False
        )
        # 归一化属性替代原始 properties（过滤隐私、保留可读参数）
        result["current_state"]["attributes"] = extract_attributes(
            {"properties": dev_state.get("properties") or {}}
        )
        result["current_state"].pop("properties", None)
    else:
        result["current_state"] = None

    # 该设备的最近cmd42推送
    device_cmd42 = []
    for entry_ in getattr(coordinator, "_cmd42_log", []):
        if entry_["device_id"] == device_id or entry_.get("raw", {}).get("uid") == device_id:
            device_cmd42.append({
                "ago_s": round(now - entry_["ts"], 1) if entry_.get("ts") else None,
                "raw": redact_packet(entry_.get("raw", {}), salt, strict=False),
            })
    result["recent_cmd42_push"] = device_cmd42[-20:]

    return result

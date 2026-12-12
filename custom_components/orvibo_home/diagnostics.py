"""Diagnostics support for orvibo_home.

在 HA 设备页面 → 三个点 → 诊断信息 中查看原始数据。
包含：设备列表、状态、最近 50 条 MQTT 推送原始记录。
"""

from __future__ import annotations
import time
from typing import Any, Iterator, Mapping
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntry

from .const import DOMAIN
from .device_types import get_device_profile
from .device_attributes import extract_attributes
from .device_display import resolve_firmware_version, resolve_model_display
from .redact import fingerprint, redact_packet
from .scene_key_events import extract_scene_key_event, is_scene_key_device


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


# remoteBind 拓扑里允许导出的字段；绑定目标/成员的设备号单独指纹化，
# 避免明文 ID 或 payload 之外的字段进入诊断文件。
_BINDING_FIELDS = (
    "key_no",
    "action_name",
    "payload",
    "bound_target_kind",
    "bound_scene_name",
    "bound_scene_type",
    "scene_target_state",
    "freq",
)


def _binding_rows_for_device(device: Any, salt: bytes) -> list[dict[str, Any]]:
    """导出一台设备的 remoteBind 按键绑定（脱敏后的只读拓扑）。

    ``bound_device_id`` 与 ``scene_members[].device_id`` 是真实设备号，
    redact_packet 只会按字段名打码，这里显式指纹化；其余字段保留可读值，
    便于确认"第几个键 → 什么动作 → 绑定到哪台设备/场景"。
    """
    bindings = device.get("scene_bindings") if isinstance(device, Mapping) else None
    if not isinstance(bindings, (list, tuple)):
        return []
    rows: list[dict[str, Any]] = []
    for binding in bindings:
        if not isinstance(binding, Mapping):
            continue
        row = {field: binding.get(field) for field in _BINDING_FIELDS}
        bound_id = binding.get("bound_device_id")
        row["bound_device_id"] = fingerprint(bound_id, salt) if bound_id else ""
        members: list[dict[str, Any]] = []
        for member in (binding.get("scene_members") or []):
            if not isinstance(member, Mapping):
                continue
            member_id = member.get("device_id")
            members.append({
                "device_id": fingerprint(member_id, salt) if member_id else "",
                "bind_value": member.get("bind_value"),
            })
        row["scene_members"] = members
        rows.append(row)
    return rows


def _scene_key_binding_summary(
    coordinator: Any, salt: bytes
) -> dict[str, Any]:
    """无线场景开关的按键拓扑汇总（按诊断导出的设备号指纹索引）。"""
    devices = getattr(coordinator, "devices", {}) or {}
    summary: dict[str, Any] = {}
    for did, dev in devices.items():
        if not is_scene_key_device(dev):
            continue
        rows = _binding_rows_for_device(dev, salt)
        summary[fingerprint(did, salt)] = {
            "device_name": dev.get("device_name"),
            "model_display": resolve_model_display(dev),
            "binding_rows": rows,
            "bound_key_numbers": sorted({
                row["key_no"] for row in rows if row.get("key_no") is not None
            }),
        }
    return summary


def _scene_key_diagnostics(
    coordinator: Any, salt: bytes, now: float, limit: int = 50
) -> tuple[list[dict], list[dict]]:
    """无线场景开关的入站推送样本池 + 已识别按键事件。

    真机按键推送格式尚未抓到，这里保留该设备的入站帧（脱敏后），并按
    现有保守规则标注哪些帧被识别成按键事件，便于按几个键后拿真实样本
    校正 scene_key_events.py 的字段白名单，而不是凭空猜协议。

    归属判定只认**设备级**标识（deviceId / extAddr / statusId）。此前把
    共用 uid、app_device_id 当别名，导致网关下所有被控设备的状态帧都被
    归到同一台开关，样本池被污染；现在把这些"关联帧"单独标为
    bound_target（按 remoteBind 拓扑命中），与开关自身帧区分开。
    """
    devices = getattr(coordinator, "devices", {}) or {}
    states = getattr(coordinator, "device_states", {}) or {}
    scene_devices = {
        did: dev for did, dev in devices.items() if is_scene_key_device(dev)
    }
    if not scene_devices:
        return [], []

    device_aliases: dict[str, str] = {}
    # 一个被控设备常同时出现在多个键的绑定里（同一盏灯同属"全开"和"全关"，
    # 甚至又被 1-4 键直接 toggle），旧实现 setdefault 只留第一条，导致
    # 场景帧全被记到键 5。这里按 (开关设备, 键号) 收集全部归属。
    target_aliases: dict[str, list[tuple[str, int | None]]] = {}
    for did, dev in scene_devices.items():
        for candidate in (did, dev.get("device_id")):
            if candidate:
                device_aliases.setdefault(str(candidate), did)
        for source in (dev, states.get(did) or {}):
            if not isinstance(source, Mapping):
                continue
            for key in ("ext_addr", "status_id"):
                value = source.get(key)
                if value:
                    device_aliases.setdefault(str(value), did)
        for binding in (dev.get("scene_bindings") or []):
            if not isinstance(binding, Mapping):
                continue
            key_no = binding.get("key_no")
            targets = [binding.get("bound_device_id")]
            targets.extend(
                member.get("device_id")
                for member in (binding.get("scene_members") or [])
                if isinstance(member, Mapping)
            )
            for target in targets:
                if not target:
                    continue
                pairs = target_aliases.setdefault(str(target), [])
                pair = (did, key_no)
                if pair not in pairs:
                    pairs.append(pair)

    def _frame_ids(entry: dict) -> Iterator[str]:
        raw = entry.get("raw") or {}
        yield str(entry.get("device_id") or "")
        for layer in (raw, raw.get("raw_data") or {}):
            if isinstance(layer, Mapping):
                for key in ("deviceId", "uid"):
                    value = layer.get(key)
                    if value:
                        yield str(value)

    packets: list[dict] = []
    events: list[dict] = []
    for entry in getattr(coordinator, "_cmd42_log", []):
        raw = entry.get("raw") or {}
        matched: str | None = None
        matched_via = ""
        related_pairs: list[tuple[str, int | None]] = []
        for candidate in _frame_ids(entry):
            if candidate and candidate in device_aliases:
                matched = device_aliases[candidate]
                matched_via = "device"
                break
            if candidate and candidate in target_aliases:
                related_pairs = target_aliases[candidate]
                matched = related_pairs[0][0]
                matched_via = "bound_target"
                break
        if matched is None:
            continue
        related_keys = sorted(
            {k for _, k in related_pairs if isinstance(k, int)}
        )
        row = {
            "ago_s": round(now - entry["ts"], 1) if entry.get("ts") else None,
            # 与 devices / scene_key_bindings 使用同一套指纹，可关联但不可还原
            "device_id": fingerprint(matched, salt),
            "matched_via": matched_via,
            # related_key_no 保留首项兼容旧消费方；列表版本才是完整归属
            "related_key_no": (related_keys[0] if related_keys else None),
            "related_key_nos": related_keys if matched_via == "bound_target" else [],
            "related_bindings": [
                {"device_id": fingerprint(pair_device, salt), "key_no": pair_key}
                for pair_device, pair_key in related_pairs[:8]
            ] if matched_via == "bound_target" else [],
            "cmd": raw.get("cmd"),
            "raw": _diagnostics_redact(raw, salt),
        }
        payload = extract_scene_key_event(
            scene_devices[matched], raw, str(raw.get("source") or "ssl")
        )
        row["recognized_as_key_event"] = payload is not None
        packets.append(row)
        if payload is not None:
            events.append({**payload, "ago_s": row["ago_s"],
                           "device_id": fingerprint(matched, salt)})
    return packets[-limit:], events[-limit:]


def _key_action_diagnostics(coordinator: Any, salt: bytes, now: float) -> list[dict]:
    """按键动作下发缓冲：按下 → 复现动作 → 结果 → 耗时 → 通道。

    与 scene_key_packets（入站帧）互补；这里记录的是出站下发。设备号/场景号
    统一指纹化，键号、耗时、通道、结果保留，便于定位"键按了但没生效"是
    去抖吞掉、未验证动作、还是下发失败/通道回退。
    """
    rows: list[dict] = []
    for entry in getattr(coordinator, "_key_action_log", []):
        rows.append({
            "ago_s": round(now - entry["ts"], 1) if entry.get("ts") else None,
            "kind": entry.get("kind"),
            "key_no": entry.get("key_no"),
            "scene_no": (fingerprint(entry["scene_no"], salt)
                         if entry.get("scene_no") else None),
            "target_id": (fingerprint(entry["target_id"], salt)
                          if entry.get("target_id") else None),
            "ok": entry.get("ok"),
            "elapsed_ms": entry.get("elapsed_ms"),
            "channel": entry.get("channel"),
            "detail": entry.get("detail"),
        })
    return rows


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
            # remoteBind 按键绑定拓扑（只读、已脱敏）：无线场景开关与
            # MixSwitch 面板的每个键 → 动作 → 目标设备/场景。
            "scene_bindings": _binding_rows_for_device(dev, salt),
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
            "device_id": fingerprint(entry_["device_id"], salt),
            "raw": redact_packet(entry_.get("raw", {}), salt, strict=False),
        })

    scene_key_packets, scene_key_events = _scene_key_diagnostics(
        coordinator, salt, now
    )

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
        # 无线场景开关：按 remoteBind 汇总的按键拓扑、入站帧样本池
        #（未识别也保留，且区分设备自身帧/绑定目标关联帧）与已识别的按键事件
        "scene_key_bindings": _scene_key_binding_summary(coordinator, salt),
        "scene_key_packets": scene_key_packets,
        "scene_key_events": scene_key_events,
        # 按键动作下发缓冲（出站），与上面的入站样本池互补。
        "key_action_log": _key_action_diagnostics(coordinator, salt, now),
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
        device_info = redact_packet(
            coordinator.devices[device_id], salt, strict=False
        )
        if isinstance(device_info, dict) and "scene_bindings" in device_info:
            # 绑定目标的 bound_device_id 不在通用标识字段名白名单里，
            # 用与配置条目诊断一致的指纹化拓扑替换原始块。
            device_info["scene_bindings"] = _binding_rows_for_device(
                coordinator.devices[device_id], salt
            )
        result["device_info"] = device_info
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

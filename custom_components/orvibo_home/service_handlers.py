"""Home Assistant service registration for lock, media, and history features."""

from __future__ import annotations

import csv
import json
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse

try:  # 兼容不同 HA 版本
    from homeassistant.exceptions import ServiceValidationError
except ImportError:  # pragma: no cover - 老版本 HA 无此类
    ServiceValidationError = RuntimeError  # type: ignore[assignment,misc]

from .const import DOMAIN
from .device_types import DeviceCategory, classify_device
from .device_attributes import extract_attributes
from .device_display import resolve_firmware_version, resolve_model_display
from .video_archive import normalize_event_object_key

_LOGGER = logging.getLogger(__name__)

SERVICE_REFRESH = "refresh_devices"
SERVICE_SET_LOCK_USER_NAME = "set_lock_user_name"
SERVICE_FETCH_VIDEO = "fetch_video"
SERVICE_LIST_EVENTS = "list_events"
SERVICE_CLEANUP_HISTORY = "cleanup_history"
SERVICE_GRANT_TEMP_PASSWORD = "grant_temp_password"
SERVICE_REVOKE_TEMP_PASSWORD = "revoke_temp_password"
SERVICE_LIST_TEMP_PASSWORDS = "list_temp_passwords"
SERVICE_DUMP_DEVICES = "dump_devices"


def _targets(hass: HomeAssistant, entry_id: object) -> list[Any]:
    coordinators = hass.data.get(DOMAIN, {})
    if entry_id:
        coordinator = coordinators.get(str(entry_id))
        return [coordinator] if coordinator is not None else []
    return list(coordinators.values())


def _bounded_int(
    value: object,
    default: int,
    minimum: int,
    maximum: int,
) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return max(minimum, min(parsed, maximum))


def _is_lock(coordinator: Any, device_id: str) -> bool:
    device = coordinator.devices.get(device_id)
    return device is not None and classify_device(device) == DeviceCategory.DOOR_LOCK


def _public_event(event: dict[str, Any]) -> dict[str, Any]:
    """Do not expose Home Assistant filesystem paths in service responses."""
    return {
        key: event[key]
        for key in ("device_id", "kind", "time", "type", "media_id")
        if key in event
    }


def _public_authorizations(result: dict[str, Any]) -> dict[str, Any]:
    """Defense in depth: never expose stored passwords from list services."""
    public: dict[str, Any] = {}
    for device_id, records in result.items():
        if not isinstance(records, list):
            continue
        public[device_id] = [
            {key: value for key, value in record.items() if key != "password"}
            for record in records
            if isinstance(record, dict)
        ]
    return public


def _deep_merge(base: dict, patch: dict) -> dict:
    """递归合并两个属性字典，不修改入参（同名嵌套块逐字段合并）。"""
    merged = dict(base)
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def _merge_readtable_tables(
    flag0: dict[str, Any] | None, flag1: dict[str, Any] | None
) -> dict[str, Any]:
    """合并两次 readtable 响应。

    flag0/flag1 常返回完全相同的 device/deviceStatus 表，直接拼接会让
    232 台设备变成 464 条。列表项按 JSON marker 去重，保留先出现的记录。
    """
    merged: dict[str, Any] = dict(flag0 or {})
    for key, value in (flag1 or {}).items():
        if key not in merged:
            merged[key] = value
        elif isinstance(merged[key], list) and isinstance(value, list):
            merged[key] = merged[key] + value
        elif isinstance(merged[key], dict) and isinstance(value, dict):
            merged[key] = {**merged[key], **value}
    # 对所有列表表按整行 JSON marker 去重：消除 flag0/flag1 之间以及
    # 单个响应内部的完全重复行（device/deviceStatus/remoteBind 等）。
    for key, value in list(merged.items()):
        if not isinstance(value, list):
            continue
        seen: set[str] = set()
        unique: list[Any] = []
        for item in value:
            marker = json.dumps(
                item, ensure_ascii=False, sort_keys=True, default=str
            )
            if marker not in seen:
                seen.add(marker)
                unique.append(item)
        merged[key] = unique
    return merged


def _dump_devices_from_table(
    readtable: dict[str, Any] | None,
    *,
    runtime_states: dict[str, Any] | None = None,
    status_push_log: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """把原始设备表展开为完整设备记录。

    每台设备包含：原始 device 行、deviceStatus 原始行、深合并属性
    properties_merged、可读型号/固件、归一化属性字典、运行时完整状态
    与该设备的推送原始包。
    """
    raw = (readtable or {}).get("device") or []
    if isinstance(raw, dict):
        devices = [
            {"deviceId": key, **(value if isinstance(value, dict) else {"value": value})}
            for key, value in raw.items()
        ]
    elif isinstance(raw, list):
        devices = [item for item in raw if isinstance(item, dict)]
    else:
        devices = []

    status_list = (readtable or {}).get("deviceStatus") or []
    status_map: dict[str, dict[str, Any]] = {}
    if isinstance(status_list, list):
        for status in status_list:
            if isinstance(status, dict) and status.get("deviceId"):
                status_map[str(status["deviceId"])] = status
    elif isinstance(status_list, dict):
        status_map = {str(k): v for k, v in status_list.items() if isinstance(v, dict)}

    pushes_by_device: dict[str, list[dict[str, Any]]] = {}
    for entry in status_push_log or []:
        if not isinstance(entry, dict):
            continue
        did = str(entry.get("deviceId") or entry.get("device_id") or "")
        if did:
            pushes_by_device.setdefault(did, []).append(entry)

    # readtable 中按 deviceId 关联的补充表：配置参数 / 场景按键绑定 / 分组归属。
    def _by_device_id(table_name: str) -> dict[str, list[dict[str, Any]]]:
        result: dict[str, list[dict[str, Any]]] = {}
        rows = (readtable or {}).get(table_name) or []
        if not isinstance(rows, list):
            return result
        for row in rows:
            if not isinstance(row, dict):
                continue
            key = str(row.get("deviceId") or "")
            if key:
                result.setdefault(key, []).append(row)
        return result

    settings_by_device = _by_device_id("deviceSetting")
    binds_by_device = _by_device_id("remoteBind")
    members_by_device = _by_device_id("groupMember")
    groups = {
        str(g.get("groupId")): g
        for g in ((readtable or {}).get("deviceGroup") or [])
        if isinstance(g, dict) and g.get("groupId")
    }

    for device in devices:
        did = str(device.get("deviceId") or "")
        status = status_map.get(did, {})
        device_props = device.get("properties")
        status_props = status.get("properties")
        merged_props = _deep_merge(
            device_props if isinstance(device_props, dict) else {},
            status_props if isinstance(status_props, dict) else {},
        )
        device["properties_merged"] = merged_props
        device["deviceStatus_raw"] = status

        # 可读型号/固件 + 归一化属性（硬件/软件/OTA/灯/门锁/浴霸…）
        normalized: dict[str, Any] = {
            "device_type_raw": device.get("deviceType"),
            "sub_device_type": device.get("subDeviceType"),
            "class_id": device.get("classId"),
            "device_name": device.get("deviceName"),
            "model": device.get("model"),
            "version": device.get("version") or status.get("version") or "",
            "properties": merged_props,
        }
        ui = device.get("ui")
        if isinstance(ui, dict):
            normalized["ui_model"] = ui.get("model", "")
        device["display_model"] = resolve_model_display(normalized)
        device["firmware_version"] = resolve_firmware_version(normalized)
        attributes = extract_attributes({"properties": merged_props})
        device["attributes"] = attributes
        # 关键属性提升到顶层，便于 CSV 直接阅读（不覆盖原始字段）。
        for key, value in attributes.items():
            device.setdefault(key, value)

        # 运行时深合并后的完整状态（含 properties 与解析值）
        runtime = (runtime_states or {}).get(did)
        if runtime is not None:
            device["runtime_state"] = runtime
        # 该设备的 SSL/LAN 推送原始包
        pushes = pushes_by_device.get(did, [])
        if pushes:
            device["status_push"] = pushes
            device["status_push_count"] = len(pushes)

        # 云端补充表（配置参数 / 按键绑定 / 所属分组）
        settings = settings_by_device.get(did, [])
        if settings:
            device["device_settings"] = settings
            device["device_setting_map"] = {
                str(s.get("paramId")): s.get("paramValue")
                for s in settings
                if s.get("paramId") is not None
            }
        binds = binds_by_device.get(did, [])
        if binds:
            device["remote_binds"] = binds
        groups_for_device = []
        for member in members_by_device.get(did, []):
            group = groups.get(str(member.get("groupId")))
            if group is not None:
                groups_for_device.append(
                    {
                        "group_id": member.get("groupId"),
                        "group_name": group.get("groupName"),
                        "room_id": group.get("roomId"),
                    }
                )
        if groups_for_device:
            device["device_groups"] = groups_for_device
    return devices


def _write_dump_files(
    out_dir: Path,
    document: dict[str, Any],
    devices: list[dict[str, Any]],
    stamp: str,
) -> tuple[Path, Path]:
    """Write full raw payload as JSON + flattened CSV (no redaction/truncation)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / f"orvibo_devices_{stamp}.json"
    # default=str 兜底：云端原始记录可能含 datetime/bytes 等非 JSON 类型，
    # 直接 dumps 会抛 TypeError 让整个导出失败（用户侧表现为"无法运行"）。
    json_path.write_text(
        json.dumps(document, ensure_ascii=False, indent=2, default=str),
        encoding="utf-8",
    )

    csv_path = out_dir / f"orvibo_devices_{stamp}.csv"
    # 常用可读列前置，硬件/固件/型号等信息一打开就能看到。
    preferred = [
        "deviceId", "deviceName", "display_model", "firmware_version",
        "deviceType", "subDeviceType", "model", "version", "product_name",
        "hardware_version", "connection_type", "serial_number", "mac_address",
        "wifi_rssi", "ip_address", "ota_available", "ota_modules",
        "roomName", "online", "properties_merged", "deviceStatus_raw",
    ]
    fieldnames: list[str] = []
    for key in preferred:
        if any(key in device for device in devices) and key not in fieldnames:
            fieldnames.append(key)
    for device in devices:
        for key in device:
            if key not in fieldnames:
                fieldnames.append(key)
    with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=fieldnames or ["deviceId"], extrasaction="ignore"
        )
        writer.writeheader()
        for device in devices:
            writer.writerow(
                {
                    key: (
                        value
                        if isinstance(value, (str, int, float, bool)) or value is None
                        else json.dumps(value, ensure_ascii=False, default=str)
                    )
                    for key, value in device.items()
                }
            )
    return json_path, csv_path


async def async_register_services(hass: HomeAssistant) -> None:
    """Register integration services once during domain setup."""

    async def handle_refresh(call: ServiceCall) -> None:
        entry_id = str(call.data.get("entry_id") or "")
        targets = _targets(hass, entry_id)
        if not entry_id or not targets:
            _LOGGER.error("refresh_devices 需要有效的 entry_id")
            return
        await targets[0].async_request_refresh()

    async def handle_set_lock_user_name(call: ServiceCall) -> None:
        device_id = str(call.data.get("device_id") or "").strip()
        user_id = str(call.data.get("user_id") or "").strip()
        name = str(call.data.get("name") or "").strip()[:64]
        if not device_id or not user_id:
            _LOGGER.error("set_lock_user_name 需要 device_id 和 user_id")
            return
        updated = False
        for coordinator in _targets(hass, call.data.get("entry_id")):
            if _is_lock(coordinator, device_id):
                updated |= coordinator.set_lock_user_name(device_id, user_id[:64], name)
        if not updated:
            _LOGGER.warning("未找到对应门锁或配置项")

    async def handle_fetch_video(call: ServiceCall) -> dict[str, Any]:
        device_id = str(call.data.get("device_id") or "").strip()
        object_key = normalize_event_object_key(
            str(call.data.get("object_key") or "")
        )
        if not device_id or object_key is None:
            return {"error": "需要有效的门锁 device_id 和事件录像对象键"}
        for coordinator in _targets(hass, call.data.get("entry_id")):
            if not _is_lock(coordinator, device_id):
                continue
            result = await coordinator.async_fetch_video(device_id, object_key)
            if result and "error" not in result:
                return {
                    "ok": True,
                    "media_id": result.get("media_id", ""),
                }
        return {"error": "未找到门锁配置项或录像拉取失败"}

    async def handle_list_events(call: ServiceCall) -> dict[str, Any]:
        device_id = str(call.data.get("device_id") or "").strip()
        limit = _bounded_int(call.data.get("limit"), 100, 1, 500)
        events: list[dict[str, Any]] = []
        for coordinator in _targets(hass, call.data.get("entry_id")):
            if device_id and not _is_lock(coordinator, device_id):
                continue
            events.extend(await coordinator.async_list_events(device_id, limit))
            if len(events) >= limit:
                break
        return {"events": [_public_event(item) for item in events[:limit]]}

    async def handle_cleanup_history(call: ServiceCall) -> dict[str, int]:
        device_id = str(call.data.get("device_id") or "").strip()
        keep_days = _bounded_int(call.data.get("keep_days"), 7, 0, 3650)
        raw_max_entries = call.data.get("max_entries")
        max_entries = (
            _bounded_int(raw_max_entries, 500, 1, 10000)
            if raw_max_entries not in (None, "")
            else None
        )
        total = 0
        for coordinator in _targets(hass, call.data.get("entry_id")):
            if device_id and not _is_lock(coordinator, device_id):
                continue
            total += await coordinator.async_cleanup_history(
                keep_days=keep_days,
                device_id=device_id,
                max_entries=max_entries,
            )
        return {"removed": total}

    async def handle_grant_temp_password(call: ServiceCall) -> dict[str, Any]:
        device_id = str(call.data.get("device_id") or "").strip()
        auth_type = _bounded_int(call.data.get("type"), 2, 1, 2)
        minutes = _bounded_int(call.data.get("minutes"), 1440, 1, 525600)
        number = _bounded_int(call.data.get("number"), 1, 0, 100)
        name = str(call.data.get("name") or "").strip()[:64]
        phone = str(call.data.get("phone") or "").strip()[:32]
        if phone and not re.fullmatch(r"\+?[0-9]{6,20}", phone):
            return {"error": "phone 必须为 6 到 20 位电话号码"}
        start_time = call.data.get("start_time")
        end_time = call.data.get("end_time")
        try:
            start = int(start_time) if start_time not in (None, "") else None
            end = int(end_time) if end_time not in (None, "") else None
        except (TypeError, ValueError):
            return {"error": "start_time/end_time 必须为 Unix 秒时间戳"}
        if start is not None and end is not None and end <= start:
            return {"error": "end_time 必须晚于 start_time"}
        for coordinator in _targets(hass, call.data.get("entry_id")):
            if not device_id:
                device_id = next(
                    (
                        did
                        for did, device in coordinator.devices.items()
                        if classify_device(device) == DeviceCategory.DOOR_LOCK
                    ),
                    "",
                )
            if not device_id or not _is_lock(coordinator, device_id):
                continue
            return await coordinator.async_grant_temp_password(
                device_id=device_id,
                auth_type=auth_type,
                minutes=minutes,
                number=number,
                name=name,
                phone=phone,
                start_time=start,
                end_time=end,
            )
        return {"error": "未找到可用的配置项或门锁设备"}

    async def handle_revoke_temp_password(call: ServiceCall) -> dict[str, Any]:
        device_id = str(call.data.get("device_id") or "").strip()
        authorized_id = _bounded_int(call.data.get("authorized_id"), 0, 0, 2**31 - 1)
        if not device_id or authorized_id <= 0:
            return {"error": "需要门锁 device_id 和有效的 authorized_id"}
        for coordinator in _targets(hass, call.data.get("entry_id")):
            if _is_lock(coordinator, device_id):
                return await coordinator.async_revoke_temp_password(
                    device_id, authorized_id
                )
        return {"error": "未找到门锁设备或配置项"}

    async def handle_list_temp_passwords(call: ServiceCall) -> dict[str, Any]:
        device_id = str(call.data.get("device_id") or "").strip()
        result: dict[str, Any] = {}
        for coordinator in _targets(hass, call.data.get("entry_id")):
            if device_id and not _is_lock(coordinator, device_id):
                continue
            result.update(await coordinator.async_list_temp_passwords(device_id))
        return _public_authorizations(result)

    async def handle_dump_devices(call: ServiceCall) -> dict[str, Any]:
        """Export complete, unredacted raw cloud device data to config/www."""
        targets = _targets(hass, call.data.get("entry_id"))
        if not targets:
            raise ServiceValidationError("未找到已加载的 ORVIBO HOME 配置项")
        coordinator = targets[0]
        client = coordinator.https_client
        if client is None:
            raise ServiceValidationError("云端客户端不可用")
        _LOGGER.info("开始导出设备清单: 拉取云端 readtable ...")
        try:
            if not await client.ensure_login():
                raise ServiceValidationError("云端登录失败，请检查账号凭据")
            flag0 = await client._readtable(0) or {}
            flag1 = await client._readtable(1) or {}
            homepage = await client.fetch_homepage_data() or {}
            # getDeviceDesc 是另一路云端接口，补充 readtable 未覆盖的描述字段；
            # 失败不影响主导出。
            try:
                device_desc = await client.fetch_device_desc() or {}
            except Exception as desc_exc:  # noqa: BLE001
                _LOGGER.warning("getDeviceDesc 拉取失败（不影响主导出）: %s", desc_exc)
                device_desc = {}
        except ServiceValidationError:
            raise
        except Exception as exc:  # noqa: BLE001
            _LOGGER.error("导出设备数据失败: %s", exc, exc_info=True)
            raise ServiceValidationError(f"拉取云端数据失败: {exc}") from exc

        merged = _merge_readtable_tables(flag0, flag1)
        runtime_states = {
            str(device_id): state
            for device_id, state in getattr(coordinator, "device_states", {}).items()
            if isinstance(state, dict)
        }
        status_push_log = [
            entry
            for entry in getattr(coordinator, "_cmd42_log", [])
            if isinstance(entry, dict)
        ]
        devices = _dump_devices_from_table(
            merged,
            runtime_states=runtime_states,
            status_push_log=status_push_log,
        )
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        document = {
            "exported_at": datetime.now().isoformat(timespec="seconds"),
            "family_id": getattr(client, "family_id", None),
            "api_host": getattr(client, "api_host", ""),
            "device_count": len(devices),
            "devices": devices,
            "raw_readtable_flag0": flag0,
            "raw_readtable_flag1": flag1,
            "raw_homepage": homepage,
            "raw_device_desc": device_desc,
            "runtime_states": runtime_states,
            "status_push_log": status_push_log,
        }
        if not devices:
            _LOGGER.error(
                "导出失败: readtable 未解析到任何设备 "
                "(flag0.keys=%s, flag1.keys=%s)",
                list(flag0.keys()) if isinstance(flag0, dict) else type(flag0).__name__,
                list(flag1.keys()) if isinstance(flag1, dict) else type(flag1).__name__,
            )
            raise ServiceValidationError("导出失败: 云端未返回任何设备记录")

        out_dir = Path(hass.config.path("www", "orvibo_export"))
        try:
            json_path, csv_path = await hass.async_add_executor_job(
                _write_dump_files, out_dir, document, devices, stamp
            )
            # 固定文件名 latest.*，避免用户因时间戳变化找不到最新导出。
            # copy2 是同步文件 I/O，必须放进线程池，否则 HA 会报
            # "blocking call to open inside the event loop"。
            def _copy_latest() -> None:
                import shutil as _shutil

                _shutil.copy2(json_path, out_dir / "latest.json")
                _shutil.copy2(csv_path, out_dir / "latest.csv")

            await hass.async_add_executor_job(_copy_latest)
        except Exception as exc:  # noqa: BLE001
            _LOGGER.error("写入导出文件失败: %s", exc, exc_info=True)
            raise ServiceValidationError(f"写入文件失败: {exc}") from exc

        result = {
            "ok": True,
            "device_count": len(devices),
            "json_url": f"/local/orvibo_export/{json_path.name}",
            "csv_url": f"/local/orvibo_export/{csv_path.name}",
            "latest_json_url": "/local/orvibo_export/latest.json",
            "latest_csv_url": "/local/orvibo_export/latest.csv",
            "json_path": str(json_path),
            "csv_path": str(csv_path),
        }
        _LOGGER.info(
            "设备清单导出完成: %d 台设备, JSON=%s, CSV=%s, 下载: %s",
            len(devices),
            json_path,
            csv_path,
            result["latest_json_url"],
        )
        return result

    hass.services.async_register(DOMAIN, SERVICE_REFRESH, handle_refresh)
    hass.services.async_register(
        DOMAIN, SERVICE_SET_LOCK_USER_NAME, handle_set_lock_user_name
    )
    for service, handler in (
        (SERVICE_FETCH_VIDEO, handle_fetch_video),
        (SERVICE_LIST_EVENTS, handle_list_events),
        (SERVICE_CLEANUP_HISTORY, handle_cleanup_history),
        (SERVICE_GRANT_TEMP_PASSWORD, handle_grant_temp_password),
        (SERVICE_REVOKE_TEMP_PASSWORD, handle_revoke_temp_password),
        (SERVICE_LIST_TEMP_PASSWORDS, handle_list_temp_passwords),
        (SERVICE_DUMP_DEVICES, handle_dump_devices),
    ):
        hass.services.async_register(
            DOMAIN,
            service,
            handler,
            supports_response=SupportsResponse.OPTIONAL,
        )

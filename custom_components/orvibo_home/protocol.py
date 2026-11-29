"""纯协议层：Orvibo REST API 数据模型与签名/解析函数。

零外部依赖（仅 Python 标准库），可在无 Home Assistant 环境下独立测试。

包含：
- OrviboDevice dataclass（标准化设备描述）
- OrviboFamily dataclass（标准化家庭描述）
- 签名函数（password_hash / sign_request）
- 请求构建（build_family_request / build_readtable_request）
- 响应解析（parse_families / parse_readtable_devices）
- 二进制协议设备提取（extract_devices）
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import hmac
import re
from typing import Any, Final, Mapping

_HMAC_SECRET: Final = "nQ45RjPtOws96jmH"
_PASSWORD_HASH_PATTERN: Final = re.compile(r"^[A-F0-9]{32}$")


@dataclass(frozen=True, slots=True)
class OrviboFamily:
    """一个 Orvibo 家庭。"""

    family_id: str
    name: str


@dataclass(frozen=True, slots=True)
class OrviboDevice:
    """标准化设备描述（从 readtable 或 binary 协议提取）。"""

    uid: str                     # deviceId
    name: str                    # deviceName
    model: str                   # model / modelName
    device_type: str             # deviceType (字符串)
    sub_device_type: str         # subDeviceType (字符串)
    room: str                    # 房间名（从 roomId 映射）
    parent_uid: str              # 网关 parentId
    online: bool | None          # 在线状态（None = 云端未提供）
    online_time: int | None = None  # deviceStatus 行 updateTimeSec（云端记录时间）
    cloud_uid: str = ""          # uid（硬件 UID，与 deviceId 不同）
    value1: int | None = None
    value2: int | None = None
    value3: int | None = None
    value4: int | None = None
    class_id: int | None = None  # classId（部分设备通过 classId 识别）
    ui_model: str = ""           # ui.model
    room_name: str = ""          # 直接从设备条目读取的 roomName（备选）
    ext_addr: str = ""           # extAddr（Zigbee 扩展地址）
    status_id: str = ""
    app_device_id: str = ""
    gateway_id: str = ""
    class_name: str = ""
    device_flag: int | None = None
    endpoint: int = 0
    properties: Mapping[str, Any] = field(default_factory=dict)
    settings: Mapping[str, Any] = field(default_factory=dict)  # deviceSetting 灯设置（缓亮/缓灭/断电记忆/通电状态）
    room_id: str = ""            # roomId 原值（用于面板/音乐子设备按房间归并）
    scene_bindings: tuple[Mapping[str, Any], ...] = ()  # remoteBind 按键绑定（无线场景开关/面板）
    version: str = ""            # 云端 version：真实固件版本（model 对多数设备是 32 位 pid 哈希）


def password_hash(password: str) -> str:
    """返回 Orvibo 要求的大写 MD5 密码哈希。"""
    return hashlib.md5(password.encode("utf-8")).hexdigest().upper()  # noqa: S324


def normalize_password_hash(value: object) -> str:
    """Validate and normalize a replayable ORVIBO password digest."""
    digest = str(value or "").strip().upper()
    if not _PASSWORD_HASH_PATTERN.fullmatch(digest):
        raise ValueError("password hash must be 32 hexadecimal characters")
    return digest


def migrate_password_credentials(data: Mapping[str, Any]) -> dict[str, Any]:
    """Return config-entry data containing only the protocol password digest."""
    migrated = dict(data)
    digest = migrated.get("password_hash")
    if digest:
        migrated["password_hash"] = normalize_password_hash(digest)
    else:
        plaintext = migrated.get("password")
        if not isinstance(plaintext, str) or not plaintext:
            raise ValueError("config entry has no password credential")
        migrated["password_hash"] = password_hash(plaintext)
    migrated.pop("password", None)
    return migrated


def _sign_request(body: Mapping[str, Any]) -> str:
    """对 Orvibo REST 请求进行 HMAC-SHA256 签名。"""
    canonical = "&".join(f"{key}={body[key]}" for key in sorted(body))
    canonical = f"{canonical}&key={_HMAC_SECRET}"
    return hmac.new(
        _HMAC_SECRET.encode("utf-8"),
        canonical.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest().upper()


def build_family_request(
    access_token: str,
    user_id: str,
    timestamp_ms: int,
    nonce: int,
) -> dict[str, str]:
    """构建带签名的家庭列表请求体。"""
    body = {
        "accessToken": access_token,
        "userId": user_id,
        "timestamp": str(timestamp_ms),
        "random": str(nonce),
    }
    body["sign"] = _sign_request(body)
    return body


def build_readtable_request(
    access_token: str,
    user_id: str,
    family_id: str,
    session_id: str,
    timestamp_ms: int,
    serial: int,
    nonce: str,
    version: str = "5.2.6.302",
) -> dict[str, Any]:
    """构建 /v2/cmd/app/readtable 请求体。"""
    body: dict[str, Any] = {
        "accessToken": access_token,
        "dataType": "all",
        "deviceFlag": 0,
        "familyId": family_id,
        "lastUpdateTime": 0,
        "pageIndex": 0,
        "random": nonce,
        "serial": serial,
        "sessionId": session_id,
        "timestamp": timestamp_ms,
        "userId": user_id,
        "userName": user_id,
        "ver": version,
    }
    body["sign"] = _sign_request(body)
    return body


def _first_text(item: Mapping[str, Any], keys: tuple[str, ...]) -> str:
    """按优先级返回第一个非空字符串字段值。"""
    for key in keys:
        value = item.get(key)
        if value not in (None, ""):
            return str(value).strip()
    return ""


def _safe_int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _parse_online(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"1", "true", "online", "connected"}:
            return True
        if normalized in {"0", "false", "offline", "disconnected"}:
            return False
    return None


def _parse_room(
    item: Mapping[str, Any],
    room_names: Mapping[str, str],
) -> str:
    """从设备条目中提取房间名（优先 roomName 字段，再按 roomId 映射）。"""
    room_name = _first_text(item, ("roomName", "room"))
    if room_name:
        return room_name
    room_id = _first_text(item, ("roomId", "roomID"))
    if room_id and room_id in room_names:
        return room_names[room_id]
    return ""


def parse_families(payload: Mapping[str, Any]) -> tuple[OrviboFamily, ...]:
    """归一化家庭响应解析（兼容多种字段名）。"""
    raw: Any = payload.get("data", [])
    if isinstance(raw, Mapping):
        raw = raw.get("families") or raw.get("familyList") or raw.get("list") or []
    if not isinstance(raw, list):
        return ()

    families: list[OrviboFamily] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, Mapping):
            continue
        family_id = str(
            item.get("familyId") or item.get("family_id") or item.get("id") or ""
        ).strip()
        if not family_id or family_id in seen:
            continue
        seen.add(family_id)
        name = str(
            item.get("familyName")
            or item.get("family_name")
            or item.get("name")
            or family_id
        ).strip()
        families.append(OrviboFamily(family_id=family_id, name=name or family_id))
    return tuple(families)


def parse_readtable_devices(
    payload: Mapping[str, Any],
) -> tuple[OrviboDevice, ...]:
    """解析 /v2/cmd/app/readtable 响应，返回归一化的设备列表。

    支持 readtable 的设备 (device[]) / 状态 (deviceStatus[]) / 房间 (room[]) 表联合查询。
    """
    data = payload.get("data")
    if not isinstance(data, Mapping):
        return ()

    # --- 房间映射 ---
    raw_rooms = data.get("room", [])
    room_names: dict[str, str] = {}
    if isinstance(raw_rooms, list):
        for item in raw_rooms:
            if not isinstance(item, Mapping) or item.get("delFlag") in (1, "1"):
                continue
            room_id = _first_text(item, ("roomId", "roomID"))
            room_name = _first_text(item, ("roomName",))
            if room_id and room_name:
                room_names[room_id] = room_name

    # --- 设备状态映射（deviceStatus[]）---
    raw_statuses = data.get("deviceStatus", [])
    online_by_device: dict[str, bool | None] = {}
    online_time_by_device: dict[str, int | None] = {}
    values_by_device: dict[str, tuple[int | None, ...]] = {}
    if isinstance(raw_statuses, list):
        for item in raw_statuses:
            if not isinstance(item, Mapping) or item.get("delFlag") in (1, "1"):
                continue
            device_id = _first_text(item, ("deviceId", "deviceID"))
            if device_id:
                online_by_device[device_id] = _parse_online(item.get("online"))
                online_time_by_device[device_id] = _safe_int(
                    item.get("updateTimeSec") or item.get("updateTime")
                )
                values: list[int | None] = []
                for key in ("value1", "value2", "value3", "value4"):
                    try:
                        values.append(int(item[key]))
                    except (KeyError, TypeError, ValueError):
                        values.append(None)
                values_by_device[device_id] = tuple(values)

    # --- 场景表（scene[]）---
    # MixSwitch 四开等面板的第 5/6 键绑定的是"全开/全关"场景，目标不是设备
    # 而是 sceneNo。建立 sceneNo -> {name, type} 映射，供按键绑定展示可读名称。
    scene_by_no: dict[str, dict[str, Any]] = {}
    raw_scenes = data.get("scene", [])
    if isinstance(raw_scenes, list):
        for item in raw_scenes:
            if not isinstance(item, Mapping) or item.get("delFlag") in (1, "1"):
                continue
            scene_no = _first_text(item, ("sceneNo",))
            if not scene_no:
                continue
            scene_by_no[scene_no] = {
                "name": _first_text(item, ("sceneName",)),
                "type": _safe_int(item.get("type")),
            }

    # --- 场景成员表（sceneBind[]）---
    # sceneBind 记录"场景 → 设备动作"。value1 是按键动作参数（toggle 语义），
    # 不是目标状态：真机全开场景里灯 value1=0、全关场景里 value1=1，与最终
    # on/off 相反。故目标状态一律按 scene.type 决定（1=全开→on，2=全关→off），
    # sceneBind 只用于取"哪些设备属于该场景"；value1=-1 的成员非 onoff 控制，跳过。
    scene_members_by_no: dict[str, tuple[dict[str, Any], ...]] = {}
    raw_scene_binds = data.get("sceneBind", [])
    if isinstance(raw_scene_binds, list):
        grouped_members: dict[str, list[dict[str, Any]]] = {}
        for item in raw_scene_binds:
            if not isinstance(item, Mapping) or item.get("delFlag") in (1, "1"):
                continue
            scene_no = _first_text(item, ("sceneNo",))
            member_id = _first_text(item, ("deviceId", "deviceID"))
            bind_value = _safe_int(item.get("value1"))
            if not scene_no or not member_id or bind_value is None or bind_value < 0:
                continue
            grouped_members.setdefault(scene_no, []).append(
                {"device_id": member_id, "bind_value": bind_value}
            )
        scene_members_by_no = {
            key: tuple(values) for key, values in grouped_members.items()
        }

    # --- 按键绑定映射（remoteBind[]）---
    # 电池版无线场景开关（type=132）与各款 MixSwitch 面板本身没有本机负载，
    # 它们的"控制参数"就是 remoteBind 表里的按键 → 动作 → 目标设备绑定。
    # 按 deviceId 聚合，随设备字典带给平台层展示，纯拓扑不做房间/型号硬编码。
    # deviceIdType: 0=绑定设备, 1=绑定设备组/虚拟设备, 2=绑定场景（全开/全关）。
    bindings_by_device: dict[str, tuple[Mapping[str, Any], ...]] = {}
    raw_bindings = data.get("remoteBind", [])
    if isinstance(raw_bindings, list):
        grouped: dict[str, list[Mapping[str, Any]]] = {}
        for item in raw_bindings:
            if not isinstance(item, Mapping) or item.get("delFlag") in (1, "1"):
                continue
            device_id = _first_text(item, ("deviceId", "deviceID"))
            if not device_id:
                continue
            bound_id = _first_text(item, ("bindedDeviceId", "boundDeviceId"))
            id_type = _safe_int(item.get("deviceIdType"))
            bound_scene = scene_by_no.get(bound_id) if id_type == 2 else None
            scene_type = (bound_scene or {}).get("type")
            # 目标状态按场景 type 决定，绝不用 sceneBind.value1（toggle 语义会反）
            target_state = "on" if scene_type == 1 else ("off" if scene_type == 2 else "")
            members = scene_members_by_no.get(bound_id, ()) if id_type == 2 else ()
            grouped.setdefault(device_id, []).append(
                {
                    "key_no": _safe_int(item.get("keyNo")),
                    "action_name": _first_text(item, ("actionName",)),
                    "payload": _first_text(item, ("pluseData", "pulseData")),
                    "bound_device_id": bound_id,
                    "bound_target_kind": "scene" if id_type == 2 else "device",
                    "bound_scene_name": (bound_scene or {}).get("name", ""),
                    "bound_scene_type": scene_type,
                    "scene_target_state": target_state,
                    "scene_members": [
                        dict(m) for m in members
                    ],
                    "freq": _safe_int(item.get("freq")),
                }
            )
        bindings_by_device = {
            key: tuple(sorted(values, key=lambda b: (b["key_no"] is None, b["key_no"] or 0)))
            for key, values in grouped.items()
        }

    # --- 设备设置参数（deviceSetting[]）---
    # App 的"缓亮/缓灭时间""渐变开关""断电记忆/通电状态"不落在 deviceStatus.properties，
    # 而是存在这张独立的配置表里（真机抓包 + latest.json 实测确证）。
    # 关键参数：brightness_delay_time/close_delay_time/level_delay_enable/
    # level_delay_time/power_status。按 deviceId 聚合，随设备字典带到状态/属性层。
    settings_by_device: dict[str, dict[str, Any]] = {}
    raw_settings = data.get("deviceSetting", [])
    if isinstance(raw_settings, list):
        for item in raw_settings:
            if not isinstance(item, Mapping) or item.get("delFlag") in (1, "1"):
                continue
            device_id = _first_text(item, ("deviceId", "deviceID"))
            param_id = _first_text(item, ("paramId",))
            if not device_id or not param_id:
                continue
            settings_by_device.setdefault(device_id, {})[param_id] = item.get("paramValue")

    # --- 设备列表（device[]）---
    raw_devices = data.get("device", [])
    if not isinstance(raw_devices, list):
        return ()

    devices: dict[str, OrviboDevice] = {}
    for item in raw_devices:
        if not isinstance(item, Mapping) or item.get("delFlag") in (1, "1"):
            continue
        device_id = _first_text(
            item,
            ("deviceId", "deviceID", "deviceUid", "deviceUUID", "uid"),
        )
        if not device_id:
            continue

        room_id = _first_text(item, ("roomId", "roomID"))
        online = online_by_device.get(device_id)
        if device_id not in online_by_device:
            online = _parse_online(item.get("online"))
        values = values_by_device.get(device_id, (None, None, None, None))

        # 提取 ui.model
        ui = item.get("ui", {})
        ui_model = ui.get("model", "") if isinstance(ui, dict) else ""

        # 提取 classId（可能在 properties.Descriptor 里）
        class_id: int | None = _safe_int(item.get("classId"))
        if class_id is None:
            properties = item.get("properties", {})
            if isinstance(properties, dict):
                descriptor = properties.get("Descriptor", {})
                if isinstance(descriptor, dict):
                    class_id = _safe_int(descriptor.get("classId"))

        devices[device_id] = OrviboDevice(
            uid=device_id,
            name=_first_text(
                item,
                ("deviceName", "devName", "name", "nickName", "nickname"),
            ),
            model=_first_text(
                item,
                (
                    "model",
                    "modelName",
                    "modelId",
                    "modelID",
                    "productName",
                    "productId",
                    "productID",
                ),
            ),
            device_type=_first_text(
                item,
                ("deviceType", "devType", "type", "category", "deviceCategory"),
            ),
            sub_device_type=_first_text(
                item,
                ("subDeviceType", "subDevType"),
            ),
            room=_parse_room(item, room_names),
            room_id=room_id,
            parent_uid=_first_text(
                item,
                ("parentUid", "parentId", "parentID", "gatewayUid", "hubUid"),
            ),
            online=online,
            online_time=online_time_by_device.get(device_id),
            cloud_uid=_first_text(item, ("uid",)),
            version=_first_text(item, ("version", "firmwareVersion", "swVersion")),
            value1=values[0],
            value2=values[1],
            value3=values[2],
            value4=values[3],
            class_id=class_id,
            ui_model=ui_model,
            ext_addr=_first_text(item, ("extAddr", "extAddress")),
            status_id=_first_text(item, ("statusId", "statusID")),
            app_device_id=_first_text(item, ("appDeviceId", "appDeviceID")),
            gateway_id=_first_text(item, ("gatewayId", "gatewayID")),
            class_name=_first_text(item, ("className",)),
            device_flag=_safe_int(item.get("deviceFlag")),
            endpoint=_safe_int(item.get("endpoint")) or 0,
            properties=(
                dict(item.get("properties", {}))
                if isinstance(item.get("properties"), Mapping)
                else {}
            ),
            settings=dict(settings_by_device.get(device_id, {})),
            scene_bindings=bindings_by_device.get(device_id, ()),
        )

    return tuple(sorted(devices.values(), key=lambda d: d.uid))


def extract_devices(payloads: Any) -> tuple[OrviboDevice, ...]:
    """从二进制协议（cmd=147/230）递归提取设备列表。

    处理多种 payload 结构：
    - {cmd: 147, tableNameList: [{tableName: "device", dataList: [...]}]}
    - {cmd: 230, deviceList: [...]}
    - 嵌套根数据
    """
    devices: dict[str, OrviboDevice] = {}
    room_names: dict[str, str] = {}
    id_keys = (
        "deviceId", "deviceID", "deviceUid", "deviceUUID",
        "deviceUuid", "uuid", "uid",
    )
    device_markers = (
        "uid", "extAddr", "deviceName", "devName",
        "deviceType", "devType", "model", "modelName",
        "productId", "productID",
    )

    def collect_room_names(value: Any) -> None:
        if isinstance(value, list):
            for child in value:
                collect_room_names(child)
            return
        if not isinstance(value, Mapping):
            return
        room_id = _first_text(value, ("roomId", "roomID"))
        room_name = _first_text(value, ("roomName",))
        if room_id and room_name:
            room_names[room_id] = room_name
        for child in value.values():
            if isinstance(child, (Mapping, list)):
                collect_room_names(child)

    collect_room_names(payloads)

    def visit(value: Any, table_name: str | None = None) -> None:
        if isinstance(value, list):
            for child in value:
                visit(child, table_name)
            return
        if not isinstance(value, Mapping):
            return

        raw_table_name = value.get("tableName")
        if isinstance(raw_table_name, str) and raw_table_name.strip():
            table_name = raw_table_name.strip().lower().replace("_", "")
        is_device_table = table_name in (
            None, "device", "devices", "devicelist",
            "privacydevice", "privacydevices",
        )

        uid = _first_text(value, id_keys)
        is_device_row = any(
            value.get(key) not in (None, "") for key in device_markers
        )
        if len(uid) >= 6 and is_device_row and is_device_table:
            room_id = _first_text(value, ("roomId", "roomID"))
            candidate = OrviboDevice(
                uid=uid,
                name=_first_text(
                    value,
                    ("deviceName", "devName", "name", "nickName", "nickname"),
                ),
                model=_first_text(
                    value,
                    (
                        "model", "modelName", "modelId", "modelID",
                        "productName", "productId", "productID",
                    ),
                ),
                device_type=_first_text(
                    value,
                    ("deviceType", "devType", "type", "category", "deviceCategory"),
                ),
                sub_device_type=_first_text(
                    value, ("subDeviceType", "subDevType"),
                ),
                room=_parse_room(value, room_names),
                room_id=room_id,
                parent_uid=_first_text(
                    value,
                    ("parentUid", "parentId", "parentID", "gatewayUid", "hubUid"),
                ),
                online=_parse_online(
                    next(
                        (
                            value[key]
                            for key in ("online", "isOnline", "connected")
                            if key in value
                        ),
                        None,
                    )
                ),
                cloud_uid=_first_text(value, ("uid",)),
                version=_first_text(value, ("version", "firmwareVersion", "swVersion")),
                value1=_safe_int(value.get("value1")),
                value2=_safe_int(value.get("value2")),
                value3=_safe_int(value.get("value3")),
                value4=_safe_int(value.get("value4")),
                class_id=_safe_int(value.get("classId")),
                ui_model=(
                    str(value.get("ui", {}).get("model", ""))
                    if isinstance(value.get("ui"), Mapping)
                    else ""
                ),
                ext_addr=_first_text(value, ("extAddr", "extAddress")),
                status_id=_first_text(value, ("statusId", "statusID")),
                app_device_id=_first_text(value, ("appDeviceId", "appDeviceID")),
                gateway_id=_first_text(value, ("gatewayId", "gatewayID")),
                class_name=_first_text(value, ("className",)),
                device_flag=_safe_int(value.get("deviceFlag")),
                endpoint=_safe_int(value.get("endpoint")) or 0,
                properties=(
                    dict(value.get("properties", {}))
                    if isinstance(value.get("properties"), Mapping)
                    else {}
                ),
            )
            previous = devices.get(uid)
            if previous is None:
                devices[uid] = candidate
            else:
                devices[uid] = OrviboDevice(
                    uid=uid,
                    name=candidate.name or previous.name,
                    model=candidate.model or previous.model,
                    device_type=candidate.device_type or previous.device_type,
                    sub_device_type=candidate.sub_device_type or previous.sub_device_type,
                    room=candidate.room or previous.room,
                    parent_uid=candidate.parent_uid or previous.parent_uid,
                    online=(
                        candidate.online
                        if candidate.online is not None
                        else previous.online
                    ),
                    cloud_uid=candidate.cloud_uid or previous.cloud_uid,
                    version=candidate.version or previous.version,
                    value1=candidate.value1 if candidate.value1 is not None else previous.value1,
                    value2=candidate.value2 if candidate.value2 is not None else previous.value2,
                    value3=candidate.value3 if candidate.value3 is not None else previous.value3,
                    value4=candidate.value4 if candidate.value4 is not None else previous.value4,
                    class_id=candidate.class_id or previous.class_id,
                    ui_model=candidate.ui_model or previous.ui_model,
                    ext_addr=candidate.ext_addr or previous.ext_addr,
                    status_id=candidate.status_id or previous.status_id,
                    app_device_id=candidate.app_device_id or previous.app_device_id,
                    gateway_id=candidate.gateway_id or previous.gateway_id,
                    class_name=candidate.class_name or previous.class_name,
                    device_flag=candidate.device_flag if candidate.device_flag is not None else previous.device_flag,
                    endpoint=candidate.endpoint or previous.endpoint,
                    properties=candidate.properties or previous.properties,
                    settings={**dict(previous.settings), **dict(candidate.settings)},
                )

        for child in value.values():
            if isinstance(child, (Mapping, list)):
                visit(child, table_name)

    visit(payloads)
    return tuple(sorted(devices.values(), key=lambda d: d.uid))


# --- 兼容函数：将 OrviboDevice 转换为现有 https_client 的 dict 格式 ---

def device_to_dict(device: OrviboDevice) -> dict[str, Any]:
    """将 OrviboDevice 转为 https_client.parse_device_status_list 兼容的 dict。

    这样 coordinator 和数据平台层无需改动。
    """
    _initial_state = _infer_initial_state(device)
    return {
        "device_id": device.uid,
        "device_name": device.name,
        "device_type": _infer_ha_device_type(device),
        "device_type_raw": _safe_int(device.device_type),
        "sub_device_type": _safe_int(device.sub_device_type),
        "class_id": device.class_id,
        "uid": device.cloud_uid,
        "status_id": device.status_id,
        "app_device_id": device.app_device_id,
        "parent_uid": device.parent_uid,
        "gateway_id": device.gateway_id,
        "ext_addr": device.ext_addr,
        "model": device.model,
        "version": device.version,
        "ui_model": device.ui_model,
        "room_id": device.room_id or "",
        "room_name": device.room,
        "online": device.online,  # None = 云端未提供，由上层决定（避免把"未知"写成离线）
        "online_time": device.online_time,
        "state": _initial_state,
        "position": device.value1 if device.value1 is not None else 0,
        "brightness": device.value2,
        "color_temp": device.value3,
        "fan_speed": "停",
        "temperature": None,
        "properties": dict(device.properties),
        "settings": dict(device.settings),
        "scene_bindings": [dict(b) for b in device.scene_bindings],
        "endpoint": device.endpoint,
        "class_name": device.class_name,
        "device_flag": device.device_flag,
        "status": {},
        "value1": device.value1,
        "value2": device.value2,
        "value3": device.value3,
        "value4": device.value4,
    }


def _infer_ha_device_type(device: OrviboDevice) -> str:
    """从 device_types.DEVICE_PROFILES 单一数据源推断兼容的 HA 平台字符串。"""
    from .capabilities import capability_for
    from .const import DEVICE_TYPE_CLOTHES_HORSE, _platform_to_device_type
    from .device_types import DeviceCategory, classify_device

    normalized = {
        "device_type_raw": _safe_int(device.device_type),
        "sub_device_type": _safe_int(device.sub_device_type),
        "class_id": device.class_id,
        "ui_model": device.ui_model,
        "model": device.model,
        "status_type": None,
    }
    if classify_device(normalized) == DeviceCategory.CLOTHES_HORSE:
        return DEVICE_TYPE_CLOTHES_HORSE
    platforms = capability_for(normalized).platforms
    if not platforms:
        return "unknown"
    return _platform_to_device_type(platforms)


def _infer_initial_state(device: OrviboDevice) -> bool:
    """根据 device_type 和 value1 推断初始开关状态。"""
    dt = _safe_int(device.device_type)
    v1 = device.value1
    if v1 is None:
        return False
    if dt in (1, 102, 38, 503, 0, 43):  # 43=COCO插线板 active-low
        return int(v1) == 0  # active-low
    if dt in (135, 136, 137, 143, 518):
        return int(v1) == 1  # active-high
    if dt == 112:
        return bool(int(v1) & 0x08)
    if dt in (34, 52):
        return int(v1) > 0  # 窗帘位置 >0 为开
    return False


def parse_readtable_to_device_dicts(
    payload: Mapping[str, Any],
) -> list[dict[str, Any]]:
    """解析 readtable 返回，直接生成兼容 https_client 的 dict 列表。

    这是 https_client.parse_device_status_list() 的纯函数替代。
    """
    devices = parse_readtable_devices(payload)
    return [device_to_dict(d) for d in devices]


def parse_families_to_dicts(
    payload: Mapping[str, Any],
) -> list[dict[str, str]]:
    """解析家庭列表，返回兼容 https_client.family_list 的 dict 列表。"""
    families = parse_families(payload)
    return [
        {"familyId": f.family_id, "familyName": f.name} for f in families
    ]


def parse_readtable_rooms(
    payload: Mapping[str, Any],
) -> dict[str, str]:
    """从 readtable 响应中提取 roomId → roomName 映射。"""
    data = payload.get("data")
    if not isinstance(data, Mapping):
        return {}
    raw_rooms = data.get("room", [])
    rooms: dict[str, str] = {}
    if isinstance(raw_rooms, list):
        for item in raw_rooms:
            if not isinstance(item, Mapping) or item.get("delFlag") in (1, "1"):
                continue
            room_id = _first_text(item, ("roomId", "roomID"))
            room_name = _first_text(item, ("roomName",))
            if room_id and room_name:
                rooms[room_id] = room_name
    return rooms

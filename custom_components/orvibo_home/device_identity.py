"""ORVIBO 设备的 Home Assistant 设备身份推导。

一个物理房间里的 MixPad M2 / Mini / X（type=114/45/590）在云端会被拆成
多条 device 记录：主机本身、内置音乐（type=128）、自带供电底壳及其 4 路
回路。它们需要归并到同一台 HA 设备下——M2/Mini/X 主机是这些“自身部件”
的容器。

全量云端导出（464 条原始记录 / 232 台去重设备）确认的通用规律：

1. 每个房间恰好一台网关型中控（type=114/45/590，model=MixPadPML5 /
   MixpadHostMini3 / MixPadGXL5）。它只收容**自身**部件：内置音乐、供电
   底壳及该底壳 extAddr 下的回路；不吞并房间里其它独立墙壁开关面板。
2. MixPad 供电底壳有**两代**，必须对称处理：
   - 一代：type=300 + sub=413，其 4 路回路是 type=1 + sub=11；
   - 二代：type=511 + sub=413，其 4 路回路是 type=501 + sub=426。
   两者 roomId 都是错误的公共假值，回路的 roomId 才是真实房间。
3. 独立 MixSwitch / Bach 面板（主控 135/136/137/143/518）即使与 M2 同
   房间，也必须保持为独立 HA 设备；它的回路按共享 extAddr 归到该面板
   主控。注意 type=511 只有 sub=413 时才是 MixPad 底壳容器；其它 sub 的
   511 仍按普通设备处理。
3b. 云端偶发**省略供电底壳记录**（如 Mini / MX 主机）：此时只剩"孤儿回路
   组"——extAddr 组内只有回路（type=1/501），既无面板主控也无底壳记录。
   这些回路仍是中控自带的供电开关，应归同房间网关中控；不能因为缺底壳
   就拆成独立设备。判定同样是拓扑式的，不依赖房间名/extAddr/型号。
4. 同一面板的主控与回路共享 ``extAddr``，这是面板内部的可靠归并键；房间
   没有中控主机或设备不属于中控自身部件时，一律回退到 extAddr 归并。
5. ``appDeviceId`` 是账号级 ID，``uid`` 是网关/子账号级 ID（同一.uid 下有
   整机所有设备），``parentUid`` 指向网关——三者都不能当设备身份键。底壳
   的 roomId 是公共假值，必须排除，改用同一 extAddr 组里其它设备的真实
   roomId。
6. 智能浴霸（type=520/sub=456）是自带照明的容器设备。照明子设备
   （type=501/sub=428）有明确的 ``parentId`` / ``parentUid`` 指向浴霸主机，
   这才是可靠的父子键——不能靠同房间/extAddr（浴霸主机 extAddr 为空）。
   子设备归并到 parent 指向的浴霸主机，房间内其它独立灯具不受影响。

本模块只做纯数据推导，不依赖 Home Assistant，便于独立测试。
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Mapping

from .device_display import (
    build_product_name_index,
    device_family,
    resolve_firmware_version,
    resolve_model_display,
)


# 面板主设备类型（墙壁开关面板主控）。
# 注意：type=511 仅在 sub!=413 时是 Bach 类面板主控；sub=413 是 MixPad 供电底壳。
PANEL_PARENT_TYPES = frozenset({135, 136, 137, 143, 518})

# MixPad 四路供电底壳有两代，均为 subDeviceType=413：
#   一代 type=300（回路 type=1/sub=11）；二代 type=511（回路 type=501/sub=426）。
PANEL_BASE_TYPES = frozenset({300, 511})
PANEL_BASE_SUB_TYPE = 413

# 面板回路：一代 type=1（sub=11/6/4/...）；二代底壳回路 type=501（sub=426）。
PANEL_CHANNEL_TYPES = frozenset({1, 501})

# 网关型中控屏（MixPad M2 / Mini / X）：每台都是其房间的设备容器。
GATEWAY_PANEL_TYPES = frozenset({114, 45, 590})

# 智能浴霸容器（type=520/sub=456）及其自带照明（type=501/sub=428）。
BATH_HEATER_TYPE = 520
BATH_HEATER_LIGHT_TYPE = 501
BATH_HEATER_SUB_TYPE = 456
BATH_HEATER_LIGHT_SUB_TYPE = 428

# "音乐"子设备（type=128）：按 roomId 归到同房间的中控主机。
MUSIC_HOST_TYPE = 128

# 参与房间级归并的"面板类"类型：主控 + 回路 + 音乐（底壳单独判定）。
_PANEL_FAMILY_TYPES = PANEL_PARENT_TYPES | PANEL_CHANNEL_TYPES | {MUSIC_HOST_TYPE}

# 用于 extAddr 归并与 roomId 补齐的类型（面板内部）。
_EXTADDR_GROUP_TYPES = PANEL_PARENT_TYPES | PANEL_CHANNEL_TYPES | PANEL_BASE_TYPES


def _safe_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _text(value: Any) -> str:
    return str(value or "").strip()


def is_panel_base(device: Mapping[str, Any]) -> bool:
    """判断是否为 MixPad 四路供电底壳（type=300/511 + sub=413）。

    必须在 is_panel_parent 之前判定：type=511 + sub=413 是底壳容器，
    不是 Bach 面板主控。
    """
    return (
        _safe_int(device.get("device_type_raw")) in PANEL_BASE_TYPES
        and _safe_int(device.get("sub_device_type")) == PANEL_BASE_SUB_TYPE
    )


def is_panel_parent(device: Mapping[str, Any]) -> bool:
    """判断是否为墙壁开关面板主控。供电底壳不计入。"""
    dt = _safe_int(device.get("device_type_raw"))
    if is_panel_base(device):
        return False
    return dt in PANEL_PARENT_TYPES


def is_panel_channel(device: Mapping[str, Any]) -> bool:
    """判断是否为面板回路（一代 type=1 或二代 type=501）。"""
    return _safe_int(device.get("device_type_raw")) in PANEL_CHANNEL_TYPES


def is_gateway_panel(device: Mapping[str, Any]) -> bool:
    """判断是否为网关型中控屏（M2 / MixPad X / Mini）。"""
    return _safe_int(device.get("device_type_raw")) in GATEWAY_PANEL_TYPES


def is_music_host(device: Mapping[str, Any]) -> bool:
    """判断是否为面板内置"音乐"子设备。"""
    return _safe_int(device.get("device_type_raw")) == MUSIC_HOST_TYPE


def is_bath_heater(device: Mapping[str, Any]) -> bool:
    """判断是否为智能浴霸主机（type=520/sub=456）。"""
    return (
        _safe_int(device.get("device_type_raw")) == BATH_HEATER_TYPE
        and _safe_int(device.get("sub_device_type")) == BATH_HEATER_SUB_TYPE
    )


def is_bath_heater_light(device: Mapping[str, Any]) -> bool:
    """判断是否为浴霸自带照明（type=501/sub=428）。"""
    return (
        _safe_int(device.get("device_type_raw")) == BATH_HEATER_LIGHT_TYPE
        and _safe_int(device.get("sub_device_type")) == BATH_HEATER_LIGHT_SUB_TYPE
    )


def bath_heater_parent_id(device: Mapping[str, Any]) -> str:
    """返回设备 parentId/parentUid 指向的浴霸主机 ID，不是浴霸子设备则返回空。

    真机浴霸主机 extAddr 为空，房间内还可能有独立浴霸灯；只有 parent 明确
    指向一台 type=520/sub=456 浴霸主机的设备才归并，纯通用拓扑判定。
    """
    parent = _text(device.get("parent_id")) or _text(device.get("parentId")) or _text(device.get("parent_uid"))
    return parent


def build_bath_heater_parent_map(
    devices: list[Mapping[str, Any]],
) -> dict[str, str]:
    """返回 device_id -> 浴霸主机 device_id（仅 parent 确实指向浴霸主机时）。"""
    by_id = {
        _text(device.get("device_id")): device
        for device in devices
        if isinstance(device, Mapping)
    }
    result: dict[str, str] = {}
    for device in devices:
        if not isinstance(device, Mapping):
            continue
        device_id = _text(device.get("device_id"))
        parent = bath_heater_parent_id(device)
        if not device_id or not parent or device_id == parent:
            continue
        parent_device = by_id.get(parent)
        if parent_device is not None and is_bath_heater(parent_device):
            result[device_id] = parent
    return result


def build_panel_parent_map(devices: list[Mapping[str, Any]]) -> dict[str, str]:
    """返回 device_id -> 面板主控 device_id（parent 明确指向面板主控时）。

    真机证据（精灵智能开关·触屏版 T54W3W，主控 type=518/sub=1018）：
    面板与三路回路（type=501/sub=1007）的 ``extAddr`` 全为空，无法用 extAddr
    归并；但回路 raw 记录带 ``parentId``、设备字典带 ``parent_uid``，明确指向
    面板主控。这与浴霸照明（``build_bath_heater_parent_map``）是同一种显式
    父子键，只是宿主从浴霸主机扩展为任意墙壁面板主控。

    为避免误伤：
      1. parent 必须确实指向一台 ``is_panel_parent`` 设备（135/136/137/143/518）；
      2. child 自身 ``ext_addr`` 必须为空——有 extAddr 的回路已被 ExtAddr 路径
         正确归并，无需（也不能）改走 parent 路径，否则会把 M2 底壳回路、
         独立 MixSwitch 回路错误地拽到其 parent 上。
    纯拓扑判定，不依赖房间名、型号或具体 deviceId。
    """
    by_id = {
        _text(device.get("device_id")): device
        for device in devices
        if isinstance(device, Mapping)
    }
    result: dict[str, str] = {}
    for device in devices:
        if not isinstance(device, Mapping):
            continue
        device_id = _text(device.get("device_id"))
        # 有 extAddr 的回路走既有 ExtAddr 归并，不参与 parent 归并
        if _text(device.get("ext_addr")):
            continue
        parent = _text(device.get("parent_uid")) or _text(device.get("parentId"))
        if not parent or parent == device_id:
            continue
        parent_device = by_id.get(parent)
        if parent_device is not None and is_panel_parent(parent_device):
            result[device_id] = parent
    return result


def is_panel_family(device: Mapping[str, Any]) -> bool:
    """是否属于面板类设备（主控、回路、音乐、底壳）。

    房间级容器判定不再直接使用本函数：M2 只收自身底壳/音乐，独立面板
    仍按 extAddr 自归并。保留本函数供外部分类使用。
    """
    dt = _safe_int(device.get("device_type_raw"))
    if dt in _PANEL_FAMILY_TYPES:
        return True
    return is_panel_base(device)


def build_extaddr_groups(devices: list[Mapping[str, Any]]) -> dict[str, list[str]]:
    """按 extAddr 分组，返回 extAddr -> [device_id, ...]（仅组内 >1 台）。"""
    groups: dict[str, list[str]] = defaultdict(list)
    for device in devices:
        ext = _text(device.get("ext_addr"))
        device_id = _text(device.get("device_id"))
        if not ext or not device_id:
            continue
        dt = _safe_int(device.get("device_type_raw"))
        if dt not in _EXTADDR_GROUP_TYPES:
            continue
        groups[ext].append(device_id)
    return {ext: members for ext, members in groups.items() if len(members) > 1}


def build_room_groups(devices: list[Mapping[str, Any]]) -> dict[str, list[str]]:
    """按 roomId 分组网关中控与音乐子设备（兼容旧调用）。"""
    groups: dict[str, list[str]] = defaultdict(list)
    for device in devices:
        room = _text(device.get("room_id"))
        device_id = _text(device.get("device_id"))
        dt = _safe_int(device.get("device_type_raw"))
        if not room or not device_id or dt not in (GATEWAY_PANEL_TYPES | {MUSIC_HOST_TYPE}):
            continue
        groups[room].append(device_id)
    return {room: members for room, members in groups.items() if len(members) > 1}


def build_room_gateway_map(devices: list[Mapping[str, Any]]) -> dict[str, str]:
    """room_id -> 该房间网关中控主机 device_id。

    每个房间恰好一台 type=114/45/590 主机。若同房间出现多台（异常快照），
    取第一台，保证映射唯一，避免同一房间设备被拆到不同 hub。
    """
    result: dict[str, str] = {}
    for device in devices:
        room = _text(device.get("room_id"))
        device_id = _text(device.get("device_id"))
        if room and device_id and is_gateway_panel(device) and room not in result:
            result[room] = device_id
    return result


def build_gateway_base_extaddrs(
    devices: list[Mapping[str, Any]],
    room_gateway_map: Mapping[str, str],
    effective_rooms: Mapping[str, str],
) -> dict[str, frozenset[str]]:
    """room_id -> 该房间中控自带的供电底壳 extAddr 集合。

    底壳自身 roomId 是公共假值，必须先用 effective_rooms 修正；修正后的
    roomId 才能映射到正确房间的中控主机。只有这些 extAddr 下的回路才属于
    M2 自带 4 路，其它同房间回路属于独立 MixSwitch。
    """
    grouped: dict[str, set[str]] = defaultdict(set)
    for device in devices:
        if not is_panel_base(device):
            continue
        device_id = _text(device.get("device_id"))
        ext = _text(device.get("ext_addr"))
        room = effective_rooms.get(device_id) or _text(device.get("room_id"))
        gateway_id = room_gateway_map.get(room)
        if ext and gateway_id and gateway_id != device_id:
            grouped[room].add(ext)
    return {room: frozenset(exts) for room, exts in grouped.items() if exts}


def build_orphan_channel_extaddrs(
    devices: list[Mapping[str, Any]],
    room_gateway_map: Mapping[str, str],
    effective_rooms: Mapping[str, str],
) -> dict[str, frozenset[str]]:
    """找出"孤儿回路组"的 extAddr：只有回路、无面板主控、无底壳记录。

    云端有时省略 MixPad 自带供电底壳的 device 记录（如 Mini / MX 主机），
    只留下 2~4 条回路。它们是中控自带的供电开关，必须归到同房间网关
    中控；若仅按"底壳 extAddr"归并就会漏掉、被拆成独立设备。

    判定完全通用（只看拓扑，不看房间名/extAddr/型号常量）：
      1. 按 extAddr 分组，组内**全部成员都是面板回路**（type=1/501）——只要
         混入任何其它设备（面板主控 135/136/137/143/511/518、供电底壳等），
         就说明这是带宿主的普通面板组，保持独立，不能被吞并；
      2. 组内至少 2 路回路——单条孤儿回路更可能是独立单开，归并风险高，
         保守不并入；
      3. 回路的真实 roomId（经 effective_rooms 修正）对应的房间有网关中控。
    满足则把这些 extAddr 视为"该房间网关自带供电回路"的 extAddr。

    返回 room_id -> frozenset(extAddr)，与 build_gateway_base_extaddrs 的
    返回结构一致，调用方取并集即可。
    """
    by_ext: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for device in devices:
        ext = _text(device.get("ext_addr"))
        if ext:
            by_ext[ext].append(device)

    grouped: dict[str, set[str]] = defaultdict(set)
    for ext, members in by_ext.items():
        # 组内必须全是回路：混入任何面板主控/底壳即视为独立面板组，不并入中控。
        if not members or not all(is_panel_channel(m) for m in members):
            continue
        # 单条回路归并风险高（可能是独立单开），要求至少 2 路。
        if len(members) < 2:
            continue
        # 用回路的真实 roomId（底壳假房间已被 effective_rooms 剔除）
        room = ""
        for member in members:
            device_id = _text(member.get("device_id"))
            candidate = effective_rooms.get(device_id) or _text(member.get("room_id"))
            if candidate:
                room = candidate
                break
        gateway_id = room_gateway_map.get(room)
        if ext and gateway_id:
            grouped[room].add(ext)
    return {room: frozenset(exts) for room, exts in grouped.items() if exts}


def build_effective_rooms(devices: list[Mapping[str, Any]]) -> dict[str, str]:
    """为每台设备推导可靠 roomId，补齐缺失值、剔除底壳的公共假房间。

    真机里部分回路的 roomId 缺失（None），但同 extAddr 组的主控/其它回路
    有真实 roomId；供电底壳的 roomId 是错误的公共假值——所有底壳共用同一
    固定值，该值因账号而异，绝不能写成常量。判定只依赖“是不是底壳”
    （type=300/sub=413），不依赖任何具体 roomId 字符串。
    规则：底壳一律不采用自身 roomId；缺失 roomId 的设备从同 extAddr 组里
    非底壳设备的真实 roomId 继承。
    """
    by_ext: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for device in devices:
        ext = _text(device.get("ext_addr"))
        if ext:
            by_ext[ext].append(device)

    effective: dict[str, str] = {}
    for device in devices:
        device_id = _text(device.get("device_id"))
        room = "" if is_panel_base(device) else _text(device.get("room_id"))
        if not room:
            ext = _text(device.get("ext_addr"))
            for other in by_ext.get(ext, ()):
                if other is device or is_panel_base(other):
                    continue
                candidate = _text(other.get("room_id"))
                if candidate:
                    room = candidate
                    break
        effective[device_id] = room

    # 第二遍：仍缺 roomId 的，从同组件已补齐的设备继承
    for device in devices:
        device_id = _text(device.get("device_id"))
        if effective.get(device_id):
            continue
        ext = _text(device.get("ext_addr"))
        for other in by_ext.get(ext, ()):
            candidate = effective.get(_text(other.get("device_id")))
            if candidate:
                effective[device_id] = candidate
                break
    return effective


def _choose_hub_device(
    members: list[Mapping[str, Any]], by_id: Mapping[str, Mapping[str, Any]]
) -> Mapping[str, Any]:
    """在 extAddr 组内挑选容器设备：主开关 > 底壳 > 第一台。"""
    ordered = [by_id[m] for m in (m.get("device_id") for m in members) if m in by_id]
    for device in ordered:
        if is_panel_parent(device):
            return device
    for device in ordered:
        if is_panel_base(device):
            return device
    return ordered[0] if ordered else members[0]


def resolve_hub(
    device: Mapping[str, Any],
    devices_by_id: Mapping[str, Mapping[str, Any]] | None = None,
    extaddr_groups: Mapping[str, tuple[str, ...]] | None = None,
    room_groups: Mapping[str, tuple[str, ...]] | None = None,
    base_gateway_map: Mapping[str, str] | None = None,
    room_gateway_map: Mapping[str, str] | None = None,
    effective_rooms: Mapping[str, str] | None = None,
    gateway_base_extaddrs: Mapping[str, frozenset[str]] | None = None,
    bath_heater_parents: Mapping[str, str] | None = None,
    product_name_index: Mapping[str, str] | None = None,
    panel_parents: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """推导单台设备的 HA 设备身份。

    返回字段：
    - hub_device_id: device_info.identifiers 使用的 ID
    - hub_name / hub_model: 容器设备展示信息（原始值）
    - hub_model_display: 容器设备的可读型号（产品名/类别名，取代云端 32 位
      pid 哈希）；各平台 device_info.model 优先使用本字段
    - hub_sw_version: 容器设备的真实固件版本（PhysicalDevInfo.firmwareVersion
      或云端 version）；各平台 device_info.sw_version 优先使用本字段
    - hub_family: 容器设备大类（mixpad / mixswitch / other），供区域归类与
      配置分组使用
    - channel_device_id: 原始 deviceId，实体 unique_id 继续使用它
    - parent_uid / endpoint / ext_addr / room_id: 透传字段
    - is_hub: 该设备本身是否为容器
    """
    by_id = devices_by_id or {}
    device_id = _text(device.get("device_id"))
    parent_uid = _text(device.get("parent_uid")) or _text(device.get("parentId"))
    ext_addr = _text(device.get("ext_addr"))
    room_id = _text(device.get("room_id"))

    hub_id = device_id
    hub_name = _text(device.get("device_name")) or device_id
    hub_model = _text(device.get("model"))

    # 房间实际归属（补齐缺失、剔除底壳假房间）
    eff_room = (effective_rooms or {}).get(device_id, room_id) or room_id
    gateway_id = (room_gateway_map or {}).get(eff_room)
    gateway_base_exts = (gateway_base_extaddrs or {}).get(eff_room, frozenset())

    # 主路径 0：浴霸自带照明等子设备按 parentId 归到浴霸主机。
    # 优先级最高——浴霸主机 extAddr 为空、roomId 与其他设备相同，
    # 只能靠 parentId 这个显式父子键识别，不能靠房间/extAddr 猜测。
    bath_parent = (bath_heater_parents or {}).get(device_id)
    if bath_parent:
        parent_device = by_id.get(bath_parent)
        if parent_device is not None:
            hub_id = bath_parent
            hub_name = _text(parent_device.get("device_name")) or hub_name
            hub_model = _text(parent_device.get("model")) or hub_model

    # 主路径 0b：无 extAddr 的面板回路按 parentId 归到面板主控（触屏三开面板）。
    # 与浴霸路径同级、优先级高于房间网关：parent 是显式父子键，且这些子设备
    # extAddr 为空，网关/extAddr 路径都不会命中；build_panel_parent_map 已确保
    # 只收录 parent 指向面板主控、且自身无 extAddr 的设备，不会误伤其它回路。
    panel_parent = (panel_parents or {}).get(device_id)
    if not bath_parent and panel_parent:
        parent_device = by_id.get(panel_parent)
        if parent_device is not None:
            hub_id = panel_parent
            hub_name = _text(parent_device.get("device_name")) or hub_name
            hub_model = _text(parent_device.get("model")) or hub_model

    # 主路径 1：只归并中控主机“自身”的部件。独立 MixSwitch / Bach 面板即使
    # 与它同房间也保持独立，不能因为 roomId 相同就被吞进 M2。
    # 已按 parentId 归到浴霸的子设备不再重复参与房间中控归并。
    attach_to_gateway = False
    if not bath_parent and not panel_parent and gateway_id and gateway_id != device_id:
        if is_music_host(device) or is_panel_base(device):
            attach_to_gateway = True
        elif is_panel_channel(device) and ext_addr and ext_addr in gateway_base_exts:
            attach_to_gateway = True

    if attach_to_gateway:
        gateway = by_id.get(gateway_id)
        if gateway is not None:
            hub_id = gateway_id
            hub_name = _text(gateway.get("device_name")) or hub_name
            hub_model = _text(gateway.get("model")) or hub_model

    # 主路径 2：其余情况（含独立墙壁面板及其回路、无中控房间）按 extAddr 归并。
    elif not bath_parent and not panel_parent and ext_addr and extaddr_groups:
        members = extaddr_groups.get(ext_addr, ())
        if device_id in members and len(members) > 1:
            hub = _choose_hub_device([by_id[m] for m in members if m in by_id], by_id)
            hub_id = _text(hub.get("device_id")) or device_id
            hub_name = _text(hub.get("device_name")) or hub_name
            hub_model = _text(hub.get("model")) or hub_model

    is_hub = (
        is_panel_parent(device)
        or is_gateway_panel(device)
        or is_bath_heater(device)
        or hub_id == device_id
    )

    # 展示层：从"容器设备"派生可读型号与大类。所有归并到同一 hub 的通道
    # 共享同一份展示信息，HA 设备页因此只呈现一台带清晰类别名的设备。
    hub_device = by_id.get(hub_id, device)
    hub_model_display = resolve_model_display(hub_device, product_name_index)
    hub_sw_version = resolve_firmware_version(hub_device)
    hub_family = device_family(hub_device)

    return {
        "hub_device_id": hub_id,
        "hub_name": hub_name,
        "hub_model": hub_model,
        "hub_model_display": hub_model_display,
        "hub_sw_version": hub_sw_version,
        "hub_family": hub_family,
        "parent_uid": parent_uid,
        "ext_addr": ext_addr,
        "room_id": room_id,
        "channel_device_id": device_id,
        "endpoint": _safe_int(device.get("endpoint")) or 0,
        "is_hub": is_hub,
    }


def resolve_hubs(devices: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """批量推导所有设备的身份，返回 device_id -> hub 信息映射。"""
    by_id = {_text(d.get("device_id")): d for d in devices if isinstance(d, dict)}

    raw_groups = build_extaddr_groups(devices)
    extaddr_groups = {key: tuple(value) for key, value in raw_groups.items()}

    raw_room_groups = build_room_groups(devices)
    room_groups = {key: tuple(value) for key, value in raw_room_groups.items()}

    room_gateway_map = build_room_gateway_map(devices)
    effective_rooms = build_effective_rooms(devices)

    # 网关自带供电回路的 extAddr = 有底壳记录的组 ∪ 孤儿回路组（底壳记录缺失）。
    # 两条路径都是纯拓扑判定，合起来覆盖真机上一代/二代底壳与 Mini/MX 缺底壳
    # 记录的所有情况。
    base_extaddrs = build_gateway_base_extaddrs(
        devices, room_gateway_map, effective_rooms
    )
    orphan_extaddrs = build_orphan_channel_extaddrs(
        devices, room_gateway_map, effective_rooms
    )
    gateway_base_extaddrs: dict[str, frozenset[str]] = {}
    for room in set(base_extaddrs) | set(orphan_extaddrs):
        gateway_base_extaddrs[room] = (
            base_extaddrs.get(room, frozenset())
            | orphan_extaddrs.get(room, frozenset())
        )

    bath_heater_parents = build_bath_heater_parent_map(devices)
    panel_parents = build_panel_parent_map(devices)

    # 同 pid 的双通道灯（type=38 裸值 / type=503 带 PDI）统一显示名索引。
    product_name_index = build_product_name_index(devices)

    return {
        device_id: resolve_hub(
            device,
            by_id,
            extaddr_groups,
            room_groups,
            None,  # base_gateway_map 保留参数兼容
            room_gateway_map,
            effective_rooms,
            gateway_base_extaddrs,
            bath_heater_parents,
            product_name_index,
            panel_parents,
        )
        for device_id, device in by_id.items()
    }

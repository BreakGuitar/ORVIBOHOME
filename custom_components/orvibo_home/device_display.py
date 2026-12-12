"""用户可见的设备"大类"、型号标注与区域归类（纯数据，不依赖 Home Assistant）。

目的：让 HA 设备页能一眼区分两类易混淆的设备——

* MixPad 家族：中控主机（M2 / Mini / X）、内置音乐、供电底壳及其 4 路回路；
* MixSwitch 家族：超级开关主控（135/136/137/143）与 Bach 面板（518）及其回路。

这两类设备在云端都被拆成多条 device 记录（主控 + 多路回路），归并逻辑在
``device_identity.resolve_hub``；本模块只负责"归并之后如何呈现"：

* ``device_family`` 给出大类键（mixpad / mixswitch / other）；
* ``display_model`` 给出可读型号，取代 MixSwitch 面板那串无意义的哈希 model；
* ``family_area_name`` 给出按类别归类时使用的区域名。

所有判定都基于 category（由 device_types 单一事实来源派生），不硬编码房间名、
deviceId 或具体型号字符串，换一套房子仍然成立。
"""
from __future__ import annotations

import json
import re
from typing import Any, Mapping

from .device_types import DeviceCategory, classify_device
from .known_device_models import KnownDeviceModel, identify_known_device

# 大类键
FAMILY_MIXPAD = "mixpad"
FAMILY_MIXSWITCH = "mixswitch"
FAMILY_BATH_HEATER = "bath_heater"
FAMILY_CURTAIN = "curtain"
FAMILY_SCENE_SWITCH = "scene_switch"
FAMILY_OTHER = "other"

# MixPad 家族：主机 + 音乐 + 两代底壳（底壳回路走 category=灯，但归并后属于主机容器）。
_MIXPAD_CATEGORIES = frozenset({
    DeviceCategory.MIXPAD_GATEWAY,
    DeviceCategory.MUSIC_HOST,
    DeviceCategory.MIXPAD_POWER_BASE,
    DeviceCategory.MIXPAD_4WAY_BASE,
})

# MixSwitch 家族：超级开关 + Bach 面板。
_MIXSWITCH_CATEGORIES = frozenset({
    DeviceCategory.MIX_SWITCH,
    DeviceCategory.BACH_SWITCH,
})

# 浴霸家族：主机（520/456）+ 自带照明（501/428，parentId 指向主机）。
_BATH_HEATER_CATEGORIES = frozenset({
    DeviceCategory.BATH_HEATER,
    DeviceCategory.BATH_HEATER_LIGHT,
})

# 窗帘大类：Zigbee 开合帘（34）/ 卷帘（35）/ 梦幻帘（506/408）/ 旧映射窗帘（39）。
# 统一归为一个独立大类，便于配置分组、按类别归区域与展示。
_CURTAIN_CATEGORIES = frozenset({
    DeviceCategory.ZIGBEE_CURTAIN,
    DeviceCategory.ZIGBEE_ROLLING_SHUTTER,
    DeviceCategory.DREAM_CURTAIN,
    DeviceCategory.LEGACY_CURTAIN,
})

# 大类中文标签（配置分组 / 区域归类共用）。
FAMILY_LABELS: dict[str, str] = {
    FAMILY_MIXPAD: "MixPad 中控面板",
    FAMILY_MIXSWITCH: "MixSwitch 超级开关",
    FAMILY_BATH_HEATER: "智能浴霸",
    FAMILY_CURTAIN: "智能窗帘",
    FAMILY_SCENE_SWITCH: "无线场景开关",
    FAMILY_OTHER: "其他设备",
}

# 按类别归类时的区域名。
FAMILY_AREA_NAMES: dict[str, str] = {
    FAMILY_MIXPAD: "MixPad 中控面板",
    FAMILY_MIXSWITCH: "MixSwitch 面板",
    FAMILY_BATH_HEATER: "智能浴霸",
    FAMILY_CURTAIN: "智能窗帘",
    FAMILY_SCENE_SWITCH: "无线场景开关",
}


def device_family(device: Any) -> str:
    """判定设备所属大类：mixpad / mixswitch / other。"""
    if not isinstance(device, Mapping):
        return FAMILY_OTHER
    category = classify_device(dict(device))
    if category in _MIXPAD_CATEGORIES:
        return FAMILY_MIXPAD
    if category in _MIXSWITCH_CATEGORIES:
        return FAMILY_MIXSWITCH
    if category in _BATH_HEATER_CATEGORIES:
        return FAMILY_BATH_HEATER
    if category in _CURTAIN_CATEGORIES:
        return FAMILY_CURTAIN
    if category == DeviceCategory.WIRELESS_SCENE_SWITCH:
        return FAMILY_SCENE_SWITCH
    return FAMILY_OTHER


def display_model(device: Any) -> str | None:
    """给出可读型号标注；返回 None 表示沿用设备原始 model。

    仅对两类易混淆设备改写：MixPad 主机带上门户名（M2/Mini/X），MixSwitch
    面板改成"MixSwitch 超级开关"——云端 model 是一串哈希，对用户毫无意义。
    """
    if not isinstance(device, Mapping):
        return None
    category = classify_device(dict(device))
    if category == DeviceCategory.MIXPAD_GATEWAY:
        name = str(device.get("device_name") or "").strip()
        return f"MixPad 中控主机 · {name}" if name else "MixPad 中控主机"
    if category == DeviceCategory.MUSIC_HOST:
        return "MixPad 内置音乐"
    if category in (DeviceCategory.MIXPAD_POWER_BASE, DeviceCategory.MIXPAD_4WAY_BASE):
        return "MixPad 供电底壳"
    # MIX_SWITCH / BACH_SWITCH 不再返回硬编码泛化名（"MixSwitch 超级开关" /
    # "Bach 开关面板"）：让 resolve_model_display 走 PDI → 官方目录产品名，
    # 显示真实型号（如"精灵智能开关（触屏版）"）。目录未命中时由
    # _CATEGORY_MODEL_NAMES 按类别兜底。
    if category == DeviceCategory.BATH_HEATER:
        return "智能浴霸"
    if category == DeviceCategory.BATH_HEATER_LIGHT:
        return "浴霸自带照明"
    if category in _CURTAIN_CATEGORIES:
        if category == DeviceCategory.DREAM_CURTAIN:
            return "梦幻帘电机"
        if category == DeviceCategory.ZIGBEE_ROLLING_SHUTTER:
            return "卷帘电机"
        return "智能窗帘电机"
    if category == DeviceCategory.WIRELESS_SCENE_SWITCH:
        return "无线场景开关（电池版）"
    return None


# 云端 model 字段对大量设备是 32 位十六进制 pid 或纯数字串，
# 对用户毫无意义；此类值统一视为不透明型号。
_OPAQUE_MODEL = re.compile(r"^(?:[0-9a-f]{32}|\d+)$", re.IGNORECASE)

# 类别 → 可读型号名。当原始 model 是不可读的 pid/数字串、且没有硬件
# 产品名时按类别兜底。全部由 category 派生，不按房间或具体 deviceId 定制。
_CATEGORY_MODEL_NAMES: dict[DeviceCategory, str] = {
    DeviceCategory.SIMPLE_ZIGBEE_LIGHT: "Zigbee 智能灯",
    DeviceCategory.MONO_LIGHT: "智能单色灯",
    DeviceCategory.CCT_LIGHT_STRIP: "色温灯带",
    DeviceCategory.CCT_LIGHT: "0-10V 色温灯",
    DeviceCategory.DIMMABLE_LIGHT: "可调光灯",
    DeviceCategory.ZIGBEE_DIMMABLE_LIGHT: "0-10V 调光灯",
    DeviceCategory.DIM_COLOR_LIGHT: "调光调色灯",
    DeviceCategory.FAST_MOVE_DIM_COLOR_LIGHT: "调光调色灯",
    DeviceCategory.LEGACY_LIGHT: "智能灯",
    DeviceCategory.LIGHT_VIRTUAL_GROUP: "灯光分组",
    DeviceCategory.ZIGBEE_CURTAIN: "智能窗帘电机",
    DeviceCategory.ZIGBEE_ROLLING_SHUTTER: "卷帘电机",
    DeviceCategory.DREAM_CURTAIN: "梦幻帘电机",
    DeviceCategory.LEGACY_CURTAIN: "智能窗帘电机",
    DeviceCategory.MIX_SWITCH: "MixSwitch 超级开关",
    DeviceCategory.BACH_SWITCH: "Bach 开关面板",
    DeviceCategory.BATH_HEATER: "智能浴霸",
    DeviceCategory.BATH_HEATER_LIGHT: "浴霸自带照明",
    DeviceCategory.DOOR_LOCK: "智能门锁",
    DeviceCategory.WIFI_CAMERA: "智能摄像头",
    DeviceCategory.CLOTHES_HORSE: "智能晾衣机",
    DeviceCategory.MOTION_SENSOR: "人体感应器",
    DeviceCategory.SMOKE_SENSOR: "烟雾传感器",
    DeviceCategory.EMERGENCY_BUTTON: "紧急按钮",
    DeviceCategory.WATER_LEAK_SENSOR: "水浸传感器",
    DeviceCategory.GAS_SENSOR: "燃气传感器",
    DeviceCategory.DOOR_WINDOW_SENSOR: "门窗传感器",
    DeviceCategory.TEMP_HUMIDITY_SENSOR: "温湿度传感器",
    DeviceCategory.SMART_REMOTE: "智能遥控器",
    DeviceCategory.WIRELESS_SCENE_SWITCH: "无线场景开关",
    DeviceCategory.VENTILATION_SYSTEM: "新风系统",
    DeviceCategory.FLOOR_HEATING: "智能地暖",
    DeviceCategory.LEGACY_FLOOR_HEATING: "智能地暖",
    DeviceCategory.FAN_COIL_AC: "风机盘管空调",
    DeviceCategory.MIXPAD_GATEWAY: "MixPad 中控主机",
    DeviceCategory.MUSIC_HOST: "MixPad 内置音乐",
    DeviceCategory.MIXPAD_POWER_BASE: "MixPad 供电底壳",
    DeviceCategory.MIXPAD_4WAY_BASE: "MixPad 四路底壳",
    DeviceCategory.OTHER: "Orvibo 智能设备",
}

# appliances.type → 可读产品名（灯类常见）。
_APPLIANCE_MODEL_NAMES: dict[str, str] = {
    "LEDstrips": "LED 灯带",
    "Spotlight": "射灯",
    "CeilingLight": "吸顶灯",
    "Downlight": "筒灯",
}

# 云端 PhysicalDevInfo.pruductName 偶发只写品类而非真实产品名（真机：
# type=503 的射灯/灯带/磁吸模块统一写"色温灯"）。这些值不能进入 pid 索引，
# 也不能覆盖官方目录里的具体产品名。占位值与类别兜底名一并视为泛化名。
_GENERIC_PRODUCT_NAME_VALUES = frozenset(
    {"色温灯", "智能灯", "灯", "灯带", "none", "null", "notset", "unknown", "-"}
) | frozenset(name.lower() for name in _CATEGORY_MODEL_NAMES.values())


def _is_generic_product_name(name: Any) -> bool:
    """是否为占位/泛化品类名（不是可信的产品身份名）。"""
    text = str(name or "").strip().lower()
    return not text or text in _GENERIC_PRODUCT_NAME_VALUES


def _as_mapping(value: Any) -> Mapping:
    return value if isinstance(value, Mapping) else {}


def build_product_name_index(devices: Any) -> dict[str, str]:
    """按 pid(model) 聚合云端 PDI 产品名，供同型号不同协议通道的灯共用显示名。

    真机证据：同一物理型号（相同 pid）在云端 readtable 里会登记成两条
    独立记录——type=38 走裸 value1/2/3、properties 为空；type=503 带完整
    PhysicalDevInfo，其 pruductName="色温灯"。原逻辑按 deviceType 分类后显示
    成"调光调色灯"和"色温灯带"两种名字，用户误以为是两个型号。

    这里用带 PDI 的那条记录的产品名作为该 pid 的统一显示名，供缺属性的
    通道复用。只影响展示，不改 classify_device / category / 控制协议。
    仅收录 opaque model（32 位 pid / 纯数字），无 PDI 证据则不臆造。
    """
    index: dict[str, str] = {}
    if not isinstance(devices, (list, tuple)):
        return index
    for device in devices:
        if not isinstance(device, Mapping):
            continue
        pid = str(device.get("model") or "").strip()
        if not pid or not _OPAQUE_MODEL.fullmatch(pid):
            continue
        props = _as_mapping(device.get("properties") or device.get("properties_merged"))
        pdi = _as_mapping(props.get("PhysicalDevInfo"))
        name = str(pdi.get("pruductName") or pdi.get("productName") or "").strip()
        # 云端 PDI 偶发占位值（notSet/null/none/unknown）或泛化品类词
        # （真机 type=503 的"色温灯"）都不能当产品名：同样会经 pid 索引
        # 污染同型号其它设备，压掉官方目录里的真实产品名。
        if _is_generic_product_name(name):
            name = ""
        if name and pid not in index:
            index[pid] = name
    return index


# 内置部件类：这些 device 是主控的一部分（音乐/底壳/浴霸照明），
# 不能用其 model（往往与主控相同）套上整机目录名，否则会出现一堆同名整机。
_SUB_COMPONENT_CATEGORIES = frozenset({
    DeviceCategory.MUSIC_HOST,
    DeviceCategory.MIXPAD_POWER_BASE,
    DeviceCategory.MIXPAD_4WAY_BASE,
    DeviceCategory.BATH_HEATER_LIGHT,
})

# 面板/网关的继电器回路类别：type=1 / type=501。当它们带 parent 时是
# 主控的一路，同样不能套整机目录名（目录里该 model 登记的是整台开关）。
_CHANNEL_CATEGORIES = frozenset({
    DeviceCategory.SIMPLE_ZIGBEE_LIGHT,
    DeviceCategory.MONO_LIGHT,
})


def _is_sub_component(device: Mapping[str, Any], category: DeviceCategory) -> bool:
    """是否为内置部件或面板回路（应沿用类别标注，不套整机产品名）。"""
    if category in _SUB_COMPONENT_CATEGORIES:
        return True
    if category in _CHANNEL_CATEGORIES:
        parent = str(
            device.get("parent_uid")
            or device.get("parentId")
            or device.get("parent_id")
            or ""
        ).strip()
        if parent and parent != str(device.get("device_id") or "").strip():
            return True
    return False


# 显示层归并：官方目录把同一款物理三开硬件（内部型号 T40W3Z）登记成多个 pid，
# 且 names[0] 不一致——有的写"超级智能开关（三开）"，有的写"智能开关（三开）"。
# 这些 pid 控制协议完全相同，只是云端分配的产品 id 不同，
# 不该在 HA 里显示成两个型号。这里按"目录条目的 internal_models 含 T40W3Z
# 且规范名属于 MixSwitch 家族"统一显示为带"超级"的规范名。
#
# 只用目录元数据判定，不硬编码具体 pid / 房间 / deviceId：换账号同样成立。
# 关键约束：必须同时满足 MixSwitch 家族 + T40W3Z，避免误伤目录里同样挂
# T40W3Z 但属于其它产品线的条目（如"经典系列智能开关 C1（三开）"）。
_CANONICAL_MIXSWITCH_3GANG = "MixSwitch 超级智能开关（三开）"
_MIXSWITCH_NAME_PREFIX = "MixSwitch"
_T40W3Z_TOKEN = "T40W3Z"


def _canonical_catalog_name(known: KnownDeviceModel) -> str:
    """返回目录产品名；T40W3Z 的 MixSwitch 三开统一为规范名。"""
    name = str(known.display_name or "").strip()
    if not name.startswith(_MIXSWITCH_NAME_PREFIX):
        return name
    for internal in known.internal_models:
        # internal_models 可能是 "T40W3Z/T40W3ZG/T40W3ZW" 这类斜杠串，
        # 按分隔符拆开逐一比对，避免 T40W3ZG 被误判为 T40W3Z。
        for token in re.split(r"[/、,，\s]+", str(internal).strip()):
            if token.upper() == _T40W3Z_TOKEN:
                return _CANONICAL_MIXSWITCH_3GANG
    return name


def resolve_model_display(
    device: Any, product_name_index: Mapping[str, str] | None = None
) -> str:
    """给出对用户可读、稳定的设备型号名。

    优先级（全部基于属性结构/类别，不按房间或 deviceId 定制）：
    1. display_model 的特殊大类标注（MixPad/浴霸/窗帘/场景开关…）；
    2. PhysicalDevInfo.pruductName（云端拼写）或 productName（真实产品名），
       仅当它不是占位值/泛化品类词（如"色温灯"）时采用；
    3. 官方目录产品名（identify_known_device）——整机与独立设备用目录登记
       的真实产品名，优先于任何同 pid 回填名；内置部件与面板回路除外
       （它们与主控共用 model，套整机名会产生一堆同名设备）；
    4. 同 pid 的具体 PDI 产品名（product_name_index / 回填字段，解决双通道异名）；
    5. appliances.type（灯类产品的英文枚举，转成中文）；
    6. 原始 model——仅当它不是 32 位 pid 哈希/纯数字串时才采用；
    7. 按 category 的可读型号名兜底。

    ``product_name_index`` 由 build_product_name_index(devices) 生成；缺省时
    行为与旧版一致，不影响单设备调用方。
    """
    if not isinstance(device, Mapping):
        return "Orvibo 智能设备"

    category = classify_device(dict(device))
    is_sub = _is_sub_component(device, category)

    special = display_model(device)
    if special:
        return special

    props = _as_mapping(device.get("properties") or device.get("properties_merged"))
    pdi = _as_mapping(props.get("PhysicalDevInfo"))
    product_name = str(pdi.get("pruductName") or pdi.get("productName") or "").strip()
    if product_name and not _is_generic_product_name(product_name):
        return product_name

    raw_model = str(device.get("model") or "").strip()

    # 官方目录产品名：整机/独立设备优先用目录登记的真实产品名，压过同 pid
    # 回填的泛化名（真机 f731/13da/9ff5 等 PDI 写"色温灯"）。部件与回路共用
    # 主控 model，跳过，避免把继电器回路标成整台开关。
    if not is_sub:
        known = identify_known_device(device)
        if known is not None:
            name = _canonical_catalog_name(known)
            if name and not _is_generic_product_name(name):
                return name

    # 同 pid 不同协议通道：用有 PDI 记录的具体产品名统一显示（仅展示层）。
    # 显式索引/回填字段是调用方给出的"同型号统一名"证据，但目录名优先。
    # 两条路径：显式索引（resolve_hubs 注入）或设备字典上已回填的字段
    # （device_inventory 回填，供诊断/导出等单设备调用方共享同一显示名）。
    if product_name_index and raw_model:
        unified = product_name_index.get(raw_model)
        if unified and not _is_generic_product_name(unified):
            return unified
    backfilled = str(device.get("product_name_display") or "").strip()
    if backfilled and not _is_generic_product_name(backfilled):
        return backfilled

    appliance = _as_mapping(props.get("appliances"))
    appliance_type = str(appliance.get("type") or "").strip()
    # 云端对未设置品类的设备会下发 appliances.type="notSet" 这类占位值。
    # 旧逻辑直接把它当产品名返回，触屏面板回路（type=501）在诊断里就显示
    # "notSet"。占位值/泛化品类词与 PDI、目录名走同一套过滤，缺证据时
    # 继续下落到类别兜底名，不臆造型号。
    if appliance_type and not _is_generic_product_name(appliance_type):
        return _APPLIANCE_MODEL_NAMES.get(appliance_type, appliance_type)

    # 部件/回路与主控共用 model（如触屏面板 pid），原始串对用户无意义；
    # 面板主控（MixSwitch/Bach）的 model 同样是 pid 串，也不暴露原始值。
    # 这些设备一律按类别兜底名显示。
    skip_raw = is_sub or category in (DeviceCategory.MIX_SWITCH, DeviceCategory.BACH_SWITCH)
    if raw_model and not _OPAQUE_MODEL.fullmatch(raw_model) and not skip_raw:
        return raw_model

    return _CATEGORY_MODEL_NAMES.get(category, "Orvibo 智能设备")


def _mixpad_sys_version(device: Mapping[str, Any]) -> str | None:
    """从 MixPad 的 deviceSetting ``mixpadVersion`` JSON 中取 sysVersion。

    真机证据：type=114/128 的 MixPad 主控没有 PhysicalDevInfo.firmwareVersion，
    顶层 version 也为空；系统版本藏在 deviceSetting 的 mixpadVersion 里，形如
    ``{"sysVersion":"5.18.4.301","osVersion":"5.18.4.301",...}``。用户 App 里
    看到的"系统版本"正是 sysVersion，用它取代占位 1.0。

    mixpadVersion 可能在 state.settings（运行时）或 attributes.device_settings
    （诊断导出）两种位置，均兼容。解析失败返回 None，不抛异常。
    """
    settings = _as_mapping(device.get("settings"))
    if not settings:
        settings = _as_mapping(
            _as_mapping(device.get("attributes")).get("device_settings")
        )
    raw = settings.get("mixpadVersion")
    if not raw:
        return None
    try:
        payload = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return None
    if not isinstance(payload, Mapping):
        return None
    # sysVersion 是 App 可见版本；osVersion 作等价回退（绝大多数固件两者相同）。
    for key in ("sysVersion", "osVersion"):
        text = str(payload.get(key) or "").strip()
        if text and text.lower() not in ("none", "null", "0", "0.0.0"):
            return text
    return None


def resolve_firmware_version(device: Any) -> str | None:
    """给出可读的固件版本；无证据时返回 None（绝不用占位 1.0 冒充）。

    优先级：PhysicalDevInfo.firmwareVersion → 云端 version 字段 →
    MixPad deviceSetting.mixpadVersion 的 sysVersion。过滤无效值。
    """
    if not isinstance(device, Mapping):
        return None
    props = _as_mapping(device.get("properties") or device.get("properties_merged"))
    pdi = _as_mapping(props.get("PhysicalDevInfo"))
    for candidate in (pdi.get("firmwareVersion"), device.get("version")):
        text = str(candidate or "").strip()
        if text and text.lower() not in ("none", "null", "0", "0.0.0"):
            return text
    return _mixpad_sys_version(device)


def family_area_name(family: str) -> str | None:
    """按类别归类时使用的 HA 区域名；其他大类返回 None（仍按房间）。"""
    return FAMILY_AREA_NAMES.get(family)


__all__ = [
    "FAMILY_MIXPAD",
    "FAMILY_MIXSWITCH",
    "FAMILY_BATH_HEATER",
    "FAMILY_CURTAIN",
    "FAMILY_SCENE_SWITCH",
    "FAMILY_OTHER",
    "FAMILY_LABELS",
    "FAMILY_AREA_NAMES",
    "device_family",
    "display_model",
    "resolve_model_display",
    "resolve_firmware_version",
    "family_area_name",
]

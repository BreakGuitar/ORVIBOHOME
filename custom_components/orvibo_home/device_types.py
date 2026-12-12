"""Orvibo 设备分类 taxonomy (HA 集成版)。

按 deviceTypeId + subType 列表定义设备分类。classify_device 接受
https_client.parse_device_status_list 输出的 device dict（含 device_type_raw /
class_id / sub_device_type / ui_model 等字段），返回 DeviceCategory 枚举值；
未识别返回 UNKNOWN。
"""
from __future__ import annotations
from dataclasses import dataclass
from enum import Enum
from typing import Any, Dict, Mapping, Optional, Tuple

from .known_device_models import identify_known_device


class DeviceCategory(Enum):
    UNKNOWN = "unknown"
    SIMPLE_ZIGBEE_LIGHT = "simple_zigbee_light"        # deviceTypeId=1
    ZIGBEE_CURTAIN = "zigbee_curtain"                  # deviceTypeId=34
    ZIGBEE_ROLLING_SHUTTER = "zigbee_rolling_shutter"   # deviceTypeId=35
    FAN_COIL_AC = "fan_coil_ac"                        # deviceTypeId=36
    MIXPAD_GATEWAY = "mixpad_gateway"                  # deviceTypeId=114
    MUSIC_HOST = "music_host"                          # deviceTypeId=128
    MIX_SWITCH = "mix_switch"                          # deviceTypeId=135/136/137/143
    MONO_LIGHT = "mono_light"                          # deviceTypeId=501
    CCT_LIGHT_STRIP = "cct_light_strip"                # deviceTypeId=503
    BACH_SWITCH = "bach_switch"                        # deviceTypeId=518
    DOOR_LOCK = "door_lock"                            # deviceTypeId=522, classId=463
    WIFI_CAMERA = "wifi_camera"                        # deviceTypeId=14
    LIGHT_VIRTUAL_GROUP = "light_virtual_group"        # deviceTypeId=10086
    DIM_COLOR_LIGHT = "dim_color_light"                # deviceTypeId=38
    LEGACY_LIGHT = "legacy_light"                      # deviceTypeId=102
    LEGACY_CURTAIN = "legacy_curtain"                  # deviceTypeId=52（旧映射，保留兼容）
    CLOTHES_HORSE = "clothes_horse"                    # deviceTypeId=52，智能电动晾衣机
    MOTION_SENSOR = "motion_sensor"                    # deviceTypeId=26
    SMOKE_SENSOR = "smoke_sensor"                      # deviceTypeId=27
    EMERGENCY_BUTTON = "emergency_button"              # deviceTypeId=56
    WATER_LEAK_SENSOR = "water_leak_sensor"            # deviceTypeId=54，水浸探测器
    GAS_SENSOR = "gas_sensor"                          # deviceTypeId=25，可燃气体探测器
    SMART_REMOTE = "smart_remote"                      # deviceTypeId=150
    WIRELESS_SCENE_SWITCH = "wireless_scene_switch"    # deviceTypeId=132，电池版无线场景开关（MixSwitch T40S6Z）
    MIXPAD_4WAY_BASE = "mixpad_4way_base"              # deviceTypeId=511
    MIXPAD_POWER_BASE = "mixpad_power_base"            # deviceTypeId=300, subType=413，MixPad 四路供电底壳（容器）
    BATH_HEATER = "bath_heater"                        # deviceTypeId=520, subType=456，智能浴霸（thermostat 属性）
    BATH_HEATER_LIGHT = "bath_heater_light"            # deviceTypeId=501, subType=428，浴霸自带照明（挂 iparentId）
    DIMMABLE_LIGHT = "dimmable_light"                  # deviceTypeId=502，可调光灯（仅亮度，无色温）
    ZIGBEE_DIMMABLE_LIGHT = "zigbee_dimmable_light"    # deviceTypeId=0, subDeviceType=-2，0-10v调光灯
    CCT_LIGHT = "cct_light"                            # statusType=503 subDeviceType=461，0-10v色温灯
    TEMP_HUMIDITY_SENSOR = "temp_humidity_sensor"      # deviceTypeId=300 subType=491，温湿度传感器
    DOOR_WINDOW_SENSOR = "door_window_sensor"          # deviceTypeId=46，门窗传感器
    FAST_MOVE_DIM_COLOR_LIGHT = "fast_move_dim_color_light"  # statusType=2, subDeviceType=6，fast move to level调光调色灯
    VENTILATION_SYSTEM = "ventilation_system"                # deviceType=516, classId=1114，新风系统
    FLOOR_HEATING = "floor_heating"                          # deviceType=300, subType=481
    LEGACY_FLOOR_HEATING = "legacy_floor_heating"            # deviceType=112, orb_floorheat
    DREAM_CURTAIN = "dream_curtain"                          # deviceType=506, subType=408
    OTHER = "other"


@dataclass(frozen=True)
class CategoryInfo:
    category: DeviceCategory
    label: str
    description: str
    capabilities: Tuple[str, ...]
    is_container: bool = False


@dataclass(frozen=True)
class DeviceProfile:
    """Resolved capability and hardware-verification metadata."""

    category: DeviceCategory
    info: CategoryInfo
    hardware_verified: bool
    registration_only: bool


_CATEGORY_INFO: Dict[DeviceCategory, CategoryInfo] = {
    DeviceCategory.SIMPLE_ZIGBEE_LIGHT: CategoryInfo(
        category=DeviceCategory.SIMPLE_ZIGBEE_LIGHT,
        label="简易 Zigbee 灯",
        description="deviceTypeId=1, subType=-2/1/13（筒灯/吊灯/灯带），仅开关",
        capabilities=("onoff",),
    ),
    DeviceCategory.ZIGBEE_CURTAIN: CategoryInfo(
        category=DeviceCategory.ZIGBEE_CURTAIN,
        label="Zigbee 开合窗帘",
        description="deviceTypeId=34, subType=-2，开度 0~100%",
        capabilities=("position",),
    ),
    DeviceCategory.ZIGBEE_ROLLING_SHUTTER: CategoryInfo(
        category=DeviceCategory.ZIGBEE_ROLLING_SHUTTER,
        label="Zigbee 卷帘",
        description="deviceTypeId=35，卷帘控制，同开合窗帘协议",
        capabilities=("position",),
    ),
    DeviceCategory.FAN_COIL_AC: CategoryInfo(
        category=DeviceCategory.FAN_COIL_AC,
        label="风机盘管空调面板",
        description="deviceTypeId=36，开关/温度/模式/风速",
        capabilities=("onoff", "temperature", "mode", "fan_speed"),
    ),
    DeviceCategory.MIXPAD_GATEWAY: CategoryInfo(
        category=DeviceCategory.MIXPAD_GATEWAY,
        label="MixPad 中控网关",
        description="deviceTypeId=114，Zigbee 中枢 + 背景音乐",
        capabilities=("gateway", "music"),
        is_container=True,
    ),
    DeviceCategory.MUSIC_HOST: CategoryInfo(
        category=DeviceCategory.MUSIC_HOST,
        label="独立背景音乐主机",
        description="deviceTypeId=128，播放/音量/切歌",
        capabilities=("music_play", "volume", "skip"),
    ),
    DeviceCategory.MIX_SWITCH: CategoryInfo(
        category=DeviceCategory.MIX_SWITCH,
        label="MixSwitch 超级开关",
        description="deviceTypeId=135/136/137/143，1/2/3/4 路，ui=MIXSWITCH",
        capabilities=("multi_channel_switch",),
        is_container=True,
    ),
    DeviceCategory.MONO_LIGHT: CategoryInfo(
        category=DeviceCategory.MONO_LIGHT,
        label="单色灯具",
        description="deviceTypeId=501, subType=426/429 (lightStd)，仅开关",
        capabilities=("onoff",),
    ),
    DeviceCategory.CCT_LIGHT_STRIP: CategoryInfo(
        category=DeviceCategory.CCT_LIGHT_STRIP,
        label="色温灯带",
        description="deviceTypeId=503, subType=436 (colorTempLightStd)，亮度 2700-6500K 色温",
        capabilities=("onoff", "brightness", "color_temp"),
    ),
    DeviceCategory.BACH_SWITCH: CategoryInfo(
        category=DeviceCategory.BACH_SWITCH,
        label="Bach 传统开关",
        description="deviceTypeId=518, subType=424 (8路)/1107 (4路)",
        capabilities=("multi_channel_switch",),
        is_container=True,
    ),
    DeviceCategory.DOOR_LOCK: CategoryInfo(
        category=DeviceCategory.DOOR_LOCK,
        label="智能门锁",
        description="deviceTypeId=522, classId=463，锁状态/门状态/电量",
        capabilities=("lock", "door_state", "battery"),
    ),
    DeviceCategory.WIFI_CAMERA: CategoryInfo(
        category=DeviceCategory.WIFI_CAMERA,
        label="WiFi 摄像机",
        description="deviceTypeId=14",
        capabilities=("camera",),
    ),
    DeviceCategory.LIGHT_VIRTUAL_GROUP: CategoryInfo(
        category=DeviceCategory.LIGHT_VIRTUAL_GROUP,
        label="灯光虚拟分组",
        description="deviceTypeId=10086",
        capabilities=("group_onoff",),
    ),
    DeviceCategory.DIM_COLOR_LIGHT: CategoryInfo(
        category=DeviceCategory.DIM_COLOR_LIGHT,
        label="调光调色灯",
        description="deviceTypeId=38（兼容字段），亮度+色温",
        capabilities=("onoff", "brightness", "color_temp"),
    ),
    DeviceCategory.LEGACY_LIGHT: CategoryInfo(
        category=DeviceCategory.LEGACY_LIGHT,
        label="单色普通灯",
        description="deviceTypeId=102（兼容字段），仅开关",
        capabilities=("onoff",),
    ),
    DeviceCategory.LEGACY_CURTAIN: CategoryInfo(
        category=DeviceCategory.LEGACY_CURTAIN,
        label="普通窗帘",
        description="deviceTypeId=52（兼容字段）",
        capabilities=("position",),
    ),
    DeviceCategory.CLOTHES_HORSE: CategoryInfo(
        category=DeviceCategory.CLOTHES_HORSE,
        label="智能晾衣机",
        description="deviceTypeId=52，电动晾衣机（照明/消毒/风干/热干/升降）",
        capabilities=("lighting", "sterilizing", "wind_drying", "heat_drying", "motor", "main_switch"),
    ),
    DeviceCategory.MOTION_SENSOR: CategoryInfo(
        category=DeviceCategory.MOTION_SENSOR,
        label="人体传感器",
        description="deviceTypeId=26，检测人体移动",
        capabilities=("motion_detection",),
    ),
    DeviceCategory.SMOKE_SENSOR: CategoryInfo(
        category=DeviceCategory.SMOKE_SENSOR,
        label="烟雾传感器",
        description="deviceTypeId=27，检测烟雾浓度",
        capabilities=("smoke_detection",),
    ),
    DeviceCategory.EMERGENCY_BUTTON: CategoryInfo(
        category=DeviceCategory.EMERGENCY_BUTTON,
        label="紧急按钮",
        description="deviceTypeId=56，紧急报警按钮",
        capabilities=("emergency_alarm",),
    ),
    DeviceCategory.WATER_LEAK_SENSOR: CategoryInfo(
        category=DeviceCategory.WATER_LEAK_SENSOR,
        label="水浸探测器",
        description="deviceTypeId=54，水浸传感器",
        capabilities=("water_leak_detection",),
    ),
    DeviceCategory.GAS_SENSOR: CategoryInfo(
        category=DeviceCategory.GAS_SENSOR,
        label="可燃气体探测器",
        description="deviceTypeId=25，检测可燃气体浓度",
        capabilities=("gas_detection",),
    ),
    DeviceCategory.SMART_REMOTE: CategoryInfo(
        category=DeviceCategory.SMART_REMOTE,
        label="智能遥控器",
        description="deviceTypeId=150，红外遥控设备",
        capabilities=("ir_control",),
    ),
    DeviceCategory.WIRELESS_SCENE_SWITCH: CategoryInfo(
        category=DeviceCategory.WIRELESS_SCENE_SWITCH,
        label="无线场景开关",
        description=(
            "deviceTypeId=132（如 MixSwitch 超级智能开关电池版 T40S6Z），"
            "无本机负载、靠 remoteBind 按键绑定控制其它设备；只读展示按键与绑定关系"
        ),
        capabilities=("scene_binding",),
    ),
    DeviceCategory.MIXPAD_4WAY_BASE: CategoryInfo(
        category=DeviceCategory.MIXPAD_4WAY_BASE,
        label="MixPad 四路底壳(legacy)",
        description="deviceTypeId=511 且 subType!=413，二代 MixPad 扩展底壳的旧分类",
        capabilities=("multi_channel_switch",),
        is_container=True,
    ),
    DeviceCategory.MIXPAD_POWER_BASE: CategoryInfo(
        category=DeviceCategory.MIXPAD_POWER_BASE,
        label="MixPad 供电底壳",
        description="deviceTypeId=300/511, subType=413，MixPad 四路供电模块底壳（仅作父容器，不产生实体）",
        capabilities=(),
        is_container=True,
    ),
    DeviceCategory.BATH_HEATER: CategoryInfo(
        category=DeviceCategory.BATH_HEATER,
        label="智能浴霸",
        description="deviceTypeId=520, subType=456，thermostat 属性（targetTemp/runMode）+ 自带照明子设备",
        capabilities=("onoff", "target_temperature", "run_mode", "lighting"),
        is_container=True,
    ),
    DeviceCategory.BATH_HEATER_LIGHT: CategoryInfo(
        category=DeviceCategory.BATH_HEATER_LIGHT,
        label="浴霸照明灯",
        description="deviceTypeId=501, subType=428，parentId 指向浴霸主机的自带照明",
        capabilities=("onoff",),
    ),
    DeviceCategory.DIMMABLE_LIGHT: CategoryInfo(
        category=DeviceCategory.DIMMABLE_LIGHT,
        label="可调光灯",
        description="deviceTypeId=502, subType=431，可调亮度，无色温",
        capabilities=("onoff", "brightness"),
    ),
    DeviceCategory.ZIGBEE_DIMMABLE_LIGHT: CategoryInfo(
        category=DeviceCategory.ZIGBEE_DIMMABLE_LIGHT,
        label="0-10v调光灯",
        description="deviceTypeId=0, subDeviceType=-2，可调亮度，value1/value2格式",
        capabilities=("onoff", "brightness"),
    ),
    DeviceCategory.TEMP_HUMIDITY_SENSOR: CategoryInfo(
        category=DeviceCategory.TEMP_HUMIDITY_SENSOR,
        label="温湿度传感器",
        description="deviceTypeId=300 subType=491，温度/湿度/电量",
        capabilities=("temperature", "humidity", "battery"),
    ),
    DeviceCategory.DOOR_WINDOW_SENSOR: CategoryInfo(
        category=DeviceCategory.DOOR_WINDOW_SENSOR,
        label="门窗传感器",
        description="deviceTypeId=46，门磁状态/电量",
        capabilities=("door_state", "battery"),
    ),
    DeviceCategory.FAST_MOVE_DIM_COLOR_LIGHT: CategoryInfo(
        category=DeviceCategory.FAST_MOVE_DIM_COLOR_LIGHT,
        label="Fast Move调光调色灯",
        description="statusType=2, subDeviceType=6，fast move to level协议，亮度+色温",
        capabilities=("onoff", "brightness", "color_temp"),
    ),
    DeviceCategory.VENTILATION_SYSTEM: CategoryInfo(
        category=DeviceCategory.VENTILATION_SYSTEM,
        label="新风系统",
        description="deviceType=516, classId=1114，新风系统（停/慢/快三档）",
        capabilities=("onoff", "fan_speed", "preset_mode"),
    ),
    DeviceCategory.FLOOR_HEATING: CategoryInfo(
        category=DeviceCategory.FLOOR_HEATING,
        label="地暖控制器",
        description="deviceType=300, subType=481, MixPadFloorHeat",
        capabilities=("onoff", "target_temperature", "temperature", "humidity"),
    ),
    DeviceCategory.LEGACY_FLOOR_HEATING: CategoryInfo(
        category=DeviceCategory.LEGACY_FLOOR_HEATING,
        label="地暖控制面板",
        description="deviceType=112, subType=-2, ui.model=orb_floorheat",
        capabilities=("onoff", "target_temperature", "temperature"),
    ),
    DeviceCategory.DREAM_CURTAIN: CategoryInfo(
        category=DeviceCategory.DREAM_CURTAIN,
        label="梦幻帘",
        description="deviceType=506, subType=408, 开合位置与叶片角度",
        capabilities=("position", "stop", "angle"),
    ),
    DeviceCategory.OTHER: CategoryInfo(
        category=DeviceCategory.OTHER,
        label="其他设备",
        description="已识别 deviceType 但未在用户 taxonomy 中",
        capabilities=(),
    ),
    DeviceCategory.UNKNOWN: CategoryInfo(
        category=DeviceCategory.UNKNOWN,
        label="未识别设备",
        description="无法匹配任何已知 deviceType / subType / ui.model",
        capabilities=(),
    ),
}


def get_category_info(category: DeviceCategory) -> CategoryInfo:
    return _CATEGORY_INFO.get(category, _CATEGORY_INFO[DeviceCategory.UNKNOWN])


@dataclass(frozen=True)
class DeviceRule:
    """唯一的设备识别规则：deviceType → 类别 + 可选 subType 细分 + HA 平台。

    新增设备只需在此表登记一行；const.py / protocol.py / https_client.py /
    capabilities.py 全部从这里派生，不再各写一份白名单。
    """

    category: DeviceCategory
    platforms: frozenset[str] = frozenset()
    sub_types: frozenset[int] | None = None
    sub_overrides: Mapping[int, DeviceCategory] | None = None


_P_LIGHT = "light"
_P_SWITCH = "switch"
_P_COVER = "cover"
_P_CLIMATE = "climate"
_P_FAN = "fan"
_P_SENSOR = "sensor"
_P_BINARY = "binary_sensor"
_P_CAMERA = "camera"
_P_SELECT = "select"
_P_NUMBER = "number"
_P_EVENT = "event"
_P_BUTTON = "button"

# 单一事实来源：deviceTypeId → 识别规则
DEVICE_PROFILES: Dict[int, DeviceRule] = {
    0: DeviceRule(DeviceCategory.ZIGBEE_DIMMABLE_LIGHT, frozenset({_P_LIGHT})),
    1: DeviceRule(DeviceCategory.SIMPLE_ZIGBEE_LIGHT, frozenset({_P_LIGHT})),
    14: DeviceRule(DeviceCategory.WIFI_CAMERA),
    22: DeviceRule(DeviceCategory.TEMP_HUMIDITY_SENSOR, frozenset({_P_SENSOR})),
    23: DeviceRule(DeviceCategory.TEMP_HUMIDITY_SENSOR, frozenset({_P_SENSOR})),
    25: DeviceRule(DeviceCategory.GAS_SENSOR, frozenset({_P_SENSOR, _P_BINARY})),
    26: DeviceRule(DeviceCategory.MOTION_SENSOR, frozenset({_P_SENSOR, _P_BINARY})),
    27: DeviceRule(DeviceCategory.SMOKE_SENSOR, frozenset({_P_SENSOR, _P_BINARY})),
    29: DeviceRule(DeviceCategory.OTHER),   # 智能插座 S30c：已登记，协议待验证
    30: DeviceRule(DeviceCategory.OTHER),   # 小方智能遥控器
    33: DeviceRule(DeviceCategory.OTHER),   # 红外遥控设备
    34: DeviceRule(DeviceCategory.ZIGBEE_CURTAIN, frozenset({_P_COVER})),
    35: DeviceRule(DeviceCategory.ZIGBEE_ROLLING_SHUTTER, frozenset({_P_COVER})),
    36: DeviceRule(DeviceCategory.FAN_COIL_AC, frozenset({_P_CLIMATE})),
    38: DeviceRule(DeviceCategory.DIM_COLOR_LIGHT, frozenset({_P_LIGHT})),
    39: DeviceRule(DeviceCategory.LEGACY_CURTAIN, frozenset({_P_COVER})),  # 多功能控制盒/卷闸门
    43: DeviceRule(DeviceCategory.SIMPLE_ZIGBEE_LIGHT, frozenset({_P_SWITCH})),  # COCO智能插线板
    45: DeviceRule(DeviceCategory.MIXPAD_GATEWAY),
    46: DeviceRule(DeviceCategory.DOOR_WINDOW_SENSOR, frozenset({_P_SENSOR, _P_BINARY})),
    52: DeviceRule(DeviceCategory.CLOTHES_HORSE, frozenset({_P_LIGHT, _P_SWITCH, _P_COVER, _P_SENSOR})),
    54: DeviceRule(DeviceCategory.WATER_LEAK_SENSOR, frozenset({_P_SENSOR, _P_BINARY})),
    56: DeviceRule(DeviceCategory.EMERGENCY_BUTTON, frozenset({_P_SENSOR, _P_BINARY})),
    58: DeviceRule(DeviceCategory.OTHER),   # MixPad 精灵内置红外
    81: DeviceRule(DeviceCategory.FAN_COIL_AC, frozenset({_P_CLIMATE})),
    102: DeviceRule(DeviceCategory.LEGACY_LIGHT, frozenset({_P_LIGHT})),
    107: DeviceRule(DeviceCategory.DOOR_LOCK, frozenset({_P_SENSOR, _P_BINARY, _P_CAMERA})),
    112: DeviceRule(DeviceCategory.LEGACY_FLOOR_HEATING, frozenset({_P_CLIMATE}), sub_types=frozenset({-2})),
    114: DeviceRule(DeviceCategory.MIXPAD_GATEWAY),
    128: DeviceRule(DeviceCategory.MUSIC_HOST),
    135: DeviceRule(DeviceCategory.MIX_SWITCH, frozenset({_P_SWITCH})),
    136: DeviceRule(DeviceCategory.MIX_SWITCH, frozenset({_P_SWITCH})),
    137: DeviceRule(DeviceCategory.MIX_SWITCH, frozenset({_P_SWITCH})),
    143: DeviceRule(DeviceCategory.MIX_SWITCH, frozenset({_P_SWITCH})),
    150: DeviceRule(DeviceCategory.SMART_REMOTE),
    152: DeviceRule(DeviceCategory.OTHER),   # MixSense S360
    # 电池版无线场景开关（按键绑定型）：只读sensor + 按键事件实体
    132: DeviceRule(DeviceCategory.WIRELESS_SCENE_SWITCH, frozenset({_P_SENSOR, _P_EVENT, _P_BUTTON})),
    500: DeviceRule(DeviceCategory.MONO_LIGHT, frozenset({_P_LIGHT})),  # MixSwitch 灯通道
    501: DeviceRule(
        DeviceCategory.MONO_LIGHT,
        frozenset({_P_LIGHT}),
        sub_types=frozenset({426, 428, 429}),
        # 真机：501/428 且 parentId 指向 520/456 浴霸主机时为浴霸自带照明。
        # 用 sub_overrides 细分；若 501/428 没有浴霸父设备，回落仍是 MONO_LIGHT，
        # 归并层会按 parentId 再判定一次，避免误伤独立灯具。
        sub_overrides={428: DeviceCategory.BATH_HEATER_LIGHT},
    ),
    502: DeviceRule(DeviceCategory.DIMMABLE_LIGHT, frozenset({_P_LIGHT}), sub_types=frozenset({431})),
    503: DeviceRule(
        DeviceCategory.CCT_LIGHT_STRIP,
        frozenset({_P_LIGHT}),
        sub_types=frozenset({432, 435, 436, 461}),
        sub_overrides={461: DeviceCategory.CCT_LIGHT},
    ),
    506: DeviceRule(DeviceCategory.DREAM_CURTAIN, frozenset({_P_COVER}), sub_types=frozenset({408})),
    511: DeviceRule(DeviceCategory.MIXPAD_4WAY_BASE, frozenset({_P_SWITCH})),
    516: DeviceRule(DeviceCategory.VENTILATION_SYSTEM, frozenset({_P_FAN})),
    518: DeviceRule(DeviceCategory.BACH_SWITCH, frozenset({_P_SWITCH})),
    520: DeviceRule(
        DeviceCategory.BATH_HEATER,
        # climate 的 HVACMode 无法表达 7 个真实业务模式，
        # 模式/开关/温度统一由 select + switch + number + sensor 承担。
        frozenset({_P_SWITCH, _P_SELECT, _P_NUMBER, _P_SENSOR}),
        sub_types=frozenset({456}),
    ),
    522: DeviceRule(DeviceCategory.DOOR_LOCK, frozenset({_P_SENSOR, _P_BINARY, _P_CAMERA}), sub_types=frozenset({463})),
    590: DeviceRule(DeviceCategory.MIXPAD_GATEWAY),  # 面板主设备容器，仅提供父设备身份
    10086: DeviceRule(DeviceCategory.LIGHT_VIRTUAL_GROUP),
}

# 兼容旧 import：以下三张表由 DEVICE_PROFILES 派生，不再单独维护。
_DEVICE_TYPE_MAP: Dict[int, DeviceCategory] = {
    key: rule.category for key, rule in DEVICE_PROFILES.items()
}

_UI_MODEL_MAP: Dict[str, DeviceCategory] = {
    "lightStd": DeviceCategory.MONO_LIGHT,
    "colorTempLightStd": DeviceCategory.CCT_LIGHT_STRIP,
    "MIXSWITCH": DeviceCategory.MIX_SWITCH,
    "orb_wifi_clotheshorse_ultimate": DeviceCategory.CLOTHES_HORSE,
    "light_colortemp": DeviceCategory.CCT_LIGHT_STRIP,
    "light_dimmable": DeviceCategory.DIMMABLE_LIGHT,
    "light_color": DeviceCategory.DIM_COLOR_LIGHT,
}

_CLASS_ID_MAP: Dict[int, DeviceCategory] = {
    424: DeviceCategory.BACH_SWITCH,
    426: DeviceCategory.MONO_LIGHT,
    429: DeviceCategory.MONO_LIGHT,
    436: DeviceCategory.CCT_LIGHT_STRIP,
    463: DeviceCategory.DOOR_LOCK,
    1107: DeviceCategory.BACH_SWITCH,
    1114: DeviceCategory.VENTILATION_SYSTEM,
}

# 不需要展示、也不需要加入 HA 的设备类别。
# 面板/开关类（135/136/137/143/518/511）已解除隐藏：它们本身就是一个设备，
# 其通道通过 device_identity.hub_device_id 归并到同一设备下成为多个实体。
HIDDEN_CATEGORIES: set = {
    # 网关型中控（type=114/45/590，含 MixPad M2 / MixPad X）现在作为只读
    # 诊断实体暴露，让用户能在 HA 里看到设备；不再整类隐藏。
    DeviceCategory.WIFI_CAMERA,         # deviceTypeId=14
    DeviceCategory.SMART_REMOTE,        # deviceTypeId=150
    DeviceCategory.MIXPAD_POWER_BASE,   # deviceTypeId=300 sub=413，供电底壳仅作容器
}

# README 支持表由维护者使用真机验证；未列入此集合不等于不兼容，
# 仅表示当前不作“真机验证通过”的能力承诺。
HARDWARE_VERIFIED_CATEGORIES = frozenset({
    DeviceCategory.SIMPLE_ZIGBEE_LIGHT,
    DeviceCategory.ZIGBEE_CURTAIN,
    DeviceCategory.FAN_COIL_AC,
    DeviceCategory.MIX_SWITCH,
    DeviceCategory.MONO_LIGHT,
    DeviceCategory.CCT_LIGHT_STRIP,
    DeviceCategory.CCT_LIGHT,
    DeviceCategory.BACH_SWITCH,
    DeviceCategory.DOOR_LOCK,
    DeviceCategory.DIM_COLOR_LIGHT,
    DeviceCategory.LEGACY_LIGHT,
    DeviceCategory.CLOTHES_HORSE,
    DeviceCategory.MOTION_SENSOR,
    DeviceCategory.SMOKE_SENSOR,
    DeviceCategory.EMERGENCY_BUTTON,
    DeviceCategory.WATER_LEAK_SENSOR,
    DeviceCategory.GAS_SENSOR,
    DeviceCategory.DIMMABLE_LIGHT,
    DeviceCategory.ZIGBEE_DIMMABLE_LIGHT,
    DeviceCategory.TEMP_HUMIDITY_SENSOR,
    DeviceCategory.DOOR_WINDOW_SENSOR,
    DeviceCategory.FAST_MOVE_DIM_COLOR_LIGHT,
    DeviceCategory.VENTILATION_SYSTEM,
    DeviceCategory.ZIGBEE_ROLLING_SHUTTER,
    DeviceCategory.FLOOR_HEATING,
    DeviceCategory.LEGACY_FLOOR_HEATING,
    DeviceCategory.DREAM_CURTAIN,
    DeviceCategory.MIXPAD_4WAY_BASE,
    DeviceCategory.BATH_HEATER,
    DeviceCategory.BATH_HEATER_LIGHT,
    DeviceCategory.WIRELESS_SCENE_SWITCH,
})


def is_hidden_category(category: DeviceCategory) -> bool:
    """判断该类别是否应被隐藏（不展示、不加入 HA）。"""
    return category in HIDDEN_CATEGORIES


def get_device_profile(device: Dict[str, Any]) -> DeviceProfile:
    """Resolve a device without granting control to unknown categories."""
    category = classify_device(device)
    known_model = identify_known_device(device)
    if category in {DeviceCategory.UNKNOWN, DeviceCategory.OTHER} and known_model:
        category = DeviceCategory.OTHER
        info = CategoryInfo(
            category=category,
            label=known_model.display_name,
            description=(
                "家庭批量审计中已识别型号；尚未验证控制协议"
                + (
                    f"（内部型号：{', '.join(known_model.internal_models)}）"
                    if known_model.internal_models
                    else ""
                )
            ),
            capabilities=(),
        )
    else:
        info = get_category_info(category)
    hardware_verified = category in HARDWARE_VERIFIED_CATEGORIES
    return DeviceProfile(
        category=category,
        info=info,
        hardware_verified=hardware_verified,
        # A catalogue/category match is identification evidence, not control
        # evidence.  Only hardware-verified profiles may leave registration-only.
        registration_only=(
            not hardware_verified
            or category == DeviceCategory.LIGHT_VIRTUAL_GROUP
        ),
    )


def _safe_int(value: Any) -> Optional[int]:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def platforms_for_device(device: Dict[str, Any]) -> frozenset[str]:
    """从单一映射表返回该设备应注册的 HA 平台集合。

    隐藏类别（如 MixPad 供电底壳 300/511 + sub=413）一律不产生平台实体，
    避免底壳虽隐藏却仍被平台入口加载。
    """
    if not isinstance(device, dict):
        return frozenset()
    if is_hidden_category(classify_device(device)):
        return frozenset()
    raw = device.get("device_type_raw")
    if raw is None:
        raw = device.get("deviceType")
    rule = DEVICE_PROFILES.get(_safe_int(raw)) if raw is not None else None
    return rule.platforms if rule is not None else frozenset()


def classify_device(device: Dict[str, Any]) -> DeviceCategory:
    """根据 device dict 字段判定分类。

    优先级：
    1. 特殊组合（0/102/112/300/38+6/statusType=2+6）
    2. DEVICE_PROFILES 单一映射表：subType 精确细分优先；subType 未登记时
       回落到 deviceType 默认分类，而不是 UNKNOWN（新型号不静默丢失）
    3. ui.model / classId / 官方型号目录兜底
    """
    if not isinstance(device, dict):
        return DeviceCategory.UNKNOWN

    raw_type = device.get("device_type_raw")
    if raw_type is None:
        raw_type = device.get("deviceType")
    raw_sub = device.get("sub_device_type")
    if raw_sub is None:
        raw_sub = device.get("subDeviceType")
    dt = _safe_int(raw_type)
    sub = _safe_int(raw_sub)

    # 1. 特殊组合
    if dt == 0:
        return DeviceCategory.ZIGBEE_DIMMABLE_LIGHT
    if dt == 102:
        return DeviceCategory.LEGACY_LIGHT
    if dt == 112:
        ui_model = device.get("ui_model")
        if not ui_model and isinstance(device.get("ui"), dict):
            ui_model = device["ui"].get("model")
        if sub == -2 and (
            ui_model == "orb_floorheat"
            or device.get("model") == "2ac836760da10748856a7e4eafb91efa"
        ):
            return DeviceCategory.LEGACY_FLOOR_HEATING
        return DeviceCategory.LEGACY_FLOOR_HEATING
    if dt == 38 and sub == 6:
        return DeviceCategory.FAST_MOVE_DIM_COLOR_LIGHT
    if dt == 511 and sub == 413:
        # 设备拓扑确认：type=511 + sub=413 是二代 MixPad 四路供电底壳，
        # 与一代 300/413 同为容器，不产生独立开关实体。
        # 它的 4 路回路是 type=501 + sub=426，按 extAddr 归并到同房间 M2 主机。
        return DeviceCategory.MIXPAD_POWER_BASE
    status_type = _safe_int(device.get("status_type") or device.get("statusType"))
    if status_type == 2 and sub == 6:
        return DeviceCategory.FAST_MOVE_DIM_COLOR_LIGHT
    if dt == 300:
        if sub == 413:
            # 真机确认：type=300 + sub=413 是 MixPad 四路供电底壳（容器），
            # 不是门锁。它与 4 路 type=1 开关共享 extAddr，归并到同房间 M2 主机。
            return DeviceCategory.MIXPAD_POWER_BASE
        if sub == 481:
            return DeviceCategory.FLOOR_HEATING
        if sub == 491:
            return DeviceCategory.TEMP_HUMIDITY_SENSOR
        # issue #15 真机证据：P20 门锁使用 deviceType=300。DOOR_LOCK 属只读分类，
        # 只暴露状态不下发推测控制，因此该回落是安全的。
        return DeviceCategory.DOOR_LOCK

    # 2. 单一映射表：未知 subType 回落 deviceType 默认分类
    rule = DEVICE_PROFILES.get(dt) if dt is not None else None
    if rule is not None:
        if rule.sub_overrides and sub in rule.sub_overrides:
            return rule.sub_overrides[sub]
        return rule.category

    # 3. 兜底
    ui_model = device.get("ui_model")
    if not ui_model and isinstance(device.get("ui"), dict):
        ui_model = device["ui"].get("model")
    if isinstance(ui_model, str) and ui_model in _UI_MODEL_MAP:
        return _UI_MODEL_MAP[ui_model]

    raw_class = device.get("class_id")
    if raw_class is None:
        raw_class = device.get("classId")
    class_id = _safe_int(raw_class)
    if class_id is not None and class_id in _CLASS_ID_MAP:
        return _CLASS_ID_MAP[class_id]

    return (
        DeviceCategory.OTHER
        if identify_known_device(device) is not None
        else DeviceCategory.UNKNOWN
    )

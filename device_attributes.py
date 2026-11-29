"""从设备原始 ``properties`` 提取完整、可读的属性（纯函数，不依赖 Home Assistant）。

背景
----
欧瑞博云端为每类设备下发结构化的 ``properties``（如 ``doorLock`` /
``brightness`` / ``colorTemp`` / ``PhysicalDevInfo`` / ``OTA`` 等）。v0.7.2 及
之前只手工解析了其中少数几个字段，导致 HA 实体「属性不完整」。

本模块提供统一的提取器 :func:`extract_attributes`：把 state 中保留的完整
``properties`` 归一化成一组扁平、可读、稳定的属性键，供所有实体通过
``extra_state_attributes`` 复用。设计原则：

* **通用**：只认属性块的语义键名，不按房间名 / deviceId / 具体型号定制；
  任何一台设备只要下发同名属性块都会被提取。
* **非破坏**：只 ``get``，不修改入参；缺失字段一律跳过，绝不写成占位值。
* **只读取**：不参与任何控制下发，纯展示层。

被提取的属性块：

* 通用硬件信息 ``PhysicalDevInfo``（型号 / 固件 / 网络 / 序列号…）
* 升级信息 ``OTA``
* 场景描述 ``Descriptor`` / 标签 ``Label`` / 户型 ``appliances``
* 灯具 ``brightness`` / ``colorTemp`` / ``lightTopic`` / ``onoff``
* 门锁 ``doorLock`` / 双电池 / ``proximityDetection`` / ``camera``
* 浴霸 ``thermostat`` / ``subDevManager``
"""
from __future__ import annotations

from typing import Any, Mapping

# ---------------------------------------------------------------------------
# 归一化工具
# ---------------------------------------------------------------------------


def _as_mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _present(value: Any) -> bool:
    """是否是一个应当展示的值（排除 None / 空串，但保留 0 / False）。"""
    if value is None:
        return False
    if isinstance(value, str) and value.strip() == "":
        return False
    return True


def _as_bool(value: Any) -> bool | None:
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


def _copy_fields(
    out: dict[str, Any], source: Any, pairs: tuple[tuple[str, str], ...]
) -> None:
    """按 (源键, 目标键) 复制存在且非空的值。"""
    block = _as_mapping(source)
    for src, dst in pairs:
        value = block.get(src)
        if _present(value):
            out[dst] = value


# ---------------------------------------------------------------------------
# 各属性块提取器
# ---------------------------------------------------------------------------


def extract_device_info(props: Mapping[str, Any]) -> dict[str, Any]:
    """通用硬件信息（几乎所有 wifi/zigbee 设备都带 PhysicalDevInfo）。"""
    out: dict[str, Any] = {}
    info = _as_mapping(props.get("PhysicalDevInfo"))
    _copy_fields(
        out,
        info,
        (
            ("netType", "connection_type"),
            ("pid", "product_id"),
            ("company", "manufacturer_id"),
            ("partNumber", "part_number"),
            ("hardwareVersion", "hardware_version"),
            ("firmwareVersion", "firmware_version"),
            ("productVersion", "product_version"),
            ("physicalDevID", "physical_device_id"),
            ("isPhysicalDev", "is_physical_device"),
            ("sn", "serial_number"),
            ("mac", "mac_address"),
        ),
    )
    # 云端字段名拼写为 pruductName（缺 o），两种拼写都兼容。
    product_name = info.get("pruductName") or info.get("productName")
    if _present(product_name):
        out["product_name"] = product_name
    # 网络详情：SSID/BSSID 属于隐私，默认不外泄，仅暴露信号强度与 IP。
    net = _as_mapping(info.get("netInfo"))
    for src, dst in (("rssi", "wifi_rssi"), ("ip", "ip_address")):
        value = net.get(src)
        if _present(value):
            out[dst] = value
    return out


def extract_ota(props: Mapping[str, Any]) -> dict[str, Any]:
    """固件升级信息。"""
    out: dict[str, Any] = {}
    ota = _as_mapping(props.get("OTA"))
    need = _as_bool(ota.get("isNeedOrbOta"))
    if need is not None:
        out["ota_available"] = need
    upgrades = ota.get("upgradeInfo")
    if isinstance(upgrades, (list, tuple)) and upgrades:
        # 只提炼模块名 + 版本，避免整个嵌套结构刷屏。
        modules: list[dict[str, Any]] = []
        for raw in upgrades:
            item = _as_mapping(raw)
            module = item.get("module")
            version = item.get("currentVersion")
            progress = _as_mapping(item.get("upgradeProgress"))
            step = progress.get("step")
            desc = progress.get("desc")
            if any(_present(v) for v in (module, version, step, desc)):
                modules.append(
                    {
                        k: v
                        for k, v in (
                            ("module", module),
                            ("version", version),
                            ("progress", step),
                            ("status", desc),
                        )
                        if _present(v)
                    }
                )
        if modules:
            out["ota_modules"] = modules
    return out


def extract_descriptor(props: Mapping[str, Any]) -> dict[str, Any]:
    """设备描述符 / 标签 / 户型信息。"""
    out: dict[str, Any] = {}
    _copy_fields(
        out,
        props.get("Descriptor"),
        (("classId", "class_id"), ("hidden", "descriptor_hidden")),
    )
    label = _as_mapping(props.get("Label"))
    _copy_fields(
        out,
        label,
        (("productLabel", "product_label"), ("position", "label_position")),
    )
    appliances = _as_mapping(props.get("appliances"))
    _copy_fields(out, appliances, (("type", "appliance_type"),))
    return out


def extract_light(props: Mapping[str, Any]) -> dict[str, Any]:
    """灯具专有属性：亮度过渡 / 色温范围 / 当前主题 / 上电状态。"""
    out: dict[str, Any] = {}
    _copy_fields(
        out,
        props.get("brightness"),
        (
            ("percent", "brightness_percent"),
            ("slowDownTime", "brightness_slow_down_time"),
            ("slowBrightTime", "brightness_slow_bright_time"),
        ),
    )
    _copy_fields(
        out,
        props.get("colorTemp"),
        (
            ("minValue", "color_temp_min"),
            ("maxValue", "color_temp_max"),
            ("value", "color_temp_value"),
            ("clientvalue", "color_temp_client_value"),
        ),
    )
    topic = _as_mapping(props.get("lightTopic"))
    _copy_fields(
        out,
        topic,
        (
            ("currentTopic", "light_topic"),
            ("is_exec_topic", "light_topic_is_exec"),
        ),
    )
    topic_list = topic.get("topicList")
    if isinstance(topic_list, (list, tuple)) and topic_list:
        out["light_topic_list"] = list(topic_list)
    onoff = _as_mapping(props.get("onoff"))
    power_on = onoff.get("powerOnStatus")
    if _present(power_on):
        out["power_on_status"] = power_on
    return out


# 灯设置参数（deviceSetting 表）的 paramId -> 可读属性名。
# 这些参数不落在 deviceStatus.properties，而是 readtable 的独立 deviceSetting 表，
# App 的「缓亮/缓灭时间」「渐变」「断电记忆/通电状态」都在这里（真机实测确证）。
_LIGHT_SETTING_LABELS: tuple[tuple[str, str], ...] = (
    ("brightness_delay_time", "fade_on_seconds"),
    ("close_delay_time", "fade_off_seconds"),
    ("level_delay_enable", "fade_enable"),
    ("level_delay_time", "fade_level_seconds"),
    ("power_status", "power_on_status"),
)

# 断电记忆/通电默认状态（deviceSetting.power_status）三态语义。
# 真机对照实验确证（同型号两盏灯交叉验证）：
#   0 = 关灯（断电记忆关闭 / 恢复供电后默认关灯）
#   1 = 开灯（恢复供电后默认开灯）
#   2 = 恢复断电前状态（断电记忆开启，绝大多数设备默认值）
# 与 deviceStatus.properties.onoff.powerOnStatus 的 off/on/memory 完全同构：
#   power_status 0/1/2  <->  powerOnStatus off/on/memory
_POWER_STATUS_LABELS: dict[str, str] = {
    "0": "关灯",
    "1": "开灯",
    "2": "恢复断电前状态",
}


def _normalize_power_status(value: Any) -> tuple[int | Any, str | None]:
    """归一化 power_status，返回 (数字值, 中文标签)。

    不再把 "0"/"1" 误归一为 False/True——power_status 是三态枚举而非布尔。
    未知值保留原样，标签为 None，避免臆造语义。
    """
    if isinstance(value, bool):
        # 防御：兼容历史上被误归一化的布尔值
        return (1 if value else 0), _POWER_STATUS_LABELS.get("1" if value else "0")
    key = str(value).strip() if value is not None else ""
    label = _POWER_STATUS_LABELS.get(key)
    try:
        numeric: int | Any = int(key)
    except (ValueError, TypeError):
        numeric = value
    return numeric, label


def _normalize_setting(value: Any) -> Any:
    """把 deviceSetting.paramValue 归一为更可读的值（保留原始语义）。"""
    if not isinstance(value, str):
        return value
    stripped = value.strip()
    if stripped.lower() in ("true", "1"):
        return True
    if stripped.lower() in ("false", "0"):
        return False
    # 纯数字字符串转为 int（缓亮/缓灭时间等均为数字）。
    try:
        return int(stripped)
    except ValueError:
        return value


def extract_light_settings(state: Mapping[str, Any]) -> dict[str, Any]:
    """从 state.settings（deviceSetting 表）提取灯类设置参数。

    ``settings`` 是 {paramId: paramValue} 映射。缺失的参数一律跳过，
    不按房间/型号定制；任何设备下发同名参数都会被提取。
    """
    out: dict[str, Any] = {}
    settings = _as_mapping(state.get("settings"))
    if not settings:
        return out
    for param_id, label in _LIGHT_SETTING_LABELS:
        if param_id in settings and _present(settings[param_id]):
            if param_id == "power_status":
                # 三态枚举：输出稳定数字 + 中文标签，不再误归一为布尔。
                numeric, text = _normalize_power_status(settings[param_id])
                out[label] = numeric
                if text:
                    out["power_on_status_label"] = text
            else:
                out[label] = _normalize_setting(settings[param_id])
    # 原始字典也一并暴露，便于诊断和后续扩展（不写空值）。
    if settings:
        out["device_settings"] = dict(settings)
    return out


def extract_lock(props: Mapping[str, Any]) -> dict[str, Any]:
    """门锁专有属性：电池类型 / 摄像机补充字段 / 门铃配置。"""
    out: dict[str, Any] = {}
    for src, dst in (
        ("batteryManager", "dry_battery_type"),
        ("batteryManager1", "lithium_battery_type"),
    ):
        battery = _as_mapping(props.get(src))
        battery_type = battery.get("type")
        if _present(battery_type):
            out[dst] = battery_type
    _copy_fields(
        out,
        props.get("camera"),
        (("connectId", "camera_connect_id"), ("screenCfg", "camera_screen_cfg")),
    )
    # 门铃（若下发）也一并展示。
    bell = _as_mapping(props.get("doorbell"))
    _copy_fields(out, bell, (("volume", "doorbell_volume"),))
    return out


def extract_relay(props: Mapping[str, Any]) -> dict[str, Any]:
    """继电器/供电底壳专有属性：断电记忆与回路状态（只读）。

    MixPad 四路供电底壳（type=300/511, sub=413）在 ``relay`` 块里以数组
    形式下发每路回路的断电恢复策略（``powerdownMemory``：memory/on/off）
    与当前 ``status``。这些是真机真实存在的属性，通用提取、不按房间定制。
    两种 relay_list 形态都兼容：{索引: 子设备id} 或 {子设备id: 索引}。
    """
    out: dict[str, Any] = {}
    relay = _as_mapping(props.get("relay"))
    memory = relay.get("powerdownMemory")
    if isinstance(memory, (list, tuple)) and memory:
        out["powerdown_memory"] = list(memory)
    status = relay.get("status")
    if isinstance(status, (list, tuple)) and status:
        out["relay_status"] = list(status)
    number = relay.get("number")
    if _present(number):
        out["relay_number"] = number
    relay_list = _as_mapping(props.get("relay_list"))
    if relay_list:
        # 归一为「回路序号 -> 子设备id」，两种形态都支持。
        channels: dict[str, Any] = {}
        for key, value in relay_list.items():
            key_s = str(key)
            if key_s.isdigit() and isinstance(value, str):
                channels[key_s] = value
            elif isinstance(value, int) and not key_s.isdigit():
                channels[str(value)] = key_s
        if channels:
            out["relay_channels"] = channels
    return out


def extract_bath_heater(props: Mapping[str, Any]) -> dict[str, Any]:
    """浴霸专有属性：温控补充字段 / 子设备清单。"""
    out: dict[str, Any] = {}
    thermostat = _as_mapping(props.get("thermostat"))
    _copy_fields(
        out,
        thermostat,
        (
            ("minHeatingTemp", "heater_min_temp"),
            ("maxHeatingTemp", "heater_max_temp"),
            ("localTemp", "heater_local_temp"),
        ),
    )
    manager = _as_mapping(props.get("subDevManager"))
    sub_list = manager.get("subDeviceList")
    if isinstance(sub_list, (list, tuple)) and sub_list:
        out["sub_device_ids"] = [
            _as_mapping(item).get("deviceId")
            for item in sub_list
            if _present(_as_mapping(item).get("deviceId"))
        ]
    return out


# ---------------------------------------------------------------------------
# 统一入口
# ---------------------------------------------------------------------------

_EXTRACTORS = (
    extract_device_info,
    extract_ota,
    extract_descriptor,
    extract_light,
    extract_lock,
    extract_relay,
    extract_bath_heater,
)


def extract_attributes(state: Any) -> dict[str, Any]:
    """从设备状态中提取完整、可读的属性字典。

    ``state`` 可以是 coordinator 的状态字典，也可以直接是 ``properties``
    映射；两种情况都能处理。返回值可直接作为 ``extra_state_attributes``。
    """
    if not isinstance(state, Mapping):
        return {}
    if "properties" in state:
        props = _as_mapping(state.get("properties"))
    else:
        props = state
    out: dict[str, Any] = {}
    if props:
        for extractor in _EXTRACTORS:
            out.update(extractor(props))
    # 灯设置参数来自独立的 deviceSetting 表（state.settings），即使 properties 为空也要提取。
    if "settings" in state or "device_settings" in state:
        out.update(extract_light_settings(state))
    return out


__all__ = ["extract_attributes", "extract_light_settings"]

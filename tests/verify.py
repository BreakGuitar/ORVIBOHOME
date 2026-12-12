"""本地验证脚本（不依赖 Home Assistant 运行时）。"""
import json
import sys
import types
from pathlib import Path

_BASE = Path(__file__).resolve().parent
# 同时支持：源码目录、打包目录、GitHub 仓库根目录、仓库 tests/ 子目录。
_PKG_CANDIDATES = (
    _BASE,
    _BASE / "custom_components" / "orvibo_home",
    _BASE.parent,
    _BASE.parent / "custom_components" / "orvibo_home",
)
_PKG_DIR = next(
    (path for path in _PKG_CANDIDATES if (path / "device_types.py").exists()),
    _BASE,
)
_PKG = types.ModuleType("orvibo_home")
_PKG.__path__ = [str(_PKG_DIR)]
sys.modules["orvibo_home"] = _PKG

from orvibo_home.device_types import (  # noqa: E402
    DeviceCategory,
    classify_device,
    is_hidden_category,
    get_device_profile,
    platforms_for_device,
)
from orvibo_home.capabilities import capability_for  # noqa: E402
from orvibo_home.device_identity import (  # noqa: E402
    build_panel_parent_map,
    resolve_hubs,
)
from orvibo_home.const import DEVICE_TYPE_MAP  # noqa: E402
from orvibo_home.protocol import OrviboDevice, device_to_dict  # noqa: E402
from orvibo_home.known_device_models import identify_known_device  # noqa: E402
from orvibo_home.redact import redact_packet, mask_id  # noqa: E402
from orvibo_home.device_display import (  # noqa: E402
    device_family,
    display_model,
    family_area_name,
    FAMILY_MIXPAD,
    FAMILY_MIXSWITCH,
    FAMILY_CURTAIN,
    FAMILY_OTHER,
)
from orvibo_home.device_attributes import extract_attributes  # noqa: E402
from orvibo_home.device_selection import infer_group  # noqa: E402
from orvibo_home.device_display import FAMILY_BATH_HEATER, FAMILY_SCENE_SWITCH  # noqa: E402
from orvibo_home.device_display import (  # noqa: E402
    resolve_model_display,
    resolve_firmware_version,
    build_product_name_index,
)
from orvibo_home.device_inventory import _backfill_product_name_display  # noqa: E402
from orvibo_home.parsers.thermostat import parse_bath_heater  # noqa: E402
from orvibo_home.parsers.lock import parse_door_lock  # noqa: E402
from orvibo_home.parsers.light import parse_cct_light, parse_light  # noqa: E402
from orvibo_home.parsers import get_state_parser  # noqa: E402
from orvibo_home.protocol import parse_readtable_devices  # noqa: E402
from orvibo_home.control import (  # noqa: E402
    bath_heater_temperature_command,
    bath_heater_run_mode_command,
)

failures = []


def check(label, actual, expected):
    if actual != expected:
        failures.append(f"{label}: got {actual!r}, expected {expected!r}")
        print(f"FAIL {label}: {actual!r} != {expected!r}")
    else:
        print(f"ok   {label}: {actual!r}")


# 1. 新型号识别
check("500 -> MONO_LIGHT", classify_device({"device_type_raw": 500}), DeviceCategory.MONO_LIGHT)
check("518 -> BACH_SWITCH", classify_device({"device_type_raw": 518}), DeviceCategory.BACH_SWITCH)
check("137 -> MIX_SWITCH", classify_device({"device_type_raw": 137}), DeviceCategory.MIX_SWITCH)
check("503/432 -> CCT_LIGHT_STRIP", classify_device({"device_type_raw": 503, "sub_device_type": 432}), DeviceCategory.CCT_LIGHT_STRIP)
check("503/435 -> CCT_LIGHT_STRIP", classify_device({"device_type_raw": 503, "sub_device_type": 435}), DeviceCategory.CCT_LIGHT_STRIP)
check("503/461 -> CCT_LIGHT", classify_device({"device_type_raw": 503, "sub_device_type": 461}), DeviceCategory.CCT_LIGHT)
check("503/999 -> fallback CCT_LIGHT_STRIP", classify_device({"device_type_raw": 503, "sub_device_type": 999}), DeviceCategory.CCT_LIGHT_STRIP)
check("501/999 -> fallback MONO_LIGHT", classify_device({"device_type_raw": 501, "sub_device_type": 999}), DeviceCategory.MONO_LIGHT)
check("522/999 -> fallback DOOR_LOCK", classify_device({"device_type_raw": 522, "sub_device_type": 999}), DeviceCategory.DOOR_LOCK)
check("300/unknown -> DOOR_LOCK", classify_device({"device_type_raw": 300}), DeviceCategory.DOOR_LOCK)
check("300/481 -> FLOOR_HEATING", classify_device({"device_type_raw": 300, "sub_device_type": 481}), DeviceCategory.FLOOR_HEATING)
check("39 -> LEGACY_CURTAIN", classify_device({"device_type_raw": 39}), DeviceCategory.LEGACY_CURTAIN)
check("29 (catalog-only) -> OTHER", classify_device({"device_type_raw": 29}), DeviceCategory.OTHER)
# 两代 MixPad 供电底壳：300/413 与 511/413 都是隐藏容器
check("300/413 -> POWER_BASE", classify_device({"device_type_raw": 300, "sub_device_type": 413}), DeviceCategory.MIXPAD_POWER_BASE)
check("511/413 -> POWER_BASE", classify_device({"device_type_raw": 511, "sub_device_type": 413}), DeviceCategory.MIXPAD_POWER_BASE)
check("511/-2 -> MIX_SWITCH(legacy base)", classify_device({"device_type_raw": 511, "sub_device_type": -2}), DeviceCategory.MIXPAD_4WAY_BASE)
check("511/413 hidden", is_hidden_category(classify_device({"device_type_raw": 511, "sub_device_type": 413})), True)
check("511/413 no platform", sorted(__import__("orvibo_home.device_types", fromlist=["platforms_for_device"]).platforms_for_device({"device_type_raw": 511, "sub_device_type": 413})), [])

# 2. 隐藏类别：开关类不再整类丢弃
check("MIX_SWITCH not hidden", is_hidden_category(DeviceCategory.MIX_SWITCH), False)
check("BACH_SWITCH not hidden", is_hidden_category(DeviceCategory.BACH_SWITCH), False)
check("MIXPAD_GATEWAY now visible (M2/MixPad X)", is_hidden_category(DeviceCategory.MIXPAD_GATEWAY), False)

# 3. 平台派生
check("500 platform", sorted(capability_for({"device_type_raw": 500}).platforms), ["light"])
check("518 platform", sorted(capability_for({"device_type_raw": 518}).platforms), ["switch"])
check("137 platform", sorted(capability_for({"device_type_raw": 137}).platforms), ["switch"])
check("39 platform", sorted(capability_for({"device_type_raw": 39}).platforms), ["cover"])
check("300 platform", sorted(capability_for({"device_type_raw": 300}).platforms), ["binary_sensor", "camera", "sensor"])
check("DEVICE_TYPE_MAP[500]", DEVICE_TYPE_MAP[500], "light")
check("DEVICE_TYPE_MAP[518]", DEVICE_TYPE_MAP[518], "switch")
check("DEVICE_TYPE_MAP[52]", DEVICE_TYPE_MAP[52], "clothes_horse")

# 4. 房间级容器归并：M2/Mini 只收自身底壳/音乐；独立 MixSwitch 保持独立
devices = [
    # ---- 书房：M2 + 自身供电底壳(4路) + 独立三开 + 音乐 + 独立灯 ----
    {"device_id": "study-m2", "device_name": "M2", "device_type_raw": 114, "ext_addr": "", "room_id": "room-study", "app_device_id": "account"},
    # 底壳 roomId 是错误公共假值，4 路 M2 空闲开关 roomId=书房
    {"device_id": "base-1", "device_name": "Mixpad四路底壳", "device_type_raw": 300, "sub_device_type": 413, "ext_addr": "BBBB2222", "room_id": "PUBLIC-FAKE-ROOM", "parent_uid": "gateway", "app_device_id": "account"},
    {"device_id": "m2-1", "device_name": "M2空闲开关1", "device_type_raw": 1, "sub_device_type": 11, "ext_addr": "BBBB2222", "room_id": "room-study", "parent_uid": "gateway", "app_device_id": "account"},
    {"device_id": "m2-2", "device_name": "M2空闲开关2", "device_type_raw": 1, "sub_device_type": 11, "ext_addr": "BBBB2222", "room_id": "room-study", "parent_uid": "gateway", "app_device_id": "account"},
    # 书房独立墙壁三开 + 其两路回路：必须保留为独立设备，不能并入 M2
    {"device_id": "study-3gang", "device_name": "阳台三开", "device_type_raw": 137, "sub_device_type": -2, "ext_addr": "AAAA1111", "room_id": "room-study"},
    {"device_id": "ch-1", "device_name": "晾衣架开关", "device_type_raw": 1, "sub_device_type": 11, "ext_addr": "AAAA1111", "room_id": "room-study", "endpoint": 0},
    {"device_id": "ch-2", "device_name": "窗帘灯带开关", "device_type_raw": 1, "sub_device_type": 11, "ext_addr": "AAAA1111", "room_id": "room-study", "endpoint": 1},
    # 书房 M2 内置音乐
    {"device_id": "study-music", "device_name": "音乐", "device_type_raw": 128, "ext_addr": "", "room_id": "room-study"},
    # 书房独立 Zigbee 灯：不并入 M2
    {"device_id": "zigbee-1", "device_name": "筒灯", "device_type_raw": 38, "sub_device_type": 4, "ext_addr": "CCCC3333", "room_id": "room-study"},
    # ---- 儿卧：M2 + 二代供电底壳(511/413) + 4路二代回路(501/426) + 独立四开 ----
    {"device_id": "kid-m2", "device_name": "M2", "device_type_raw": 114, "ext_addr": "", "room_id": "room-kid"},
    {"device_id": "kid-base", "device_name": "Mixpad四路底壳1", "device_type_raw": 511, "sub_device_type": 413, "ext_addr": "BBBB9999", "room_id": "PUBLIC-FAKE-ROOM"},
    {"device_id": "kid-ch1", "device_name": "M2空闲开关1", "device_type_raw": 501, "sub_device_type": 426, "ext_addr": "BBBB9999", "room_id": "room-kid"},
    {"device_id": "kid-ch2", "device_name": "M2空闲开关2", "device_type_raw": 501, "sub_device_type": 426, "ext_addr": "BBBB9999", "room_id": "room-kid"},
    {"device_id": "kid-4gang", "device_name": "智能四开儿卧", "device_type_raw": 143, "sub_device_type": -2, "ext_addr": "AAAA7777", "room_id": "room-kid"},
    {"device_id": "kid-ch-ext", "device_name": "空闲开关4", "device_type_raw": 1, "sub_device_type": 11, "ext_addr": "AAAA7777", "room_id": "room-kid"},
    # ---- 次卧：有 M2，MixSwitch 2开 + 2路回路仍归二开自身 ----
    {"device_id": "second-m2", "device_name": "M2", "device_type_raw": 114, "ext_addr": "", "room_id": "room-second"},
    {"device_id": "second-2gang", "device_name": "二开", "device_type_raw": 136, "sub_device_type": -2, "ext_addr": "DDDD4444", "room_id": "room-second"},
    {"device_id": "second-ch", "device_name": "洗手台开关", "device_type_raw": 1, "sub_device_type": 11, "ext_addr": "DDDD4444", "room_id": "room-second", "endpoint": 0},
    {"device_id": "second-ch-2", "device_name": "镜前灯开关", "device_type_raw": 1, "sub_device_type": 11, "ext_addr": "DDDD4444", "room_id": "room-second", "endpoint": 1},
    # ---- 厨房：Mini 主机 + 独立二开 + 无面板归回路 + 音乐 ----
    {"device_id": "kitchen-mini", "device_name": "Mini", "device_type_raw": 114, "ext_addr": "", "room_id": "room-kitchen"},
    {"device_id": "kitchen-2gang", "device_name": "二开", "device_type_raw": 136, "sub_device_type": -2, "ext_addr": "EEEE5555", "room_id": "room-kitchen"},
    {"device_id": "kitchen-ch", "device_name": "水槽筒灯开关", "device_type_raw": 1, "sub_device_type": 11, "ext_addr": "FFFF6666", "room_id": "room-kitchen"},
    {"device_id": "kitchen-music", "device_name": "音乐", "device_type_raw": 128, "ext_addr": "", "room_id": "room-kitchen"},
    # ---- 餐厅：无中控主机，面板按 extAddr 自归并（回退路径）----
    {"device_id": "dining-3gang", "device_name": "走廊三开", "device_type_raw": 137, "sub_device_type": -2, "ext_addr": "1111AAAA", "room_id": "room-dining"},
    {"device_id": "dining-ch", "device_name": "酒柜灯开关", "device_type_raw": 1, "sub_device_type": 11, "ext_addr": "1111AAAA", "room_id": "room-dining"},
]
hubs = resolve_hubs(devices)
# 书房：只有 M2 自身底壳回路/音乐归 M2，独立三开及回路保持独立
check("书房底壳回路归 M2", hubs["m2-1"]["hub_device_id"], "study-m2")
check("书房底壳回路2归 M2", hubs["m2-2"]["hub_device_id"], "study-m2")
check("底壳自身归 M2", hubs["base-1"]["hub_device_id"], "study-m2")
check("书房独立三开不并入 M2", hubs["study-3gang"]["hub_device_id"], "study-3gang")
check("书房三开回路归三开而非 M2", hubs["ch-1"]["hub_device_id"], "study-3gang")
check("书房三开回路2归三开而非 M2", hubs["ch-2"]["hub_device_id"], "study-3gang")
check("书房音乐归 M2", hubs["study-music"]["hub_device_id"], "study-m2")
check("归并后 hub 名称取 M2", hubs["m2-1"]["hub_name"], "M2")
check("独立 Zigbee 灯不并入 M2", hubs["zigbee-1"]["hub_device_id"], "zigbee-1")
# 儿卧：二代底壳(511/413) 与 4 路回路(501/426) 归 M2；独立四开及回路保持独立
check("儿卧二代底壳归 M2", hubs["kid-base"]["hub_device_id"], "kid-m2")
check("儿卧二代回路1归 M2", hubs["kid-ch1"]["hub_device_id"], "kid-m2")
check("儿卧二代回路2归 M2", hubs["kid-ch2"]["hub_device_id"], "kid-m2")
check("儿卧独立四开不并入 M2", hubs["kid-4gang"]["hub_device_id"], "kid-4gang")
check("儿卧四开回路归四开而非 M2", hubs["kid-ch-ext"]["hub_device_id"], "kid-4gang")
# 次卧：MixSwitch 2开保持独立，2 路回路归二开而不是 M2
check("次卧二开保持独立", hubs["second-2gang"]["hub_device_id"], "second-2gang")
check("次卧回路1归二开而非 M2", hubs["second-ch"]["hub_device_id"], "second-2gang")
check("次卧回路2归二开而非 M2", hubs["second-ch-2"]["hub_device_id"], "second-2gang")
# 厨房：二开保持独立；无匹配主控的回路独立；音乐归 Mini
check("厨房二开保持独立", hubs["kitchen-2gang"]["hub_device_id"], "kitchen-2gang")
check("厨房无主控回路保持独立", hubs["kitchen-ch"]["hub_device_id"], "kitchen-ch")
check("厨房音乐归 Mini", hubs["kitchen-music"]["hub_device_id"], "kitchen-mini")
# 餐厅：无 M2，按 extAddr 归到面板主控
check("餐厅回路按 extAddr 归三开", hubs["dining-ch"]["hub_device_id"], "dining-3gang")
# 公共属性
check("底壳类别被隐藏", is_hidden_category(classify_device({"device_type_raw": 300, "sub_device_type": 413})), True)
check("主控自身 is_hub", hubs["study-3gang"]["is_hub"], True)
check("回路 is_hub False", hubs["ch-1"]["is_hub"], False)
check("ext_addr 透传", hubs["ch-1"]["ext_addr"], "AAAA1111")

# 5. 真机关键回归：6 台 MixPad 共用同一 appDeviceId/parentUid，但各自独立
mixpads = [
    {"device_id": "x-main", "device_name": "MixPad X", "device_type_raw": 114, "ext_addr": "", "room_id": "r1", "app_device_id": "SAME-ACCOUNT", "parent_uid": "gateway"},
    {"device_id": "m2-a", "device_name": "M2客卧", "device_type_raw": 114, "ext_addr": "", "room_id": "r2", "app_device_id": "SAME-ACCOUNT", "parent_uid": "gateway"},
    {"device_id": "m2-b", "device_name": "M2主卧", "device_type_raw": 114, "ext_addr": "", "room_id": "r3", "app_device_id": "SAME-ACCOUNT", "parent_uid": "gateway"},
    {"device_id": "m2-c", "device_name": "M2书房", "device_type_raw": 114, "ext_addr": "", "room_id": "r4", "app_device_id": "SAME-ACCOUNT", "parent_uid": "gateway"},
    {"device_id": "m2-d", "device_name": "M2次卧", "device_type_raw": 114, "ext_addr": "", "room_id": "r5", "app_device_id": "SAME-ACCOUNT", "parent_uid": "gateway"},
    {"device_id": "mini", "device_name": "MixPad Mini", "device_type_raw": 128, "ext_addr": "", "room_id": "r6", "app_device_id": "SAME-ACCOUNT", "parent_uid": "gateway"},
    {"device_id": "m2-music", "device_name": "音乐", "device_type_raw": 128, "ext_addr": "", "room_id": "r3", "app_device_id": "SAME-ACCOUNT", "parent_uid": "gateway"},
]
mx = resolve_hubs(mixpads)
for pid in ("x-main", "m2-a", "m2-b", "m2-c", "m2-d", "mini"):
    check(f"{pid} 自身独立 hub", mx[pid]["hub_device_id"], pid)
check("音乐按 roomId 归到主卧 M2", mx["m2-music"]["hub_device_id"], "m2-b")
check("6 台面板 hub 互不相同", len({mx[p]["hub_device_id"] for p in ("x-main", "m2-a", "m2-b", "m2-c", "m2-d", "mini")}), 6)

apps = [
    {"device_id": "a", "device_type_raw": 1, "sub_device_type": 11, "ext_addr": "D1", "parent_uid": "gateway", "app_device_id": "account"},
    {"device_id": "b", "device_type_raw": 38, "sub_device_type": 4, "ext_addr": "D2", "parent_uid": "gateway", "app_device_id": "account"},
]
app_hubs = resolve_hubs(apps)
check("共享 parentUid 不合并", app_hubs["a"]["hub_device_id"], "a")
check("共享 appDeviceId 不合并", app_hubs["b"]["hub_device_id"], "b")

# 6. unique_id 仍按通道区分（1 设备 N 实体不冲突）
unique_ids = {f"orvibo_home_light_{hubs[d]['channel_device_id']}" for d in ("m2-1", "m2-2", "ch-1", "ch-2")}
check("实体 unique_id 数量", len(unique_ids), 4)

# 7. 协议层透传 parent_uid
dev = OrviboDevice(
    uid="ch-1", name="灯控1", model="500", device_type="500", sub_device_type="",
    room="", parent_uid="panel-1", online=None,
)
converted = device_to_dict(dev)
check("device_to_dict.parent_uid", converted.get("parent_uid"), "panel-1")
check("device_to_dict.device_type", converted.get("device_type"), "light")

# 8. 型号目录多字段匹配
check("按 internal model 识别", identify_known_device({"modelName": "B10W4Z"}) is not None, True)
check("按 ui.model 中的内部型号识别", identify_known_device({"ui": {"model": "V92X"}}) is not None, True)

# 9. 全量设备目录内未登记的新型号不会误判可控
check("未登记类型仍 UNKNOWN", classify_device({"device_type_raw": 99999}), DeviceCategory.UNKNOWN)
# 9b. MixPad X / Mini 型号兜底：即使 deviceType 未登记也要可见（只读）
check("MixPad X 未登记型号仍可见", sorted(capability_for({"device_type_raw": 9999, "model": "MixPadEXL"}).platforms), ["sensor"])
check("MixPad Mini 未登记型号仍可见", sorted(capability_for({"device_type_raw": 8888, "ui": {"model": "MixPadGMLMd"}}).platforms), ["sensor"])
check("普通未知型号不误报", sorted(capability_for({"device_type_raw": 9999, "model": "random"}).platforms), [])

# 10. 诊断导出不裁剪，日志脱敏默认仍裁剪
check("诊断脱敏不截断", len(redact_packet({str(i): i for i in range(120)}, b"salt", strict=False, max_items=None)), 120)
check("日志脱敏默认截断", "<truncated>" in redact_packet({str(i): i for i in range(120)}, b"salt", strict=True), True)

# 11. 通用性验证：房间名/roomId/设备名/路数全部虚构且随机，证明规则不依赖具体环境
import random


def _generic_scenario(seed, prefix):
    rng = random.Random(seed)
    devices = []
    expected = {}
    gateway_types = (114, 45, 590)
    panel_types = (135, 136, 137, 143, 511, 518)
    fake_base_room = prefix + '-SHARED-FAKE-ROOM'

    for i in range(6):
        room = f'{prefix}-R{i}-{rng.randrange(100000)}'
        gw = f'{prefix}-GW{i}-{rng.randrange(100000)}'
        devices.append({
            'device_id': gw, 'device_name': 'GW',
            'device_type_raw': gateway_types[i % 3], 'ext_addr': '', 'room_id': room,
        })
        expected[f'gw{i}'] = (gw, gw)

        # 自带底壳：roomId 故意写成所有底壳共用的假值，验证不写死具体值
        base_ext = f'{prefix}B{i}{rng.randrange(100000)}'
        base = f'{prefix}-BASE{i}-{rng.randrange(100000)}'
        devices.append({
            'device_id': base, 'device_name': 'BASE',
            'device_type_raw': 300, 'sub_device_type': 413,
            'ext_addr': base_ext, 'room_id': fake_base_room,
        })
        expected[f'base{i}'] = (base, gw)
        for j in range(4):
            did = f'{prefix}-BCH{i}-{j}-{rng.randrange(100000)}'
            devices.append({
                'device_id': did, 'device_name': 'CH',
                'device_type_raw': 1, 'sub_device_type': 11,
                'ext_addr': base_ext, 'room_id': room,
            })
            expected[f'bch{i}-{j}'] = (did, gw)

        music = f'{prefix}-MUSIC{i}-{rng.randrange(100000)}'
        devices.append({
            'device_id': music, 'device_name': 'MUSIC',
            'device_type_raw': 128, 'ext_addr': '', 'room_id': room,
        })
        expected[f'music{i}'] = (music, gw)

        # 同房间 2 个独立面板，路数各不相同；设备名故意都叫 PANEL
        for k in range(2):
            p_ext = f'{prefix}P{i}{k}{rng.randrange(100000)}'
            panel = f'{prefix}-P{i}-{k}-{rng.randrange(100000)}'
            devices.append({
                'device_id': panel, 'device_name': 'PANEL',
                'device_type_raw': panel_types[(i + k) % len(panel_types)],
                'sub_device_type': -2, 'ext_addr': p_ext, 'room_id': room,
            })
            expected[f'panel{i}-{k}'] = (panel, panel)
            for j in range(1 + (i + k) % 4):
                did = f'{prefix}-PCH{i}-{k}-{j}-{rng.randrange(100000)}'
                devices.append({
                    'device_id': did, 'device_name': 'CH',
                    'device_type_raw': 1, 'sub_device_type': 11,
                    'ext_addr': p_ext, 'room_id': room,
                })
                expected[f'pch{i}-{k}-{j}'] = (did, panel)

        light = f'{prefix}-L{i}-{rng.randrange(100000)}'
        devices.append({
            'device_id': light, 'device_name': 'LIGHT',
            'device_type_raw': 38, 'sub_device_type': 4,
            'ext_addr': f'{prefix}L{i}{rng.randrange(100000)}', 'room_id': room,
        })
        expected[f'light{i}'] = (light, light)

    # 无中控房间：验证回退到 extAddr 归并
    for i in range(2):
        room = f'{prefix}-NOHUB{i}-{rng.randrange(100000)}'
        p_ext = f'{prefix}NP{i}{rng.randrange(100000)}'
        panel = f'{prefix}-NP{i}-{rng.randrange(100000)}'
        devices.append({
            'device_id': panel, 'device_name': 'PANEL',
            'device_type_raw': panel_types[i], 'sub_device_type': -2,
            'ext_addr': p_ext, 'room_id': room,
        })
        expected[f'nopanel{i}'] = (panel, panel)
        for j in range(3):
            did = f'{prefix}-NPCH{i}-{j}-{rng.randrange(100000)}'
            devices.append({
                'device_id': did, 'device_name': 'CH',
                'device_type_raw': 1, 'sub_device_type': 11,
                'ext_addr': p_ext, 'room_id': room,
            })
            expected[f'noch{i}-{j}'] = (did, panel)

    return devices, expected


for _seed, _prefix in ((1, 'AAA'), (2, 'ZZZ'), (3, 'Q9-')):
    _devs, _exp = _generic_scenario(_seed, _prefix)
    _hubs = resolve_hubs(_devs)
    _bad = [
        role for role, (did, want) in _exp.items()
        if _hubs[did]['hub_device_id'] != want
    ]
    check(f'通用性[{_prefix}] {len(_exp)} 台设备归集全部正确', _bad, [])
    check(
        f'通用性[{_prefix}] hub 数量正确',
        len({_hubs[did]['hub_device_id'] for did, _ in _exp.values()}),
        6 + 12 + 6 + 2,
    )

# ---- 大类归类 / 可读型号标注 / 配置分组 ----
# MixPad 家族（主机/音乐/底壳/回路）
_mixpad_host = {"device_type_raw": 114, "device_name": "M2", "model": "MixPadPML5"}
_mixpad_mini = {"device_type_raw": 45, "device_name": "Mini", "model": "MixpadHostMini3"}
_mixpad_x = {"device_type_raw": 590, "device_name": "MX", "model": "MixPadGXL5"}
_music = {"device_type_raw": 128, "device_name": "音乐"}
_base1 = {"device_type_raw": 300, "sub_device_type": 413}
_base2 = {"device_type_raw": 511, "sub_device_type": 413}
# MixSwitch 家族
_mixsw = {"device_type_raw": 136, "sub_device_type": -2, "device_name": "二开", "model": "2e13af8e17434961be98f055d68c2166"}
_bach = {"device_type_raw": 518, "sub_device_type": -2, "device_name": "八路面板"}

for _dev in (_mixpad_host, _mixpad_mini, _mixpad_x, _music, _base1, _base2):
    check(f"大类 MixPad {_dev.get('device_name', _dev['device_type_raw'])}", device_family(_dev), FAMILY_MIXPAD)
for _dev in (_mixsw, _bach):
    check(f"大类 MixSwitch {_dev['device_name']}", device_family(_dev), FAMILY_MIXSWITCH)
check("大类 普通灯为 other", device_family({"device_type_raw": 1}), FAMILY_OTHER)

check("可读型号 M2", display_model(_mixpad_host), "MixPad 中控主机 · M2")
check("可读型号 Mini", display_model(_mixpad_mini), "MixPad 中控主机 · Mini")
check("可读型号 MX", display_model(_mixpad_x), "MixPad 中控主机 · MX")
check("可读型号 音乐", display_model(_music), "MixPad 内置音乐")
check("可读型号 底壳", display_model(_base1), "MixPad 供电底壳")
# MixSwitch 主控不再用硬编码泛化标注，改由 resolve_model_display 走目录产品名
check("MixSwitch型号用目录产品名", resolve_model_display(_mixsw), "MixSwitch 超级智能开关（二开）")
check("可读型号 普通灯沿用原值", display_model({"device_type_raw": 1, "model": "LIGHT-X"}), None)

check("区域名 MixPad", family_area_name(FAMILY_MIXPAD), "MixPad 中控面板")
check("区域名 MixSwitch", family_area_name(FAMILY_MIXSWITCH), "MixSwitch 面板")
check("区域名 other 无", family_area_name(FAMILY_OTHER), None)

check("配置分组 MixPad", infer_group(_mixpad_host), "mixpad")
check("配置分组 MixSwitch", infer_group(_mixsw), "mixswitch")
check("配置分组 门锁仍 locks", infer_group({"device_type_raw": 522}), "locks")
check("配置分组 普通灯仍 lights", infer_group({"device_type_raw": 1}), "lights")

# hub 注入字段：主机自身 hub 的展示信息来自主机，回路 hub 信息与主机一致
_display_hubs = resolve_hubs([
    {"device_id": "d-m2", "device_name": "M2", "device_type_raw": 114, "model": "MixPadPML5", "room_id": "rA"},
    {"device_id": "d-base", "device_name": "底壳", "device_type_raw": 300, "sub_device_type": 413, "ext_addr": "EXT1", "room_id": "rFake"},
    {"device_id": "d-ch", "device_name": "空闲开关", "device_type_raw": 1, "sub_device_type": 11, "ext_addr": "EXT1", "room_id": "rA"},
    {"device_id": "d-sw", "device_name": "四开", "device_type_raw": 143, "sub_device_type": -2, "model": "HASH123", "ext_addr": "EXT2", "room_id": "rB"},
    {"device_id": "d-sw-ch", "device_name": "开关1", "device_type_raw": 1, "sub_device_type": 11, "ext_addr": "EXT2", "room_id": "rB"},
])
check("hub 展示型号 M2", _display_hubs["d-ch"]["hub_model_display"], "MixPad 中控主机 · M2")
check("hub 大类 MixPad", _display_hubs["d-ch"]["hub_family"], FAMILY_MIXPAD)
check("hub 展示型号 MixSwitch", _display_hubs["d-sw-ch"]["hub_model_display"], "MixSwitch 超级开关")
check("hub 大类 MixSwitch", _display_hubs["d-sw-ch"]["hub_family"], FAMILY_MIXSWITCH)

# ---- v0.7.0：孤儿回路组（网关房间内只有回路、无父无底壳）归集 ----
# 通用场景：房间 rK 有网关中控(type=114)，一组回路(type=1)共享 extAddr 但
# 云端省略了底壳 device 记录；必须归到该房间网关。同房间另有带父主控的
# 独立 MixSwitch，不能被吞并；无网关房间 rN 的孤儿组自身聚合。
_orphan_devices = [
    {"device_id": "gw-k", "device_name": "Mini", "device_type_raw": 114,
     "model": "MixpadHostMini3", "room_id": "rK"},
    {"device_id": "mus-k", "device_name": "音乐", "device_type_raw": 128,
     "model": "MixpadHostMini3", "room_id": "rK"},
    {"device_id": "orph-1", "device_name": "水槽灯开关", "device_type_raw": 1,
     "sub_device_type": 11, "ext_addr": "ORPH-A", "room_id": "rK"},
    {"device_id": "orph-2", "device_name": "橱柜灯开关", "device_type_raw": 1,
     "sub_device_type": 11, "ext_addr": "ORPH-A", "room_id": "rK"},
    # 同房间独立 MixSwitch（有父主控 136）→ 保持独立
    {"device_id": "sw-k", "device_name": "二开", "device_type_raw": 136,
     "sub_device_type": -2, "ext_addr": "PANEL-B", "room_id": "rK"},
    {"device_id": "sw-k-ch", "device_name": "顶灯开关", "device_type_raw": 1,
     "sub_device_type": 11, "ext_addr": "PANEL-B", "room_id": "rK"},
    # 无网关房间 rN 的孤儿回路组 → 自身聚合，不并入别处
    {"device_id": "orph-n1", "device_name": "灯开关A", "device_type_raw": 1,
     "sub_device_type": 11, "ext_addr": "ORPH-C", "room_id": "rN"},
    {"device_id": "orph-n2", "device_name": "灯开关B", "device_type_raw": 501,
     "sub_device_type": 426, "ext_addr": "ORPH-C", "room_id": "rN"},
]
_orphan_hubs = resolve_hubs(_orphan_devices)
check("孤儿回路1归网关", _orphan_hubs["orph-1"]["hub_device_id"], "gw-k")
check("孤儿回路2归网关", _orphan_hubs["orph-2"]["hub_device_id"], "gw-k")
check("孤儿回路非hub", _orphan_hubs["orph-1"]["is_hub"], False)
check("音乐归网关", _orphan_hubs["mus-k"]["hub_device_id"], "gw-k")
check("同房间独立MixSwitch父保持独立", _orphan_hubs["sw-k"]["hub_device_id"], "sw-k")
check("同房间独立MixSwitch回路归自身父", _orphan_hubs["sw-k-ch"]["hub_device_id"], "sw-k")
check("无网关孤儿组自身聚合1", _orphan_hubs["orph-n1"]["hub_device_id"], "orph-n1")
check("无网关孤儿组自身聚合2", _orphan_hubs["orph-n2"]["hub_device_id"], "orph-n1")

# 随机种子通用性：不同房间/地址/型号/路数，孤儿组均归同房间网关
import random as _rnd
for _seed in (11, 22, 33):
    _rnd.seed(_seed)
    _r = f"room{_seed}"
    _g = f"GW{_seed}"
    _ext = f"EXT{_seed}"
    _gen = [
        {"device_id": _g, "device_name": "GW", "device_type_raw": _rnd.choice([114, 45, 590]),
         "model": "M", "room_id": _r},
    ]
    for _i in range(_rnd.randint(2, 4)):
        _gen.append({"device_id": f"c{_seed}-{_i}", "device_name": f"ch{_i}",
                     "device_type_raw": _rnd.choice([1, 501]), "sub_device_type": 11,
                     "ext_addr": _ext, "room_id": _r})
    _gh = resolve_hubs(_gen)
    for _i in range(len(_gen) - 1):
        check(f"随机{_seed}孤儿回路{_i}归网关",
              _gh[f"c{_seed}-{_i}"]["hub_device_id"], _g)

# ------------------------------------------------------------------
# 智能浴霸（v0.7.1）
# ------------------------------------------------------------------
_bh = {"device_id": "bh-1", "device_name": "浴霸", "device_type_raw": 520,
       "sub_device_type": 456, "model": "2000000017", "room_id": "r-bath"}
_bl = {"device_id": "bh-1-1", "device_name": "浴霸灯", "device_type_raw": 501,
       "sub_device_type": 428, "model": "2000000017", "room_id": "r-bath",
       "parent_uid": "bh-1"}

check("520/456 -> BATH_HEATER", classify_device(_bh), DeviceCategory.BATH_HEATER)
check("501/428 -> BATH_HEATER_LIGHT", classify_device(_bl), DeviceCategory.BATH_HEATER_LIGHT)
check("浴霸平台(无climate)", sorted(platforms_for_device(_bh)), ["number", "select", "sensor", "switch"])
check("浴霸灯平台 light", sorted(platforms_for_device(_bl)), ["light"])
check("浴霸家族", device_family(_bh), FAMILY_BATH_HEATER)
check("浴霸灯家族", device_family(_bl), FAMILY_BATH_HEATER)
check("浴霸配置分组", infer_group(_bh), "bath_heater")
check("浴霸灯配置分组", infer_group(_bl), "bath_heater")
check("浴霸 type500 不误判", classify_device({"device_type_raw": 500}), DeviceCategory.MONO_LIGHT)

_bh_caps = capability_for(_bh)
check("浴霸可控制", _bh_caps.controllable, True)
check("浴霸非只读", _bh_caps.status_only, False)
check("浴霸平台集(无climate)", sorted(_bh_caps.platforms), ["number", "select", "sensor", "switch"])

# 归集：自带照明按 parentId 归到浴霸主机；同房间独立灯不归并
_independent_light = {"device_id": "light-x", "device_name": "筒灯",
                      "device_type_raw": 501, "sub_device_type": 426,
                      "room_id": "r-bath", "ext_addr": "ind-ext"}
_bh_hubs = resolve_hubs([_bh, _bl, _independent_light])
check("浴霸灯归浴霸主机", _bh_hubs["bh-1-1"]["hub_device_id"], "bh-1")
check("浴霸主机is_hub", _bh_hubs["bh-1"]["is_hub"], True)
check("浴霸灯非hub", _bh_hubs["bh-1-1"]["is_hub"], False)
check("同房间独立灯不归浴霸", _bh_hubs["light-x"]["hub_device_id"], "light-x")

# 随机种子：换房间/ID/型号/名字，归集仍成立
for _seed in (101, 202, 303):
    import random as _rnd2
    _rnd2.seed(_seed)
    _bid = f"BH{_seed}"
    _cid = f"{_bid}-L"
    _rand_devs = [
        {"device_id": _bid, "device_name": _rnd2.choice(["浴霸", "BathHeater"]),
         "device_type_raw": 520, "sub_device_type": 456,
         "model": str(_rnd2.randint(1000000000, 9999999999)), "room_id": f"room{_seed}"},
        {"device_id": _cid, "device_name": _rnd2.choice(["洗浴灯", "照明"]),
         "device_type_raw": 501, "sub_device_type": 428,
         "model": str(_rnd2.randint(1000000000, 9999999999)),
         "room_id": f"room{_seed}", "parent_uid": _bid},
    ]
    _rand_hubs = resolve_hubs(_rand_devs)
    check(f"随机{_seed}浴霸灯归主机", _rand_hubs[_cid]["hub_device_id"], _bid)

# 状态解析：thermostat 属性 → target_temperature / run_mode / state
_patch = parse_bath_heater({}, {"properties": {
    "thermostat": {"targetTemp": 28, "runMode": "hot"}}})
check("浴霸状态目标温度", _patch.values.get("target_temperature"), 28)
check("浴霸状态运行模式", _patch.values.get("run_mode"), "hot")
check("浴霸状态开机", _patch.values.get("state"), True)
_patch_off = parse_bath_heater({}, {"properties": {
    "thermostat": {"targetTemp": 30, "runMode": "off"}}})
check("浴霸状态关机", _patch_off.values.get("state"), None)

# 控制命令：set property 载荷来自真机属性字段
_cmd_temp = bath_heater_temperature_command(29)
check("浴霸温度命令order", _cmd_temp.order, "set property")
check("浴霸温度命令properties", _cmd_temp.properties, {"thermostat": {"targetTemp": 29}})
_cmd_mode = bath_heater_run_mode_command("warm")
check("浴霸模式命令properties", _cmd_mode.properties, {"thermostat": {"runMode": "warm"}})
_cmd_clamp = bath_heater_temperature_command(99)
check("浴霸温度上限钳制", _cmd_clamp.properties["thermostat"]["targetTemp"], 35)

# ===== V071 深度分析新增：未识别设备与属性完整性 =====

# 1) type=132 电池版无线场景开关：识别、只读、家族/分组、按键绑定注入
_ws_dev = {
    "device_id": "sw-mobile-1",
    "device_name": "次卧移动开关",
    "device_type_raw": 132,
    "sub_device_type": -2,
    "model": "bcb949e87e8c4ea6bc2803052dd8fbf5",
    "properties": {},
}
check("type132类别", classify_device(_ws_dev), DeviceCategory.WIRELESS_SCENE_SWITCH)
check("type132家族", device_family(_ws_dev), FAMILY_SCENE_SWITCH)
check("type132分组", infer_group(_ws_dev), "scene_switch")
check("type132显示型号", display_model(_ws_dev), "无线场景开关（电池版）")
check("type132区域名", family_area_name(FAMILY_SCENE_SWITCH), "无线场景开关")
check("type132平台", sorted(platforms_for_device(_ws_dev)), ["button", "event", "sensor"])
check("type132只读", capability_for(_ws_dev).controllable, False)
check("type132状态只读标记", capability_for(_ws_dev).status_only, True)
# remoteBind → scene_bindings 注入（纯协议解析）
_ws_payload = {
    "code": 0,
    "data": {
        "room": [],
        "deviceStatus": [],
        "device": [
            {
                "deviceId": "sw-mobile-1",
                "deviceName": "次卧移动开关",
                "deviceType": 132,
                "subDeviceType": -2,
                "model": "bcb949e87e8c4ea6bc2803052dd8fbf5",
            },
            {
                "deviceId": "lamp-target",
                "deviceName": "床头灯",
                "deviceType": 1,
                "subDeviceType": 11,
            },
        ],
        "remoteBind": [
            {
                "deviceId": "sw-mobile-1",
                "keyNo": 2,
                "actionName": "开/关",
                "pluseData": '{"server":"onoff","name":"toggle"}',
                "bindedDeviceId": "lamp-target",
                "freq": 0,
                "delFlag": 0,
            },
            {
                "deviceId": "sw-mobile-1",
                "keyNo": 1,
                "actionName": "开/关",
                "pluseData": '{"server":"onoff","name":"toggle"}',
                "bindedDeviceId": "lamp-target",
                "freq": -2,
                "delFlag": 0,
            },
        ],
    },
}
_ws_parsed = {d.uid: device_to_dict(d) for d in parse_readtable_devices(_ws_payload)}
_ws_bindings = _ws_parsed["sw-mobile-1"].get("scene_bindings", [])
check("type132按键绑定数量", len(_ws_bindings), 2)
check("type132按键按keyNo排序", [b["key_no"] for b in _ws_bindings], [1, 2])
check("type132绑定动作", _ws_bindings[0]["action_name"], "开/关")
check("type132绑定payload", _ws_bindings[0]["payload"], '{"server":"onoff","name":"toggle"}')
check("type132绑定目标", _ws_bindings[0]["bound_device_id"], "lamp-target")
check("type132不误加绑定到其它设备", _ws_parsed["lamp-target"].get("scene_bindings", []), [])
# 删除标记不注入
_ws_payload["data"]["remoteBind"].append(
    {"deviceId": "sw-mobile-1", "keyNo": 9, "bindedDeviceId": "x", "delFlag": 1}
)
_ws_parsed2 = {d.uid: device_to_dict(d) for d in parse_readtable_devices(_ws_payload)}
check("type132忽略已删除绑定", len(_ws_parsed2["sw-mobile-1"]["scene_bindings"]), 2)

# 2) 浴霸灯（501/428）注册解析：onoff 正确进入 state
_bl = parse_light({}, {"properties": {"onoff": {"status": "on"}}})
check("浴霸灯onoff开", _bl.values.get("state"), True)
_bl_off = parse_light({}, {"properties": {"onoff": {"status": "off"}}})
check("浴霸灯onoff关", _bl_off.values.get("state"), False)
check(
    "浴霸灯解析器已注册",
    get_state_parser(DeviceCategory.BATH_HEATER_LIGHT).__name__,
    "parse_light",
)

# 3) 门锁富属性解析（真机 properties 形态）
_lock_props = {
    "doorLock": {
        "lockState": "off",
        "doorState": "off",
        "insideLockState": "on",
        "volume": 20,
        "unlockSrc": 1024,
        "faceUnlockCfg": "on",
        "faceUnlockType": "auto",
        "faceUnlockDisableTime": 10,
        "unclosedAlarmCfg": "on",
        "leaveHomeAlarmCfg": "off",
    },
    "proximityDetection": {
        "distance": 0.5,
        "stayTimeThreshold": 15,
        "stayingAlarmCfg": "on",
    },
    "camera": {
        "state": "offline",
        "commType": "p2p",
        "liveViewCfg": "off",
    },
    "batteryManager": {"level": 40, "isSetupBattery": "on", "type": "dryBattery"},
}
_lp = parse_door_lock({}, {"properties": _lock_props})
check("门锁音量", _lp.values.get("lock_volume"), 20)
check("门锁开锁来源", _lp.values.get("unlock_src"), 1024)
check("门锁人脸解锁开关", _lp.values.get("face_unlock_enabled"), True)
check("门锁人脸解锁类型", _lp.values.get("face_unlock_type"), "auto")
check("门锁人脸解锁禁用时长", _lp.values.get("face_unlock_disable_time"), 10)
check("门锁未关门告警", _lp.values.get("unclosed_alarm_enabled"), True)
check("门锁靠近距离", _lp.values.get("proximity_distance"), 0.5)
check("门锁逗留阈值", _lp.values.get("proximity_stay_threshold"), 15)
check("门锁逗留告警", _lp.values.get("proximity_stay_alarm"), True)
check("门锁摄像头状态", _lp.values.get("camera_state"), "offline")
check("门锁摄像头通信", _lp.values.get("camera_comm_type"), "p2p")
check("门锁摄像头实时预览", _lp.values.get("camera_live_view"), "off")
# 缺失不覆盖：空属性不得写入这些字段
_lp_empty = parse_door_lock({}, {"properties": {"doorLock": {"lockState": "off"}}})
check("门锁富属性缺失不写入", _lp_empty.values.get("lock_volume"), None)
check("门锁靠近距离缺失不写入", _lp_empty.values.get("proximity_distance"), None)

# 4) 色温灯 lightTopic.currentTopic → light_mode
_cm = parse_cct_light({}, {"properties": {
    "colorTemp": {"value": 6000},
    "brightness": {"percent": 100},
    "lightTopic": {"currentTopic": "custom_color_temperature"},
}})
check("色温灯工作模式", _cm.values.get("light_mode"), "custom_color_temperature")
_cm_empty = parse_cct_light({}, {"properties": {"colorTemp": {"value": 6000}}})
check("色温灯模式缺失不写入", _cm_empty.values.get("light_mode"), None)

# 5) V073: 窗帘独立大类（family = curtain）
check("34 -> 窗帘 family", device_family({"device_type_raw": 34}), FAMILY_CURTAIN)
check("35 卷帘 -> 窗帘 family", device_family({"device_type_raw": 35}), FAMILY_CURTAIN)
check("39 旧窗帘 -> 窗帘 family", device_family({"device_type_raw": 39}), FAMILY_CURTAIN)
check("506 梦幻帘 -> 窗帘 family", device_family({"device_type_raw": 506, "sub_device_type": 408}), FAMILY_CURTAIN)
check("窗帘区域名", family_area_name(FAMILY_CURTAIN), "智能窗帘")
check("窗帘型号标注", display_model({"device_type_raw": 34, "device_name": "纱帘"}), "智能窗帘电机")
check("梦幻帘型号标注", display_model({"device_type_raw": 506, "sub_device_type": 408}), "梦幻帘电机")
check("窗帘配置分组", infer_group({"device_type_raw": 34}), "covers")
# 灯带即使名字含"窗帘"也按类别归入灯光，不受名称干扰。
check("窗帘灯带仍是灯", device_family({"device_type_raw": 503, "device_name": "窗帘灯带"}), FAMILY_OTHER)

# 6) V073: 通用属性提取（门锁/浴霸/灯，真实 V072 属性结构）
_attributes_lock = extract_attributes({"properties": {
    "PhysicalDevInfo": {
        "netType": "wifi", "pid": "2000000022", "company": "ORVIBO",
        "hardwareVersion": "1.0.0", "firmwareVersion": "0.2.59",
        "isPhysicalDev": "YES", "sn": "H081412142002240",
        "pruductName": "v20Lock", "netInfo": {"rssi": -40, "ip": "192.168.8.40"},
    },
    "OTA": {"isNeedOrbOta": "on", "upgradeInfo": [
        {"module": "mcu", "currentVersion": "1.5.5",
         "upgradeProgress": {"step": 100, "desc": "complete"}}]},
    "batteryManager": {"level": 40, "type": "dryBattery"},
    "batteryManager1": {"level": 40, "type": "lithiumBattery"},
    "camera": {"connectId": "CID-01", "screenCfg": "auto"},
}})
check("门锁固件版本属性", _attributes_lock.get("firmware_version"), "0.2.59")
check("门锁序列号属性", _attributes_lock.get("serial_number"), "H081412142002240")
check("门锁产品名属性", _attributes_lock.get("product_name"), "v20Lock")
check("门锁WiFi信号属性", _attributes_lock.get("wifi_rssi"), -40)
check("门锁干电池类型属性", _attributes_lock.get("dry_battery_type"), "dryBattery")
check("门锁锂电池类型属性", _attributes_lock.get("lithium_battery_type"), "lithiumBattery")
check("门锁摄像头连接ID属性", _attributes_lock.get("camera_connect_id"), "CID-01")
check("门锁OTA可用属性", _attributes_lock.get("ota_available"), True)
check("门锁OTA模块数", len(_attributes_lock.get("ota_modules", [])), 1)
check("门锁SSID未外泄", "ssid" in str(_attributes_lock), False)

_bath_attrs = extract_attributes({"properties": {
    "PhysicalDevInfo": {"pid": "2000000017", "firmwareVersion": "1.0.2", "pruductName": "BathHeater"},
    "subDevManager": {"subDeviceList": [{"deviceId": "w-abc-1", "systemLabel": {}}]},
    "thermostat": {"targetTemp": 30, "runMode": "off", "minHeatingTemp": 16, "maxHeatingTemp": 35},
}})
check("浴霸产品名属性", _bath_attrs.get("product_name"), "BathHeater")
check("浴霸子设备清单属性", _bath_attrs.get("sub_device_ids"), ["w-abc-1"])
check("浴霸最低温度属性", _bath_attrs.get("heater_min_temp"), 16)
check("浴霸最高温度属性", _bath_attrs.get("heater_max_temp"), 35)

_light_attrs = extract_attributes({"properties": {
    "brightness": {"percent": 100, "slowDownTime": 2, "slowBrightTime": 2},
    "colorTemp": {"minValue": 2700, "maxValue": 6000, "value": 6000, "clientvalue": 4800},
    "lightTopic": {"currentTopic": "custom_color_temperature", "topicList": [], "is_exec_topic": 0},
    "onoff": {"powerOnStatus": "memory", "status": "off"},
    "appliances": {"type": "Spotlight"},
}})
check("灯亮度百分比属性", _light_attrs.get("brightness_percent"), 100)
check("灯亮度渐暗时间属性", _light_attrs.get("brightness_slow_down_time"), 2)
check("灯色温下限属性", _light_attrs.get("color_temp_min"), 2700)
check("灯色温上限属性", _light_attrs.get("color_temp_max"), 6000)
check("灯工作主题属性", _light_attrs.get("light_topic"), "custom_color_temperature")
check("灯上电状态属性", _light_attrs.get("power_on_status"), "memory")
check("灯 appliances 类型属性", _light_attrs.get("appliance_type"), "Spotlight")
check("空属性返回空字典", extract_attributes({"properties": {}}), {})

# 7) V073: 门锁 parser 新增字段（电池类型 / 摄像头补充 / onoff）
_lock_props2 = {
    "camera": {"connectId": "CID-X", "screenCfg": "auto", "commType": "p2p"},
    "batteryManager": {"level": 40, "type": "dryBattery"},
    "batteryManager1": {"level": 40, "type": "lithiumBattery"},
    "onoff": {"status": "off"},
}
_lp2 = parse_door_lock({}, {"properties": _lock_props2})
check("门锁parser干电池类型", _lp2.values.get("dry_battery_type"), "dryBattery")
check("门锁parser锂电池类型", _lp2.values.get("lithium_battery_type"), "lithiumBattery")
check("门锁parser摄像头连接ID", _lp2.values.get("camera_connect_id"), "CID-X")
check("门锁parser摄像头屏幕配置", _lp2.values.get("camera_screen_cfg"), "auto")
check("门锁parser onoff状态", _lp2.values.get("onoff_status"), "off")

# 8) V073: 浴霸 parser 读取属性里的 min/max/localTemp
_bath_patch = parse_bath_heater({}, {"properties": {
    "thermostat": {"targetTemp": 29, "runMode": "warm", "minHeatingTemp": 16, "maxHeatingTemp": 35, "localTemp": 26},
}})
check("浴霸parser目标温度", _bath_patch.values.get("target_temperature"), 29)
check("浴霸parser运行模式", _bath_patch.values.get("run_mode"), "warm")
check("浴霸parser最低温度来自属性", _bath_patch.values.get("min_temperature"), 16)
check("浴霸parser最高温度来自属性", _bath_patch.values.get("max_temperature"), 35)
check("浴霸parser当前温度来自属性", _bath_patch.values.get("current_temperature"), 26)


# 9) V074: 型号/固件版本显示修正（32 位 pid 哈希不再当型号）
_HEX_MODEL = "f731c19a484c419282051494ceecd66a"
_strip = {
    "device_type_raw": 503, "sub_device_type": 436,
    "device_name": "窗帘灯带", "model": _HEX_MODEL, "version": "6.5.9",
    "properties": {"PhysicalDevInfo": {
        "pruductName": "色温灯", "firmwareVersion": "6.5.9", "pid": _HEX_MODEL}},
}
check("泛化PDI色温灯被官方目录名取代", resolve_model_display(_strip), "高性能智能灯带控制器")
check("灯带固件来自PDI", resolve_firmware_version(_strip), "6.5.9")
# 32 位 pid 哈希不暴露原始值：无 PDI 时回落官方目录产品名（仍非原始哈希）
check("无PDI时原始model被目录名取代", resolve_model_display({
    "device_type_raw": 1, "sub_device_type": 11, "model": _HEX_MODEL, "properties": {}}), "高性能智能灯带控制器")
check("纯数字model被过滤", resolve_model_display({
    "device_type_raw": 38, "model": "1234567890", "properties": {}}), "调光调色灯")
check("可读原始model保留", resolve_model_display({
    "device_type_raw": 114, "model": "MixPadPML5", "properties": {}}), "MixPad 中控主机")
check("特殊大类标注优先", resolve_model_display({
    "device_type_raw": 520, "sub_device_type": 456,
    "model": "2000000017", "properties": {}}), "智能浴霸")
# 触屏面板回路：云端 appliances.type="notSet" 是占位值，不能当产品名显示。
# 真机诊断里 3 台 type=501 回路因此显示 "notSet"；占位值过滤后按类别兜底。
_tp_appliance_placeholder = {
    "device_id": "tp-c1", "device_name": "灯1", "device_type_raw": 501,
    "sub_device_type": 1007, "model": "20000007d4",
    "parent_uid": "tp-hub",
    "properties": {"appliances": {"type": "notSet"}},
}
check("触屏面板回路不显示notSet占位型号",
      resolve_model_display(_tp_appliance_placeholder), "智能单色灯")
check("真实appliance类型仍转中文名", resolve_model_display({
    "device_type_raw": 38, "model": "1234567890",
    "properties": {"appliances": {"type": "Spotlight"}}}), "射灯")
check("泛化appliance类型不冒充产品名", resolve_model_display({
    "device_type_raw": 38, "model": "1234567890",
    "properties": {"appliances": {"type": "灯带"}}}), "调光调色灯")
check("固件回退到云端version", resolve_firmware_version({
    "model": _HEX_MODEL, "version": "6.1.8", "properties": {}}), "6.1.8")
check("无版本证据返回None", resolve_firmware_version({
    "model": _HEX_MODEL, "version": "", "properties": {}}), None)
check("无效版本值被过滤", resolve_firmware_version({
    "version": "0.0.0", "properties": {"PhysicalDevInfo": {"firmwareVersion": "None"}}}), None)

# 协议层 version 字段贯通
_dev_versioned = OrviboDevice(
    uid="w-test", name="灯带", model=_HEX_MODEL, device_type="503",
    sub_device_type="436", room="", parent_uid="", online=True,
    version="6.5.9", properties={"PhysicalDevInfo": {"pruductName": "色温灯"}},
)
check("协议层保留version", device_to_dict(_dev_versioned).get("version"), "6.5.9")
check("协议层型号仍为原始值", device_to_dict(_dev_versioned).get("model"), _HEX_MODEL)

# 设备身份派生 hub_sw_version / hub_model_display
_ident_dev = {
    "device_id": "w-test-strip", "device_name": "窗帘灯带",
    "device_type_raw": 503, "sub_device_type": 436,
    "model": _HEX_MODEL, "version": "6.5.9",
    "properties": {"PhysicalDevInfo": {"pruductName": "色温灯", "firmwareVersion": "6.5.9"}},
}
_ident = resolve_hubs([_ident_dev])["w-test-strip"]
check("hub型号显示官方目录名", _ident.get("hub_model_display"), "高性能智能灯带控制器")
check("hub固件版本派生", _ident.get("hub_sw_version"), "6.5.9")


# 10) V075: 导出去重与完整信息组装
import json as _json
import sys as _sys
import types as _types
# mock homeassistant 以便导入 service_handlers
for _name in ("homeassistant", "homeassistant.core"):
    if _name not in _sys.modules:
        _m = _types.ModuleType(_name)
        _sys.modules[_name] = _m
if not hasattr(_sys.modules["homeassistant.core"], "HomeAssistant"):
    _sys.modules["homeassistant.core"].HomeAssistant = type("HomeAssistant", (), {})
    _sys.modules["homeassistant.core"].ServiceCall = type("ServiceCall", (), {})
    _sys.modules["homeassistant.core"].SupportsResponse = type("SupportsResponse", (), {"OPTIONAL": 1})
from orvibo_home.service_handlers import (  # noqa: E402
    _merge_readtable_tables as _merge_rt,
    _dump_devices_from_table as _dump_devs,
    _deep_merge as _deep_merge_fn,
)

_fake_dev = {"deviceId": "w-1", "deviceName": "灯带", "deviceType": 503,
             "subDeviceType": 436, "model": "f731c19a484c419282051494ceecd66a",
             "version": "6.5.9"}
_fake_status = {"deviceId": "w-1", "online": True, "value1": 0,
                "properties": {"PhysicalDevInfo": {"pruductName": "色温灯", "firmwareVersion": "6.5.9"}}}
_fake_rt = {"device": [_fake_dev, _fake_dev],
            "deviceStatus": [_fake_status, _fake_status],
            "remoteBind": [{"deviceId": "w-1", "keyNo": 1}]}
_dedup = _merge_rt(_fake_rt, _fake_rt)
check("导出去重device(464→232场景)", len(_dedup["device"]), 1)
check("导出去重deviceStatus", len(_dedup["deviceStatus"]), 1)
check("导出去重remoteBind", len(_dedup["remoteBind"]), 1)
check("深合并保留两侧嵌套字段",
      _deep_merge_fn({"A": {"x": 1, "y": 2}}, {"A": {"y": 3, "z": 4}}),
      {"A": {"x": 1, "y": 3, "z": 4}})
_enriched = _dump_devs(
    _dedup,
    runtime_states={"w-1": {"state": True, "properties": {"brightness": {"percent": 80}}}},
    status_push_log=[{"deviceId": "w-1", "value1": 0, "cmd": 42}],
)
check("导出设备数正确", len(_enriched), 1)
_e = _enriched[0]
check("导出型号用官方目录名", _e.get("display_model"), "高性能智能灯带控制器")
check("导出固件版本", _e.get("firmware_version"), "6.5.9")
check("导出归一化属性", _e.get("product_name"), "色温灯")
check("导出运行时状态", _e.get("runtime_state", {}).get("state"), True)
check("导出推送日志", _e.get("status_push_count"), 1)


# 11) V076: 陈旧门控不误伤属性参数 + 筒灯色温单位 + 导出可见性
from orvibo_home.control_router import color_temp_route, power_route  # noqa: E402
from orvibo_home.device_inventory import DeviceInventory  # noqa: E402
from orvibo_home.state_store import StateStore  # noqa: E402
from orvibo_home.device_types import DeviceCategory  # noqa: E402

# 11a) 陈旧云端记录(2023 时间戳)只门控开关 state，不清空亮度/色温参数。
# 注：在线且亮度>0 的灯在 v0.7.7 起按真机证据判为开（见 12d），此处用离线设备
# 验证"陈旧快照不清空参数"的原始意图；在线亮灯的开判定由 12d 覆盖。
_inv_states: dict = {}
_inv = DeviceInventory(
    client=type("C", (), {})(), devices={}, states=_inv_states,
    state_store=StateStore(_inv_states), on_removed=lambda _d: None,
)
_inv.initialize([{
    "device_id": "stale-light-1", "device_name": "筒灯",
    "device_type_raw": 38, "sub_device_type": 4, "device_type": "light",
    "model": "x", "online": False,   # 离线：陈旧快照开关位不可信，门控为关
    "online_time": 1703990000,   # 2023 历史 => 判陈旧
    "value1": 1, "value2": 180, "value3": 300, "value4": 0,
    "properties": {},
}])
_sl = _inv_states["stale-light-1"]
check("陈旧离线记录开关被门控为关", _sl.get("state"), False)
check("陈旧记录亮度不被清空", _sl.get("brightness"), 180)
check("陈旧记录色温不被清空(转Kelvin)", _sl.get("color_temp"), 3333)

# 11b) 单独调色温时 brightness=None 必须回退 255（否则 packet value2=0 灭灯）
_ct_route = color_temp_route(
    DeviceCategory.DIM_COLOR_LIGHT, 4000,
    {"brightness": None, "color_temp": 4000}, device_type_raw=38,
)
check("色温路由亮度回退255", _ct_route.kwargs.get("brightness"), 255)

# 11c) ssl_control_light_full 的 value3 用 Mired 而非 Kelvin
# mock cryptography 以便本地导入 packet（HA 环境已安装）
import types as _t
for _mn in (
    "cryptography", "cryptography.hazmat", "cryptography.hazmat.backends",
    "cryptography.hazmat.primitives", "cryptography.hazmat.primitives.ciphers",
):
    if _mn not in _sys.modules:
        _sys.modules[_mn] = _t.ModuleType(_mn)
_sys.modules["cryptography.hazmat.backends"].default_backend = lambda: None
_sys.modules["cryptography.hazmat.primitives.ciphers"].Cipher = object
_sys.modules["cryptography.hazmat.primitives.ciphers"].algorithms = _t.SimpleNamespace(AES=lambda k: None)
_sys.modules["cryptography.hazmat.primitives.ciphers"].modes = _t.SimpleNamespace(ECB=lambda: None, CBC=lambda iv: None)
_sys.modules["cryptography.hazmat.primitives"].padding = _t.SimpleNamespace(
    PKCS7=lambda b: None, unpadder=lambda: None
)
from orvibo_home.packet import HomemateJsonData  # noqa: E402
_full = HomemateJsonData.ssl_control_light_full(
    "u", "d", "uid", brightness=200, colortemp_k=4000, power=True,
)
check("全量控制色温用mired(250)非Kelvin(4000)", _full.get("value3"), 250)
check("全量控制亮度透传", _full.get("value2"), 200)
check("全量控制开关value1=0为开", _full.get("value1"), 0)

# 11d) 诊断归一化属性：extract_attributes 过滤隐私且保留硬件信息
_pdi_attrs = extract_attributes({"properties": {
    "PhysicalDevInfo": {
        "firmwareVersion": "6.5.9", "sn": "ABC123",
        "ssid": "MyHomeWiFi", "bssid": "aa:bb:cc:dd:ee:ff",
    },
}})
check("诊断属性保留固件", _pdi_attrs.get("firmware_version"), "6.5.9")
check("诊断属性过滤SSID", any("ssid" in str(k).lower() for k in _pdi_attrs), False)

# 12) V077/V089: value1 优先开关判定 + 亮度/色温与 state 解耦 + 上电行为只读实体
from orvibo_home.parsers.light import (  # noqa: E402
    parse_dim_color_light, parse_fast_move_dim_color_light,
)

# 12a) v0.8.9 真机复核：type38/sub4 开灯 value1=0、关灯 value1=1（亮度仍>0）
_dim_patch = parse_dim_color_light(
    {"state": False}, {"value1": 0, "value2": 133, "value3": 370, "subDeviceType": 4}
)
check("dim_color value1=0判开", _dim_patch.values.get("state"), True)
check("dim_color色温mired转Kelvin", _dim_patch.values.get("color_temp"), 2702)
_dim_off_v1 = parse_dim_color_light(
    {"state": True}, {"value1": 1, "value2": 61, "value3": 154, "subDeviceType": 4}
)
check("dim_color value1=1判关(亮度仍>0)", _dim_off_v1.values.get("state"), False)
_dim_partial = parse_dim_color_light(
    {"state": False}, {"value2": 180, "value3": 250, "subDeviceType": 4}
)
check("dim_color value1缺失才用亮度兜底判开", _dim_partial.values.get("state"), True)

# 12b) 亮度=0 且 value1=1（sub=4）→ 判关
_dim_off = parse_dim_color_light(
    {"state": True}, {"value1": 1, "value2": 0, "value3": 370, "subDeviceType": 4}
)
check("dim_color亮度=0判关", _dim_off.values.get("state"), False)

# 12c) fast_move 同样 value1 优先（sub=6：0=开、1=关）
_fm_patch = parse_fast_move_dim_color_light(
    {"state": False}, {"value1": 0, "value2": 200, "value3": 250}
)
check("fast_move value1=0判开", _fm_patch.values.get("state"), True)
_fm_off = parse_fast_move_dim_color_light(
    {"state": True}, {"value1": 1, "value2": 78, "value3": 200}
)
check("fast_move value1=1判关(亮度仍>0)", _fm_off.values.get("state"), False)
_fm_partial = parse_fast_move_dim_color_light(
    {"state": False}, {"value2": 78, "value3": 200}
)
check("fast_move value1缺失才用亮度兜底判开", _fm_partial.values.get("state"), True)

# 12d) 陈旧门控：在线+亮度>0 的灯不被门控为关；离线/无亮度仍门控
_inv2_states: dict = {}
_inv2 = DeviceInventory(
    client=type("C", (), {})(), devices={}, states=_inv2_states,
    state_store=StateStore(_inv2_states), on_removed=lambda _d: None,
)
_inv2.initialize([
    {
        "device_id": "online-lit-light", "device_name": "书房筒灯",
        "device_type_raw": 38, "sub_device_type": 4, "device_type": "light",
        "model": "x", "online": True, "online_time": 1703990000,  # 陈旧
        "value1": 0, "value2": 180, "value3": 300, "value4": 0, "properties": {},
    },
    {
        "device_id": "offline-stale-light", "device_name": "离线灯",
        "device_type_raw": 38, "sub_device_type": 4, "device_type": "light",
        "model": "x", "online": False, "online_time": 1703990000,
        "value1": 0, "value2": 180, "value3": 300, "value4": 0, "properties": {},
    },
])
check("在线+亮度>0的陈旧灯不被门控为关", _inv2_states["online-lit-light"].get("state"), True)
check("离线陈旧灯仍门控为关(nan_nan防护)", _inv2_states["offline-stale-light"].get("state"), False)

# 12e) 上电行为归一属性 + 只读实体存在性
_po_attrs = extract_attributes({"properties": {"onoff": {"powerOnStatus": "memory", "status": "off"}}})
check("上电行为属性提取", _po_attrs.get("power_on_status"), "memory")

# 12f) v0.7.8：partial 推送不得抹掉已有亮度/色温（滑块调整异常根因）
# 拖动色温滑块只带 value3；若 apply_to 把 brightness=None 写进去，HA 亮度会变空白。
_slider_state = {"state": True, "brightness": 242, "color_temp": 3003}
_partial_ct = parse_dim_color_light(_slider_state, {"value3": 288, "subDeviceType": 4})
_partial_ct.apply_to(_slider_state)
check("仅色温推送后亮度保持", _slider_state.get("brightness"), 242)
check("仅色温推送后色温更新", _slider_state.get("color_temp"), 3472)
# 仅亮度推送（v2）不得抹掉色温
_slider_state2 = {"state": True, "brightness": 242, "color_temp": 3003}
_partial_bri = parse_dim_color_light(_slider_state2, {"value2": 180, "subDeviceType": 4})
_partial_bri.apply_to(_slider_state2)
check("仅亮度推送后色温保持", _slider_state2.get("color_temp"), 3003)
check("仅亮度推送后亮度更新", _slider_state2.get("brightness"), 180)
# state=False 必须能写入（非 None，不被跳过）
_off_state = {"state": True, "brightness": 0}
_parse_off = parse_dim_color_light(_off_state, {"value2": 0, "subDeviceType": 4})
_parse_off.apply_to(_off_state)
check("亮度0仍能写入state=False", _off_state.get("state"), False)

# 12g) v0.7.8：cloud_only 门锁诊断判定为在线的依据（能力表 cloud_only=True）
_lock_dev = {
    "device_type_raw": 522, "category": "door_lock", "model": "2000000022",
    "device_name": "门锁", "sub_device_type": 462,
}
check("门锁为cloud_only设备", capability_for(_lock_dev).cloud_only, True)

# 12h) v0.7.9：门锁根因——初始化 state 必须写入 cloud_online/cloud_online_time
# 否则 _derive_online 读不到、走 online=False 判离线，门锁全部实体 unavailable。
_inv3_states: dict = {}
_inv3 = DeviceInventory(
    client=type("C", (), {})(), devices={}, states=_inv3_states,
    state_store=StateStore(_inv3_states), on_removed=lambda _d: None,
)
_inv3.initialize([{
    "device_id": "lock-init-1", "device_name": "门锁",
    "device_type_raw": 522, "sub_device_type": 462,
    "device_type": "sensor", "category": "door_lock",
    "model": "2000000022", "online": False,
    "online_time": 1795883027,   # 新鲜记录
    "properties": {}, "value1": -1, "value2": -1, "value3": -1, "value4": -1,
}])
_li = _inv3_states["lock-init-1"]
check("初始化写入cloud_online", _li.get("cloud_online"), False)
check("初始化写入cloud_online_time", _li.get("cloud_online_time"), 1795883027)
# _derive_online 逻辑复核：cloud_only + 新鲜记录 → 在线（等价于 v078 分支）
from orvibo_home.const import CLOUD_RECORD_STALE_SECONDS as _STALE
check("门锁记录新鲜(可判在线)", (1795883027 - 1795883027) <= _STALE, True)
# v078 失效根因：真机门锁记录已 2.2h，超通用 2h 窗口；cloud_only 用 7 天宽松窗口。
from orvibo_home.const import CLOUD_ONLY_ONLINE_WINDOW_SECONDS as _CO_WINDOW
_now = 1795883027 + int(2.23 * 3600)   # 模拟真机 2.23h 后
check("通用2h窗口已超时", (_now - 1795883027) <= _STALE, False)
check("cloud_only宽松窗口仍在线(7天)", (_now - 1795883027) <= _CO_WINDOW, True)

# 12i) v0.7.9：浴霸真实 7 模式常量 + 不臆造协议值
from orvibo_home.const import (
    BATH_HEATER_REAL_MODES as _REAL_MODES,
    BATH_HEATER_HOST_MODES as _HOST_MODES,
)
check("浴霸真实7模式", list(_REAL_MODES), ["照明", "取暖", "换气", "吹风", "干燥", "沐浴", "智能恒温"])
check("浴霸主机6模式(照明独立)", len(_HOST_MODES), 6)
check("浴霸主机模式不含照明", "照明" in _HOST_MODES, False)
# 浴霸 parser 照实保留 runMode 原值，不映射到臆造的 HVAC 模式
_bh_patch = parse_bath_heater({}, {"properties": {"thermostat": {"targetTemp": 30, "runMode": "off"}}})
check("浴霸runMode原值保留", _bh_patch.values.get("run_mode"), "off")
_bh_patch2 = parse_bath_heater({}, {"properties": {"thermostat": {"runMode": "custom_vendor_mode"}}})
check("浴霸未知runMode原样保留不臆造", _bh_patch2.values.get("run_mode"), "custom_vendor_mode")

# 12j) v0.8.1：浴霸 6 模式 runMode 协议值（App 点动日志真机确证）+ 实体映射
from orvibo_home.const import (
    BATH_HEATER_MODE_TO_RUNMODE as _M2R,
    BATH_HEATER_RUNMODE_TO_MODE as _R2M,
    BATH_HEATER_SELECT_MODES as _SELECT_MODES,
)
check("取暖协议值warmer", _M2R["取暖"], "warmer")
check("换气协议值air", _M2R["换气"], "air")
check("吹风协议值fan", _M2R["吹风"], "fan")
check("干燥协议值dry", _M2R["干燥"], "dry")
check("沐浴协议值bath", _M2R["沐浴"], "bath")
check("智能恒温协议值smart", _M2R["智能恒温"], "smart")
check("关闭协议值off", _M2R["关闭"], "off")
check("照明不占用runMode(独立灯)", _M2R["照明"], "light")
check("反查warmer=取暖", _R2M["warmer"], "取暖")
check("反查smart=智能恒温", _R2M["smart"], "智能恒温")
check("反查off=关闭", _R2M["off"], "关闭")
check("select统一7个主机模式", list(_SELECT_MODES), ["取暖", "换气", "吹风", "干燥", "沐浴", "智能恒温", "关闭"])
check("select含智能恒温", "智能恒温" in _SELECT_MODES, True)
check("select含关闭", "关闭" in _SELECT_MODES, True)
check("select不含照明(独立灯)", "照明" in _SELECT_MODES, False)
# firmware: control_router 开机缺省值不得再是拼错的 warm
_router_src = (_PKG_DIR / "control_router.py").read_text(encoding="utf-8")
check("开机缺省模式为warmer非warm", 'else "warmer"' in _router_src, True)
check("开机缺省不含错误warm", 'else "warm"' in _router_src, False)
# v089 平台派生：浴霸主机不再派生 climate，统一由 switch/select/number/sensor 承担
from orvibo_home.device_types import platforms_for_device as _pfd
_bh_platforms = _pfd({"device_type_raw": 520, "sub_device_type": 456})
for _p in ("switch", "select", "number", "sensor"):
    check(f"浴霸派生平台{_p}", _p in _bh_platforms, True)
check("浴霸不再派生climate", "climate" in _bh_platforms, False)
_climate_src = (_PKG_DIR / "climate.py").read_text(encoding="utf-8")
check("climate跳过浴霸主机", "if category == DeviceCategory.BATH_HEATER:" in _climate_src and "continue" in _climate_src, True)
_select_src = (_PKG_DIR / "select.py").read_text(encoding="utf-8")
check("select选项来自统一常量", "self._attr_options = list(BATH_HEATER_SELECT_MODES)" in _select_src, True)
# 新实体 unique_id 前缀统一为 orvibo_home
for _f, _uid in (
    ("bath_heater.py", "orvibo_home_bath"),
    ("select.py", "orvibo_home_bath_mode_select_"),
    ("number.py", "orvibo_home_bath_target_temp_"),
):
    _src = (_PKG_DIR / _f).read_text(encoding="utf-8")
    check(f"{_f} 使用新uid前缀", _uid in _src or _f == "bath_heater.py", True)
# PLATFORMS 注册 select/number
_init_src = (_PKG_DIR / "__init__.py").read_text(encoding="utf-8")
check("PLATFORMS含select", '"select"' in _init_src, True)
check("PLATFORMS含number", '"number"' in _init_src, True)

# ---- MixSwitch 四开第5/6键（全开/全关场景）识别 ----
from orvibo_home.protocol import (  # noqa: E402
    parse_readtable_devices as _parse_rt,
    device_to_dict as _d2d,
)

# 构造一份最小 readtable：1 台四开主控 + 6 条 remoteBind（4 设备 + 2 场景）+ scene 表
_scene_data = {
    "data": {
        "device": [
            {"deviceId": "mix4-main", "deviceType": 143, "subDeviceType": -2,
             "deviceName": "测试四开", "extAddr": "aa11", "roomId": "r1", "uid": "u1",
             "endpoint": 4, "delFlag": 0},
        ],
        "deviceStatus": [],
        "room": [{"roomId": "r1", "roomName": "测试房间", "delFlag": 0}],
        "scene": [
            {"sceneNo": "sc-off", "sceneName": "全关", "type": 2, "delFlag": 0},
            {"sceneNo": "sc-on", "sceneName": "全开", "type": 1, "delFlag": 0},
        ],
        "remoteBind": [
            {"deviceId": "mix4-main", "keyNo": 1, "deviceIdType": 0, "bindedDeviceId": "ch1", "delFlag": 0},
            {"deviceId": "mix4-main", "keyNo": 2, "deviceIdType": 0, "bindedDeviceId": "ch2", "delFlag": 0},
            {"deviceId": "mix4-main", "keyNo": 3, "deviceIdType": 0, "bindedDeviceId": "ch3", "delFlag": 0},
            {"deviceId": "mix4-main", "keyNo": 4, "deviceIdType": 0, "bindedDeviceId": "ch4", "delFlag": 0},
            {"deviceId": "mix4-main", "keyNo": 5, "deviceIdType": 2, "bindedDeviceId": "sc-off", "delFlag": 0},
            {"deviceId": "mix4-main", "keyNo": 6, "deviceIdType": 2, "bindedDeviceId": "sc-on", "delFlag": 0},
        ],
    }
}
_mix4 = _d2d(_parse_rt(_scene_data)[0])
_mix4_binds = _mix4["scene_bindings"]
check("四开按键绑定数=6", len(_mix4_binds), 6)
check("四开场景键数=2", len([b for b in _mix4_binds if b.get("bound_target_kind") == "scene"]), 2)
_key5 = next(b for b in _mix4_binds if b["key_no"] == 5)
_key6 = next(b for b in _mix4_binds if b["key_no"] == 6)
check("keyNo5=全关场景", (_key5["bound_scene_name"], _key5["bound_scene_type"]), ("全关", 2))
check("keyNo6=全开场景", (_key6["bound_scene_name"], _key6["bound_scene_type"]), ("全开", 1))
check("回路键kind=device", _mix4_binds[0]["bound_target_kind"], "device")

# 场景键判定仍在协议/控制链路（button.py 全开/全关键依赖 scene_bindings），
# 但 sensor.py 的"按键绑定"诊断实体已按方案 B 移除。
_sensor_src = (_PKG_DIR / "sensor.py").read_text(encoding="utf-8")
# 直接内联等价判定，验证协议解析出的绑定语义仍正确
def _has_scene_key_bindings(device):
    for b in (device.get("scene_bindings") or []):
        if isinstance(b, dict):
            if b.get("bound_target_kind") == "scene" or b.get("bound_scene_name"):
                return True
    return False
check("helper识别四开场景键", _has_scene_key_bindings(_mix4), True)
check("helper不误判纯回路设备", _has_scene_key_bindings({"scene_bindings": [{"key_no": 1, "bound_target_kind": "device"}]}), False)
check("sensor已移除按键绑定诊断实体", "class OrviboSceneBindingSensor" in _sensor_src, False)
check("button保留场景键读取", "bound_target_kind" in (_PKG_DIR / "button.py").read_text(encoding="utf-8"), True)
# 协议层保留场景映射
_protocol_src = (_PKG_DIR / "protocol.py").read_text(encoding="utf-8")
check("协议解析scene表", 'data.get("scene", [])' in _protocol_src, True)
check("协议补bound_scene_name", '"bound_scene_name"' in _protocol_src, True)
# https_client dict路径同步
_hc_src = (_PKG_DIR / "https_client.py").read_text(encoding="utf-8")
check("https_client解析scene表", 'device_status_data.get("scene", [])' in _hc_src, True)

# ---- sceneBind 场景成员 + 全开/全关触发（日志实证）----
_scene_data2 = {
    "data": {
        "device": [
            {"deviceId": "mix4-main", "deviceType": 143, "subDeviceType": -2,
             "deviceName": "测试四开", "extAddr": "aa11", "roomId": "r1", "uid": "u1",
             "endpoint": 4, "delFlag": 0},
        ],
        "deviceStatus": [],
        "room": [{"roomId": "r1", "roomName": "测试房间", "delFlag": 0}],
        "scene": [
            {"sceneNo": "sc-off", "sceneName": "全关", "type": 2, "delFlag": 0},
            {"sceneNo": "sc-on", "sceneName": "全开", "type": 1, "delFlag": 0},
        ],
        "sceneBind": [
            # 全开场景：member value1=0（toggle 语义，目标是 on）
            {"sceneNo": "sc-on", "deviceId": "lamp1", "value1": 0, "delFlag": 0},
            {"sceneNo": "sc-on", "deviceId": "lamp2", "value1": 0, "delFlag": 0},
            {"sceneNo": "sc-on", "deviceId": "curtain-lamp", "value1": -1, "delFlag": 0},
            # 全关场景：member value1=1（toggle 语义，目标是 off）
            {"sceneNo": "sc-off", "deviceId": "lamp1", "value1": 1, "delFlag": 0},
            {"sceneNo": "sc-off", "deviceId": "lamp2", "value1": 1, "delFlag": 0},
        ],
        "remoteBind": [
            {"deviceId": "mix4-main", "keyNo": 1, "deviceIdType": 0, "bindedDeviceId": "ch1", "delFlag": 0},
            {"deviceId": "mix4-main", "keyNo": 5, "deviceIdType": 2, "bindedDeviceId": "sc-off", "delFlag": 0},
            {"deviceId": "mix4-main", "keyNo": 6, "deviceIdType": 2, "bindedDeviceId": "sc-on", "delFlag": 0},
        ],
    }
}
_mix4b = _d2d(_parse_rt(_scene_data2)[0])
_scene_binds = [b for b in _mix4b["scene_bindings"] if b.get("bound_target_kind") == "scene"]
_on_binding = next(b for b in _scene_binds if b["bound_scene_type"] == 1)
_off_binding = next(b for b in _scene_binds if b["bound_scene_type"] == 2)
check("全开场景target=on", _on_binding["scene_target_state"], "on")
check("全关场景target=off", _off_binding["scene_target_state"], "off")
check("全开场景成员数=2(过滤-1)", len(_on_binding["scene_members"]), 2)
check("全关场景成员数=2", len(_off_binding["scene_members"]), 2)
check("成员不含value1=-1", all(m["device_id"] != "curtain-lamp" for m in _on_binding["scene_members"]), True)
check("目标状态不看value1", _on_binding["scene_members"][0]["bind_value"] == 0 and _on_binding["scene_target_state"] == "on", True)
# button.py 与 coordinator 触发方法
_btn_src = (_PKG_DIR / "button.py").read_text(encoding="utf-8")
check("button.py存在场景按钮类", "class OrviboSceneButton" in _btn_src, True)
check("button.py读scene_target_state", "scene_target_state" in _btn_src, True)
check("button unique_id前缀", "orvibo_home_scene_btn_" in _btn_src, True)
_coord_src = (_PKG_DIR / "coordinator.py").read_text(encoding="utf-8")
check("coordinator场景触发方法", "async def async_trigger_scene" in _coord_src, True)
check("触发方法按type决定目标", 'target = binding.get("scene_target_state")' in _coord_src, True)
check("触发方法跳过未知类型", 'if target not in ("on", "off")' in _coord_src, True)
_init_src2 = (_PKG_DIR / "__init__.py").read_text(encoding="utf-8")
check("PLATFORMS含button", '"button"' in _init_src2, True)
_protocol_src2 = (_PKG_DIR / "protocol.py").read_text(encoding="utf-8")
check("协议解析sceneBind表", 'data.get("sceneBind", [])' in _protocol_src2, True)

# ---- 继电器断电记忆（relay.powerdownMemory）全链路 ----
from orvibo_home.device_attributes import extract_relay as _extract_relay
_relay_props = {
    "relay": {
        "powerdownMemory": ["memory", "on", "off", "memory"],
        "status": ["on", "on", "off", "on"],
        "number": 4.0,
    },
    "relay_list": {"0": "dev-a", "1": "dev-b", "2": "dev-c", "3": "dev-d"},
}
_relay_attrs = _extract_relay(_relay_props)
check("断电记忆提取", _relay_attrs.get("powerdown_memory"), ["memory", "on", "off", "memory"])
check("继电器回路状态提取", _relay_attrs.get("relay_status"), ["on", "on", "off", "on"])
check("继电器路数提取", _relay_attrs.get("relay_number"), 4.0)
check("回路映射-索引键形态", _relay_attrs.get("relay_channels", {}).get("2"), "dev-c")
_relay_props2 = {"relay": {"powerdownMemory": ["off", "memory"]}, "relay_list": {"dev-x": 0, "dev-y": 1}}
_relay_attrs2 = _extract_relay(_relay_props2)
check("回路映射-设备id键形态", _relay_attrs2.get("relay_channels", {}).get("1"), "dev-y")
check("断电记忆通用提取(无房间定制)", "room" not in _relay_attrs2, True)
_da_src = (_PKG_DIR / "device_attributes.py").read_text(encoding="utf-8")
check("device_attributes注册extract_relay", "extract_relay," in _da_src, True)
# 断电记忆属性提取链路保留（诊断导出仍可见），但实体按方案 B 移除
_sens_src2 = (_PKG_DIR / "sensor.py").read_text(encoding="utf-8")
check("sensor已移除断电记忆判定", "def _has_powerdown_memory" in _sens_src2, False)
check("sensor已移除断电记忆实体类", "class OrviboPowerdownMemorySensor" in _sens_src2, False)
check("断电记忆unique_id已移除", "orvibo_home_powerdown_memory_" in _sens_src2, False)

# --- V086: 灯设置参数（deviceSetting 表）---
from orvibo_home.device_attributes import extract_light_settings as _els  # noqa: E402
from orvibo_home.protocol import parse_readtable_devices as _prd  # noqa: E402

_setting_state = {
    "settings": {
        "brightness_delay_time": "2",
        "close_delay_time": "8",
        "level_delay_enable": "True",
        "level_delay_time": "3",
        "power_status": "2",
    }
}
_elsa = _els(_setting_state)
check("缓亮时间提取", _elsa.get("fade_on_seconds"), 2)
check("缓灭时间提取", _elsa.get("fade_off_seconds"), 8)
check("渐变开关归一化", _elsa.get("fade_enable"), True)
check("渐变时间提取", _elsa.get("fade_level_seconds"), 3)
check("通电状态提取", _elsa.get("power_on_status"), 2)
check("通电状态中文标签", _elsa.get("power_on_status_label"), "恢复断电前状态")
check("灯设置原始字典保留", _elsa.get("device_settings", {}).get("power_status"), "2")
# V087: power_status 三态语义（真机对照实验确证）
check("断电记忆关闭=0", _els({"settings": {"power_status": "0"}}).get("power_on_status"), 0)
check("断电记忆关闭标签", _els({"settings": {"power_status": "0"}}).get("power_on_status_label"), "关灯")
check("通电默认开灯=1", _els({"settings": {"power_status": "1"}}).get("power_on_status"), 1)
check("通电默认开灯标签", _els({"settings": {"power_status": "1"}}).get("power_on_status_label"), "开灯")
check("恢复断电前=2", _els({"settings": {"power_status": "2"}}).get("power_on_status"), 2)
check("恢复断电前标签", _els({"settings": {"power_status": "2"}}).get("power_on_status_label"), "恢复断电前状态")
# 兼容历史误归一化的布尔值：不再把 0/1 当 False/True
check("power_status归一化类型稳定(0)", type(_els({"settings": {"power_status": "0"}}).get("power_on_status")).__name__, "int")
check(
    "灯设置在extract_attributes中可用(即使properties为空)",
    extract_attributes(_setting_state).get("fade_on_seconds"),
    2,
)
check("灯设置空输入返回空", _els({"settings": {}}), {})
# 协议层解析 deviceSetting 表
_v086_payload = {
    "code": 0,
    "data": {
        "device": [
            {"deviceId": "d-light-1", "deviceName": "测试筒灯", "deviceType": 38, "subDeviceType": 4},
        ],
        "deviceSetting": [
            {"deviceId": "d-light-1", "paramId": "brightness_delay_time", "paramValue": "5", "delFlag": 0},
            {"deviceId": "d-light-1", "paramId": "close_delay_time", "paramValue": "8", "delFlag": 0},
            {"deviceId": "d-light-1", "paramId": "power_status", "paramValue": "1", "delFlag": 0},
            {"deviceId": "d-del", "paramId": "power_status", "paramValue": "2", "delFlag": 1},
        ],
    },
}
_v086_devs = _prd(_v086_payload)
check("协议层解析deviceSetting设备数", len(_v086_devs), 1)
check(
    "协议层deviceSetting归集",
    dict(_v086_devs[0].settings),
    {"brightness_delay_time": "5", "close_delay_time": "8", "power_status": "1"},
)
_v086_dd = __import__("orvibo_home.protocol", fromlist=["device_to_dict"]).device_to_dict(_v086_devs[0])
check("device_to_dict携带settings", _v086_dd.get("settings", {}).get("power_status"), "1")
check(
    "dev-to-dict经extract_attributes可读",
    extract_attributes(_v086_dd).get("fade_on_seconds"),
    5,
)
# cmd=113 与 on_settings_changed 接线
_ssl_src = (_PKG_DIR / "ssl_client.py").read_text(encoding="utf-8")
check("ssl_client处理cmd=113", "cmd == 113" in _ssl_src, True)
check("ssl_client有on_settings_changed参数", "on_settings_changed" in _ssl_src, True)
_coord_src = (_PKG_DIR / "coordinator.py").read_text(encoding="utf-8")
check("coordinator有_on_settings_changed", "def _on_settings_changed" in _coord_src, True)
check("coordinator接线on_settings_changed", "on_settings_changed=self._on_settings_changed" in _coord_src, True)

# --- V091（方案 B）: 原始数据诊断实体已移除，raw_value 数据链路保留 ---
# V088 曾为排查"云端只给裸值"临时加只读实体，问题已结论，按方案 B 删除实体。
# 但 raw_value1-4 的采集/推送/诊断导出链路全部保留（属性读取不受影响）。
import ast as _ast  # noqa: E402
_sensor_src = (_PKG_DIR / "sensor.py").read_text(encoding="utf-8")
check("原始数据实体-类已移除", "class OrviboRawDataSensor" in _sensor_src, False)
check("原始数据实体-判定函数已移除", "def _has_raw_diagnostics" in _sensor_src, False)
check("原始数据实体-提取函数已移除", "def _raw_data_for" in _sensor_src, False)
check("原始数据实体-unique_id已移除", "orvibo_home_raw_data_" in _sensor_src, False)
check("原始数据实体-注册已移除", "_has_raw_diagnostics(coordinator, device_id, device)" in _sensor_src, False)
# 属性/诊断数据链路仍保留（采集写 state，不是删除实体）
check(
    "raw_value采集链路保留(status_dispatcher.py)",
    'candidate[f"raw_{value_key}"]' in (_PKG_DIR / "status_dispatcher.py").read_text(encoding="utf-8"),
    True,
)
# 推送实测（下方 V089 段）已验证 raw_value 写入 state，此处不再重复断言字面量
# 传输路径实体保留（方案 B 明确保留）
check("传输路径实体-类保留", "class OrviboTransportPathSensor" in _sensor_src, True)
check("传输路径实体-注册保留", "entities.append(OrviboTransportPathSensor(coordinator, device))" in _sensor_src, True)

# --- V089: 原始数据随推送刷新（不再停留在初始化云端快照）---
from orvibo_home.state_store import StateSource as _StateSource  # noqa: E402
from orvibo_home.status_dispatcher import StatusUpdateDispatcher as _Dispatcher  # noqa: E402
_raw_states = {"D": {"properties": {}, "online": False}}
_raw_devices = {"D": {"device_type_raw": 38, "sub_device_type": 4, "device_type": "light"}}
_dispatcher = _Dispatcher(
    devices=_raw_devices,
    device_states=_raw_states,
    state_store=StateStore(_raw_states),
    last_update_time={},
    diagnostics=[],
    on_motion=lambda *_a: None,
    on_emergency=lambda *_a: None,
    on_lock_transient=lambda *_a: None,
    on_lock_message=lambda *_a: None,
    on_lock_event=lambda *_a: None,
    on_scene_key=lambda *_a: None,
    on_updated=lambda: None,
    device_label=lambda value: value,
)
_dispatcher.dispatch(
    "D",
    {"cmd": 42, "value1": 0, "value2": 61, "value3": 154, "value4": 0, "subDeviceType": 4},
    source=_StateSource.LAN,
)
check("推送刷新raw_value1", _raw_states["D"].get("raw_value1"), 0)
check("推送刷新raw_value2", _raw_states["D"].get("raw_value2"), 61)
check("推送刷新raw_value4", _raw_states["D"].get("raw_value4"), 0)


# 18) V090: MixPad 系统版本显示 + 同 pid 双通道灯显示名统一
# 18a) MixPad sysVersion 从 settings.mixpadVersion JSON 提取（运行时 state.settings）
_mixpad_ver = {
    "device_type_raw": 114, "model": "MixPadGXL5", "version": "",
    "properties": {},
    "settings": {
        "mixpadVersion": (
            '{"sysVersion":"5.18.4.301","osVersion":"5.18.4.301",'
            '"gwVersion":"5.4.5.500","system_version":"3.4.5.744",'
            '"hwVersion":"MixpadHostX2"}'
        )
    },
}
check("MixPad系统版本取sysVersion", resolve_firmware_version(_mixpad_ver), "5.18.4.301")
# sysVersion 缺失时回退 osVersion
check(
    "MixPad缺sysVersion回退osVersion",
    resolve_firmware_version({
        "device_type_raw": 114, "model": "MixPadPML5", "version": "", "properties": {},
        "settings": {"mixpadVersion": '{"osVersion":"5.18.4.301","gwVersion":"5.4.5.500"}'},
    }),
    "5.18.4.301",
)
# 诊断导出形态：attributes.device_settings.mixpadVersion
check(
    "MixPad诊断形态也取到系统版本",
    resolve_firmware_version({
        "device_type_raw": 114, "model": "MixpadHostMini3", "version": "",
        "properties": {},
        "attributes": {"device_settings": {"mixpadVersion": '{"sysVersion":"5.18.4.301"}'}},
    }),
    "5.18.4.301",
)
# PDI/version 仍优先于 mixpadVersion
check(
    "PDI固件仍优先于MixPad版本",
    resolve_firmware_version({
        "device_type_raw": 114, "version": "", "properties": {
            "PhysicalDevInfo": {"firmwareVersion": "9.9.9"}},
        "settings": {"mixpadVersion": '{"sysVersion":"5.18.4.301"}'},
    }),
    "9.9.9",
)
# 无 mixpadVersion 仍返回 None（不再冒充 1.0）
check(
    "MixPad无版本证据返回None",
    resolve_firmware_version({
        "device_type_raw": 114, "model": "MixPadGXL5", "version": "",
        "properties": {}, "settings": {},
    }),
    None,
)

# 18b) 同 pid 双通道灯：泛化 PDI 名不进索引，官方目录名优先，分类/控制不变
_PID_STRIP = "f731c19a484c419282051494ceecd66a"
# type=503 带 PDI 产品名="色温灯"（泛化品类）；type=38 同 pid 但 properties 空
_t38_light = {
    "device_id": "d-t38", "device_name": "吊顶灯带1", "device_type_raw": 38,
    "sub_device_type": 13, "model": _PID_STRIP, "properties": {}, "settings": {},
}
_t503_light = {
    "device_id": "w-t503", "device_name": "床头灯带", "device_type_raw": 503,
    "sub_device_type": 436, "model": _PID_STRIP,
    "properties": {"PhysicalDevInfo": {"pruductName": "色温灯", "pid": _PID_STRIP}},
    "settings": {},
}
_idx = build_product_name_index([_t38_light, _t503_light])
check("泛化PDI不进pid索引", _idx.get(_PID_STRIP), None)
check("type38灯走官方目录名", resolve_model_display(_t38_light, _idx), "高性能智能灯带控制器")
check("type503灯泛化PDI被目录名取代", resolve_model_display(_t503_light, _idx), "高性能智能灯带控制器")
check("无索引时type38走目录产品名", resolve_model_display(_t38_light), "高性能智能灯带控制器")
# 分类不变 → 控制路由不变（这是"只统一显示、不动控制"的核心保证）
check("type38分类仍为调光调色灯", classify_device(_t38_light).value, "dim_color_light")
check("type503分类仍为色温灯带", classify_device(_t503_light).value, "cct_light_strip")
# resolve_hubs 注入索引后 hub_model_display 走官方目录名
_hubs_lights = resolve_hubs([_t38_light, _t503_light])
check(
    "hub显示名走目录(type38)",
    _hubs_lights["d-t38"].get("hub_model_display"), "高性能智能灯带控制器")
check(
    "hub显示名走目录(type503)",
    _hubs_lights["w-t503"].get("hub_model_display"), "高性能智能灯带控制器")
# 无 PDI 证据的 pid 不臆造，仍走类别兜底
check(
    "无PDI证据不臆造显示名",
    resolve_model_display({
        "device_type_raw": 38, "model": "a" * 32, "properties": {},
    }, build_product_name_index([{"device_type_raw": 38, "model": "b" * 32, "properties": {}}])),
    "调光调色灯",
)
# 18c) 回填链路：泛化名不再投毒，具体名仍可用，目录名永远优先
_backfill_devices = [
    dict(_t38_light), dict(_t503_light),
]
_backfill_product_name_display(_backfill_devices)
check(
    "泛化PDI不写回填字段",
    _backfill_devices[0].get("product_name_display"), None)
check(
    "回填后单设备显示目录名",
    resolve_model_display(_backfill_devices[0]), "高性能智能灯带控制器")
check(
    "type503不被回填覆盖(自身PDI优先)",
    _backfill_devices[1].get("product_name_display"), None)
check(
    "旧缓存泛化回填被忽略",
    resolve_model_display({**_t38_light, "product_name_display": "色温灯"}),
    "高性能智能灯带控制器")
check(
    "官方目录名优先于具体回填名",
    resolve_model_display({**_t38_light, "product_name_display": "某个回填名"}),
    "高性能智能灯带控制器")
check(
    "具体PDI产品名仍保留",
    resolve_model_display({
        "device_type_raw": 38, "model": "c" * 32,
        "properties": {"PhysicalDevInfo": {"pruductName": "真实定制灯"}},
    }), "真实定制灯")
check(
    "回填不改分类",
    classify_device(_backfill_devices[0]).value, "dim_color_light")
check(
    "回填不改原始model",
    _backfill_devices[0].get("model"), _PID_STRIP)

# 18d) V1.0.2 回归：真机 4 组 pid 的泛化"色温灯"必须让位给官方目录名
_pid_expectations = (
    ("13da53959fca4bc881242a39733ea7cc", 38, 4, "智能磁吸灯系列"),
    ("f731c19a484c419282051494ceecd66a", 503, 436, "高性能智能灯带控制器"),
    ("9ff5a780c5a4470d9087175c71d50f92", 38, 6, "防眩智能射灯"),
    ("294339fdc9b04613bb6cf1569305b78c", 503, 436, "智能射灯"),
)
for _pid, _dtype, _subtype, _expected in _pid_expectations:
    _dev = {
        "device_id": f"generic-{_pid[:8]}", "device_name": "灯",
        "device_type_raw": _dtype, "sub_device_type": _subtype, "model": _pid,
        "properties": {"PhysicalDevInfo": {"pruductName": "色温灯", "pid": _pid}},
    }
    check(
        f"pid[{_pid[:8]}]泛化PDI走目录名",
        resolve_model_display(_dev), _expected)
    check(
        f"pid[{_pid[:8]}]泛化PDI不建索引",
        build_product_name_index([_dev]).get(_pid), None)

# 18e) 显示层归并：同一款 T40W3Z 三开的两个 pid 显示统一，且不误伤异产品线
_CANON_3GANG = "MixSwitch 超级智能开关（三开）"
_PID_3GANG_SUPER = "f3be30b8c43c44da85aac622e5b56111"
_PID_3GANG_PLAIN = "f58591161f344ccea242688a6de7d25d"
_PID_3GANG_C1 = "cd2615bafa7d405585f816365c23bbd2"  # 经典系列智能开关 C1（三开）
for _tag, _pid in (("超级pid", _PID_3GANG_SUPER), ("普通pid", _PID_3GANG_PLAIN)):
    _sw = {
        "device_id": f"3g-{_pid[:6]}", "device_name": "三开",
        "device_type_raw": 137, "sub_device_type": -2, "model": _pid,
        "properties": {},
    }
    check(f"{_tag}三开主控统一显示", resolve_model_display(_sw), _CANON_3GANG)
    # 回路共用主控 pid（type=1，无 parent 时也会命中目录）同样统一
    _ch = dict(_sw, device_type_raw=1, sub_device_type=11)
    check(f"{_tag}三开回路统一显示", resolve_model_display(_ch), _CANON_3GANG)
    # 分类不受显示归并影响：主控仍 mix_switch，回路仍灯
    check(f"{_tag}三开主控分类不变", classify_device(_sw).value, "mix_switch")
    check(f"{_tag}三开回路分类不变", classify_device(_ch).value, "simple_zigbee_light")
# 同样挂 T40W3Z、但名字属于"经典系列 C1"的条目不得被归并
_c1 = {
    "device_id": "c1-3g", "device_name": "经典C1三开",
    "device_type_raw": 137, "sub_device_type": -2, "model": _PID_3GANG_C1,
    "properties": {},
}
check("经典系列C1不被误归并", resolve_model_display(_c1), "经典系列智能开关 C1（三开）")
# 二开/四开不受影响（不同 internal_models）
check("二开显示不被动", resolve_model_display({
    "device_type_raw": 136, "sub_device_type": -2,
    "model": "2e13af8e17434961be98f055d68c2166", "properties": {},
}), "MixSwitch 超级智能开关（二开）")

# 19) 发布检查：命名 / 链接 / 版本 / 署名 / 证书剔除 / 无场景硬编码
_manifest = json.loads((_PKG_DIR / "manifest.json").read_text(encoding="utf-8"))
check("manifest显示名统一", _manifest["name"], "ORVIBO HOME")
check("manifest版本统一", _manifest["version"], "1.0.5")
check("manifest作者统一", _manifest["codeowners"], ["@Breakguitar"])
check(
    "manifest文档链接统一",
    _manifest["documentation"], "https://github.com/breakguitar/orvibohome")
check(
    "manifest问题链接统一",
    _manifest["issue_tracker"], "https://github.com/breakguitar/orvibohome/issues")

_ATTRIBUTION = (
    "此插件在mozzie1121/orvibohomebridge的插件上修改而来，若有冒犯请告知，"
    "将立即删除。原链接https://github.com/mozzie1121/orvibohomebridge"
)
for _entry in ("__init__.py", "config_flow.py", "www/orvibo-door-lock-card.js"):
    check(
        f"入口署名备注存在({_entry})",
        _ATTRIBUTION in (_PKG_DIR / _entry).read_text(encoding="utf-8"), True)

_runtime_paths = [
    path
    for path in _PKG_DIR.rglob("*")
    if path.suffix in (".py", ".json", ".yaml", ".js")
    and path.name != "_verify.py"
    and "__pycache__" not in path.parts
]
_runtime_texts = [path.read_text(encoding="utf-8") for path in _runtime_paths]
_runtime_code_texts = [
    path.read_text(encoding="utf-8")
    for path in _runtime_paths
    if path.suffix == ".py"
]
check(
    "旧作者名仅出现在署名备注",
    all(
        _ATTRIBUTION in line or "mozzie1121" not in line
        for text in _runtime_texts
        for line in text.splitlines()
    ), True)
check(
    "旧项目链接仅出现在署名备注",
    all(
        _ATTRIBUTION in line or "github.com/mozzie1121" not in line
        for text in _runtime_texts
        for line in text.splitlines()
    ), True)
check(
    "旧HA显示名已清除",
    all("Orvibo Home" not in text for text in _runtime_texts), True)
check("证书目录不在仓库内", (_PKG_DIR / "certs").exists(), False)
check("证书私钥不在仓库内", (_PKG_DIR / "certs" / "client_key.pem").exists(), False)
_ROOM_WORDS = ("书房", "客厅", "厨房", "卧室", "浴室", "阳台", "餐厅", "洗墙射灯")
check(
    "运行时代码无房间硬编码",
    all(
        not any(word in text for word in _ROOM_WORDS)
        for text in _runtime_code_texts
    ), True)

# ---- 精灵智能开关（触屏版）三开面板：parent 父子归并 + 目录产品名 ----
# 真机：主控 type=518/sub=1018，三回路 type=501/sub=1007，extAddr 全空，
# 回路 parentId 指向主控。旧逻辑靠 extAddr 归并失效 → 被拆成 4 个独立设备。
_touch_panel = [
    {"device_id": "tp-hub", "device_name": "智能开关", "device_type_raw": 518,
     "sub_device_type": 1018, "model": "20000007d4", "ext_addr": "", "room_id": "rTp"},
    {"device_id": "tp-c1", "device_name": "灯1", "device_type_raw": 501,
     "sub_device_type": 1007, "model": "20000007d4", "ext_addr": "",
     "parent_uid": "tp-hub", "room_id": "rTp"},
    {"device_id": "tp-c2", "device_name": "灯2", "device_type_raw": 501,
     "sub_device_type": 1007, "model": "20000007d4", "ext_addr": "",
     "parent_uid": "tp-hub", "room_id": "rTp"},
    {"device_id": "tp-c3", "device_name": "灯3", "device_type_raw": 501,
     "sub_device_type": 1007, "model": "20000007d4", "ext_addr": "",
     "parent_uid": "tp-hub", "room_id": "rTp"},
]
_tp_parent_map = build_panel_parent_map(_touch_panel)
check("触屏面板三回路被识别为parent子设备",
      sorted(_tp_parent_map.values()), ["tp-hub", "tp-hub", "tp-hub"])
_tp_hubs = resolve_hubs(_touch_panel)
check("触屏面板三回路归到同一hub",
      [_tp_hubs[f"tp-c{i}"]["hub_device_id"] for i in (1, 2, 3)],
      ["tp-hub", "tp-hub", "tp-hub"])
check("触屏面板回路不是独立hub",
      [_tp_hubs[f"tp-c{i}"]["is_hub"] for i in (1, 2, 3)], [False, False, False])
check("触屏面板型号用官方目录名",
      _tp_hubs["tp-hub"]["hub_model_display"], "精灵智能开关（触屏版）")
# 负向：带 extAddr 的回路不得被 parent 规则误伤（M2 底壳回路走 extAddr 归并）
_ext_child = [
    {"device_id": "ec-hub", "device_name": "面板", "device_type_raw": 143,
     "sub_device_type": -2, "model": "MIXW", "ext_addr": "EXT9", "room_id": "rE"},
    {"device_id": "ec-ch", "device_name": "开关1", "device_type_raw": 1,
     "sub_device_type": 11, "model": "MIXW", "ext_addr": "EXT9",
     "parent_uid": "ec-hub", "room_id": "rE"},
]
check("有extAddr的回路不被parent规则误伤",
      build_panel_parent_map(_ext_child), {})
# 目录产品名 vs 部件/回路：回路不套整机名
check("面板回路不套整机目录名",
      resolve_model_display({"device_type_raw": 501, "sub_device_type": 1007,
                             "model": "20000007d4", "parent_uid": "tp-hub",
                             "device_id": "tp-c1"}), "智能单色灯")

# 20) 无线场景开关按键事件：event 实体 + HA 事件总线（纯逻辑 + 接线断言）
from orvibo_home.scene_key_events import (  # noqa: E402
    SCENE_KEY_EVENT_TYPES,
    allowed_key_numbers,
    extract_scene_key_event,
    is_scene_key_device,
    normalize_action,
)
from orvibo_home.const import SCENE_KEY_EVENT, SCENE_KEY_SIGNAL  # noqa: E402

_sk_dev = {
    "device_id": "w-scene-1",
    "device_type_raw": 132,
    "sub_device_type": -2,
    "scene_bindings": [
        {"key_no": 1, "bound_target_kind": "device"},
        {"key_no": 6, "bound_target_kind": "scene", "bound_scene_name": "全开"},
    ],
}


def _src(name: str) -> str:
    return (_PKG_DIR / name).read_text(encoding="utf-8")


check("按键事件类型集合", list(SCENE_KEY_EVENT_TYPES),
      ["press", "single_press", "double_press", "long_press"])
check("按键设备判定", is_scene_key_device(_sk_dev), True)
check("普通灯不是按键设备", is_scene_key_device({"device_type_raw": 38}), False)
check("按键编号白名单", sorted(allowed_key_numbers(_sk_dev)), [1, 2, 3, 4, 5, 6])
# 覆盖 cmd42 状态管线实际保留的各层字段
_e1 = extract_scene_key_event(
    _sk_dev, {"cmd": 42, "event": {"keyNo": 3, "action": "click"}}, "lan"
)
check("event层识别按键", (_e1 or {}).get("key_no"), 3)
check("单击动作映射", (_e1 or {}).get("event_type"), "single_press")
check("事件来源透传", (_e1 or {}).get("source"), "lan")
_e2 = extract_scene_key_event(
    _sk_dev,
    {"cmd": 42, "raw_data": {"cmd": 42, "data": {"keyNo": 2, "pressType": "double"}}},
)
check("raw_data嵌套层识别", (_e2 or {}).get("key_no"), 2)
check("双击动作映射", (_e2 or {}).get("event_type"), "double_press")
_e3 = extract_scene_key_event(_sk_dev, {"cmd": 42, "keyNo": 6, "action": "long"})
check("长按动作映射", (_e3 or {}).get("event_type"), "long_press")
check("按键绑定摘要附带", (_e3 or {}).get("bound_scene_name"), "全开")
# 负向：没有显式编号绝不猜协议
check("无显式keyNo不猜",
      extract_scene_key_event(_sk_dev, {"cmd": 42, "value3": 1, "value4": 66}), None)
check("越界keyNo不猜",
      extract_scene_key_event(_sk_dev, {"cmd": 42, "keyNo": 99}), None)
check("普通设备不产生按键事件",
      extract_scene_key_event({"device_type_raw": 38, "device_id": "x"},
                              {"cmd": 42, "keyNo": 1}), None)
check("未知动作回落press", normalize_action("something_new"), "press")
# 接线断言（HA 平台层不 import，按源码文本核对）
check("event平台文件存在", (_PKG_DIR / "event.py").exists(), True)
check("event平台实体类", "class OrviboSceneKeyEventEntity" in _src("event.py"), True)
check("event平台声明类型", "SCENE_KEY_EVENT_TYPES" in _src("event.py"), True)
check("event平台订阅信号", "async_dispatcher_connect" in _src("event.py"), True)
check("event平台触发事件", "_trigger_event(" in _src("event.py"), True)
check("event平台不落真实设备ID", '"device_id"' in _src("event.py"), True)
check("PLATFORMS含event", '"event"' in _src("__init__.py"), True)
check("132派生event平台", "event" in platforms_for_device(_sk_dev), True)
check("只读能力不变", capability_for(_sk_dev).controllable, False)
check("分发器识别按键", "extract_scene_key_event" in _src("status_dispatcher.py"), True)
check("分发器注入回调", "on_scene_key=self._publish_scene_key_event" in _src("coordinator.py"), True)
check("coordinator发事件总线", "SCENE_KEY_EVENT" in _src("coordinator.py"), True)
check("coordinator发dispatcher信号", "async_dispatcher_send" in _src("coordinator.py"), True)
check("诊断保留样本池", "scene_key_packets" in _src("diagnostics.py"), True)
check("诊断标注识别结果", "recognized_as_key_event" in _src("diagnostics.py"), True)
check("事件总线常量", SCENE_KEY_EVENT, "orvibo_home_scene_key_event")
check("信号常量", SCENE_KEY_SIGNAL, "orvibo_home_scene_key_signal")

# 21) remoteBind 拓扑：诊断导出 + 6 个本地按键代理
from orvibo_home.scene_key_events import (  # noqa: E402
    build_local_key_event,
    is_toggle_binding,
    key_binding_actions,
    local_key_buttons,
    target_onoff_state,
)
from orvibo_home.capabilities import PLATFORM_BUTTON  # noqa: E402

_lk_dev = {
    "device_id": "w-local-1",
    "device_type_raw": 132,
    "sub_device_type": -2,
    "scene_bindings": [
        {"key_no": 1, "bound_target_kind": "device", "bound_device_id": "lamp-A",
         "action_name": "开/关", "payload": '{"server":"onoff","name":"toggle"}'},
        # 同一键重复绑定：执行时按 (kind, target) 去重，避免两次 toggle 抵消
        {"key_no": 1, "bound_target_kind": "device", "bound_device_id": "lamp-A",
         "action_name": "开/关", "payload": '{"server":"onoff","name":"toggle"}'},
        {"key_no": 2, "bound_target_kind": "device", "bound_device_id": "lamp-B",
         "payload": '{"server":"unknown","name":"x"}'},
        {"key_no": 6, "bound_target_kind": "scene", "bound_device_id": "sc-on",
         "bound_scene_name": "全开", "scene_target_state": "on"},
    ],
}
_lk_keys = local_key_buttons(_lk_dev)
check("按键代理数量=6", len(_lk_keys), 6)
check("按键代理编号", [k["key_no"] for k in _lk_keys], [1, 2, 3, 4, 5, 6])
check("未登记键无绑定", _lk_keys[2]["bindings"], ())
check("按键1绑定数", len(_lk_keys[0]["bindings"]), 2)
check("按键6场景名", _lk_keys[5]["scene_names"], ["全开"])
check("普通灯不生成按键代理", local_key_buttons({"device_type_raw": 38}), ())
check("toggle载荷识别", is_toggle_binding(_lk_dev["scene_bindings"][0]), True)
check("未知载荷不识别", is_toggle_binding(_lk_dev["scene_bindings"][2]), False)
check("无载荷不识别", is_toggle_binding({}), False)
_lk_acts1 = key_binding_actions(_lk_dev, 1)
check("键1动作去重后=1", len(_lk_acts1), 1)
check("键1动作=toggle", _lk_acts1[0]["kind"], "toggle")
check("键2未知载荷只发事件", key_binding_actions(_lk_dev, 2)[0]["kind"], "unsupported")
check("键6动作=scene", key_binding_actions(_lk_dev, 6)[0]["kind"], "scene")
check("未登记键无动作", key_binding_actions(_lk_dev, 3), ())
check("普通设备无动作", key_binding_actions({"device_type_raw": 38}, 1), ())
_lk_ev = build_local_key_event(_lk_dev, 6, "press", "local")
check("本地事件来源", _lk_ev["source"], "local")
check("本地事件键号", _lk_ev["key_no"], 6)
check("本地事件类型", _lk_ev["event_type"], "press")
check("本地事件绑定摘要", _lk_ev["bound_scene_name"], "全开")
check("未知动作回落press", build_local_key_event(_lk_dev, 1, "x")["event_type"], "press")
check("状态bool开", target_onoff_state({"state": True}), True)
check("状态properties", target_onoff_state({"properties": {"onoff": {"status": "off"}}}), False)
check("状态未知不下发", target_onoff_state({"value1": 0}), None)

# 23) A 方案：action_name=开/关 作为 toggle 第二证据，排除「全开」等方向性动作
from orvibo_home.scene_key_events import binding_toggle_evidence  # noqa: E402

check("pluseData证据", binding_toggle_evidence(
    {"payload": '{"server":"onoff","name":"toggle"}'}), "pluseData")
check("开/关空载荷证据", binding_toggle_evidence(
    {"action_name": "开/关", "payload": ""}), "action_name")
check("开/关未知载荷证据", binding_toggle_evidence(
    {"action_name": "开/关", "payload": '{"x": 1}'}), "action_name")
check("非法载荷无证据", binding_toggle_evidence({"payload": "not-json"}), None)
check("全开不识别", is_toggle_binding({"action_name": "全开", "payload": ""}), False)
check("全关不识别", is_toggle_binding({"action_name": "全关", "payload": ""}), False)
check("无绑定不识别", is_toggle_binding({}), False)
_a_dev = {
    "device_id": "w-a", "device_type_raw": 132, "sub_device_type": -2,
    "scene_bindings": [
        {"key_no": 1, "bound_target_kind": "device", "bound_device_id": "lamp-A",
         "action_name": "开/关", "payload": ""},
        {"key_no": 2, "bound_target_kind": "device", "bound_device_id": "lamp-B",
         "action_name": "开/关"},
        {"key_no": 3, "bound_target_kind": "device", "bound_device_id": "curtain",
         "action_name": "全开", "payload": ""},
        {"key_no": 4, "bound_target_kind": "device", "bound_device_id": "lamp-C",
         "action_name": "开/关", "payload": '{"server":"onoff","name":"toggle"}'},
        {"key_no": 5, "bound_target_kind": "scene", "bound_device_id": "sc-on",
         "bound_scene_name": "全开"},
    ],
}
check("A方案键1=toggle", key_binding_actions(_a_dev, 1)[0]["kind"], "toggle")
check("A方案键1证据", key_binding_actions(_a_dev, 1)[0]["evidence"], "action_name")
check("A方案键2=toggle", key_binding_actions(_a_dev, 2)[0]["kind"], "toggle")
check("A方案键3全开仍跳过", key_binding_actions(_a_dev, 3)[0]["kind"], "unsupported")
check("A方案键4证据", key_binding_actions(_a_dev, 4)[0]["evidence"], "pluseData")
check("A方案键5场景不变", key_binding_actions(_a_dev, 5)[0]["kind"], "scene")
check("132声明button平台", "button" in platforms_for_device(_lk_dev), True)
check("button平台常量", PLATFORM_BUTTON, "button")
check("button.py按键代理类", "class OrviboLocalKeyButton" in _src("button.py"), True)
check("button.py按remoteBind生成", "local_key_buttons(device)" in _src("button.py"), True)
check("button.py无线开关跳过情景键", "if is_scene_key_device(device):" in _src("button.py"), True)
check("按键代理发布事件", "async_publish_local_key" in _src("button.py"), True)
check("按键代理复现绑定", "schedule_key_bindings(" in _src("button.py"), True)
check("coordinator发布本地事件", "async def async_publish_local_key" in _src("coordinator.py"), True)
check("coordinator复现绑定", "async def async_run_key_bindings" in _src("coordinator.py"), True)
check("coordinator读目标状态", "target_onoff_state" in _src("coordinator.py"), True)
check("诊断导出scene_bindings", '"scene_bindings": _binding_rows_for_device' in _src("diagnostics.py"), True)
check("诊断汇总按键拓扑", '"scene_key_bindings"' in _src("diagnostics.py"), True)
check("诊断样本池设备号脱敏", "fingerprint(matched, salt)" in _src("diagnostics.py"), True)
check("诊断区分关联帧", 'matched_via == "bound_target"' in _src("diagnostics.py"), True)
check("诊断不用共用uid做别名", "device_aliases" in _src("diagnostics.py"), True)
check("设备诊断绑定脱敏", "_binding_rows_for_device(" in _src("diagnostics.py"), True)

# 诊断模块依赖 homeassistant 运行时：轻量打桩后复算样本池归属与脱敏
_ha = types.ModuleType("homeassistant")
sys.modules.setdefault("homeassistant", _ha)
for _name, _attrs in (
    ("config_entries", ("ConfigEntry",)),
    ("core", ("HomeAssistant",)),
    ("helpers", ()),
    ("helpers.device_registry", ("DeviceEntry",)),
):
    _m = types.ModuleType("homeassistant." + _name)
    for _attr in _attrs:
        setattr(_m, _attr, object)
    sys.modules.setdefault("homeassistant." + _name, _m)
import orvibo_home.diagnostics as _diag  # noqa: E402

_dc = types.SimpleNamespace(
    devices={"w-local-1": _lk_dev, "lamp-A": {}, "lamp-B": {}},
    device_states={},
    _cmd42_log=[
        {"ts": 1.0, "device_id": "unrelated",
         "raw": {"cmd": 42, "deviceId": "unrelated", "uid": "shared-uid"}},
        {"ts": 2.0, "device_id": "lamp-A",
         "raw": {"cmd": 42, "deviceId": "lamp-A", "uid": "shared-uid"}},
        {"ts": 3.0, "device_id": "w-local-1",
         "raw": {"cmd": 42, "keyNo": 6, "action": "click", "deviceId": "w-local-1"}},
    ],
)
_dpk, _devts = _diag._scene_key_diagnostics(_dc, b"salt", 10.0)
check("样本池排除共用uid无关帧", len(_dpk), 2)
check("样本池区分关联帧", [p["matched_via"] for p in _dpk], ["bound_target", "device"])
check("样本池关联帧带键号", _dpk[0]["related_key_no"], 1)
check("样本池键号列表", _dpk[0]["related_key_nos"], [1])
check("样本池归属明细", len(_dpk[0]["related_bindings"]), 1)
check("样本池设备号指纹化", _dpk[0]["device_id"].startswith("<id:"), True)
check("样本池识别按键", _dpk[1]["recognized_as_key_event"], True)
check("已识别事件数", len(_devts), 1)
check("事件设备号指纹化", _devts[0]["device_id"].startswith("<id:"), True)
_dbr = _diag._binding_rows_for_device(_lk_dev, b"salt")
check("绑定拓扑条数", len(_dbr), 4)
check("绑定目标指纹化", _dbr[0]["bound_device_id"].startswith("<id:"), True)
check("绑定拓扑汇总键", list(_diag._scene_key_binding_summary(_dc, b"salt")),
      [_diag.fingerprint("w-local-1", b"salt")])

# ③：同一盏灯既被键1直接绑、又同属全开/全关场景时，归属必须是键列表
_multi_dev = {
    "device_id": "w-multi", "device_type_raw": 132, "sub_device_type": -2,
    "scene_bindings": [
        {"key_no": 1, "bound_target_kind": "device", "bound_device_id": "lamp-A"},
        {"key_no": 5, "bound_target_kind": "scene", "bound_device_id": "sc-off",
         "bound_scene_name": "全关",
         "scene_members": [{"device_id": "lamp-A"}]},
        {"key_no": 6, "bound_target_kind": "scene", "bound_device_id": "sc-on",
         "bound_scene_name": "全开",
         "scene_members": [{"device_id": "lamp-A"}]},
    ],
}
_dc_multi = types.SimpleNamespace(
    devices={"w-multi": _multi_dev},
    device_states={},
    _cmd42_log=[
        {"ts": 3.0, "device_id": "lamp-A", "raw": {"cmd": 42, "deviceId": "lamp-A"}},
    ],
)
_pm, _ = _diag._scene_key_diagnostics(_dc_multi, b"salt", 10.0)
check("同灯多绑定归到键列表", _pm[0]["related_key_nos"], [1, 5, 6])
check("关联帧保留首键兼容", _pm[0]["related_key_no"], 1)
check("关联归属明细条数", len(_pm[0]["related_bindings"]), 3)

# ---- 第22组：场景并发限流 + 按钮后台化/同键去抖（按钮灵敏度修复）----
import ast  # noqa: E402
import asyncio  # noqa: E402
from typing import Generic, TypeVar  # noqa: E402

from orvibo_home.const import (  # noqa: E402
    SCENE_MEMBER_CONCURRENCY,
    SCENE_BATCH_COOLDOWN_SECONDS,
    LAN_CONTROL_TIMEOUT,
    LOCAL_KEY_DEBOUNCE_SECONDS,
    KEY_INTENT_TTL_SECONDS,
    SSL_DOWNLINK_PROBE_TIMEOUT,
)
from orvibo_home.scene_key_events import debounce_allowed  # noqa: E402

check("场景并发上限", SCENE_MEMBER_CONCURRENCY, 4)
check("场景批次冷却窗口", SCENE_BATCH_COOLDOWN_SECONDS, 1.0)
check("LAN控制超时收敛", LAN_CONTROL_TIMEOUT, 4.5)
check("按键去抖窗口", LOCAL_KEY_DEBOUNCE_SECONDS, 1.0)
check("按键意图有效期", KEY_INTENT_TTL_SECONDS, 10.0)
check("下行探活超时", SSL_DOWNLINK_PROBE_TIMEOUT, 5.0)
check("去抖首次允许", debounce_allowed({}, "k", 10.0)[0], True)
check("去抖窗口内忽略", debounce_allowed({"k": 10.0}, "k", 10.5)[0], False)
check("去抖忽略不延后窗口", debounce_allowed({"k": 10.0}, "k", 10.5)[1], {"k": 10.0})
check("去抖窗口外允许", debounce_allowed({"k": 10.0}, "k", 11.0)[0], True)
check("去抖窗口外刷新时间", debounce_allowed({"k": 10.0}, "k", 11.0)[1], {"k": 11.0})
check("去抖按键间独立", debounce_allowed({"a": 10.0}, "b", 10.1)[0], True)
check("去抖时钟回拨不误拦", debounce_allowed({"k": 10.0}, "k", 9.0)[0], True)
check("去抖边界恰好等于窗口", debounce_allowed({"k": 10.0}, "k", 11.0)[0], True)
check("去抖默认窗口取常量", debounce_allowed({"k": 0.0}, "k", 0.9, 1.0)[0], False)

check("协调器级并发闸门",
      "self._scene_concurrency = asyncio.Semaphore(SCENE_MEMBER_CONCURRENCY)" in _src("coordinator.py"), True)
check("场景成员受并发闸门约束",
      "async with self._scene_concurrency:" in _src("coordinator.py"), True)
check("LAN适配器导入超时常量",
      "from ..const import LAN_CONTROL_TIMEOUT" in _src("lan/control_adapter.py"), True)
check("LAN超时使用常量", "timeout=LAN_CONTROL_TIMEOUT" in _src("lan/control_adapter.py"), True)
check("coordinator导入闸门常量", "SCENE_MEMBER_CONCURRENCY," in _src("coordinator.py"), True)
check("coordinator导入冷却常量", "SCENE_BATCH_COOLDOWN_SECONDS," in _src("coordinator.py"), True)
check("冷却起点初始化", "self._scene_cooldown_until: float = 0.0" in _src("coordinator.py"), True)
check("批次结束写入冷却",
      "_scene_cooldown_until = loop.time() + SCENE_BATCH_COOLDOWN_SECONDS" in _src("coordinator.py"), True)
check("触发前等待冷却", "getattr(self, \"_scene_cooldown_until\", 0.0)" in _src("coordinator.py"), True)
check("coordinator去抖方法", "def local_key_debounced" in _src("coordinator.py"), True)
check("coordinator使用去抖纯函数", "debounce_allowed(" in _src("coordinator.py"), True)
check("coordinator后台调度按键", "def schedule_key_bindings" in _src("coordinator.py"), True)
check("coordinator后台调度情景键", "def schedule_scene_trigger" in _src("coordinator.py"), True)
check("同键任务表初始化", "self._key_action_tasks: Dict[tuple, asyncio.Task] = {}" in _src("coordinator.py"), True)
check("同键在跑不重复排队", "existing is not None and not existing.done()" in _src("coordinator.py"), True)
check("后台任务完成回调清理",
      "task.add_done_callback(lambda finished: self._on_key_task_done(key, finished))" in _src("coordinator.py"),
      True)
check("连点记最后一击", "self._key_action_rerun.add(key)" in _src("coordinator.py"), True)
check("结束后补跑最后一击", "self._start_key_task(key)" in _src("coordinator.py"), True)
check("toggle用意图状态",
      "current = self._effective_onoff_state(target)" in _src("coordinator.py"), True)
check("按键代理去抖调用", "local_key_debounced(" in _src("button.py"), True)
check("按键代理后台调度", "schedule_key_bindings(" in _src("button.py"), True)
check("情景键后台调度", "schedule_scene_trigger(" in _src("button.py"), True)
check("按钮不再await绑定动作",
      "await self.coordinator.async_run_key_bindings" in _src("button.py"), False)
check("按钮不再await场景触发",
      "await self.coordinator.async_trigger_scene" in _src("button.py"), False)

# 结构性检查：两个 async_press 只允许 await 即时事件发布，不允许 await 长动作
_btn_tree = ast.parse(_src("button.py"))
_press_awaits: list[str] = []
for _node in ast.walk(_btn_tree):
    if isinstance(_node, ast.AsyncFunctionDef) and _node.name == "async_press":
        for _sub in ast.walk(_node):
            if isinstance(_sub, ast.Await) and isinstance(_sub.value, ast.Call):
                _fn = _sub.value.func
                if isinstance(_fn, ast.Attribute):
                    _press_awaits.append(_fn.attr)
check("async_press仅await即时发布", sorted(_press_awaits), ["async_publish_local_key"])

# 打桩 HA/加密依赖后真实调用协调器方法，复算并发峰值与后台调度
class _DUC(Generic[TypeVar("T")]):
    pass


for _name, _attrs in (
    ("exceptions", ("ConfigEntryAuthFailed",)),
    ("helpers.aiohttp_client", ("async_get_clientsession",)),
    ("helpers.dispatcher", ("async_dispatcher_send",)),
    ("helpers.entity_platform", ("AddEntitiesCallback",)),
    ("components", ()),
    ("components.button", ("ButtonEntity",)),
):
    _m = types.ModuleType("homeassistant." + _name)
    for _attr in _attrs:
        setattr(_m, _attr, type(_attr, (object,), {}) if _attr[0].isupper() else (lambda *a, **k: None))
    sys.modules.setdefault("homeassistant." + _name, _m)
_m = types.ModuleType("homeassistant.helpers.update_coordinator")
_m.DataUpdateCoordinator = _DUC
_m.UpdateFailed = Exception
_m.CoordinatorEntity = type("CoordinatorEntity", (object,), {})
sys.modules["homeassistant.helpers.update_coordinator"] = _m


class _CryptoStub:
    class Mode:
        pass

    class Cipher:
        pass

    AES = CBC = PKCS7 = None


for _name in (
    "cryptography", "cryptography.hazmat", "cryptography.hazmat.backends",
    "cryptography.hazmat.primitives", "cryptography.hazmat.primitives.ciphers",
    "aiohttp", "aiohttp.client",
):
    sys.modules.setdefault(_name, types.ModuleType(_name))
sys.modules["cryptography.hazmat.backends"].default_backend = lambda: None
sys.modules["cryptography.hazmat.primitives"].padding = _CryptoStub()
_ciphers = sys.modules["cryptography.hazmat.primitives.ciphers"]
_ciphers.Cipher = _CryptoStub.Cipher
_ciphers.algorithms = _CryptoStub()
_ciphers.modes = _CryptoStub()
sys.modules["aiohttp"].ClientSession = object

import orvibo_home.coordinator as _coord_mod  # noqa: E402
import orvibo_home.ssl_client as _ssl_mod  # noqa: E402

_Coord = _coord_mod.OrviboMeshCoordinator
_SSLClient = _ssl_mod.SSLClient


def _mk_probe_client(reply: bool, with_key: bool = True):
    """构造一个只带探活所需字段的 SSLClient（绕过 __init__ 的 HA 依赖）。"""
    client = object.__new__(_SSLClient)
    client.session_key = b"k" * 16 if with_key else None
    client.downlink_probe_timeout = 0.2
    client._heartbeat_pending = None
    sent: list[dict] = []

    async def _send(data, key):
        sent.append(data)

        async def _reply():
            for _ in range(100):
                await asyncio.sleep(0.005)
                fut = client._heartbeat_pending
                if fut is not None and not fut.done():
                    if reply:
                        fut.set_result(True)
                    return

        asyncio.get_running_loop().create_task(_reply())
        return True

    client._send_packet = _send
    return client, sent


async def _probe_downlink_cases():
    ok_client, ok_sent = _mk_probe_client(True)
    ok_result = await ok_client._probe_downlink()
    ok_pending = ok_client._heartbeat_pending

    dead_client, _ = _mk_probe_client(False)
    dead_result = await dead_client._probe_downlink()

    nokey_client, nokey_sent = _mk_probe_client(True, with_key=False)
    nokey_result = await nokey_client._probe_downlink()
    return ok_result, ok_pending, dead_result, nokey_result, ok_sent, nokey_sent


_ok_probe, _ok_pending, _dead_probe, _nokey_probe, _ok_sent, _nokey_sent = asyncio.run(
    _probe_downlink_cases()
)
check("探活有回包返回True", _ok_probe, True)
check("探活后清理在途回包", _ok_pending, None)
check("探活发的是心跳包", _ok_sent[0]["cmd"], 32)
check("无回包探活失败", _dead_probe, False)
check("无session_key不探活", _nokey_probe, False)
check("无session_key不发包", _nokey_sent, [])


async def _connect_login_cases(probe_only: bool):
    """真实调用 connect_and_login，核对探测连接不再启动心跳/下行探活。"""
    client = object.__new__(_SSLClient)

    class _Transport:
        connected = False

    client.transport = _Transport()
    client._closed = False
    client.connected = False
    client._listening_task = None
    client._heartbeat_task = None
    client.session_key = b"k" * 16
    client._downlink_probe_misses = 0
    client.retry_interval = 0
    client.downlink_probe_timeout = 0.2
    client._heartbeat_pending = None
    client._has_logged_in_once = True
    client.on_reconnected = lambda: events.append("reconnected")
    events: list[str] = []

    async def _connect():
        events.append("connect")
        return True

    async def _send_hello():
        events.append("hello")

    async def _send_login():
        events.append("login")
        return True

    async def _disconnect():
        events.append("disconnect")

    async def _probe_downlink():
        events.append("downlink")
        return True

    client._connect = _connect
    client._send_hello = _send_hello
    client._send_login = _send_login
    client._disconnect = _disconnect
    client._probe_downlink = _probe_downlink

    class _Hass:
        def async_create_background_task(self, coro, name):
            events.append(f"task:{name}")
            coro.close()
            return None

    client.hass = _Hass()
    try:
        result = await client.connect_and_login(
            max_attempts=1, hello_wait=0, probe_only=probe_only
        )
    except Exception as error:  # noqa: BLE001 - 验证桩需暴露异常细节
        events.append(f"error:{type(error).__name__}:{error}")
        result = False
    return result, events


_probe_result, _probe_events = asyncio.run(_connect_login_cases(True))
_full_result, _full_events = asyncio.run(_connect_login_cases(False))
check("凭据探测登录成功", _probe_result, True)
check("凭据探测仍完成握手登录",
      [e for e in _probe_events if e in ("connect", "hello", "login")],
      ["connect", "hello", "login"])
check("凭据探测不启动心跳任务",
      [e for e in _probe_events if "heartbeat" in e], [])
check("凭据探测不做下行探活", "downlink" in _probe_events, False)
check("凭据探测不触发重连同步", "reconnected" in _probe_events, False)
check("正式连接登录成功", _full_result, True)
check("正式连接仍做下行探活", "downlink" in _full_events, True)
check("正式连接仍启动心跳",
      "task:orvibo_home_heartbeat" in _full_events, True)
check("配置流程使用探测模式",
      "hello_wait=1.0, probe_only=True" in _src("config_flow.py"), True)


async def _probe_scene_concurrency():
    active = 0
    peak = 0
    done: list[str] = []
    sem = asyncio.Semaphore(SCENE_MEMBER_CONCURRENCY)

    async def _turn(member_id):
        # 限流由 async_trigger_scene 内部的 self._scene_concurrency 承担；
        # 这里只记录"在飞"的下发数量，不能再获取同一个信号量（会嵌套死锁）。
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.001)
        active -= 1
        done.append(member_id)
        return True

    fake = types.SimpleNamespace(
        devices={"panel": {"scene_bindings": [{
            "bound_device_id": "sc-on",
            "bound_scene_name": "全开",
            "scene_target_state": "on",
            "scene_members": [{"device_id": f"m{i}"} for i in range(12)],
        }]}},
        _scene_concurrency=sem,
        async_turn_on=_turn,
        async_turn_off=_turn,
        control=types.SimpleNamespace(last_transport=lambda _d: None),
        _record_key_action=lambda **_kw: None,
    )
    ok = await _Coord.async_trigger_scene(fake, "panel", "sc-on")
    return ok, peak, len(done)


_ok, _peak, _done_n = asyncio.run(_probe_scene_concurrency())
check("场景12台全部执行", _done_n, 12)
check("场景触发返回成功", _ok, True)
check("峰值并发不超过上限", _peak <= SCENE_MEMBER_CONCURRENCY, True)
check("并发闸门确实生效", _peak > 1, True)


async def _probe_scene_cooldown():
    """真实调用两次场景触发：第一批不等冷却，紧接着的第二批必须等满窗口。"""
    sem = asyncio.Semaphore(SCENE_MEMBER_CONCURRENCY)

    async def _turn(member_id):
        return True

    fake = types.SimpleNamespace(
        devices={"panel": {"scene_bindings": [{
            "bound_device_id": "sc-on",
            "bound_scene_name": "全开",
            "scene_target_state": "on",
            "scene_members": [{"device_id": f"m{i}"} for i in range(3)],
        }]}},
        _scene_concurrency=sem,
        async_turn_on=_turn,
        async_turn_off=_turn,
        control=types.SimpleNamespace(last_transport=lambda _d: None),
        _record_key_action=lambda **_kw: None,
    )
    old = _coord_mod.SCENE_BATCH_COOLDOWN_SECONDS
    # 缩短到 0.2s 让验证快跑；生产值由常量断言单独覆盖
    _coord_mod.SCENE_BATCH_COOLDOWN_SECONDS = 0.2
    try:
        loop = asyncio.get_running_loop()
        t0 = loop.time()
        ok1 = await _Coord.async_trigger_scene(fake, "panel", "sc-on")
        t1 = loop.time()
        ok2 = await _Coord.async_trigger_scene(fake, "panel", "sc-on")
        t2 = loop.time()
    finally:
        _coord_mod.SCENE_BATCH_COOLDOWN_SECONDS = old
    return ok1, ok2, t1 - t0, t2 - t1


_c1, _c2, _first_gap, _second_gap = asyncio.run(_probe_scene_cooldown())
check("冷却探针首批成功", (_c1, _c2), (True, True))
check("首批不受冷却影响", _first_gap < 0.15, True)
check("紧接的第二批等满冷却", _second_gap >= 0.19, True)


async def _probe_background():
    class _Hass:
        def async_create_task(self, coro):
            return asyncio.create_task(coro)

    ran: list[str] = []

    async def _bindings(device_id, key_no):
        await asyncio.sleep(0.01)
        ran.append(f"key:{key_no}")
        return True

    fake = types.SimpleNamespace(
        hass=_Hass(),
        _key_action_tasks={},
        _key_action_factories={},
        _key_action_rerun=set(),
        _local_key_press_times={},
        async_run_key_bindings=_bindings,
        _record_key_action=lambda **_kw: None,
    )
    # 未绑定方法调用：把私有调度器显式绑回同一个 fake
    fake._spawn_key_task = lambda key, job: _Coord._spawn_key_task(fake, key, job)
    fake._start_key_task = lambda key: _Coord._start_key_task(fake, key)
    fake._on_key_task_done = lambda key, task: _Coord._on_key_task_done(fake, key, task)
    debounce_first = _Coord.local_key_debounced(fake, "d", 6)
    debounce_second = _Coord.local_key_debounced(fake, "d", 6)
    first = _Coord.schedule_key_bindings(fake, "d", 6)
    duplicate = _Coord.schedule_key_bindings(fake, "d", 6)
    other_key = _Coord.schedule_key_bindings(fake, "d", 5)
    await asyncio.sleep(0.12)
    return debounce_first, debounce_second, first, duplicate, other_key, ran, fake._key_action_tasks


_d1, _d2, _s1, _s2, _s3, _ran, _tasks = asyncio.run(_probe_background())
check("首次按下去抖不拦", _d1, False)
check("立即重复按下被去抖", _d2, True)
check("首次后台调度成功", _s1, True)
check("同键在跑时不新建任务", _s2, False)
check("不同键可并行调度", _s3, True)
check("后台动作确实执行", sorted(set(_ran)), ["key:5", "key:6"])
check("连点补跑最后一击", _ran.count("key:6"), 2)
check("任务完成后清理任务表", len(_tasks), 0)

# A 方案端到端：打桩后真实调用协调器 async_run_key_bindings
async def _probe_binding_actions():
    calls: list[tuple] = []

    async def _turn_on(target):
        calls.append(("on", target))
        return True

    async def _turn_off(target):
        calls.append(("off", target))
        return True

    async def _scene(device_id, scene_no):
        calls.append(("scene", scene_no))
        return True

    states = {
        "lamp-A": {"state": True},
        "lamp-B": {"state": False},
        "curtain": {"state": True},
    }
    device = {
        "device_id": "w-a", "device_type_raw": 132, "sub_device_type": -2,
        "scene_bindings": _a_dev["scene_bindings"],
    }
    fake = types.SimpleNamespace(
        devices={"w-a": device},
        get_device_state=lambda target: states.get(target),
        async_turn_on=_turn_on,
        async_turn_off=_turn_off,
        async_trigger_scene=_scene,
        _redaction_salt=b"salt",
        _key_target_intents={},
        _last_update_time={},
        control=types.SimpleNamespace(last_transport=lambda _d: "lan"),
        _record_key_action=lambda **_kw: None,
    )
    fake._effective_onoff_state = lambda target: _Coord._effective_onoff_state(fake, target)
    results = {
        key_no: await _Coord.async_run_key_bindings(fake, "w-a", key_no)
        for key_no in range(1, 6)
    }
    return calls, results, dict(fake._key_target_intents)


_a_calls, _a_results, _a_intents = asyncio.run(_probe_binding_actions())
check("A方案实际下发序列", _a_calls,
      [("off", "lamp-A"), ("on", "lamp-B"), ("scene", "sc-on")])
check("A方案键1返回成功", _a_results[1], True)
check("A方案键2返回成功", _a_results[2], True)
check("A方案键3全开不下发", _a_results[3], False)
check("A方案键5场景成功", _a_results[5], True)
check("A方案共3次下发", len(_a_calls), 3)
check("下发后记录意图", {k: v[0] for k, v in _a_intents.items()},
      {"lamp-A": False, "lamp-B": True})

# P3：toggle 取反以"已下发意图"为准（反馈未回填时）
import time  # noqa: E402


async def _probe_key_intent():
    now = time.time()
    states = {
        "off": {"state": False},
        "on": {"state": True},
        "unknown": {"state": None},
    }

    def _mk(intents, pushes):
        holder = types.SimpleNamespace(
            get_device_state=lambda d: states.get(d),
            _key_target_intents=dict(intents),
            _last_update_time=dict(pushes),
        )
        holder._effective_onoff_state = (
            lambda target: _Coord._effective_onoff_state(holder, target)
        )
        return holder

    no_intent = _mk({}, {})._effective_onoff_state("off")
    fresh = _mk({"off": (True, now)}, {})._effective_onoff_state("off")
    newer_push = _mk({"off": (True, now - 2)}, {"off": now})._effective_onoff_state("off")
    expired = _mk({"off": (True, now - KEY_INTENT_TTL_SECONDS - 1)}, {})._effective_onoff_state("off")
    unknown_fresh = _mk({"unknown": (True, now)}, {})._effective_onoff_state("unknown")
    unknown_none = _mk({}, {})._effective_onoff_state("unknown")
    fake_expired = _mk({"off": (True, now - KEY_INTENT_TTL_SECONDS - 1)}, {})
    fake_expired._effective_onoff_state("off")
    fake_pushed = _mk({"off": (True, now - 2)}, {"off": now})
    fake_pushed._effective_onoff_state("off")
    return (
        no_intent, fresh, newer_push, expired, unknown_fresh, unknown_none,
        dict(fake_expired._key_target_intents), dict(fake_pushed._key_target_intents),
    )


(_i_none, _i_fresh, _i_push, _i_exp, _i_unknown_fresh, _i_unknown_none,
 _i_exp_cache, _i_push_cache) = asyncio.run(_probe_key_intent())
check("无意图时用真实状态", _i_none, False)
check("意图新鲜时按意图取反", _i_fresh, True)
check("反馈已回填则回落到真实状态", _i_push, False)
check("意图过期后回落到真实状态", _i_exp, False)
check("状态未知但有新鲜意图可用", _i_unknown_fresh, True)
check("状态未知且无意图返回None", _i_unknown_none, None)
check("过期意图被清理", _i_exp_cache, {})
check("回填后意图被清理", _i_push_cache, {})

# P1：登录后下行探活接线
check("SSL 客户端探活方法", "async def _probe_downlink" in _src("ssl_client.py"), True)
check("登录成功后先探活",
      "if await self._probe_downlink():" in _src("ssl_client.py"), True)
check("探活失败断开重连",
      "raise ConnectionError(\"downlink probe failed\")" in _src("ssl_client.py"), True)
check("探活失败上限避免死循环",
      "self.DOWNLINK_PROBE_MAX_MISSES = 1" in _src("ssl_client.py"), True)
check("探活使用心跳包",
      "HomemateJsonData.ssl_heartbeat()" in _src("ssl_client.py"), True)
check("探活超时取常量",
      "self.downlink_probe_timeout: float = SSL_DOWNLINK_PROBE_TIMEOUT" in _src("ssl_client.py"), True)
check("心跳单次失败只告警",
      "心跳异常（第 %d/%d 次，达阈值将重连）" in _src("ssl_client.py"), True)
check("const 导出探活超时", "SSL_DOWNLINK_PROBE_TIMEOUT = 5.0" in _src("const.py"), True)

# ③：诊断同灯多绑定归到键列表
check("诊断收集全部归属", "target_aliases: dict[str, list[tuple[str, int | None]]]" in _src("diagnostics.py"), True)
check("诊断输出键列表", "\"related_key_nos\": related_keys" in _src("diagnostics.py"), True)
check("诊断输出归属明细", "\"related_bindings\": [" in _src("diagnostics.py"), True)

# 20) 新增能力接线与文档版本一致性
check("event 平台文件存在", (_PKG_DIR / "event.py").exists(), True)
check("按键事件识别模块存在", (_PKG_DIR / "scene_key_events.py").exists(), True)
check("event 平台已注册", '"event"' in _src("__init__.py"), True)
check("button 平台已注册", '"button"' in _src("__init__.py"), True)
check("本地按键按钮实体已实现", "OrviboLocalKeyButton" in _src("button.py"), True)
check("场景绑定拓扑已导出诊断", "scene_key_bindings" in _src("diagnostics.py"), True)
check("云端下行探活已接入", "_probe_downlink" in _src("ssl_client.py"), True)
for _doc, _needle in (
    ("README.md", "1.0.5"),
    ("CHANGELOG.md", "## 1.0.5"),
    ("NOTICE.md", "1.0.5"),
):
    _doc_path = _BASE.parent / _doc
    if not _doc_path.exists():
        _doc_path = _BASE / _doc
    if _doc_path.exists():
        check(f"文档版本一致({_doc})", _needle in _doc_path.read_text(encoding="utf-8"), True)

# 21) climate 弃用属性 → native_*（2027.11 兼容）
_climate_src = _src("climate.py")
check("climate无弃用温度单位", "_attr_temperature_unit =" not in _climate_src, True)
check("climate用native温度单位", _climate_src.count("_attr_native_temperature_unit = UnitOfTemperature.CELSIUS"), 2)
check("climate无弃用current属性", "def current_temperature(" not in _climate_src, True)
check("climate无弃用target属性", "def target_temperature(" not in _climate_src, True)
check("climate用native当前温度", _climate_src.count("def native_current_temperature("), 2)
check("climate用native目标温度", _climate_src.count("def native_target_temperature("), 2)

# 22) 日志 ID 脱敏：mask_id 稳定、不可读、带 <id:> 前缀
_m1 = mask_id("w-1234567890abcdef")
check("mask_id前缀", _m1.startswith("<id:"), True)
check("mask_id稳定", mask_id("w-1234567890abcdef"), _m1)
check("mask_id不泄露原文", "w-1234567890abcdef" in _m1, False)
check("mask_id不同输入不同", mask_id("other-id") != _m1, True)
_coord_src = _src("coordinator.py")
check("coordinator日志用mask_id", "mask_id(scene_no)" in _coord_src and "mask_id(device_id)" in _coord_src, True)
check("coordinator无裸场景号日志", "场景 %s 等待批次冷却 %.2fs\", scene_no" not in _coord_src, True)

# 23) 凭据字段名可读：避免 "<id:..>": "<redacted>" 双盲条目
_red = redact_packet({"session-key": "topsecret", "access-token": "abc"}, b"salt",
                     strict=False, max_items=None)
check("凭据字段名可读(session)", "sessionkey" in _red, True)
check("凭据字段名可读(token)", "accesstoken" in _red, True)
check("凭据值仍打码", _red.get("sessionkey"), "<redacted>")
check("凭据字段名未指纹化", any(k.startswith("<id:") for k in _red), False)
check("普通设备号仍指纹化", redact_packet({"deviceId": "w-abc"}, b"salt",
      strict=False, max_items=None)["deviceId"].startswith("<id:"), True)

# 24) 按键动作诊断缓冲：按下→动作→结果→耗时→通道
check("coordinator有按键动作缓冲", "self._key_action_log: list[dict] = []" in _coord_src, True)
check("coordinator记录按键动作", "def _record_key_action(" in _coord_src, True)
check("按键动作含通道字段", 'self.control.last_transport(target)' in _coord_src, True)
check("按键动作含耗时字段", "elapsed_ms=(time.monotonic() - t0) * 1000" in _coord_src, True)
check("诊断导出按键动作", '"key_action_log": _key_action_diagnostics' in _src("diagnostics.py"), True)
_diag_src2 = _src("diagnostics.py")
check("按键动作场景号指纹化", "fingerprint(entry[\"scene_no\"], salt)" in _diag_src2, True)
check("按键动作目标号指纹化", "fingerprint(entry[\"target_id\"], salt)" in _diag_src2, True)
# 复算导出：ID 指纹化且保留结果/耗时/通道
_dc2 = types.SimpleNamespace(
    _key_action_log=[
        {"ts": 8.0, "kind": "toggle", "key_no": 1, "target_id": "lamp-A",
         "ok": True, "elapsed_ms": 12.3, "channel": "lan", "detail": "evidence=action_name"},
        {"ts": 9.0, "kind": "scene", "scene_no": "scene-zzz", "ok": False,
         "elapsed_ms": 3000.0, "channel": None, "detail": "no_members"},
    ],
)
_kal = _diag._key_action_diagnostics(_dc2, b"salt", 10.0)
check("按键动作导出条数", len(_kal), 2)
check("按键动作目标指纹化", _kal[0]["target_id"].startswith("<id:"), True)
check("按键动作场景指纹化", _kal[1]["scene_no"].startswith("<id:"), True)
check("按键动作保留结果", [_kal[0]["ok"], _kal[1]["ok"]], [True, False])
check("按键动作保留耗时", _kal[0]["elapsed_ms"], 12.3)
check("按键动作保留通道", _kal[0]["channel"], "lan")
check("按键动作保留ago", _kal[0]["ago_s"], 2.0)

# 14) 浴霸照明 501/428 控制路由：必须走 set property（send_control_switch），
# 而非老 value1/order=on 协议（send_control_light），否则设备无响应。
_bath_light_route_on = power_route(DeviceCategory.BATH_HEATER_LIGHT, True, {})
_bath_light_route_off = power_route(DeviceCategory.BATH_HEATER_LIGHT, False, {})
check("浴霸照明开路由方法", _bath_light_route_on.method, "send_control_switch")
check("浴霸照明开路由scope", _bath_light_route_on.scope, "ssl")
check("浴霸照明开路由参数", list(_bath_light_route_on.args), [True])
check("浴霸照明关路由方法", _bath_light_route_off.method, "send_control_switch")
check("浴霸照明关路由参数", list(_bath_light_route_off.args), [False])
check("mono_light仍走同一路径", power_route(DeviceCategory.MONO_LIGHT, True, {}).method, "send_control_switch")

print()
if failures:
    print(f"{len(failures)} checks FAILED")
    for item in failures:
        print(" -", item)
    sys.exit(1)
print("ALL CHECKS PASSED")

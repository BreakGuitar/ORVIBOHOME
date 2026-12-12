"""无线场景开关按键事件识别（纯逻辑，不依赖 Home Assistant 运行时）。

背景：deviceType=132 的电池版无线场景开关（T40S6Z）本机无可控负载，
多个按键通过云端 remoteBind 表绑定目标设备/场景。要让 HA 自动化响应
"某个键被按下"，需要在入站状态推送里识别按键编号并转成事件。

协议状态（重要）：真机按键推送样本尚未抓到。本模块按 ORVIBO cmd42
通用字段结构做**保守识别**——只接受显式携带按键编号的字段，且编号必须
落在该设备 remoteBind 已登记的 key_no 集合（或该型号的 1..6）内。任何
无法确认的推送都不视为按键事件；诊断里的 scene_key_packets 样本池会保留
原始包，待真机按键后核对字段再校正解析规则，不臆造未抓到的协议。

字段来源覆盖 cmd42 状态管线实际保留的层级：raw_status 本身、
event（主动事件字典）、raw_data（完整原始包）、properties，以及
raw_data.data 嵌套层。
"""
from __future__ import annotations

import json
from typing import Any, Iterator, Mapping

from .const import LOCAL_KEY_DEBOUNCE_SECONDS
from .device_types import DeviceCategory, classify_device

# event 平台声明的事件类型（与 EventEntity.event_types 保持一致）
SCENE_KEY_EVENT_TYPES: tuple[str, ...] = (
    "press",
    "single_press",
    "double_press",
    "long_press",
)

# 该型号物理按键数量；无 remoteBind 证据时的保守上界
DEFAULT_KEY_COUNT = 6

_KEY_NO_FIELDS = (
    "keyNo", "key_no", "keyId", "keyID", "keyIndex",
    "key", "buttonId", "button", "btnId", "btn",
)
_ACTION_FIELDS = (
    "action", "pressType", "clickType", "keyAction",
    "eventType", "operType", "type",
)

_SINGLE_ALIASES = frozenset({
    "single", "click", "short", "short_press", "single_press", "press", "1",
})
_DOUBLE_ALIASES = frozenset({"double", "double_click", "double_press", "2"})
_LONG_ALIASES = frozenset({"long", "hold", "long_press", "longpress", "3"})


def _iter_layers(raw_status: Any) -> Iterator[Mapping[str, Any]]:
    """按可信度顺序产出推送里可能携带按键信息的字典层。"""
    if not isinstance(raw_status, Mapping):
        return
    yield raw_status
    for key in ("event", "raw_data", "properties"):
        layer = raw_status.get(key)
        if isinstance(layer, Mapping):
            yield layer
            nested = layer.get("data")
            if isinstance(nested, Mapping):
                yield nested


def _safe_positive_int(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _first_int(layers: list[Mapping[str, Any]], fields: tuple[str, ...]) -> int | None:
    for layer in layers:
        for field in fields:
            number = _safe_positive_int(layer.get(field))
            if number is not None:
                return number
    return None


def _first_text(layers: list[Mapping[str, Any]], fields: tuple[str, ...]) -> str | None:
    for layer in layers:
        for field in fields:
            value = layer.get(field)
            if value is None or isinstance(value, (dict, list, tuple)):
                continue
            text = str(value).strip()
            if text:
                return text
    return None


def is_scene_key_device(device: Any) -> bool:
    """Only battery-powered wireless scene switches expose key press events."""
    if not isinstance(device, Mapping):
        return False
    return classify_device(dict(device)) == DeviceCategory.WIRELESS_SCENE_SWITCH


def allowed_key_numbers(device: Mapping[str, Any]) -> frozenset[int]:
    """按键编号白名单：remoteBind 已登记的 key_no，或该型号 1..6 上界。"""
    bindings = device.get("scene_bindings") or ()
    known: set[int] = set()
    if isinstance(bindings, (list, tuple)):
        for binding in bindings:
            if not isinstance(binding, Mapping):
                continue
            number = _safe_positive_int(binding.get("key_no"))
            if number is not None:
                known.add(number)
    upper = max(DEFAULT_KEY_COUNT, max(known) if known else 0)
    return frozenset(range(1, upper + 1))


def normalize_action(text: Any) -> str:
    """把动作描述收敛到 event 平台声明的四种事件类型之一。"""
    normalized = str(text or "").strip().lower()
    if normalized in _SINGLE_ALIASES:
        return "single_press"
    if normalized in _DOUBLE_ALIASES:
        return "double_press"
    if normalized in _LONG_ALIASES:
        return "long_press"
    return "press"


def _binding_summary(device: Mapping[str, Any], key_no: int) -> dict[str, Any]:
    bindings = device.get("scene_bindings") or ()
    if isinstance(bindings, (list, tuple)):
        for binding in bindings:
            if not isinstance(binding, Mapping):
                continue
            if _safe_positive_int(binding.get("key_no")) != key_no:
                continue
            return {
                "bound_target_kind": binding.get("bound_target_kind"),
                "bound_scene_name": binding.get("bound_scene_name"),
                "bound_scene_type": binding.get("bound_scene_type"),
            }
    return {}


def extract_scene_key_event(
    device: Any,
    raw_status: Any,
    source: str = "ssl",
) -> dict[str, Any] | None:
    """识别一次按键事件；无法确认时返回 None（绝不猜）。

    只在无线场景开关设备上生效，且要求推送显式携带落在白名单内的正整数
    按键编号。返回的是可直接用于 HA 事件总线 / EventEntity 的载荷。
    """
    if not is_scene_key_device(device):
        return None
    layers = list(_iter_layers(raw_status))
    if not layers:
        return None
    key_no = _first_int(layers, _KEY_NO_FIELDS)
    if key_no is None or key_no not in allowed_key_numbers(device):
        return None

    action = _first_text(layers, _ACTION_FIELDS)
    payload: dict[str, Any] = {
        "device_id": str(device.get("device_id") or ""),
        "key_no": key_no,
        "event_type": normalize_action(action),
        "action": action,
        "source": source,
        "cmd": layers[0].get("cmd"),
    }
    payload.update(_binding_summary(device, key_no))
    return payload


# ---- 本地按键代理（HA button 平台）----
# 真机物理按键上报尚未抓到，但 remoteBind 拓扑明确登记了每个键的动作与
# 目标。button 平台据此生成一台开关的 6 个"按键代理"：按下时既发布
# SCENE_KEY_EVENT 让自动化可用，也复现已验证的绑定动作（不臆造协议）。


def local_key_buttons(device: Any) -> tuple[dict[str, Any], ...]:
    """按 remoteBind 拓扑生成该开关的按键代理描述（默认 6 键）。

    即使某个键在云端未配置绑定，也生成实体：HA 侧点按仍会发按键事件，
    可用自动化补上本地逻辑；但不会对该键下发任何未登记的控制指令。
    """
    if not is_scene_key_device(device):
        return ()
    bindings = device.get("scene_bindings") or ()
    grouped: dict[int, list[Mapping[str, Any]]] = {}
    if isinstance(bindings, (list, tuple)):
        for binding in bindings:
            if not isinstance(binding, Mapping):
                continue
            number = _safe_positive_int(binding.get("key_no"))
            if number is not None:
                grouped.setdefault(number, []).append(binding)
    rows: list[dict[str, Any]] = []
    for key_no in sorted(allowed_key_numbers(device)):
        items = grouped.get(key_no, [])
        rows.append({
            "key_no": key_no,
            "bindings": tuple(items),
            "label": f"按键{key_no}",
            "bound_target_kinds": sorted({
                str(item.get("bound_target_kind") or "") for item in items
            } - {""}),
            "action_names": [
                str(item.get("action_name") or "") for item in items
                if item.get("action_name")
            ],
            "scene_names": [
                str(item.get("bound_scene_name") or "") for item in items
                if item.get("bound_scene_name")
            ],
        })
    return tuple(rows)


def build_local_key_event(
    device: Any,
    key_no: int,
    action: str = "press",
    source: str = "local",
) -> dict[str, Any]:
    """构造与入站按键事件同结构的载荷，用于本地按键代理发布。"""
    event_type = action if action in SCENE_KEY_EVENT_TYPES else "press"
    payload: dict[str, Any] = {
        "device_id": str(device.get("device_id") or "") if isinstance(device, Mapping) else "",
        "key_no": key_no,
        "event_type": event_type,
        "action": action,
        "source": source,
        "cmd": None,
    }
    if isinstance(device, Mapping):
        payload.update(_binding_summary(device, key_no))
    return payload


# remoteBind 中「开/关」动作名：pluseData 之外的第二证据。
# 刻意不放行「全开」「全关」等动作名（常绑窗帘电机或整组场景），
# 避免把批量/方向性动作误复现成一次 onoff 取反。
_TOGGLE_ACTION_NAMES = frozenset({"开/关"})


def binding_toggle_evidence(binding: Any) -> str | None:
    """返回允许复现 toggle 的证据来源；无证据返回 None。

    两类证据任一即可：
    - pluseData 明确为 {"server":"onoff","name":"toggle"}；
    - action_name 明确为「开/关」。

    真机 remoteBind 里大量 device 绑定的 payload 为空、只有 action_name，
    此前只认 pluseData 会让这些键变成 unsupported（只发事件不下发）。
    证据只决定"允许尝试"，真正下发仍由协调器在读到明确 on/off 状态后执行。
    """
    if not isinstance(binding, Mapping):
        return None
    text = str(binding.get("payload") or "")
    if text:
        try:
            data = json.loads(text)
        except (ValueError, TypeError):
            data = None
        if (
            isinstance(data, dict)
            and data.get("server") == "onoff"
            and data.get("name") == "toggle"
        ):
            return "pluseData"
    action = str(binding.get("action_name") or "").strip()
    if action in _TOGGLE_ACTION_NAMES:
        return "action_name"
    return None


def is_toggle_binding(binding: Any) -> bool:
    """是否允许把该 device 绑定复现为一次 onoff 取反。"""
    return binding_toggle_evidence(binding) is not None


def key_binding_actions(device: Any, key_no: int) -> tuple[dict[str, Any], ...]:
    """列出某个键按下后允许复现的动作（纯逻辑，不含任何 I/O）。

    - scene：复用已验证的 async_trigger_scene（按 scene.type 批量 on/off）；
    - toggle：目标设备走已验证的 turn_on/turn_off，取反前必须读到明确状态；
      证据为 pluseData(onoff/toggle) 或 action_name=开/关，
      「全开」等其它动作名不算证据（避免误动窗帘电机）；
    - unsupported：无证据或目标缺失，只发事件、不下发指令。
    同一键的多条绑定按 (kind, target) 去重，避免重复 toggle 相互抵消。
    """
    if not is_scene_key_device(device):
        return ()
    bindings = device.get("scene_bindings") or ()
    if not isinstance(bindings, (list, tuple)):
        return ()
    actions: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for binding in bindings:
        if not isinstance(binding, Mapping):
            continue
        if _safe_positive_int(binding.get("key_no")) != key_no:
            continue
        target_id = str(binding.get("bound_device_id") or "")
        kind = binding.get("bound_target_kind")
        if kind == "scene" and target_id:
            action = {
                "kind": "scene",
                "scene_no": target_id,
                "scene_name": str(binding.get("bound_scene_name") or ""),
            }
        elif kind == "device" and target_id and is_toggle_binding(binding):
            action = {
                "kind": "toggle",
                "target_id": target_id,
                "action_name": str(binding.get("action_name") or ""),
                "evidence": binding_toggle_evidence(binding),
            }
        else:
            action = {
                "kind": "unsupported",
                "target_id": target_id,
                "reason": "unverified_payload" if kind == "device" else "missing_target",
            }
        signature = (str(action["kind"]), str(action.get("scene_no") or action.get("target_id") or ""))
        if signature in seen and action["kind"] != "unsupported":
            continue
        seen.add(signature)
        actions.append(action)
    return tuple(actions)


def debounce_allowed(
    last_times: Mapping[Any, float],
    key: Any,
    now: float,
    window: float = LOCAL_KEY_DEBOUNCE_SECONDS,
) -> tuple[bool, dict[Any, float]]:
    """同键去抖：窗口内的重复按下应被忽略，返回 (是否允许, 更新后的时间表)。

    纯函数，便于本地验证；只有允许时才刷新时间，被忽略的按下不延后窗口。
    now 由调用方传入单调时钟值，避免模块内引入时钟依赖。
    """
    times = dict(last_times or {})
    last = times.get(key)
    if last is not None and 0 <= now - last < window:
        return False, times
    times[key] = now
    return True, times


def target_onoff_state(state: Any) -> bool | None:
    """从协调器状态里读出目标设备的明确开关状态；未知返回 None。"""
    if not isinstance(state, Mapping):
        return None
    current = state.get("state")
    if isinstance(current, bool):
        return current
    props = state.get("properties")
    onoff = props.get("onoff") if isinstance(props, Mapping) else None
    status = onoff.get("status") if isinstance(onoff, Mapping) else None
    if status in ("on", "off"):
        return status == "on"
    return None

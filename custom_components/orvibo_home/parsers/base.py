"""Shared contracts for pure device-state parsers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, Mapping


def to_int(value: Any) -> int | None:
    """Safe int conversion：dict/list/非数字一律返回 None，不再抛异常。

    历史教训：v0.5.0 修过属性型 brightness/colortemp 为 dict 导致 int(dict)
    崩溃的 bug，但 value3/zigbee/fast-move 等分支仍有裸 int()。统一走这里。
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


@dataclass(frozen=True)
class StatePatch:
    """A side-effect-free set of normalized state values."""

    values: Mapping[str, Any]

    def apply_to(self, state: Dict[str, Any]) -> None:
        """Apply this patch to a coordinator-owned mutable state mapping.

        只写入非 None 的字段：真机 cmd42 推送经常是"部分更新"（例如拖动色温
        滑块只带 value3/色温，不带 value2/亮度）。若把 None 也写进去，会把
        上一次推送已经解析好的亮度/色温抹成 None，HA 界面在滑块调整过程中
        亮度或色温突然变空白、控件跳变（v0.7.7 实测滑块异常的根因）。
        "缺失"应理解为"该字段本次未上报，保持原值"，而不是"清空"。
        """
        for key, value in self.values.items():
            if value is None:
                continue
            state[key] = value


StateParser = Callable[[Mapping[str, Any], Mapping[str, Any]], StatePatch]

"""Redaction helpers for logs and diagnostics.

移植自 orvibo-cloud 的 capture.py 脱敏方案：

- 凭据类字段（token/password/sessionKey/dynamicKey 等）统一打码；
- 标识类字段（deviceId/uid/userId 等）指纹化，便于关联但不可还原；
- ``strict=True`` 时所有字符串只保留长度，用于日志；``strict=False``
  保留可读值，用于诊断信息。
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from typing import Final

_REDACTED: Final = "<redacted>"
_MAX_DEPTH: Final = 6
_MAX_ITEMS: Final = 50

# 日志用的固定盐：日志指纹需跨会话/跨模块一致，便于把同一设备号关联起来，
# 而诊断盐是每次启动随机的（不可跨会话关联）。device_id/scene_no 均为长随机
# 串，sha256 前缀不可反推，固定盐不会泄露原文。
_LOG_SALT: Final = b"orvibo_home_log_v1"


def mask_id(value: object) -> str:
    """把日志里的设备号/场景号变成短指纹 ``<id:xxxxxxxxxxxx>``。

    与诊断的 ``fingerprint`` 同风格，但使用固定盐，保证日志跨会话可读关联；
    仅用于日志，不用于需要强隔离的诊断导出。
    """
    digest = hashlib.sha256(
        _LOG_SALT + str(value).encode("utf-8", errors="replace")
    ).hexdigest()
    return f"<id:{digest[:12]}>"

_SECRET_KEYS: Final = frozenset(
    {
        "accesstoken",
        "authorization",
        "dynamickey",
        "key",
        "password",
        "passwordmd5",
        "phonetoken",
        "phonenumber",
        "secret",
        "sessionid",
        "sessionkey",
        "token",
    }
)

_IDENTIFIER_KEYS: Final = frozenset(
    {
        "account",
        "appdeviceid",
        "channeldeviceid",
        "deviceid",
        "email",
        "familyid",
        "gatewayid",
        "gatewayuid",
        "hubdeviceid",
        "hubuid",
        "identifier",
        "parentid",
        "mac",
        "parentuid",
        "phone",
        "uid",
        "userid",
        "username",
    }
)

_SAFE_FIELD_NAME: Final = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")
_HEX_IDENTIFIER_KEY: Final = re.compile(r"^[A-Fa-f0-9]{12,64}$")


def _normalized_key(key: object) -> str:
    return "".join(
        character for character in str(key).casefold() if character.isalnum()
    )


def fingerprint(value: object, salt: bytes) -> str:
    """Return a salted fingerprint that cannot be reversed without the salt."""

    digest = hashlib.sha256(
        salt + str(value).encode("utf-8", errors="replace")
    ).hexdigest()
    return f"<id:{digest[:12]}>"


def _redacted_key(key: object, salt: bytes) -> str:
    text = str(key)
    if _SAFE_FIELD_NAME.fullmatch(text) and not _HEX_IDENTIFIER_KEY.fullmatch(text):
        return text
    # 已知凭据字段名（可能含 '-'、空格等非安全字符，归一化后仍落在名单里）
    # 本身不是秘密。保留归一化后的可读字段名，避免诊断出现
    # "<id:..>": "<redacted>" 这种字段名与值都不可读的"双盲"条目——
    # 排障时至少要能看出是哪个凭据字段被打了码。值依旧由 redact_packet 打码。
    normalized = _normalized_key(text)
    if normalized in _SECRET_KEYS:
        return normalized
    return fingerprint(text, salt)


def redact_packet(
    value: object,
    salt: bytes,
    *,
    key: object = "",
    depth: int = 0,
    strict: bool = True,
    max_items: int | None = _MAX_ITEMS,
) -> object:
    """Return a bounded redacted copy of a packet or state object.

    ``strict=True`` replaces every string with a length marker (suitable for
    logs); ``strict=False`` keeps values readable while still redacting
    credentials and fingerprinting identifiers (suitable for diagnostics).

    ``max_items`` 默认 50 用于日志限流；诊断导出可传 ``None`` 关闭条数截断，
    但凭据打码和标识指纹化仍然生效。
    """

    normalized_key = _normalized_key(key)
    if normalized_key in _SECRET_KEYS:
        return _REDACTED
    if normalized_key in _IDENTIFIER_KEYS and value is not None:
        return fingerprint(value, salt)
    if depth >= _MAX_DEPTH:
        return "<max-depth>"
    if isinstance(value, Mapping):
        entries = list(value.items())
        selected = entries if max_items is None else entries[:max_items]
        result: dict[str, object] = {
            _redacted_key(child_key, salt): redact_packet(
                child_value,
                salt,
                key=child_key,
                depth=depth + 1,
                strict=strict,
                max_items=max_items,
            )
            for child_key, child_value in selected
        }
        if max_items is not None and len(entries) > max_items:
            result["<truncated>"] = len(entries) - max_items
        return result
    if isinstance(value, (list, tuple)):
        selected = value if max_items is None else value[:max_items]
        result = [
            redact_packet(
                item,
                salt,
                key=key,
                depth=depth + 1,
                strict=strict,
                max_items=max_items,
            )
            for item in selected
        ]
        if max_items is not None and len(value) > max_items:
            result.append(f"<truncated:{len(value) - max_items}>")
        return result
    if isinstance(value, str):
        return f"<string:length={len(value)}>" if strict else value
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return f"<{type(value).__name__}>"

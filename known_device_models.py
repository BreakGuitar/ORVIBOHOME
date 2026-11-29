"""Exact model identities generated from the official ORVIBO device catalog."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any, Mapping, Optional


@dataclass(frozen=True)
class KnownDeviceModel:
    names: tuple[str, ...]
    internal_models: tuple[str, ...]

    @property
    def display_name(self) -> str:
        if self.names:
            return self.names[0]
        if self.internal_models:
            return self.internal_models[0]
        return "官方目录已登记设备"


def _load_official_catalog() -> dict[str, KnownDeviceModel]:
    path = Path(__file__).with_name("known_device_catalog.json")
    with path.open("r", encoding="utf-8") as handle:
        payload = json.load(handle)
    if payload.get("schema_version") != 1:
        raise ValueError("unsupported known-device catalogue schema")
    raw_models = payload.get("models")
    if not isinstance(raw_models, dict):
        raise ValueError("known-device catalogue does not contain models")
    models: dict[str, KnownDeviceModel] = {}
    for model, value in raw_models.items():
        if not isinstance(model, str) or not isinstance(value, dict):
            continue
        models[model] = KnownDeviceModel(
            names=tuple(str(item) for item in value.get("names", [])),
            internal_models=tuple(
                str(item) for item in value.get("internal_models", [])
            ),
        )
    expected = payload.get("model_count")
    if expected != len(models):
        raise ValueError(
            f"known-device catalogue model count mismatch: {len(models)} != {expected}"
        )
    return models


# Full official catalogue.  A hit means identity only; device_types.py grants
# platform/control capabilities independently from verified protocol profiles.
KNOWN_DEVICE_MODELS = _load_official_catalog()


_MODEL_LOOKUP = {key.upper(): value for key, value in KNOWN_DEVICE_MODELS.items()}

_INTERNAL_MODEL_INDEX: dict[str, KnownDeviceModel] = {}
for _model, _known in KNOWN_DEVICE_MODELS.items():
    for _internal in _known.internal_models:
        if _internal:
            _INTERNAL_MODEL_INDEX.setdefault(_internal.strip().upper(), _known)

_MODEL_FIELDS = (
    "model",
    "modelName",
    "modelId",
    "productId",
    "productName",
)


def identify_known_device(device: Mapping[str, Any]) -> Optional[KnownDeviceModel]:
    """Return official metadata for a model match across common payload fields.

    readtable 各固件版本把型号放在 model / modelName / productId / ui.model 等
    不同字段；原先只查 model，导致大量「目录里其实有」的设备被判为未识别。
    """
    candidates: list[str] = []
    for field in _MODEL_FIELDS:
        value = device.get(field)
        if isinstance(value, str) and value.strip():
            candidates.append(value.strip())
    ui = device.get("ui")
    if isinstance(ui, Mapping):
        ui_model = ui.get("model")
        if isinstance(ui_model, str) and ui_model.strip():
            candidates.append(ui_model.strip())

    for candidate in candidates:
        hit = KNOWN_DEVICE_MODELS.get(candidate) or _MODEL_LOOKUP.get(candidate.upper())
        if hit is not None:
            return hit
    for candidate in candidates:
        hit = _INTERNAL_MODEL_INDEX.get(candidate.upper())
        if hit is not None:
            return hit
    return None

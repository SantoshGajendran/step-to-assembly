"""Small disk-backed sequence cost scorer for deterministic local learning."""

from __future__ import annotations

import json
import logging
from pathlib import Path
import threading
from typing import Optional

import numpy as np
from .core.io_utils import atomic_write_text

_LOGGER = logging.getLogger(__name__)
_WEIGHTS_LOCK = threading.RLock()
_WEIGHTS_CACHE: dict[tuple[Path, str], tuple[float, dict]] = {}
_WEIGHTS_DICT_CACHE: dict[tuple[Path, str], tuple[float, dict[str, float]]] = {}

SCHEMA_VERSION = 1
DEFAULT_WEIGHTS = {
    "schema_version": SCHEMA_VERSION,
    "weights": {
        "reorient": 0.35,
        "travel": 0.25,
        "top_down": 0.20,
        "unheld": 0.15,
        "exposure": 0.05,
        "fastener_bias": 0.10,
        "same_pattern_group": -0.15,
        "tool_clearance_margin": -0.05,
        "role_tier_delta": 0.10,
    },
    "updates_count": 0,
}
_DEFAULT_WEIGHTS_DICT: dict[str, float] = dict(DEFAULT_WEIGHTS["weights"])


def load_weights(cache_dir: Path, profile: str = "generic") -> dict:
    path = Path(cache_dir) / "learned_weights.json"
    with _WEIGHTS_LOCK:
        if not path.exists():
            return json.loads(json.dumps(DEFAULT_WEIGHTS))
        try:
            mtime = path.stat().st_mtime
            cache_key = (path.resolve(), profile)
            cached = _WEIGHTS_CACHE.get(cache_key)
            if cached is not None and cached[0] == mtime:
                return json.loads(json.dumps(cached[1]))
            data = json.loads(path.read_text(encoding="utf-8"))
            if data.get("schema_version") != SCHEMA_VERSION:
                return json.loads(json.dumps(DEFAULT_WEIGHTS))
            weights = dict(DEFAULT_WEIGHTS["weights"])
            weights.update(data.get("profiles", {}).get(profile, data.get("weights", {})))
            result = {
                "schema_version": SCHEMA_VERSION,
                "weights": weights,
                "updates_count": int(data.get("updates_count", 0)),
            }
            _WEIGHTS_CACHE[cache_key] = (mtime, result)
            return json.loads(json.dumps(result))
        except Exception as exc:
            _LOGGER.warning("Failed to load learned weights from %s: %s", path, exc)
            return json.loads(json.dumps(DEFAULT_WEIGHTS))


def save_weights(cache_dir: Path, data: dict, profile: Optional[str] = None) -> None:
    path = Path(cache_dir) / "learned_weights.json"
    with _WEIGHTS_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.loads(json.dumps(data))
        if profile:
            payload.setdefault("profiles", {})[profile] = dict(data["weights"])
        atomic_write_text(path, json.dumps(payload, sort_keys=True, indent=2))
        resolved = path.resolve()
        for key in [k for k in _WEIGHTS_CACHE if k[0] == resolved]:
            _WEIGHTS_CACHE.pop(key, None)
        for key in [k for k in _WEIGHTS_DICT_CACHE if k[0] == resolved]:
            _WEIGHTS_DICT_CACHE.pop(key, None)


def get_weights_snapshot(cache_dir: Optional[Path], profile: str = "generic") -> dict[str, float]:
    """Return a cached weights dict with zero per-call JSON cloning overhead."""
    if cache_dir is None:
        return _DEFAULT_WEIGHTS_DICT
    path = Path(cache_dir) / "learned_weights.json"
    with _WEIGHTS_LOCK:
        if not path.exists():
            return _DEFAULT_WEIGHTS_DICT
        try:
            mtime = path.stat().st_mtime
            cache_key = (path.resolve(), profile)
            cached = _WEIGHTS_DICT_CACHE.get(cache_key)
            if cached is not None and cached[0] == mtime:
                return cached[1]
            data = json.loads(path.read_text(encoding="utf-8"))
            if data.get("schema_version") != SCHEMA_VERSION:
                return _DEFAULT_WEIGHTS_DICT
            weights = dict(DEFAULT_WEIGHTS["weights"])
            weights.update(data.get("profiles", {}).get(profile, data.get("weights", {})))
            _WEIGHTS_DICT_CACHE[cache_key] = (mtime, weights)
            return weights
        except Exception as exc:
            _LOGGER.warning("Failed to load learned weights snapshot from %s: %s", path, exc)
            return _DEFAULT_WEIGHTS_DICT


def reset_weights(cache_dir: Path) -> dict:
    with _WEIGHTS_LOCK:
        data = json.loads(json.dumps(DEFAULT_WEIGHTS))
        save_weights(cache_dir, data)
        return data


def score_candidate(
    features: dict[str, float],
    profile: str = "generic",
    cache_dir: Optional[Path] = None,
    weights_override: Optional[dict[str, float]] = None,
) -> float:
    weights = (
        weights_override
        if weights_override is not None
        else (get_weights_snapshot(cache_dir, profile) if cache_dir is not None else _DEFAULT_WEIGHTS_DICT)
    )
    total = 0.0
    for k, w in weights.items():
        v = features.get(k)
        if v:
            total += float(w) * float(v)
    return total


def update_pairwise(
    cache_dir: Path,
    rejected_features: dict[str, float],
    chosen_features: dict[str, float],
    profile: str = "generic",
    lr: float = 0.02,
) -> dict:
    with _WEIGHTS_LOCK:
        data = load_weights(cache_dir, profile)
        weights = data["weights"].copy()
        for key in weights:
            delta = float(chosen_features.get(key, 0.0) - rejected_features.get(key, 0.0))
            lower = -0.5 if key in {"same_pattern_group", "tool_clearance_margin"} else 0.0
            weights[key] = min(1.0, max(lower, weights[key] + lr * delta))
        data["weights"] = weights
        data["updates_count"] = int(data.get("updates_count", 0)) + 1
        save_weights(cache_dir, data, profile)
        return data

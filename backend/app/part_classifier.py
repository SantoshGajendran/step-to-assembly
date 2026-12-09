"""Lightweight deterministic part-role classifier with fixed hashed text features."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Iterable

import numpy as np

N_BUCKETS = 512


def normalize_part_no(part_no: str) -> str:
    return re.sub(
        r"[-_. ]*(?:rev(?:[._-]?[a-z0-9]+)*|v\d+)$",
        "",
        part_no or "",
        flags=re.I,
    ).strip()


def text_features(*texts: str) -> np.ndarray:
    vector = np.zeros(N_BUCKETS, dtype=np.float64)
    for text in texts:
        s = (text or "").lower()
        for word in re.findall(r"[a-z0-9]+", s):
            for gram in (word,):
                bucket = sum((i + 1) * ord(c) for i, c in enumerate(gram)) % N_BUCKETS
                vector[bucket] += 1.0
        for i in range(max(0, len(s) - 2)):
            gram = s[i:i + 3]
            bucket = sum((j + 1) * ord(c) for j, c in enumerate(gram)) % N_BUCKETS
            vector[bucket] += 0.25
    norm = float(np.linalg.norm(vector))
    return vector / norm if norm > 1e-12 else vector


def dense_geometry_features(raw_rows: Iterable[dict[str, float]]) -> np.ndarray:
    rows = [dict(r) for r in raw_rows]
    if not rows:
        return np.zeros(8, dtype=np.float64)
    keys = ("log_volume", "u_min", "u_max", "rel_footprint", "fill_ratio", "horiz_span", "adj_degree", "above_below")
    matrix = np.asarray([[float(r.get(k, 0.0)) for k in keys] for r in rows], dtype=np.float64)
    lo = matrix.min(axis=0)
    hi = matrix.max(axis=0)
    den = hi - lo
    den[den < 1e-12] = 1.0
    normalized = (matrix - lo) / den
    normalized[np.isnan(normalized)] = 0.0
    return normalized.reshape(-1)


def normalized_dense_features(raw_rows: Iterable[dict[str, float]]) -> list[list[float]]:
    rows = [dict(r) for r in raw_rows]
    if not rows:
        return []
    keys = ("log_volume", "u_min", "u_max", "rel_footprint", "fill_ratio", "horiz_span", "adj_degree", "above_below")
    matrix = np.asarray([[float(r.get(k, 0.0)) for k in keys] for r in rows], dtype=np.float64)
    lo = matrix.min(axis=0)
    hi = matrix.max(axis=0)
    den = hi - lo
    den[den < 1e-12] = 1.0
    normalized = (matrix - lo) / den
    normalized[np.isnan(normalized)] = 0.0
    return normalized.tolist()


def record_override(cache_dir: Path, part_no: str, instance_path: str, role: str, anchor_unit_id: str = "") -> dict:
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    path = cache_dir / "classifier_overrides.jsonl"
    row = {
        "normalized_part_no": normalize_part_no(part_no),
        "instance_path": instance_path,
        "role": role,
        "anchor_unit_id": anchor_unit_id,
    }
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, sort_keys=True) + "\n")
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) % 5 == 0:
        retrain_weightless(rows)
    return row


def retrain_weightless(rows: list[dict]) -> dict:
    # Stable batch ridge placeholder; sparse text remains fixed-size and SGD is never used.
    roles = sorted({str(r.get("role", "")) for r in rows if r.get("role")})
    return {"role_classes": roles, "override_count": len(rows)}


def feature_vector(text: str, dense: dict[str, float]) -> np.ndarray:
    return np.concatenate((text_features(text), np.asarray([
        float(dense.get("log_volume", 0.0)),
        float(dense.get("u_min", 0.0)),
        float(dense.get("u_max", 0.0)),
        float(dense.get("rel_footprint", 0.0)),
        float(dense.get("fill_ratio", 0.0)),
        float(dense.get("horiz_span", 0.0)),
        float(dense.get("adj_degree", 0.0)),
        float(dense.get("above_below", 0.0)),
    ], dtype=np.float64)))


def suggest_inputs(units, geom=None, adj=None) -> dict:
    suggested_anchor = ""
    if units:
        candidates = list(units)
        if geom is not None:
            suggested_anchor = max(
                (getattr(u, "id", "") for u in candidates),
                key=lambda uid: sum(
                    1 for i, u in enumerate(candidates)
                    if getattr(u, "id", "") == uid and adj is not None and uid in adj
                ),
                default="",
            )
        else:
            suggested_anchor = max(
                candidates,
                key=lambda u: float(getattr(u, "volume_mm3", 0.0) or 0.0),
                default=candidates[0] if candidates else None,
            )
            suggested_anchor = getattr(suggested_anchor, "id", "")
    return {
        "suggested_anchor_unit_id": suggested_anchor,
        "suggested_role_overrides": {},
        "confidences": {},
    }


def apply_override_memory(
    override_rows: Iterable[dict],
    units: Iterable,
    explicit_role_overrides: dict[str, str] | None = None,
) -> dict[str, str]:
    """Apply exact/fuzzy learned overrides only after explicit settings."""
    explicit = dict(explicit_role_overrides or {})
    learned: dict[str, str] = {}
    unit_list = list(units)
    for row in override_rows:
        normalized = normalize_part_no(str(row.get("normalized_part_no", "")))
        role = str(row.get("role", "")).lower()
        if normalized and role:
            learned.setdefault(normalized, role)
    out: dict[str, str] = {}
    for unit in unit_list:
        if explicit.get(unit.id) or explicit.get(unit.part_no):
            continue
        exact = learned.get(normalize_part_no(unit.part_no))
        if exact:
            out[unit.id] = exact
    return out

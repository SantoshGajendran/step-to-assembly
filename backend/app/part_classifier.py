"""Lightweight deterministic part-role classifier with fixed hashed text features."""

from __future__ import annotations

import json
import re
from pathlib import Path
import threading
from typing import Iterable

import numpy as np

from .core.io_utils import atomic_write_text

N_BUCKETS = 512
_OVERRIDE_LOCK = threading.RLock()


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
    path = cache_dir / "classifier_overrides.jsonl"
    row = {
        "normalized_part_no": normalize_part_no(part_no),
        "instance_path": instance_path,
        "role": role,
        "anchor_unit_id": anchor_unit_id,
    }
    with _OVERRIDE_LOCK:
        cache_dir.mkdir(parents=True, exist_ok=True)
        existing = path.read_text(encoding="utf-8") if path.exists() else ""
        atomic_write_text(path, existing + json.dumps(row, sort_keys=True) + "\n")
    return row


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


_TOKEN_ROLE_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("fastener", ("bolt", "screw", "nut", "washer", "circlip", "snap_ring", "retaining", "pin", "rivet", "stud", "shcs")),
    ("base", ("base", "chassis", "plinth", "foundation", "bedplate", "skid")),
    ("door", ("door", "hatch", "gate", "swing")),
    ("panel", ("cover", "lid", "shroud", "panel", "guard", "cap", "roof", "sidewall")),
    ("upright", ("upright", "column", "post", "stanchion", "frame", "rail", "beam")),
    ("deck", ("deck", "shelf", "tray", "platform", "plate")),
)


_STANDARD_DESIGNATION_RULES: tuple[tuple[re.Pattern[str], str, str, str, float, str], ...] = (
    # (pattern, part_type, assembly_role, confidence_tier, heuristic_score, evidence_tag)
    (re.compile(r"(?<![a-z0-9])(?:din[\s_-]*912|iso[\s_-]*4762)(?![a-z0-9])", re.I), "socket_head_cap_screw", "fastener", "high", 0.90, "standard_designation:DIN912/ISO4762"),
    (re.compile(r"(?<![a-z0-9])(?:din[\s_-]*933|din[\s_-]*931|iso[\s_-]*4017|iso[\s_-]*4014)(?![a-z0-9])", re.I), "hex_bolt", "fastener", "high", 0.90, "standard_designation:DIN933/ISO4017"),
    (re.compile(r"(?<![a-z0-9])(?:din[\s_-]*934|din[\s_-]*985|iso[\s_-]*4032)(?![a-z0-9])", re.I), "hex_nut", "fastener", "high", 0.90, "standard_designation:DIN934/ISO4032"),
    (re.compile(r"(?<![a-z0-9])(?:din[\s_-]*125|din[\s_-]*127|iso[\s_-]*7089)(?![a-z0-9])", re.I), "washer", "fastener", "high", 0.90, "standard_designation:DIN125/ISO7089"),
    (re.compile(r"(?<![a-z0-9])(?:din[\s_-]*7991|iso[\s_-]*10642)(?![a-z0-9])", re.I), "countersunk_screw", "fastener", "high", 0.90, "standard_designation:DIN7991/ISO10642"),
    (re.compile(r"(?<![a-z0-9])(?:din[\s_-]*916|iso[\s_-]*4029)(?![a-z0-9])", re.I), "set_screw", "fastener", "high", 0.90, "standard_designation:DIN916/ISO4029"),
    (re.compile(r"(?<![a-z0-9])(?:din[\s_-]*471|din[\s_-]*472)(?![a-z0-9])", re.I), "circlip", "fastener", "high", 0.90, "standard_designation:DIN471/472"),
    (re.compile(r"(?<![a-z0-9])(?:brg|bearing|skf|fag|nsk|ntn|timken)[\s_-]*\d{3,5}(?![a-z0-9])", re.I), "bearing", "inner", "high", 0.90, "standard_designation:bearing_prefix"),
    (re.compile(r"(?<![a-z0-9])m(?:[1-9]\d?)(?:x\d+(?:\.\d+)?)?(?:x\d+(?:\.\d+)?)(?![a-z0-9])", re.I), "metric_fastener", "fastener", "medium", 0.75, "metric_thread_designation"),
    (re.compile(r"(?<![a-z0-9])(?:mtr|motor)(?![a-z0-9])", re.I), "motor", "inner", "medium", 0.70, "designation_keyword:motor"),
    (re.compile(r"(?<![a-z0-9])(?:shaft|spindle|axle)(?![a-z0-9])", re.I), "shaft", "inner", "medium", 0.70, "designation_keyword:shaft"),
    (re.compile(r"(?<![a-z0-9])(?:gear|pinion|sprocket|pulley)(?![a-z0-9])", re.I), "gear", "inner", "medium", 0.70, "designation_keyword:gear"),
    (re.compile(r"(?<![a-z0-9])(?:bracket|gusset|mount)(?![a-z0-9])", re.I), "bracket", "upright", "medium", 0.65, "designation_keyword:bracket"),
)

_BARE_BEARING_CODE_RE = re.compile(r"^(?:6[0-3]\d{2})(?:[-_ ]?(?:2rs|zz|z|rs|2z))?$", re.I)


def _extract_meta_text(extracted_metadata: object | None) -> str:
    if extracted_metadata is None:
        return ""
    if isinstance(extracted_metadata, dict):
        pname = str(extracted_metadata.get("product_name") or "").strip()
        desc = str(extracted_metadata.get("description") or "").strip()
    else:
        pname = str(getattr(extracted_metadata, "product_name", None) or "").strip()
        desc = str(getattr(extracted_metadata, "description", None) or "").strip()
    return f"{pname} {desc}".strip()


def classify_part_with_evidence(
    part_no: str,
    step_name: str = "",
    role_overrides: dict[str, str] | None = None,
    override_rows: Iterable[dict] = (),
    extracted_metadata: object | None = None,
) -> dict:
    """
    Deterministic explainable part classifier separating `part_type` from `assembly_role`.
    Uses rule-based confidence tiers (not calibrated probabilities) and preserves explicit/confirmed overrides.
    """
    explicit = dict(role_overrides or {})
    pn = (part_no or "").strip()
    sn = (step_name or "").strip()
    norm_pn = normalize_part_no(pn)

    for key in (pn, sn, norm_pn):
        if key and key in explicit:
            role = str(explicit[key]).lower()
            return {
                "part_type": role,
                "assembly_role": role,
                "source": "explicit_exact",
                "confidence_tier": "confirmed",
                "confidence": 1.0,
                "confirmed": True,
                "evidence": [f"explicit_role_override:{key}"],
            }

    prefixes = [
        (k, v)
        for k, v in explicit.items()
        if (pn and pn.startswith(k)) or (sn and sn.startswith(k)) or (norm_pn and norm_pn.startswith(k))
    ]
    if prefixes:
        best_prefix = sorted(prefixes, key=lambda kv: len(kv[0]), reverse=True)[0]
        role = str(best_prefix[1]).lower()
        return {
            "part_type": role,
            "assembly_role": role,
            "source": "explicit_prefix",
            "confidence_tier": "confirmed",
            "confidence": 1.0,
            "confirmed": True,
            "evidence": [f"explicit_prefix_override:{best_prefix[0]}"],
        }

    norm_key = norm_pn.lower()
    for row in override_rows:
        r_pn = normalize_part_no(str(row.get("normalized_part_no", ""))).lower()
        r_role = str(row.get("role", "")).lower()
        if norm_key and r_pn == norm_key and r_role:
            return {
                "part_type": str(row.get("part_type") or r_role).lower(),
                "assembly_role": r_role,
                "source": "override_memory",
                "confidence_tier": "confirmed",
                "confidence": 1.0,
                "confirmed": True,
                "evidence": [f"override_memory:{norm_key}"],
            }

    base_text = f"{pn} {sn}".strip()
    meta_text = _extract_meta_text(extracted_metadata)
    text = f"{base_text} {meta_text}".strip() if meta_text else base_text
    for pat, ptype, role, tier, score, ev in _STANDARD_DESIGNATION_RULES:
        if pat.search(text):
            evs = [ev]
            if not pat.search(base_text) and meta_text:
                evs.append("xcaf_metadata_fallback")
            return {
                "part_type": ptype,
                "assembly_role": role,
                "source": "standard_designation",
                "confidence_tier": tier,
                "confidence": score,
                "confirmed": False,
                "evidence": evs,
            }

    # Bare 4-digit bearing code only when standalone (not e.g. PART_6205)
    for candidate in (pn, sn, norm_pn):
        if candidate and _BARE_BEARING_CODE_RE.match(candidate):
            return {
                "part_type": "bearing",
                "assembly_role": "inner",
                "source": "standard_designation",
                "confidence_tier": "low",
                "confidence": 0.45,
                "confirmed": False,
                "evidence": [f"possible_bearing_designation:{candidate}"],
            }

    text_l = text.lower()
    base_l = base_text.lower()
    tokens = set(re.findall(r"[a-z0-9]+", text_l))
    base_tokens = set(re.findall(r"[a-z0-9]+", base_l))
    for role_name, keywords in _TOKEN_ROLE_KEYWORDS:
        matched_kws = [kw for kw in keywords if kw in tokens or ("_" in kw and kw in text_l)]
        if matched_kws:
            evs = [f"token_keyword:{matched_kws[0]}"]
            if not any(kw in base_tokens or ("_" in kw and kw in base_l) for kw in matched_kws) and meta_text:
                evs.append("xcaf_metadata_fallback")
            return {
                "part_type": matched_kws[0],
                "assembly_role": role_name,
                "source": "token_keyword",
                "confidence_tier": "medium",
                "confidence": 0.60,
                "confirmed": False,
                "evidence": evs,
            }

    return {
        "part_type": "unknown",
        "assembly_role": "inner",
        "source": "default_inner",
        "confidence_tier": "none",
        "confidence": 0.0,
        "confirmed": False,
        "evidence": [],
    }


def predict_role_token_baseline(
    part_no: str,
    step_name: str = "",
    role_overrides: dict[str, str] | None = None,
    override_rows: Iterable[dict] = (),
    extracted_metadata: object | None = None,
) -> tuple[str, str]:
    """
    Deterministic Phase 6a baseline classifier:
      1. Exact explicit role_overrides (never overridden)
      2. Longest prefix explicit role_overrides
      3. Historical normalized override memory
      4. Standard designation rules
      5. Descriptive token keyword baseline
    Returns (predicted_role, source).
    """
    res = classify_part_with_evidence(
        part_no=part_no,
        step_name=step_name,
        role_overrides=role_overrides,
        override_rows=override_rows,
        extracted_metadata=extracted_metadata,
    )
    return str(res["assembly_role"]), str(res["source"])


def _fingerprint_similarity(fp_a: dict, fp_b: dict) -> float:
    """Compute bounded [0, 1] similarity between two transform-invariant shape fingerprints."""
    def _rel_sim(va: float, vb: float) -> float:
        denom = max(abs(va), abs(vb), 1e-6)
        return max(0.0, 1.0 - abs(va - vb) / denom)

    scores: list[tuple[float, float]] = []  # (weight, score)
    va, vb = float(fp_a.get("volume_mm3", 0.0)), float(fp_b.get("volume_mm3", 0.0))
    if va > 0 or vb > 0:
        scores.append((0.20, _rel_sim(va, vb)))
    aa, ab = float(fp_a.get("surface_area_mm2", 0.0)), float(fp_b.get("surface_area_mm2", 0.0))
    if aa > 0 or ab > 0:
        scores.append((0.20, _rel_sim(aa, ab)))

    da = fp_a.get("sorted_bbox_mm") or []
    db = fp_b.get("sorted_bbox_mm") or []
    if len(da) == 3 and len(db) == 3:
        dim_sim = sum(_rel_sim(float(x), float(y)) for x, y in zip(da, db)) / 3.0
        scores.append((0.20, dim_sim))

    ia = fp_a.get("inertia_ratios") or []
    ib = fp_b.get("inertia_ratios") or []
    if len(ia) == 3 and len(ib) == 3:
        iner_sim = sum(max(0.0, 1.0 - abs(float(x) - float(y))) for x, y in zip(ia, ib)) / 3.0
        scores.append((0.15, iner_sim))

    ha = fp_a.get("face_hist") or {}
    hb = fp_b.get("face_hist") or {}
    if ha and hb:
        l1 = sum(abs(float(ha.get(k, 0.0)) - float(hb.get(k, 0.0))) for k in ("plane", "cylinder", "cone", "torus", "sphere", "other"))
        scores.append((0.15, max(0.0, 1.0 - 0.5 * l1)))

    hc_a, hc_b = int(fp_a.get("hole_count", 0)), int(fp_b.get("hole_count", 0))
    hd_a = [float(x) for x in (fp_a.get("hole_diameters_mm") or [])]
    hd_b = [float(x) for x in (fp_b.get("hole_diameters_mm") or [])]
    if hc_a == 0 and hc_b == 0:
        hole_sim = 1.0
    elif hc_a != hc_b:
        hole_sim = max(0.0, 1.0 - abs(hc_a - hc_b) / max(hc_a, hc_b)) * 0.5
    else:
        n_hd = min(len(hd_a), len(hd_b))
        hole_sim = (sum(_rel_sim(hd_a[i], hd_b[i]) for i in range(n_hd)) / n_hd) if n_hd > 0 else 1.0
    scores.append((0.10, hole_sim))

    w_sum = sum(w for w, _ in scores)
    return round(sum(w * s for w, s in scores) / max(w_sum, 1e-9), 4) if scores else 0.0


def suggest_role_by_shape_similarity(
    query_fingerprint: dict,
    reference_records: Iterable[dict],
    *,
    min_similarity: float = 0.90,
    min_margin: float = 0.05,
) -> dict | None:
    """
    Suggest a part classification from engineer-confirmed shape fingerprints only.
    Never acts as an override (`confirmed=False`); enforces both threshold and top-2 margin gating.
    """
    scored: list[tuple[float, dict]] = []
    for ref in reference_records:
        if ref.get("confirmed") is not True:
            continue
        ref_fp = ref.get("fingerprint")
        role = str(ref.get("assembly_role") or ref.get("role") or "").lower()
        if not isinstance(ref_fp, dict) or not role:
            continue
        sim = _fingerprint_similarity(query_fingerprint, ref_fp)
        scored.append((sim, {**ref, "assembly_role": role}))

    if not scored:
        return None
    scored.sort(key=lambda item: item[0], reverse=True)
    best_sim, best_ref = scored[0]
    if best_sim < float(min_similarity):
        return None

    best_role = best_ref["assembly_role"]
    best_ptype = str(best_ref.get("part_type") or best_role).lower()
    second_distinct_sim = max(
        (s for s, r in scored[1:] if r["assembly_role"] != best_role or str(r.get("part_type") or "").lower() != best_ptype),
        default=0.0,
    )
    if second_distinct_sim > 0.0 and (best_sim - second_distinct_sim) < float(min_margin):
        return None

    return {
        "part_type": best_ptype,
        "assembly_role": best_role,
        "source": "shape_similarity",
        "confidence_tier": "medium" if best_sim >= 0.95 else "low",
        "confidence": best_sim,
        "confirmed": False,
        "matched_reference_part_no": best_ref.get("part_no", ""),
        "evidence": [
            f"shape_similarity:{best_sim:.3f}",
            f"matched_confirmed_ref:{best_ref.get('part_no') or best_ref.get('mesh_id') or 'ref'}",
        ],
    }


def evaluate_role_classifier_with_bootstrap(
    labeled_records: list[dict],
    predict_fn,
    *,
    n_boot: int = 200,
    seed: int = 42,
) -> dict:
    """Evaluate macro-F1, per-class recall, and 95% bootstrap confidence intervals for Phase 6a gating."""
    if not labeled_records:
        return {"count": 0, "macro_f1": 0.0, "macro_f1_ci95": [0.0, 0.0], "per_class_recall": {}}

    labels = sorted({str(r["role"]).lower() for r in labeled_records if r.get("role")})
    y_true = [str(r["role"]).lower() for r in labeled_records]
    y_pred = [str(predict_fn(r)).lower() for r in labeled_records]

    def _metrics(idxs: list[int]) -> tuple[float, dict[str, float]]:
        f1s: list[float] = []
        recalls: dict[str, float] = {}
        for cls in labels:
            tp = sum(1 for i in idxs if y_true[i] == cls and y_pred[i] == cls)
            fp = sum(1 for i in idxs if y_true[i] != cls and y_pred[i] == cls)
            fn = sum(1 for i in idxs if y_true[i] == cls and y_pred[i] != cls)
            rec = tp / (tp + fn) if (tp + fn) > 0 else 0.0
            prec = tp / (tp + fp) if (tp + fp) > 0 else 0.0
            f1 = (2.0 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0
            recalls[cls] = round(rec, 4)
            f1s.append(f1)
        macro = float(sum(f1s) / len(f1s)) if f1s else 0.0
        return round(macro, 4), recalls

    base_macro, base_recalls = _metrics(list(range(len(labeled_records))))
    rng = np.random.default_rng(seed)
    n = len(labeled_records)
    boot_macros: list[float] = []
    for _ in range(max(10, int(n_boot))):
        sample_idxs = rng.integers(0, n, size=n).tolist()
        m, _ = _metrics(sample_idxs)
        boot_macros.append(m)
    lo, hi = np.percentile(np.asarray(boot_macros, dtype=np.float64), [2.5, 97.5])
    return {
        "count": n,
        "macro_f1": base_macro,
        "macro_f1_ci95": [round(float(lo), 4), round(float(hi), 4)],
        "per_class_recall": base_recalls,
    }

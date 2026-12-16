"""Lightweight local opt-in decision logger and offline ready-frontier replay (Phase 6b)."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import threading
from typing import Iterable, Optional

from .core.io_utils import atomic_write_text

_LOGGER = logging.getLogger(__name__)
_DECISION_LOG_LOCK = threading.RLock()

DECISION_LOG_SCHEMA_VERSION = 1
DEFAULT_RETENTION_CAP = 500


def _config_path(cache_dir: Path) -> Path:
    return Path(cache_dir) / "ml_decision_logger_config.json"


def _log_path(cache_dir: Path) -> Path:
    return Path(cache_dir) / "ml_decisions_v1.jsonl"


def is_decision_logging_enabled(cache_dir: Path) -> bool:
    cfg_p = _config_path(cache_dir)
    with _DECISION_LOG_LOCK:
        if not cfg_p.exists():
            return False
        try:
            data = json.loads(cfg_p.read_text(encoding="utf-8"))
            return bool(data.get("opt_in", False))
        except Exception as exc:
            _LOGGER.warning("Failed to read decision logger config %s: %s", cfg_p, exc)
            return False


def set_decision_logging_enabled(cache_dir: Path, enabled: bool) -> dict:
    cache_dir = Path(cache_dir)
    with _DECISION_LOG_LOCK:
        cache_dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": DECISION_LOG_SCHEMA_VERSION,
            "opt_in": bool(enabled),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        atomic_write_text(_config_path(cache_dir), json.dumps(payload, indent=2))
        return payload


def clear_decision_logs(cache_dir: Path) -> dict:
    lp = _log_path(cache_dir)
    with _DECISION_LOG_LOCK:
        removed = 0
        if lp.exists():
            lines = [ln for ln in lp.read_text(encoding="utf-8").splitlines() if ln.strip()]
            removed = len(lines)
            lp.unlink()
        return {"cleared": True, "removed_records": removed}


def read_decision_logs(cache_dir: Path) -> list[dict]:
    lp = _log_path(cache_dir)
    with _DECISION_LOG_LOCK:
        if not lp.exists():
            return []
        out: list[dict] = []
        for line in lp.read_text(encoding="utf-8").splitlines():
            if line.strip():
                try:
                    out.append(json.loads(line))
                except Exception as exc:
                    _LOGGER.warning("Skipping corrupt decision log line in %s: %s", lp, exc)
                    continue
        return out


def log_approved_decision(
    cache_dir: Path,
    *,
    project_hash: str,
    product_family: str,
    raw_unit_order: list[str],
    final_unit_order: list[str],
    run_spec: Optional[dict] = None,
    precedence_edges: Optional[list[tuple[str, str]]] = None,
    correction_diff: Optional[dict] = None,
    retention_cap: int = DEFAULT_RETENTION_CAP,
) -> Optional[dict]:
    """Append a compact local decision record when opt-in is enabled. Does nothing when opted out."""
    with _DECISION_LOG_LOCK:
        if not is_decision_logging_enabled(cache_dir):
            return None
        cache_dir = Path(cache_dir)
        cache_dir.mkdir(parents=True, exist_ok=True)
        human_edited = list(raw_unit_order) != list(final_unit_order)
        record = {
            "schema_version": DECISION_LOG_SCHEMA_VERSION,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "project_hash": str(project_hash),
            "product_family": str(product_family or "unknown"),
            "human_edited": human_edited,
            "untouched_approval": not human_edited,
            "run_spec": run_spec or {},
            "raw_unit_order": list(raw_unit_order),
            "final_unit_order": list(final_unit_order),
            "precedence_edges": [list(e) for e in (precedence_edges or [])],
            "correction_diff": correction_diff or {},
        }
        existing = read_decision_logs(cache_dir)
        existing.append(record)
        cap = max(1, int(retention_cap))
        if len(existing) > cap:
            existing = existing[-cap:]
        lp = _log_path(cache_dir)
        atomic_write_text(lp, "".join(json.dumps(r, sort_keys=True) + "\n" for r in existing))
        return record


def replay_decision_pairs(
    record: dict,
    *,
    include_untouched: bool = False,
) -> list[dict]:
    """
    Offline ready-frontier replay extractor.
    Computes valid ready frontier at each decision step without overhead during live generation.
    Excludes untouched auto-generated approvals by default so rankers do not imitate baseline heuristics.
    """
    if not include_untouched and not record.get("human_edited", False):
        return []
    final_order = list(record.get("final_unit_order") or [])
    if len(final_order) < 2:
        return []
    all_units = set(final_order)
    preds: dict[str, set[str]] = {uid: set() for uid in all_units}
    for edge in record.get("precedence_edges") or []:
        if isinstance(edge, (list, tuple)) and len(edge) >= 2:
            before_id, after_id = str(edge[0]), str(edge[1])
            if before_id in preds and after_id in preds and before_id != after_id:
                preds[after_id].add(before_id)

    placed: set[str] = set()
    decisions: list[dict] = []
    for step_idx, chosen_id in enumerate(final_order):
        ready = sorted(
            uid for uid in (all_units - placed)
            if preds.get(uid, set()).issubset(placed)
        )
        if chosen_id not in ready:
            ready = sorted({chosen_id, *ready})
        skipped = [uid for uid in ready if uid != chosen_id]
        decisions.append({
            "project_hash": record.get("project_hash"),
            "product_family": record.get("product_family"),
            "step_index": step_idx,
            "chosen_unit_id": chosen_id,
            "ready_frontier_unit_ids": ready,
            "skipped_unit_ids": skipped,
        })
        placed.add(chosen_id)
    return decisions


def dataset_readiness_summary(records: Iterable[dict]) -> dict:
    """Summarize logged human-edited product families toward Phase 6c training thresholds."""
    all_recs = list(records)
    edited = [r for r in all_recs if r.get("human_edited")]
    families = sorted({str(r.get("product_family") or "unknown") for r in edited})
    return {
        "total_records": len(all_recs),
        "human_edited_records": len(edited),
        "untouched_records": len(all_recs) - len(edited),
        "distinct_product_families": len(families),
        "product_families": families,
        "ready_for_6c_ranker": len(edited) >= 50 and len(families) >= 5,
    }

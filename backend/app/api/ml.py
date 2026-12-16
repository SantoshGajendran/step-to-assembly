"""Decision logging opt-in/log endpoints and scorer weight reset route."""

from __future__ import annotations

from fastapi import APIRouter

from ..core.config import CACHE_DIR
from ..core.runtime import main_attr
from ..decision_logger import (
    clear_decision_logs,
    dataset_readiness_summary,
    is_decision_logging_enabled,
    log_approved_decision,
    read_decision_logs,
    set_decision_logging_enabled,
)
from ..projects.store import load_cached_result
from ..schemas.requests import DecisionOptInRequest, LogDecisionRequest
from ..sequence_engine import compute_manual_correction_diff
from ..sequence_scorer import reset_weights

router = APIRouter()


@router.post("/api/settings/reset-scorer-weights")
def api_reset_scorer_weights():
    """Reset learned scorer feature weights back to defaults."""
    return reset_weights(main_attr("CACHE_DIR", CACHE_DIR))


@router.get("/api/ml/decisions/status")
def get_decision_logger_status():
    """Return decision-logging opt-in status and accumulated dataset summary."""
    cache_dir = main_attr("CACHE_DIR", CACHE_DIR)
    return {
        "opt_in": is_decision_logging_enabled(cache_dir),
        "summary": dataset_readiness_summary(read_decision_logs(cache_dir)),
    }


@router.post("/api/ml/decisions/opt-in")
def set_decision_logger_opt_in(req: DecisionOptInRequest):
    """Enable or disable opt-in assembly decision telemetry logging."""
    return set_decision_logging_enabled(main_attr("CACHE_DIR", CACHE_DIR), req.enabled)


@router.delete("/api/ml/decisions")
def delete_decision_logs():
    """Clear all logged assembly decision records from cache."""
    return clear_decision_logs(main_attr("CACHE_DIR", CACHE_DIR))


@router.post("/api/project/{file_hash}/log-decision")
def log_project_approved_decision(file_hash: str, req: LogDecisionRequest):
    """Append an approved manual vs. auto-generated correction delta if opt-in is active."""
    cache_dir = main_attr("CACHE_DIR", CACHE_DIR)
    result = main_attr("_load_cached_result", load_cached_result)(file_hash)
    if not is_decision_logging_enabled(cache_dir):
        return {"logged": False, "reason": "opt_in_disabled"}
    rec = result.recorded_sequence
    if rec is None or not rec.steps:
        return {"logged": False, "reason": "no_recorded_sequence"}
    raw_steps = rec.raw_steps or rec.steps
    raw_order = [sp.unit_id for st in raw_steps for sp in st.parts]
    final_order = [sp.unit_id for st in rec.steps for sp in st.parts]
    run_spec_dump = rec.provenance.run_spec.model_dump(mode="json") if (rec.provenance and rec.provenance.run_spec) else {}
    diff_summary = compute_manual_correction_diff(raw_steps, rec.steps)
    logged = log_approved_decision(
        cache_dir,
        project_hash=file_hash,
        product_family=req.product_family,
        raw_unit_order=raw_order,
        final_unit_order=final_order,
        run_spec=run_spec_dump,
        correction_diff=diff_summary,
    )
    return {"logged": logged is not None, "record": logged}

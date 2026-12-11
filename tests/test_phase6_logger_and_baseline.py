from __future__ import annotations

from pathlib import Path
import sys

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app import main as app_main  # noqa: E402
from app.decision_logger import (  # noqa: E402
    clear_decision_logs,
    dataset_readiness_summary,
    is_decision_logging_enabled,
    log_approved_decision,
    read_decision_logs,
    replay_decision_pairs,
    set_decision_logging_enabled,
)
from app.part_classifier import (  # noqa: E402
    evaluate_role_classifier_with_bootstrap,
    predict_role_token_baseline,
)


def test_decision_logger_opt_in_retention_replay_and_delete(tmp_path: Path):
    cache_dir = tmp_path / "ml_cache"
    # Disabled by default — never logs unprompted
    assert is_decision_logging_enabled(cache_dir) is False
    skipped = log_approved_decision(
        cache_dir,
        project_hash="aaaabbbbccccdddd",
        product_family="gearbox",
        raw_unit_order=["u1", "u2", "u3"],
        final_unit_order=["u1", "u3", "u2"],
    )
    assert skipped is None
    assert read_decision_logs(cache_dir) == []

    # Opt-in + write records + retention cap
    set_decision_logging_enabled(cache_dir, True)
    assert is_decision_logging_enabled(cache_dir) is True

    # Untouched approval must be separated from human-edited approvals
    rec_untouched = log_approved_decision(
        cache_dir,
        project_hash="1111111111111111",
        product_family="gearbox",
        raw_unit_order=["u1", "u2", "u3"],
        final_unit_order=["u1", "u2", "u3"],
    )
    assert rec_untouched is not None and rec_untouched["untouched_approval"] is True
    assert replay_decision_pairs(rec_untouched) == []

    rec_edited = log_approved_decision(
        cache_dir,
        project_hash="2222222222222222",
        product_family="enclosure",
        raw_unit_order=["u1", "u2", "u3"],
        final_unit_order=["u1", "u3", "u2"],
        precedence_edges=[("u1", "u2"), ("u1", "u3")],
    )
    assert rec_edited is not None and rec_edited["human_edited"] is True
    pairs = replay_decision_pairs(rec_edited)
    assert len(pairs) == 3
    assert pairs[0]["chosen_unit_id"] == "u1"
    assert pairs[1]["chosen_unit_id"] == "u3"
    assert pairs[1]["ready_frontier_unit_ids"] == ["u2", "u3"]

    summary = dataset_readiness_summary(read_decision_logs(cache_dir))
    assert summary["human_edited_records"] == 1
    assert summary["untouched_records"] == 1
    assert summary["ready_for_6c_ranker"] is False

    # Retention cap & delete API
    for i in range(5):
        log_approved_decision(
            cache_dir,
            project_hash=f"p{i}",
            product_family=f"fam{i}",
            raw_unit_order=["a", "b"],
            final_unit_order=["b", "a"],
            retention_cap=3,
        )
    assert len(read_decision_logs(cache_dir)) == 3
    cleared = clear_decision_logs(cache_dir)
    assert cleared["cleared"] is True and cleared["removed_records"] == 3
    assert read_decision_logs(cache_dir) == []


def test_role_classifier_baseline_overrides_and_bootstrap_ci():
    overrides = {"BRK-100": "upright", "PN-COV": "panel"}
    assert predict_role_token_baseline("BRK-100_RevB", role_overrides=overrides) == ("upright", "explicit_exact")
    assert predict_role_token_baseline("PN-COV-01", role_overrides=overrides) == ("panel", "explicit_prefix")
    assert predict_role_token_baseline("PN-COV-01", role_overrides={**overrides, "PN-COV-01": "door"}) == ("door", "explicit_exact")
    assert predict_role_token_baseline("M6_SHCS_BOLT")[0] == "fastener"
    assert predict_role_token_baseline("MAIN_CHASSIS")[0] == "base"
    assert predict_role_token_baseline("REAR_COVER")[0] == "panel"

    labeled = [
        {"part_no": "M6_BOLT", "role": "fastener"},
        {"part_no": "WASHER_10", "role": "fastener"},
        {"part_no": "MAIN_BASE_FRAME", "role": "base"},
        {"part_no": "TOP_COVER_LID", "role": "panel"},
        {"part_no": "CABINET_DOOR", "role": "door"},
        {"part_no": "UPRIGHT_COLUMN", "role": "upright"},
        {"part_no": "ACP1278_1", "role": "inner"},
    ]
    eval_out = evaluate_role_classifier_with_bootstrap(
        labeled,
        lambda row: predict_role_token_baseline(row["part_no"])[0],
        n_boot=50,
    )
    assert eval_out["count"] == 7
    assert eval_out["macro_f1"] >= 0.99
    assert len(eval_out["macro_f1_ci95"]) == 2
    assert eval_out["per_class_recall"]["base"] == 1.0
    assert eval_out["per_class_recall"]["panel"] == 1.0


def test_ml_decision_logger_api_endpoints():
    client = TestClient(app_main.app)
    r_status = client.get("/api/ml/decisions/status")
    assert r_status.status_code == 200
    assert r_status.json()["opt_in"] is False

    assert client.post("/api/ml/decisions/opt-in", json={"enabled": True}).status_code == 200
    assert client.get("/api/ml/decisions/status").json()["opt_in"] is True
    assert client.delete("/api/ml/decisions").status_code == 200
    assert client.post("/api/ml/decisions/opt-in", json={"enabled": False}).status_code == 200

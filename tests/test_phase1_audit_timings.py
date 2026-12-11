from __future__ import annotations

import json
from pathlib import Path
import sys
import time
import tracemalloc

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.model_checks import run_model_checks  # noqa: E402
from app.models import AssemblyStep, ProjectSettings  # noqa: E402
from app.sequence_engine import (  # noqa: E402
    _collect_leaves,
    _get_cached_solver_context,
    generate_auto_recorded_sequence,
)
from app.simulator import simulate_sequence  # noqa: E402
from app.step_parser import parse_step_file  # noqa: E402
from app.tessellator import export_prototypes_to_glb  # noqa: E402


def _measure_step_file_audit(step_path: Path, cache_root: Path) -> dict:
    tracemalloc.start()
    t0 = time.perf_counter()
    parsed = parse_step_file(step_path)
    glb_files = export_prototypes_to_glb(parsed.prototypes, cache_root, parsed.file_hash)
    parse_s = time.perf_counter() - t0

    t1 = time.perf_counter()
    run_model_checks(parsed)
    leaves = _collect_leaves(parsed.tree)
    qa_s = time.perf_counter() - t1

    settings = ProjectSettings(up_axis="+Y", solver_rule_version=3)
    units = list(parsed.tree.children or leaves)
    t2 = time.perf_counter()
    units_ord, ctx = _get_cached_solver_context(
        units,
        cache_root,
        parsed.file_hash,
        glb_files,
        settings.tolerance_mm,
        settings.up_axis,
    )
    contact_graph_s = time.perf_counter() - t2
    adj = ctx[5]
    n_u = max(1, len(units_ord))
    total_pairs = max(1, n_u * (n_u - 1) // 2)
    adj_pairs = sum(len(v) for v in adj.values()) // 2
    pruning_ratio = 1.0 - (adj_pairs / float(total_pairs))

    t3 = time.perf_counter()
    auto_out = generate_auto_recorded_sequence(
        parsed.tree,
        cache_root,
        parsed.file_hash,
        glb_files,
        existing_steps=[],
        mode="full",
        granularity="leaves",
        settings=settings,
        strategy="outside_in",
    )
    sequence_s = time.perf_counter() - t3

    steps_objs = [AssemblyStep(**s) for s in auto_out["steps"]]
    t4 = time.perf_counter()
    sim_report = simulate_sequence(
        parsed.tree,
        cache_root,
        parsed.file_hash,
        glb_files,
        steps_objs,
        settings=settings,
        state_source="live_request",
    )
    sim_s = time.perf_counter() - t4
    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    disagreements = 0
    for st, srep in zip(steps_objs, sim_report.steps):
        rep_by_uid = {pr.unit_id: pr for pr in srep.parts}
        for sp in st.parts:
            pr = rep_by_uid.get(sp.unit_id)
            if pr is None:
                continue
            solver_blocked = not bool(sp.collision_free)
            sim_red = pr.verdict == "red"
            if solver_blocked != sim_red:
                disagreements += 1

    return {
        "file": step_path.name,
        "leaves": len(leaves),
        "units": len(units_ord),
        "parse_s": round(parse_s, 3),
        "qa_s": round(qa_s, 4),
        "contact_graph_s": round(contact_graph_s, 3),
        "sequence_s": round(sequence_s, 3),
        "simulation_s": round(sim_s, 3),
        "sim_per_step_s": round(sim_s / max(1, len(sim_report.steps)), 3),
        "pruning_ratio": round(pruning_ratio, 4),
        "peak_ram_mb": round(peak_bytes / (1024.0 * 1024.0), 2),
        "solver_sim_disagreements": disagreements,
        "sim_red": sim_report.red_count,
        "sim_amber": sim_report.amber_count,
        "sim_unchecked": len(sim_report.unchecked_items),
    }


def test_gearbox_import_and_simulator_stage_timings_and_memory(tmp_path: Path):
    step_path = ROOT / "samples" / "Gearbox_Assembly.step"
    assert step_path.exists()
    metrics = _measure_step_file_audit(step_path, tmp_path)
    out_file = tmp_path / "gearbox_stage_audit.json"
    out_file.write_text(json.dumps(metrics, indent=2), encoding="utf-8")

    assert metrics["parse_s"] > 0.0
    assert metrics["sequence_s"] < 60.0
    assert metrics["simulation_s"] < 60.0
    assert metrics["sim_per_step_s"] < 15.0
    assert metrics["peak_ram_mb"] < 2048.0
    assert 0.0 <= metrics["pruning_ratio"] <= 1.0


@pytest.mark.slow
def test_md3400_import_and_simulator_stage_timings_and_memory(tmp_path: Path):
    step_path = ROOT / "samples" / "MD3400-1-V2.STEP"
    if not step_path.exists():
        pytest.skip("MD3400 sample file not present on disk.")
    metrics = _measure_step_file_audit(step_path, tmp_path)
    assert metrics["parse_s"] > 0.0
    assert metrics["leaves"] > 100

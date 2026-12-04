"""Isolated subprocess worker for OpenCascade STEP parsing and GLB tessellation.

Runs in a killable child process writing exclusively into an isolated staging root so
cancelling mid-parse immediately terminates OpenCascade C++ without leaving partial files
in `CACHE_DIR/<file_hash>/`.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from .model_checks import run_model_checks
from .models import WorkerParseOutput, atomic_write_text
from .step_parser import build_flat_bom, build_top_level_bom, compute_file_hash, parse_step_file
from .tessellator import export_prototypes_to_glb


def _emit(payload: dict) -> None:
    sys.stdout.write(json.dumps(payload) + "\n")
    sys.stdout.flush()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Isolated STEP parse + tessellation worker")
    parser.add_argument("--step-path", required=True, help="Path to input .step/.stp file")
    parser.add_argument("--stage-root", required=True, help="Isolated temporary staging root directory")
    parser.add_argument("--file-hash", required=False, default="", help="Expected 16-char file hash")
    args = parser.parse_args(argv)

    step_path = Path(args.step_path)
    stage_root = Path(args.stage_root)
    stage_root.mkdir(parents=True, exist_ok=True)

    def progress_cb(pct: float, stage: str) -> None:
        _emit({"type": "progress", "pct": float(pct), "stage": str(stage)})

    try:
        parsed = parse_step_file(step_path, progress_cb=progress_cb)
        effective_hash = args.file_hash or parsed.file_hash or compute_file_hash(step_path)
        parsed.file_hash = effective_hash

        glb_files = export_prototypes_to_glb(
            parsed.prototypes,
            stage_root,
            effective_hash,
            progress_cb=progress_cb,
        )

        progress_cb(90.0, "Running model checks & building BOM")
        checks = run_model_checks(parsed)
        top_bom = build_top_level_bom(parsed.tree)
        flat_bom = build_flat_bom(parsed.leaf_instances)

        worker_out = WorkerParseOutput(
            file_hash=effective_hash,
            filename=parsed.filename,
            assembly_name=parsed.assembly_name,
            total_instances=len(parsed.leaf_instances),
            unique_parts=len(parsed.prototypes),
            tree=parsed.tree,
            top_level_bom=top_bom,
            flat_bom=flat_bom,
            checks=checks,
            glb_files=glb_files,
            single_part_subassemblies=parsed.single_part_subassemblies,
        )
        summary_file = stage_root / effective_hash / "worker_output.json"
        atomic_write_text(summary_file, worker_out.model_dump_json())
        _emit({"type": "done", "summary_file": str(summary_file)})
        return 0
    except Exception as exc:
        _emit({"type": "error", "error": str(exc)})
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

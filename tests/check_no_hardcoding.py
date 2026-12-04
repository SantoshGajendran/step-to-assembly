"""Automated no-hardcoding check across W1-W4 modules."""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

TARGET_FILES = [
    ROOT / "backend" / "app" / "project_bundle.py",
    ROOT / "backend" / "app" / "projects_index.py",
    ROOT / "frontend" / "src" / "components" / "ProjectFileModals.tsx",
    ROOT / "frontend" / "src" / "components" / "ProjectsDashboard.tsx",
    ROOT / "frontend" / "src" / "utils" / "stepBoardEngine.ts",
    ROOT / "frontend" / "src" / "components" / "StepBoardPanel.tsx",
    ROOT / "frontend" / "src" / "utils" / "stepStore.ts",
    ROOT / "frontend" / "src" / "components" / "StepSettingsPanel.tsx",
    ROOT / "frontend" / "src" / "components" / "ExportPdfModal.tsx",
    ROOT / "backend" / "app" / "pdf_exporter.py",
    ROOT / "backend" / "app" / "holder_graph.py",
    ROOT / "backend" / "app" / "sequence_engine.py",
    ROOT / "frontend" / "src" / "components" / "HolderGraphPanel.tsx",
]

FORBIDDEN_PATTERNS = [
    (r"\bMD3400\b", "Hardcoded model MD3400"),
    (r"\bMD3409\b", "Hardcoded model MD3409"),
    (r"\bGearbox\b", "Hardcoded model Gearbox"),
    (r"\b(?:FR|RL|PN|APL|ACP|ARL|BF|BX|CV|PL)\d{3,5}\b", "Hardcoded part number"),
]


def main() -> int:
    violations: list[str] = []
    for fpath in TARGET_FILES:
        if not fpath.exists():
            continue
        text = fpath.read_text(encoding="utf-8")
        for lineno, line in enumerate(text.splitlines(), start=1):
            for rx, desc in FORBIDDEN_PATTERNS:
                if re.search(rx, line):
                    violations.append(f"{fpath.name}:{lineno}: {desc} -> {line.strip()}")
    if violations:
        print("NO-HARDCODE CHECK FAILED:")
        for v in violations:
            print(" ", v)
        return 1
    print(f"NO-HARDCODE CHECK PASSED: {len(TARGET_FILES)} files scanned, 0 violations.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

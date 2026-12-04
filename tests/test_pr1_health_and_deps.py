"""PR 1 tests: /api/health capability diagnostics, fallback error path, lazy imports, and zero PyMuPDF."""

import importlib.abc
from pathlib import Path
import sys

from fastapi.testclient import TestClient
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app import browser_utils  # noqa: E402
from app.main import app  # noqa: E402


def test_health_reports_capabilities_and_no_missing_deps():
    client = TestClient(app)
    resp = client.get("/api/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    caps = data["capabilities"]
    assert caps["pdf_2d"] is True
    assert caps["pdf_3d"] is True
    assert caps["xlsx"] is True
    assert caps["chromium"] is True
    assert caps["decimation"] is True
    assert data["missing_deps"] == []
    assert data["remediation_hints"] == []


def test_health_reports_plain_language_hint_when_chromium_missing(monkeypatch):
    monkeypatch.setattr(browser_utils, "_CHROMIUM_PATH_OK", False)
    monkeypatch.setattr(browser_utils, "check_chromium_available", lambda: False)
    diag = browser_utils.get_runtime_capabilities()
    assert diag["capabilities"]["pdf_2d"] is False
    assert diag["capabilities"]["chromium"] is False
    assert "chromium" in diag["missing_deps"]
    assert any("playwright install chromium" in h for h in diag["remediation_hints"])


def test_launch_chromium_browser_readable_error_when_missing(monkeypatch):
    class _BrokenChromium:
        def launch(self, **kwargs):
            raise RuntimeError("Executable doesn't exist")

    class _FakePlaywright:
        chromium = _BrokenChromium()

    with pytest.raises(RuntimeError) as exc:
        browser_utils.launch_chromium_browser(_FakePlaywright())
    assert "playwright install chromium" in str(exc.value)


def test_lazy_imports_allow_boot_when_optional_export_deps_missing(monkeypatch):
    monkeypatch.setattr(
        browser_utils,
        "has_module",
        lambda name: False if name in ("reportlab", "openpyxl") else True,
    )
    monkeypatch.setattr(browser_utils, "check_chromium_available", lambda: True)
    diag = browser_utils.get_runtime_capabilities()
    assert diag["capabilities"]["pdf_3d"] is False
    assert diag["capabilities"]["xlsx"] is False
    assert diag["capabilities"]["pdf_2d"] is True
    assert "reportlab" in diag["missing_deps"]
    assert "openpyxl" in diag["missing_deps"]

    # Also verify a real MetaPath block prevents import of reportlab/openpyxl without crashing boot
    class _Blocker(importlib.abc.MetaPathFinder):
        def find_spec(self, name, path, target=None):
            if name.split(".")[0] in ("reportlab", "openpyxl"):
                raise ImportError(f"Blocked {name}")
            return None

    blocker = _Blocker()
    sys.meta_path.insert(0, blocker)
    try:
        resp = TestClient(app).get("/api/health")
        assert resp.status_code == 200
    finally:
        sys.meta_path.remove(blocker)


def test_no_pymupdf_or_fitz_imports_in_backend_or_tests():
    for folder in (ROOT / "backend", ROOT / "tests"):
        for py_file in folder.rglob("*.py"):
            if py_file.name == "test_pr1_health_and_deps.py":
                continue
            text = py_file.read_text(encoding="utf-8")
            for line in text.splitlines():
                stripped = line.strip()
                assert not stripped.startswith(("import fitz", "from fitz", "import pymupdf", "from pymupdf")), (
                    f"Disallowed PyMuPDF import in {py_file}: {stripped}"
                )

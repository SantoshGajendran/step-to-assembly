"""Shared Playwright Chromium launcher and optional-dependency health diagnostics."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
from typing import Any

_CHROMIUM_PATH_OK: bool = False


def has_module(name: str) -> bool:
    """Return True if a Python module can be resolved without importing it."""
    try:
        return importlib.util.find_spec(name) is not None
    except Exception:
        return False


def _has_windows_edge() -> bool:
    """Return True when Microsoft Edge exists at standard Windows install paths."""
    if sys.platform != "win32":
        return False
    candidates = [
        Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
    ]
    return any(path.exists() for path in candidates)


def check_chromium_available() -> bool:
    """Check whether Playwright Chromium (or Windows Edge fallback) is available."""
    global _CHROMIUM_PATH_OK
    if _CHROMIUM_PATH_OK:
        return True
    if not has_module("playwright"):
        return False
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            exe = Path(p.chromium.executable_path)
            if exe.exists() or _has_windows_edge():
                _CHROMIUM_PATH_OK = True
                return True
    except Exception:
        if _has_windows_edge():
            _CHROMIUM_PATH_OK = True
            return True
        return False
    return False


def launch_chromium_browser(playwright_ctx: Any):
    """
    Launch headless Chromium via Playwright with WebGL enabled.
    Falls back to Microsoft Edge on Windows only if Playwright Chromium is absent.
    """
    args = ["--enable-webgl", "--use-gl=angle"]
    try:
        return playwright_ctx.chromium.launch(headless=True, args=args)
    except Exception as chromium_exc:
        if sys.platform == "win32":
            try:
                return playwright_ctx.chromium.launch(channel="msedge", headless=True, args=args)
            except Exception:
                pass
        raise RuntimeError(
            "Headless Chromium failed to launch. Run: python -m playwright install chromium"
        ) from chromium_exc


def get_runtime_capabilities() -> dict[str, Any]:
    """Inspect optional export packages and browser availability with plain-language hints."""
    facade = sys.modules.get("app.browser_utils")
    has_module_fn = (getattr(facade, "has_module", None) if facade is not None else None) or has_module
    check_chromium_fn = (
        getattr(facade, "check_chromium_available", None) if facade is not None else None
    ) or check_chromium_available
    has_pypdf = has_module_fn("pypdf")
    has_reportlab = has_module_fn("reportlab")
    has_openpyxl = has_module_fn("openpyxl")
    has_playwright = has_module_fn("playwright")
    has_chromium = check_chromium_fn() if has_playwright else False
    has_decimation = has_module_fn("fast_simplification")

    missing_deps: list[str] = []
    remediation_hints: list[str] = []

    if not has_pypdf:
        missing_deps.append("pypdf")
        remediation_hints.append("PDF export requires pypdf — run: pip install -r backend/requirements.txt")
    if not has_reportlab:
        missing_deps.append("reportlab")
        remediation_hints.append("3D PDF cover sheets require reportlab — run: pip install -r backend/requirements.txt")
    if not has_openpyxl:
        missing_deps.append("openpyxl")
        remediation_hints.append("Excel BOM export requires openpyxl — run: pip install -r backend/requirements.txt")
    if not has_playwright:
        missing_deps.append("playwright")
        remediation_hints.append("2D PDF rendering requires playwright — run: pip install playwright")
    elif not has_chromium:
        missing_deps.append("chromium")
        remediation_hints.append("Chromium browser missing — run: python -m playwright install chromium")
    if not has_decimation:
        missing_deps.append("fast-simplification")
        remediation_hints.append("Mesh simplification package missing — run: pip install -r backend/requirements.txt")

    return {
        "capabilities": {
            "pdf_2d": has_pypdf and has_playwright and has_chromium,
            "pdf_3d": has_pypdf and has_reportlab,
            "xlsx": has_openpyxl,
            "chromium": has_chromium,
            "decimation": has_decimation,
        },
        "missing_deps": missing_deps,
        "remediation_hints": remediation_hints,
    }

"""Tests for the security chain: CORS origin restriction, export-root injection, open-path containment."""

from __future__ import annotations

from pathlib import Path
import sys

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.main import OUTPUT_DIR, app, process_step_sync, _resolve_export_dir  # noqa: E402

THIN_BOX_STEP = ROOT / "tests" / "fixtures" / "thin_panel_box.step"


def test_cors_middleware_configured_correctly():
    """Verify CORS middleware is configured with allow_origin_regex for loopback only."""
    from starlette.middleware.cors import CORSMiddleware

    cors_middleware = None
    for middleware in app.user_middleware:
        if middleware.cls == CORSMiddleware:
            cors_middleware = middleware
            break

    assert cors_middleware is not None, "CORSMiddleware should be configured"
    # Access the middleware's kwargs via the `kwargs` attribute
    kwargs = cors_middleware.kwargs
    assert "allow_origin_regex" in kwargs
    assert kwargs["allow_origin_regex"] == r"^https?://(127\.0\.0\.1|localhost)(:\d+)?$"
    assert "allow_credentials" in kwargs
    assert kwargs["allow_credentials"] is True


def test_cors_rejects_non_loopback_origin():
    """Verify CORS configuration rejects non-loopback origins via regex."""
    from starlette.middleware.cors import CORSMiddleware
    import re

    cors_middleware = None
    for middleware in app.user_middleware:
        if middleware.cls == CORSMiddleware:
            cors_middleware = middleware
            break

    assert cors_middleware is not None
    kwargs = cors_middleware.kwargs
    pattern = kwargs["allow_origin_regex"]
    compiled = re.compile(pattern)

    # Loopback origins should match
    assert compiled.match("http://127.0.0.1:8000")
    assert compiled.match("http://127.0.0.1")
    assert compiled.match("http://localhost:5173")
    assert compiled.match("http://localhost")
    assert compiled.match("https://127.0.0.1:8000")
    assert compiled.match("https://localhost")

    # Non-loopback origins should NOT match
    assert not compiled.match("https://evil.example.com")
    assert not compiled.match("http://evil.example.com")
    assert not compiled.match("https://192.168.1.100:8000")
    assert not compiled.match("https://example.com")


def test_open_path_rejects_arbitrary_paths(tmp_path):
    """open-path must reject arbitrary filesystem paths, only allowing folders with app-created exports."""
    client = TestClient(app)

    # Arbitrary path outside any allowed root
    evil_file = tmp_path / "secret.txt"
    evil_file.write_text("secret", encoding="utf-8")
    r_bad = client.post("/api/open-path", json={"path": str(evil_file)})
    assert r_bad.status_code == 403

    # Path in OUTPUT_DIR but no app-created exports in that folder
    r_missing = client.post("/api/open-path", json={"path": str(OUTPUT_DIR / "nonexistent.pdf")})
    assert r_missing.status_code == 403

    # Try to open a file directly (should be redirected to parent folder, but still rejected if no exports)
    r_file = client.post("/api/open-path", json={"path": str(OUTPUT_DIR / "some_file.pdf")})
    assert r_file.status_code == 403


def test_export_root_injection_blocked():
    """Clients must not be able to inject arbitrary export roots via output_dir parameter."""
    # This test verifies that _resolve_export_dir ignores client-supplied paths
    # and always returns the fixed OUTPUT_DIR

    # Client tries to inject a path outside OUTPUT_DIR
    injected_path = _resolve_export_dir("/tmp/evil_export_root")
    assert injected_path == OUTPUT_DIR

    # Client tries to inject a relative path
    injected_path = _resolve_export_dir("../evil")
    assert injected_path == OUTPUT_DIR

    # None/empty returns OUTPUT_DIR
    injected_path = _resolve_export_dir(None)
    assert injected_path == OUTPUT_DIR

    injected_path = _resolve_export_dir("")
    assert injected_path == OUTPUT_DIR


def test_open_path_allows_app_created_export_folder():
    """After a successful export, the containing folder should be openable via /api/open-path."""
    client = TestClient(app)

    # Manually add a fake app-created path to test authorization logic
    # (Real export requires Playwright/server which isn't available in TestClient)
    from app.main import _app_created_paths, _jobs_lock
    test_file = OUTPUT_DIR / "test_export.pdf"
    test_file.parent.mkdir(parents=True, exist_ok=True)
    test_file.write_bytes(b"%PDF-1.4 test")

    with _jobs_lock:
        _app_created_paths.add(test_file.resolve())
        _app_created_paths.add(test_file.parent.resolve())

    try:
        # Now try to open the OUTPUT_DIR folder (which contains the app-created file)
        r_open = client.post("/api/open-path", json={"path": str(OUTPUT_DIR)})
        # Should succeed (200) because OUTPUT_DIR now contains an app-created export
        # Note: On headless CI, os.startfile/xdg-open may fail, but the API should return 200 before that
        # We only test the authorization logic here
        assert r_open.status_code in (200, 500)  # 500 if os.startfile fails on headless, but auth passed

        # Verify the response indicates the folder was opened
        if r_open.status_code == 200:
            assert "opened" in r_open.json()
    finally:
        # Clean up
        with _jobs_lock:
            _app_created_paths.discard(test_file.resolve())
            _app_created_paths.discard(test_file.parent.resolve())
        test_file.unlink(missing_ok=True)
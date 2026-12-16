"""Health check and SPA entrypoint routes."""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

from ..core.browser import get_runtime_capabilities
from ..core.config import FRONTEND_DIST, OUTPUT_DIR, STATIC_DIR
from ..core.runtime import main_attr

router = APIRouter()


@router.get("/api/health")
def health():
    """Return service health, configured export directory, and optional runtime capabilities."""
    diag = get_runtime_capabilities()
    output_dir = main_attr("OUTPUT_DIR", OUTPUT_DIR)
    return {
        "status": "ok",
        "default_output_dir": str(output_dir),
        **diag,
    }


@router.get("/", response_class=HTMLResponse)
async def index():
    """Serve built SPA entrypoint (with fallback to static placeholder)."""
    dist_index = FRONTEND_DIST / "index.html"
    if dist_index.exists():
        return dist_index.read_text(encoding="utf-8")
    return (STATIC_DIR / "index.html").read_text(encoding="utf-8")

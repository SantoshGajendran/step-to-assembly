"""Compatibility facade for browser utilities moved to ``app.core.browser``."""

from __future__ import annotations

from .core.browser import (
    _CHROMIUM_PATH_OK,
    check_chromium_available,
    get_runtime_capabilities,
    has_module,
    launch_chromium_browser,
)

__all__ = [
    "_CHROMIUM_PATH_OK",
    "has_module",
    "check_chromium_available",
    "launch_chromium_browser",
    "get_runtime_capabilities",
]

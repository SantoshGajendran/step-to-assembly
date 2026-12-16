"""Compatibility barrel re-exporting all domain schemas and atomic file helpers."""

from __future__ import annotations

from .core.io_utils import _WRITE_LOCKS, _WRITE_LOCKS_GUARD, _path_write_lock, atomic_write_bytes, atomic_write_text
from .schemas import *  # noqa: F401, F403
from .schemas import __all__ as _SCHEMA_ALL

__all__ = [*_SCHEMA_ALL, "atomic_write_bytes", "atomic_write_text"]

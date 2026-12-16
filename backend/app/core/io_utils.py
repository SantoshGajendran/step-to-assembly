"""Thread-safe atomic file writes, filename sanitization, and directory utilities."""

from __future__ import annotations

from collections import OrderedDict
import os
from pathlib import Path
import re
import threading
import time
import uuid
from typing import Optional

_WRITE_LOCKS_GUARD = threading.Lock()
_WRITE_LOCKS: OrderedDict[Path, threading.Lock] = OrderedDict()
_MAX_WRITE_LOCKS = 2048


def _path_write_lock(path: Path) -> threading.Lock:
    """Return a per-path mutex, bounding the lock registry to avoid unbounded growth."""
    rp = path.resolve()
    with _WRITE_LOCKS_GUARD:
        lk = _WRITE_LOCKS.get(rp)
        if lk is not None:
            _WRITE_LOCKS.move_to_end(rp)
            return lk
        lk = threading.Lock()
        _WRITE_LOCKS[rp] = lk
        if len(_WRITE_LOCKS) > _MAX_WRITE_LOCKS:
            for key in list(_WRITE_LOCKS.keys()):
                if len(_WRITE_LOCKS) <= _MAX_WRITE_LOCKS:
                    break
                candidate = _WRITE_LOCKS[key]
                if key != rp and not candidate.locked():
                    _WRITE_LOCKS.pop(key, None)
        return lk


def atomic_write_bytes(path: Path, data: bytes) -> None:
    """Write bytes atomically via per-path lock, same-dir temp file, and os.replace with Windows retry."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with _path_write_lock(path):
        tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}.tmp")
        try:
            tmp.write_bytes(data)
            for attempt in range(5):
                try:
                    os.replace(tmp, path)
                    break
                except PermissionError:
                    if attempt == 4:
                        raise
                    time.sleep(0.01 * (attempt + 1))
        finally:
            if tmp.exists():
                tmp.unlink(missing_ok=True)


def atomic_write_text(path: Path, content: str, encoding: str = "utf-8") -> None:
    """Write text atomically via per-path lock, same-dir temp file, and os.replace with Windows retry."""
    atomic_write_bytes(path, content.encode(encoding))


def sanitize_export_filename(raw_name: Optional[str]) -> Optional[str]:
    """Strip directory traversal and unsafe filesystem characters from an export filename."""
    if not raw_name:
        return None
    name = Path(raw_name).name
    cleaned = re.sub(r"[^\w.\- ()]", "_", name).strip()
    return cleaned or None


def sanitize_upload_filename(raw_name: Optional[str], default: str = "model.step") -> str:
    """Return a safe single-segment filename for uploaded CAD models."""
    name = Path(raw_name or default).name
    cleaned = re.sub(r"[^\w.\- ()]", "_", name).strip()
    return cleaned or default


def directory_size_bytes(path: Path) -> int:
    """Compute total regular file size under `path`, ignoring inaccessible entries."""
    total = 0
    try:
        for entry in path.rglob("*"):
            if entry.is_file():
                total += entry.stat().st_size
    except OSError:
        pass
    return total

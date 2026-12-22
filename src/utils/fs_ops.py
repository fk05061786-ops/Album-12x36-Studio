"""Filesystem helpers: atomic writes and small cache/path utilities.

PySide6-free. Used by core/utils for stability on flaky/mobile filesystems.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Any


def ensure_dir(path: str | Path) -> Path:
    p = Path(path)
    p.mkdir(parents=True, exist_ok=True)
    return p


def file_fingerprint(path: str | Path) -> dict[str, Any]:
    p = Path(path)
    try:
        st = p.stat()
    except FileNotFoundError:
        return {"path": str(p), "exists": False, "size": None, "mtime_ns": None}
    return {"path": str(p), "exists": True, "size": st.st_size, "mtime_ns": st.st_mtime_ns}


def atomic_write_text(path: str | Path, text: str, encoding: str = "utf-8") -> Path:
    dest = Path(path)
    ensure_dir(dest.parent)
    fd, tmp_name = tempfile.mkstemp(prefix=dest.name + ".", dir=str(dest.parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding=encoding) as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, dest)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
    return dest


def atomic_write_bytes(path: str | Path, data: bytes) -> Path:
    dest = Path(path)
    ensure_dir(dest.parent)
    fd, tmp_name = tempfile.mkstemp(prefix=dest.name + ".", dir=str(dest.parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, dest)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
    return dest

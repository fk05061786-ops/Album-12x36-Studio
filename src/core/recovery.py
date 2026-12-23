"""Autosave / crash-recovery snapshots kept outside normal project files.

Recovery data lives under ``%LOCALAPPDATA%\\Album12x36Studio\\recovery`` (or an
explicit directory for tests) and is written atomically, so a crash mid-write
can never leave a half-written recovery file.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

RECOVERY_VERSION = 1
RECOVERY_DIR_NAME = "recovery"
RECOVERY_FILE_PREFIX = "recovery"

__all__ = [
    "RECOVERY_VERSION",
    "clear_recovery_files",
    "default_recovery_dir",
    "find_latest_recovery",
    "has_valid_recovery",
    "recovery_counts",
    "save_recovery_snapshot",
]


def default_recovery_dir() -> Path:
    root = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_DATA_HOME")
    if root:
        return Path(root) / "Album12x36Studio" / RECOVERY_DIR_NAME
    return Path.home() / ".album12x36studio" / RECOVERY_DIR_NAME


def _resolve_dir(recovery_dir: str | Path | None) -> Path:
    return Path(recovery_dir).expanduser() if recovery_dir else default_recovery_dir()


def recovery_counts(project: dict[str, Any]) -> tuple[int, int]:
    """(sheet_count, placement_count) for a project dict."""
    spreads = (project or {}).get("spreads") or []
    sheets = [s for s in spreads if isinstance(s, dict)]
    placements = sum(len(s.get("placements") or []) for s in sheets)
    return len(sheets), placements


def save_recovery_snapshot(
    project: dict[str, Any],
    original_path: str = "",
    recovery_dir: str | Path | None = None,
) -> Path:
    """Atomically write one recovery snapshot; returns the written path."""
    if not isinstance(project, dict):
        raise TypeError("project must be a dict")
    directory = _resolve_dir(recovery_dir)
    directory.mkdir(parents=True, exist_ok=True)
    sheet_count, placement_count = recovery_counts(project)
    payload = {
        "version": RECOVERY_VERSION,
        "saved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "original_project_path": str(original_path or ""),
        "sheet_count": sheet_count,
        "placement_count": placement_count,
        "project": project,
    }
    # Serialize before touching the existing file: an unserializable project
    # must leave the previous recovery snapshot intact.
    encoded = json.dumps(payload, ensure_ascii=False, indent=2)
    target = directory / f"{RECOVERY_FILE_PREFIX}.json"
    fd, tmp_name = tempfile.mkstemp(prefix=target.name + ".", suffix=".tmp", dir=str(directory))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(encoded)
        os.replace(tmp_name, target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return target


def _recovery_files(directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    files = [p for p in directory.glob(f"{RECOVERY_FILE_PREFIX}*.json") if p.is_file()]
    try:
        files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        pass
    return files


def find_latest_recovery(recovery_dir: str | Path | None = None) -> dict[str, Any] | None:
    """Newest valid recovery payload, or None. Corrupt files are skipped with a log."""
    directory = _resolve_dir(recovery_dir)
    for path in _recovery_files(directory):
        try:
            with path.open(encoding="utf-8") as handle:
                payload = json.load(handle)
        except Exception as exc:
            logger.warning("Skipping unreadable recovery file %s: %s", path, exc)
            continue
        if not isinstance(payload, dict) or not isinstance(payload.get("project"), dict):
            logger.warning("Skipping invalid recovery file %s", path)
            continue
        return payload
    return None


def has_valid_recovery(recovery_dir: str | Path | None = None) -> bool:
    return find_latest_recovery(recovery_dir) is not None


def clear_recovery_files(recovery_dir: str | Path | None = None) -> int:
    """Remove all recovery snapshots (and leftovers); returns the number deleted."""
    directory = _resolve_dir(recovery_dir)
    if not directory.is_dir():
        return 0
    removed = 0
    candidates = list(directory.glob(f"{RECOVERY_FILE_PREFIX}*.json")) + list(directory.glob("*.tmp"))
    for path in candidates:
        try:
            path.unlink()
            removed += 1
        except FileNotFoundError:
            continue
        except OSError as exc:
            logger.warning("Could not remove recovery file %s: %s", path, exc)
    return removed

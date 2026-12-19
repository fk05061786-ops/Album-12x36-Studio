"""Persistent manual slot corrections for 12x36 templates.

Corrected slot layouts are stored as JSON in an app-local directory, keyed by a
hash of the resolved template path. Original template files (PSD/JPG/PNG) are
never modified.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

logger = logging.getLogger(__name__)

OVERRIDE_VERSION = 1
DEFAULT_SHEET_WIDTH = 10800
DEFAULT_SHEET_HEIGHT = 3600
MIN_SLOT_SIZE = 20

__all__ = [
    "DEFAULT_SHEET_HEIGHT",
    "DEFAULT_SHEET_WIDTH",
    "MIN_SLOT_SIZE",
    "OVERRIDE_VERSION",
    "default_override_dir",
    "delete_slot_override",
    "has_slot_override",
    "load_slot_override",
    "override_path_for",
    "save_slot_override",
    "validate_slots",
]


def default_override_dir() -> Path:
    """App-local directory for slot overrides (never inside the template folder)."""
    root = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_DATA_HOME")
    if root:
        return Path(root) / "Album12x36Studio" / "slot_overrides"
    return Path.home() / ".album12x36studio" / "slot_overrides"


def _resolved_template_path(template_path: str | Path) -> str:
    resolved = str(Path(template_path).expanduser().resolve())
    # Windows paths are case-insensitive; key them consistently.
    return resolved.casefold() if os.name == "nt" else resolved


def _template_key(template_path: str | Path) -> str:
    return hashlib.sha256(_resolved_template_path(template_path).encode("utf-8")).hexdigest()[:24]


def _safe_stem(template_path: str | Path) -> str:
    stem = Path(template_path).stem or "template"
    cleaned = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in stem)[:60]
    return cleaned or "template"


def override_path_for(template_path: str | Path, override_dir: str | Path | None = None) -> Path:
    """JSON path for one template's override (hash keeps same-named files apart)."""
    directory = Path(override_dir).expanduser() if override_dir else default_override_dir()
    return directory / f"{_safe_stem(template_path)}-{_template_key(template_path)}.json"


def _coerce_box(slot: Any) -> list[int] | None:
    """Accept [x, y, w, h] (or a dict with a 'box' entry); return integer corners."""
    if isinstance(slot, dict):
        slot = slot.get("box")
    if not isinstance(slot, (list, tuple)) or len(slot) < 4:
        return None
    try:
        values = [int(round(float(value))) for value in slot[:4]]
    except (TypeError, ValueError):
        return None
    return values


def validate_slots(
    slots: Iterable[Any] | None,
    sheet_width: int = DEFAULT_SHEET_WIDTH,
    sheet_height: int = DEFAULT_SHEET_HEIGHT,
    min_size: int = MIN_SLOT_SIZE,
) -> list[list[int]]:
    """Normalize slot boxes to integer [x, y, w, h] clamped inside the sheet.

    Invalid entries are skipped; undersized boxes are raised to ``min_size`` and
    boxes that extend past the sheet edge are clamped.
    """
    width = max(1, int(sheet_width))
    height = max(1, int(sheet_height))
    smallest = max(1, int(min_size))
    validated: list[list[int]] = []
    for slot in slots or []:
        box = _coerce_box(slot)
        if box is None:
            continue
        x, y, w, h = box
        w = max(smallest, min(w, width))
        h = max(smallest, min(h, height))
        x = max(0, min(x, width - w))
        y = max(0, min(y, height - h))
        validated.append([x, y, w, h])
    return validated


def save_slot_override(
    template_path: str | Path,
    slots: Iterable[Any],
    sheet_width: int = DEFAULT_SHEET_WIDTH,
    sheet_height: int = DEFAULT_SHEET_HEIGHT,
    override_dir: str | Path | None = None,
) -> Path:
    """Validate and persist a slot layout; returns the written JSON path."""
    validated = validate_slots(slots, sheet_width, sheet_height)
    if not validated:
        raise ValueError("No valid slots to save")
    path = override_path_for(template_path, override_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": OVERRIDE_VERSION,
        "template_path": str(Path(template_path).expanduser().resolve()),
        "template_name": Path(template_path).name,
        "sheet_width": int(sheet_width),
        "sheet_height": int(sheet_height),
        "slots": validated,
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return path


def load_slot_override(
    template_path: str | Path,
    override_dir: str | Path | None = None,
    sheet_width: int = DEFAULT_SHEET_WIDTH,
    sheet_height: int = DEFAULT_SHEET_HEIGHT,
) -> list[list[int]] | None:
    """Load a saved override; corrupted/empty JSON logs a warning and returns None."""
    path = override_path_for(template_path, override_dir)
    if not path.is_file():
        return None
    try:
        with path.open(encoding="utf-8") as handle:
            payload = json.load(handle)
        slots = payload.get("slots") if isinstance(payload, dict) else payload
        validated = validate_slots(slots, sheet_width, sheet_height)
    except Exception as exc:  # corrupted JSON, unreadable file, wrong shape...
        logger.warning("Ignoring unreadable slot override %s: %s", path, exc)
        return None
    if not validated:
        logger.warning("Slot override %s contains no valid slots; ignoring", path)
        return None
    return validated


def has_slot_override(template_path: str | Path, override_dir: str | Path | None = None) -> bool:
    return override_path_for(template_path, override_dir).is_file()


def delete_slot_override(template_path: str | Path, override_dir: str | Path | None = None) -> bool:
    """Remove a saved override; returns True when a file was deleted."""
    try:
        override_path_for(template_path, override_dir).unlink()
        return True
    except FileNotFoundError:
        return False

"""Pre-export project validation: missing assets, duplicates and empty slots.

Pure core logic (no Qt) so it can run in tests and headless tools.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any, Iterable

logger = logging.getLogger(__name__)

__all__ = ["format_validation_summary", "validate_project"]


def _path_key(path: str) -> str:
    """Normalized identity for a photo path (case-folded on Windows)."""
    resolved = str(Path(path).expanduser().resolve())
    return resolved.casefold() if os.name == "nt" else resolved


def _exists(path: str) -> bool:
    try:
        return Path(path).expanduser().is_file()
    except OSError:
        return False


def _slot_index(placement: dict) -> int:
    try:
        return int(placement.get("slot_index", -1))
    except (TypeError, ValueError):
        return -1


def validate_project(spreads: Iterable[Any] | None) -> dict[str, Any]:
    """Check a project's spreads before export.

    Returns ``missing_templates`` [(sheet_index, path)], ``missing_photos``
    [(sheet_index, slot_index, path)], ``duplicate_photos`` {key: {path, locations}},
    ``empty_slots`` [{sheet, empty, slots}], ``empty_slot_count``, ``sheet_count``,
    ``issue_count`` and ``summary_lines``. Malformed spreads are skipped, never fatal.
    """
    missing_templates: list[tuple[int, str]] = []
    missing_photos: list[tuple[int, int, str]] = []
    photo_locations: dict[str, dict[str, Any]] = {}
    empty_slots: list[dict[str, Any]] = []
    empty_slot_count = 0
    sheet_count = 0

    for sheet_index, spread in enumerate(spreads or [], start=1):
        if not isinstance(spread, dict):
            continue
        sheet_count += 1

        template_path = str(spread.get("template_path") or "")
        if template_path and not _exists(template_path):
            missing_templates.append((sheet_index, template_path))

        placements = [p for p in (spread.get("placements") or []) if isinstance(p, dict)]
        filled: set[int] = set()
        for placement in placements:
            slot_index = _slot_index(placement)
            if slot_index >= 0:
                filled.add(slot_index)
            photo_path = str(placement.get("photo_path") or placement.get("path") or "")
            if not photo_path:
                continue
            if not _exists(photo_path):
                missing_photos.append((sheet_index, slot_index, photo_path))
            key = _path_key(photo_path)
            entry = photo_locations.setdefault(key, {"path": photo_path, "locations": []})
            entry["locations"].append((sheet_index, slot_index))

        stored_slots = spread.get("slots")
        if isinstance(stored_slots, list) and stored_slots:
            # Hand-edited layout persisted with the project is authoritative.
            slot_count = len(stored_slots)
        else:
            slot_count = spread.get("slot_count")
            if slot_count is None:
                slot_count = (spread.get("auto_build") or {}).get("slot_count")
        try:
            slot_count = int(slot_count or 0)
        except (TypeError, ValueError):
            slot_count = 0
        if slot_count > 0:
            empty = [index for index in range(slot_count) if index not in filled]
            if empty:
                empty_slots.append({"sheet": sheet_index, "empty": len(empty), "slots": empty})
                empty_slot_count += len(empty)

    duplicate_photos = {
        key: entry for key, entry in photo_locations.items() if len(entry["locations"]) > 1
    }

    issue_count = (
        len(missing_templates)
        + len(missing_photos)
        + len(duplicate_photos)
        + empty_slot_count
    )

    summary_lines: list[str] = []
    if missing_templates:
        summary_lines.append(f"{len(missing_templates)} sheet(s) reference a missing template")
    if missing_photos:
        summary_lines.append(f"{len(missing_photos)} placed photo file(s) are missing")
    if duplicate_photos:
        summary_lines.append(f"{len(duplicate_photos)} photo(s) are placed more than once")
    if empty_slot_count:
        summary_lines.append(
            f"{empty_slot_count} empty slot(s) across {len(empty_slots)} sheet(s)"
        )

    return {
        "sheet_count": sheet_count,
        "missing_templates": missing_templates,
        "missing_photos": missing_photos,
        "duplicate_photos": duplicate_photos,
        "empty_slots": empty_slots,
        "empty_slot_count": empty_slot_count,
        "issue_count": issue_count,
        "summary_lines": summary_lines,
    }


def format_validation_summary(report: dict[str, Any] | None, max_items: int = 10) -> str:
    """Concise multi-line summary for a status bar or confirmation dialog."""
    report = report or {}
    if not report.get("issue_count"):
        return "No issues found."

    lines = list(report.get("summary_lines") or [])
    details: list[str] = []
    for sheet_index, path in report.get("missing_templates") or []:
        details.append(f"Sheet {sheet_index}: missing template {Path(str(path)).name}")
    for sheet_index, slot_index, path in report.get("missing_photos") or []:
        details.append(
            f"Sheet {sheet_index}, slot {slot_index + 1}: missing photo {Path(str(path)).name}"
        )
    for entry in (report.get("duplicate_photos") or {}).values():
        locations = ", ".join(
            f"sheet {sheet}/slot {slot + 1}" for sheet, slot in entry.get("locations") or []
        )
        details.append(f"Duplicate photo {Path(str(entry.get('path') or '')).name}: {locations}")
    for entry in report.get("empty_slots") or []:
        details.append(f"Sheet {entry.get('sheet')}: {entry.get('empty')} empty slot(s)")

    limit = max(0, int(max_items))
    if len(details) > limit:
        hidden = len(details) - limit
        details = details[:limit] + [f"... {hidden} more issue(s)"]

    return "\n".join(lines + [""] + details) if details else "\n".join(lines)

"""Advanced album layout engine.

Extends auto_album's batch-aware template selection with conflict-aware
photo-to-slot assignment, explicit conflict reporting, slot-marker fallback
chains, and backup-before-conflict-fix safety.

All functions here are PySide6-free core logic and safe to run headless.
"""

from __future__ import annotations

import copy
import logging
from pathlib import Path
from typing import Any, Callable

from src.core.auto_album import (
    _aspect_ratio,
    _classify_orientation,
    _match_key,
    _ratio_penalty,
    build_album_spreads,
    plan_sheet_count,
    profile_template,
)
from src.core.slot_detector import detect_slots, preset_grid
from src.core.slot_overrides import load_slot_override

SHEET_WIDTH_PX = 10800
SHEET_HEIGHT_PX = 3600
DEFAULT_TARGET_SLOTS = 8

# Placements at or above this total penalty are flagged as layout conflicts.
CONFLICT_PENALTY_THRESHOLD = 2.0
# Slot-marker fallback chain, highest priority first.
FALLBACK_CHAIN = ("override", "detection", "preset_grid")

logger = logging.getLogger(__name__)


class LayoutConflict:
    """A photo that could only be placed with a high penalty or not at all."""

    def __init__(self, sheet_index, slot_index, photo_id, photo_path, reason, penalty):
        self.sheet_index = int(sheet_index)
        self.slot_index = int(slot_index)
        self.photo_id = str(photo_id)
        self.photo_path = str(photo_path)
        self.reason = str(reason)  # "aspect_mismatch" | "orientation_mismatch" | "overflow"
        self.penalty = float(penalty)

    def __repr__(self):  # pragma: no cover - debugging aid
        return (
            f"LayoutConflict(sheet={self.sheet_index}, slot={self.slot_index}, "
            f"photo={self.photo_id}, reason={self.reason}, penalty={self.penalty:.2f})"
        )


def fallback_slots(
    template_path: str | Path,
    expected_count: int = 0,
    slot_detector_fn: Callable[..., list[list[int]]] | None = None,
    sheet_width: int = SHEET_WIDTH_PX,
    sheet_height: int = SHEET_HEIGHT_PX,
) -> list[list[int]]:
    """Resolve photo slots through the marker fallback chain.

    Order: saved manual override -> template detection -> preset grid.
    The preset grid is the final fallback, so a template never yields zero
    slots and zero-drop placement stays possible.
    """
    path = Path(template_path)
    # 1. Saved manual override wins (slot-marker fallback #1).
    try:
        override = load_slot_override(path, sheet_width=sheet_width, sheet_height=sheet_height)
        if override:
            return override
    except Exception:
        pass
    # 2. Template detection (alpha/PSD/JPG analysis; fallback #2).
    if slot_detector_fn is not None:
        try:
            boxes = slot_detector_fn(str(path))
            if boxes:
                return boxes
        except Exception:
            pass
    # 3. Preset grid: always-available final fallback (#3).
    return preset_grid(max(1, int(expected_count or 4)), sheet_width, sheet_height)


def _score_slot_photo(slot_box: list[int], photo: dict[str, Any]) -> float:
    """Total assignment penalty for one photo in one slot (lower is better)."""
    slot_orientation = _classify_orientation(slot_box[2], slot_box[3])
    photo_orientation = str(photo.get("orientation") or "unknown")
    orientation_penalty = 0
    if "unknown" not in (slot_orientation, photo_orientation) and "square" not in (slot_orientation, photo_orientation):
        orientation_penalty = 0 if slot_orientation == photo_orientation else 1
    slot_ratio = _aspect_ratio(slot_box[2], slot_box[3])
    return orientation_penalty + _ratio_penalty(slot_ratio, photo.get("aspect")) * 2.0


def _conflict_reason(slot_box: list[int], photo: dict[str, Any]) -> str:
    slot_orientation = _classify_orientation(slot_box[2], slot_box[3])
    photo_orientation = str(photo.get("orientation") or "unknown")
    if "unknown" not in (slot_orientation, photo_orientation) and "square" not in (slot_orientation, photo_orientation):
        if slot_orientation != photo_orientation:
            return "orientation_mismatch"
    return "aspect_mismatch"


def analyze_conflicts(
    spreads: list[dict[str, Any]],
    photos: list[dict[str, Any]],
) -> list[LayoutConflict]:
    """Return placements whose penalty meets or exceeds the conflict threshold.

    Photos are looked up by ``photo_id`` so the report works on spreads built
    by any caller (auto_album, manual placement, or a loaded project).
    """
    by_id = {str(p.get("id")): p for p in photos}
    conflicts: list[LayoutConflict] = []
    for sheet_index, spread in enumerate(spreads or []):
        if not isinstance(spread, dict):
            continue
        for placement in spread.get("placements", []) or []:
            if not isinstance(placement, dict):
                continue
            photo = by_id.get(str(placement.get("photo_id")))
            box = placement.get("box")
            if not photo or not box or len(box) != 4:
                continue
            penalty = _score_slot_photo([int(v) for v in box], photo)
            if penalty >= CONFLICT_PENALTY_THRESHOLD:
                conflicts.append(
                    LayoutConflict(
                        sheet_index,
                        int(placement.get("slot_index", 0)),
                        photo["id"],
                        photo["path"],
                        _conflict_reason([int(v) for v in box], photo),
                        penalty,
                    )
                )
    return conflicts


def snapshot_layout(spreads: list[dict[str, Any]]) -> dict[str, Any]:
    """Deep-copy a layout for backup-before-conflict-fix safety.

    Returns a serializable snapshot that ``restore_layout`` can invert.
    """
    return {"spreads": copy.deepcopy(spreads or [])}


def restore_layout(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    """Restore a layout previously captured by ``snapshot_layout``."""
    return copy.deepcopy(snapshot.get("spreads") or [])


def _first_conflicted_photo_index(spreads, photos, conflict: LayoutConflict) -> int | None:
    """Find the queue index of a conflicted photo within its sheet's window."""
    for sheet_index, spread in enumerate(spreads or []):
        if sheet_index != conflict.sheet_index or not isinstance(spread, dict):
            continue
        for slot_index, placement in enumerate(spread.get("placements", []) or []):
            if not isinstance(placement, dict):
                continue
            if int(placement.get("slot_index", -1)) == conflict.slot_index:
                for photo_index, photo in enumerate(photos):
                    if str(photo.get("id")) == str(placement.get("photo_id")):
                        return photo_index
    return None


def resolve_conflicts(
    spreads: list[dict[str, Any]],
    photos: list[dict[str, Any]],
    slot_detector_fn: Callable[..., list[list[int]]] | None = None,
    target_slots: int = DEFAULT_TARGET_SLOTS,
) -> tuple[list[dict[str, Any]], list[LayoutConflict]]:
    """Attempt to fix layout conflicts, with backup-before-fix safety.

    The current layout is snapshotted first. For each conflicted placement the
    engine tries the next unused photo in folder order; if no better fit
    exists, the original placement is kept and the conflict is reported.
    Returns (possibly_repaired_spreads, remaining_conflicts).
    """
    backup = snapshot_layout(spreads)
    repaired = copy.deepcopy(spreads)
    remaining: list[LayoutConflict] = []

    conflicts = analyze_conflicts(repaired, photos)
    for conflict in conflicts:
        photo_index = _first_conflicted_photo_index(repaired, photos, conflict)
        if photo_index is None:
            remaining.append(conflict)
            continue
        # Try the next photo in folder order as a better fit for this slot.
        slot_box = None
        for spread in repaired:
            if not isinstance(spread, dict):
                continue
            for placement in spread.get("placements", []) or []:
                if not isinstance(placement, dict):
                    continue
                if int(placement.get("slot_index", -1)) == conflict.slot_index and str(placement.get("photo_id")) == conflict.photo_id:
                    slot_box = [int(v) for v in placement.get("box") or [0, 0, 0, 0]]
                    break
        if slot_box is None:
            remaining.append(conflict)
            continue

        best_index = photo_index
        best_penalty = conflict.penalty
        for candidate_index in range(photo_index + 1, len(photos)):
            candidate = photos[candidate_index]
            penalty = _score_slot_photo(slot_box, candidate)
            if penalty < best_penalty:
                best_index = candidate_index
                best_penalty = penalty

        if best_index != photo_index and best_penalty < conflict.penalty:
            candidate = photos[best_index]
            for spread in repaired:
                if not isinstance(spread, dict):
                    continue
                for placement in spread.get("placements", []) or []:
                    if not isinstance(placement, dict):
                        continue
                    if int(placement.get("slot_index", -1)) == conflict.slot_index and str(placement.get("photo_id")) == conflict.photo_id:
                        placement["photo_id"] = candidate["id"]
                        placement["photo_path"] = candidate["path"]
                        placement["_penalty"] = best_penalty
                        break
        else:
            remaining.append(conflict)

    # Re-report conflicts after attempted fixes.
    remaining = analyze_conflicts(repaired, photos)
    return repaired, remaining


def build_advanced_spreads(
    templates: list[Any],
    photos: list[Any],
    slot_detector_fn: Callable[..., list[list[int]]] | None = None,
    spread_count: int | None = None,
    expected_slots: int | None = None,
    target_slots: int = DEFAULT_TARGET_SLOTS,
    resolve: bool = True,
) -> dict[str, Any]:
    """Build spreads with conflict-aware layout and a full conflict report.

    Wraps :func:`src.core.auto_album.build_album_spreads`, then analyzes and
    (optionally) repairs placement conflicts. Zero-drop placement is preserved:
    no photo is silently dropped; overflow flows to extra sheets.

    Returns:
        {
          "spreads": [...],
          "conflicts": [LayoutConflict, ...],      # remaining after repair
          "conflict_count": int,
          "backup": snapshot dict,                 # pre-repair layout
          "resolved": bool,
        }
    """
    spreads = build_album_spreads(
        templates,
        photos,
        slot_detector_fn=slot_detector_fn,
        spread_count=spread_count,
        expected_slots=expected_slots,
        target_slots=target_slots,
    )
    normalized_photos = []
    for idx, item in enumerate(photos or []):
        if not isinstance(item, dict):
            continue
        path = str(item.get("path") or "")
        if not path:
            continue
        normalized_photos.append(
            {
                "id": str(item.get("id") or f"photo-{idx}"),
                "path": path,
                "orientation": item.get("orientation") or _classify_orientation(item.get("width"), item.get("height")),
                "aspect": _aspect_ratio(item.get("width"), item.get("height")),
            }
        )

    backup = snapshot_layout(spreads)
    conflicts = analyze_conflicts(spreads, normalized_photos)
    resolved_spreads = spreads
    remaining = conflicts
    if resolve and conflicts:
        resolved_spreads, remaining = resolve_conflicts(
            spreads, normalized_photos, slot_detector_fn=slot_detector_fn, target_slots=target_slots
        )

    return {
        "spreads": resolved_spreads,
        "conflicts": remaining,
        "conflict_count": len(remaining),
        "backup": backup,
        "resolved": resolve,
    }


__all__ = [
    "SHEET_WIDTH_PX",
    "SHEET_HEIGHT_PX",
    "DEFAULT_TARGET_SLOTS",
    "CONFLICT_PENALTY_THRESHOLD",
    "FALLBACK_CHAIN",
    "LayoutConflict",
    "fallback_slots",
    "analyze_conflicts",
    "snapshot_layout",
    "restore_layout",
    "resolve_conflicts",
    "build_advanced_spreads",
]

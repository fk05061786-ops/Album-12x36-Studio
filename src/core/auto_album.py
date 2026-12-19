from __future__ import annotations

import logging
import math
from pathlib import Path
from typing import Any, Callable

Spread = dict[str, Any]
Placement = dict[str, Any]

# Width/height beyond this factor counts as a clear orientation.
ORIENTATION_TOLERANCE = 1.05
# Penalty used when a photo or slot has no usable dimensions.
UNKNOWN_RATIO_PENALTY = 0.35

logger = logging.getLogger(__name__)


def _classify_orientation(width: int | None, height: int | None) -> str:
    if not width or not height:
        return "unknown"
    if width > height * ORIENTATION_TOLERANCE:
        return "landscape"
    if height > width * ORIENTATION_TOLERANCE:
        return "portrait"
    return "square"


def _aspect_ratio(width: int | None, height: int | None) -> float | None:
    if not width or not height:
        return None
    return float(width) / float(height)


def _photo_orientation(width: int | None, height: int | None) -> str:
    return _classify_orientation(width, height)


def _slot_orientation(box: list[int] | tuple[int, ...]) -> str:
    if len(box) != 4:
        return "unknown"
    return _classify_orientation(int(box[2]), int(box[3]))


def _orientation_penalty(slot_orientation: str, photo_orientation: str) -> int:
    # Square/unknown shapes can host either orientation; only a real mismatch counts.
    if "unknown" in (slot_orientation, photo_orientation):
        return 0
    if "square" in (slot_orientation, photo_orientation):
        return 0
    return 0 if slot_orientation == photo_orientation else 1


def _ratio_penalty(slot_ratio: float | None, photo_ratio: float | None) -> float:
    if not slot_ratio or not photo_ratio:
        return UNKNOWN_RATIO_PENALTY
    # Log ratio is symmetric: 2:1 vs 1:1 scores the same as 1:1 vs 1:2.
    return abs(math.log(slot_ratio / photo_ratio))


def _match_key(
    slot_box: list[int] | tuple[int, ...],
    photo: dict[str, Any],
    index: int,
    used_in_spread: set[int],
    use_counts: dict[int, int],
) -> tuple:
    slot_orientation = _slot_orientation(slot_box)
    slot_ratio = _aspect_ratio(slot_box[2], slot_box[3]) if len(slot_box) == 4 else None
    return (
        1 if index in used_in_spread else 0,
        _orientation_penalty(slot_orientation, str(photo.get("orientation") or "unknown")),
        _ratio_penalty(slot_ratio, photo.get("aspect")),
        use_counts.get(index, 0),
        index,
    )


def _pick_unused(
    slot_box: list[int] | tuple[int, ...],
    photos: list[dict[str, Any]],
    used: set[int],
    use_counts: dict[int, int],
) -> int | None:
    """Best unused photo for a slot (orientation first, then aspect similarity)."""
    candidates = [index for index in range(len(photos)) if index not in used]
    if not candidates:
        return None
    return min(candidates, key=lambda index: _match_key(slot_box, photos[index], index, used, use_counts))


def _pick_reuse(
    slot_box: list[int] | tuple[int, ...],
    photos: list[dict[str, Any]],
    spread_used: set[int],
    use_counts: dict[int, int],
) -> int | None:
    """Best photo when every unique photo has been used; spreads reuse evenly."""
    if not photos:
        return None
    return min(
        range(len(photos)),
        key=lambda index: _match_key(slot_box, photos[index], index, spread_used, use_counts),
    )


def _normalize_templates(templates: list[Any]) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for item in templates or []:
        if isinstance(item, dict):
            path = str(item.get("path") or "")
            name = str(item.get("name") or Path(path).stem or "Template")
        else:
            path = str(item)
            name = Path(path).stem or "Template"
        if not path:
            continue
        normalized.append({"name": name, "path": path})
    return normalized


def _normalize_photos(photos: list[Any]) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for idx, item in enumerate(photos or []):
        if not isinstance(item, dict):
            continue
        path = str(item.get("path") or "")
        if not path:
            continue
        width = item.get("width")
        height = item.get("height")
        try:
            width = int(width) if width is not None else None
        except Exception:
            width = None
        try:
            height = int(height) if height is not None else None
        except Exception:
            height = None
        if width is None or height is None:
            # No dimensions from the scanner: read EXIF-oriented size from the file.
            try:
                from src.core.photo_manager import open_photo

                with open_photo(path) as img:
                    width, height = img.size
            except Exception:
                pass
        normalized.append(
            {
                "id": str(item.get("id") or f"photo-{idx}"),
                "path": path,
                "name": str(item.get("name") or Path(path).stem),
                "width": width,
                "height": height,
                # Orientation class plus the exact ratio for crop-score tie-breaking.
                "orientation": _photo_orientation(width, height),
                "aspect": _aspect_ratio(width, height),
            }
        )
    return normalized


def _normalize_boxes(boxes: Any) -> list[list[int]]:
    normalized: list[list[int]] = []
    for box in boxes or []:
        if len(box) != 4:
            continue
        try:
            normalized.append([int(v) for v in box])
        except Exception:
            continue
    return normalized


def _typical_slot_count(counts: list[int]) -> int:
    """Median slot count: robust against one unusually dense or sparse template."""
    if not counts:
        return 4
    ordered = sorted(counts)
    return max(1, ordered[len(ordered) // 2])


def _make_placement(slot_index: int, box: list[int], photo: dict[str, Any]) -> Placement:
    return {
        "slot_index": slot_index,
        "photo_id": photo["id"],
        "photo_path": photo["path"],
        "box": [int(v) for v in box],
        "zoom": 1.0,
        "pan_x": 0.0,
        "pan_y": 0.0,
        "rotation": 0.0,
    }


def build_album_spreads(
    templates: list[Any],
    photos: list[Any],
    slot_detector_fn: Callable[..., list[list[int]]] | None = None,
    spread_count: int | None = None,
    expected_slots: int | None = None,
) -> list[Spread]:
    """Build spread dicts by assigning photos into template slots.

    Matching is orientation-first (portrait/landscape/square from the aspect ratio)
    then aspect-ratio similarity, and photos are not reused until every unique photo
    has been placed once. When a template exposes fewer slots than expected, extra
    spreads are generated (cycling templates) so no photo is silently dropped.

    Returns spreads compatible with project_io/exporter:
    {"template_path": str, "placements": [{"photo_id","photo_path","box",...}],
     "auto_build": {"slot_count", "expected_slots", "slot_shortfall", "photos_placed",
                    "orientation_matches"}}
    """
    normalized_templates = _normalize_templates(templates)
    normalized_photos = _normalize_photos(photos)

    if spread_count is None:
        spread_count = len(normalized_templates)
    try:
        spread_count = max(0, int(spread_count))
    except Exception:
        spread_count = len(normalized_templates)

    if spread_count == 0 and not normalized_photos:
        return []

    if not normalized_templates:
        # No templates: return empty spreads so caller can still create sheets.
        return [{"template_path": "", "placements": []} for _ in range(spread_count)]

    # Detect slots once per template path (detectors are often expensive on PSDs).
    boxes_by_path: dict[str, list[list[int]]] = {}
    for template in normalized_templates:
        path = template["path"]
        if path in boxes_by_path:
            continue
        boxes: list[list[int]] = []
        if slot_detector_fn is not None:
            try:
                boxes = _normalize_boxes(slot_detector_fn(path))
            except Exception:
                boxes = []
        boxes_by_path[path] = boxes

    detected_counts = [len(boxes) for boxes in boxes_by_path.values() if boxes]
    if expected_slots is not None:
        expected = max(1, int(expected_slots))
    else:
        expected = _typical_slot_count(detected_counts)

    # Conservative fallback when detection fails entirely.
    fallback = [[0, 0, 10800, 3600]] if not normalized_photos else [[0, 0, 5400, 3600], [5400, 0, 5400, 3600]]

    used: set[int] = set()
    use_counts: dict[int, int] = {index: 0 for index in range(len(normalized_photos))}
    spreads: list[Spread] = []
    spread_used_sets: list[set[int]] = []

    # Phase A: place every unique photo once, adding sheets as needed.
    max_spreads = max(spread_count, 0) + len(normalized_photos) + len(normalized_templates)
    while len(spreads) < max_spreads:
        need_sheets = len(spreads) < spread_count
        photos_left = len(used) < len(normalized_photos)
        if not need_sheets and not photos_left:
            break

        template = normalized_templates[len(spreads) % len(normalized_templates)]
        boxes = boxes_by_path[template["path"]] or fallback
        placements: list[Placement] = []
        spread_used: set[int] = set()
        for slot_index, box in enumerate(boxes):
            photo_index = _pick_unused(box, normalized_photos, used, use_counts)
            if photo_index is None:
                break
            placements.append(_make_placement(slot_index, box, normalized_photos[photo_index]))
            used.add(photo_index)
            spread_used.add(photo_index)
            use_counts[photo_index] += 1

        spreads.append({"template_path": template["path"], "placements": placements})
        spread_used_sets.append(spread_used)

    # Phase B: fill leftover slots with evenly reused photos (never duplicates first).
    if normalized_photos:
        for spread, spread_used in zip(spreads, spread_used_sets):
            boxes = boxes_by_path.get(spread["template_path"]) or fallback
            for slot_index, box in enumerate(boxes):
                if slot_index < len(spread["placements"]):
                    continue
                photo_index = _pick_reuse(box, normalized_photos, spread_used, use_counts)
                if photo_index is None:
                    continue
                spread["placements"].append(_make_placement(slot_index, box, normalized_photos[photo_index]))
                spread_used.add(photo_index)
                use_counts[photo_index] += 1

    # Per-sheet report metadata.
    for spread in spreads:
        boxes = boxes_by_path.get(spread["template_path"]) or fallback
        placements = spread["placements"]
        matches = 0
        for placement in placements:
            photo = next((p for p in normalized_photos if p["id"] == placement["photo_id"]), None)
            if photo is not None and _slot_orientation(placement["box"]) == photo["orientation"]:
                matches += 1
        spread["auto_build"] = {
            "slot_count": len(boxes),
            "expected_slots": expected,
            "slot_shortfall": max(0, expected - len(boxes)),
            "photos_placed": len(placements),
            "orientation_matches": matches,
        }

    for sheet_index, spread in enumerate(spreads, start=1):
        meta = spread["auto_build"]
        if meta["slot_shortfall"]:
            logger.warning(
                "Sheet %d: %d slot(s) detected, %d expected; remaining photos were moved to extra sheets",
                sheet_index,
                meta["slot_count"],
                meta["expected_slots"],
            )
        else:
            logger.info(
                "Sheet %d: %d slot(s), %d photo(s), %d orientation match(es)",
                sheet_index,
                meta["slot_count"],
                meta["photos_placed"],
                meta["orientation_matches"],
            )

    return spreads


__all__ = ["build_album_spreads"]

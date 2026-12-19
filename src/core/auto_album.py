from __future__ import annotations

import logging
import math
from pathlib import Path
from typing import Any, Callable

from src.core.smart_crop import compute_smart_crop_pan, detect_faces, open_photo

Spread = dict[str, Any]
Placement = dict[str, Any]

<<<<<<< HEAD
# Width/height beyond this factor counts as a clear orientation.
ORIENTATION_TOLERANCE = 1.05
# Penalty used when a photo or slot has no usable dimensions.
UNKNOWN_RATIO_PENALTY = 0.35
# Reuse penalties: PSD layouts repeat freely while they remain the best fit;
# JPG/PNG templates keep a strong variety preference for when PSDs run out.
REUSE_PENALTY_PSD = 0.0
REUSE_PENALTY_OTHER = 3.0
# Default photo window used to choose a template for the next sheet.
DEFAULT_TARGET_SLOTS = 8
=======
# A small zoom gives pan room so detected faces can actually be framed.
SMART_CROP_ZOOM = 1.05

>>>>>>> 2b0be6f (Part 3: Add smart face-aware cropping and align preview crop math)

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


def _pick_from_candidates(
    slot_box: list[int] | tuple[int, ...],
    candidates: list[int],
    photos: list[dict[str, Any]],
    use_counts: dict[int, int],
) -> int | None:
    """Best photo among the next-window candidates (orientation first, then aspect)."""
    if not candidates:
        return None
    return min(candidates, key=lambda index: _match_key(slot_box, photos[index], index, set(), use_counts))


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
    """Normalize photos without reordering them (folder/filename order is kept)."""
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


def profile_template(boxes: list[Any]) -> dict[str, Any]:
    """Summarize a template: slot count, orientation mix and exact slot aspect ratios."""
    aspects: list[float] = []
    counts = {"portrait": 0, "landscape": 0, "square": 0}
    for box in boxes or []:
        if len(box) != 4:
            continue
        width, height = int(box[2]), int(box[3])
        if width <= 0 or height <= 0:
            continue
        orientation = _classify_orientation(width, height)
        counts[orientation] += 1
        aspects.append(width / height)
    return {
        "slot_count": len(aspects),
        "portrait": counts["portrait"],
        "landscape": counts["landscape"],
        "square": counts["square"],
        "aspects": aspects,
    }


def _aspect_fit(slot_aspects: list[float], window_photos: list[dict[str, Any]]) -> float:
    """Mean aspect-ratio mismatch when pairing slot ratios with the window's photos."""
    if not slot_aspects or not window_photos:
        return 0.0
    remaining = list(range(len(window_photos)))
    total = 0.0
    paired = 0
    for slot_aspect in slot_aspects:
        if not remaining:
            break
        best = min(remaining, key=lambda i: _ratio_penalty(slot_aspect, window_photos[i].get("aspect")))
        total += _ratio_penalty(slot_aspect, window_photos[best].get("aspect"))
        remaining.remove(best)
        paired += 1
    return total / paired if paired else 0.0


def _is_psd(template: dict[str, Any]) -> bool:
    return Path(template["path"]).suffix.lower() == ".psd"


def _fit_score(
    profile: dict[str, Any],
    window_photos: list[dict[str, Any]],
    window_portrait: int,
    window_landscape: int,
) -> float:
    """Slot-count closeness + P/L count match + aspect-ratio fit for one template."""
    if not profile["slot_count"]:
        # Unknown layout: only use it when nothing better exists.
        return float(len(window_photos))
    count_penalty = abs(profile["slot_count"] - len(window_photos))
    orientation_penalty = abs(profile["portrait"] - window_portrait) + abs(
        profile["landscape"] - window_landscape
    )
    aspect_penalty = _aspect_fit(profile["aspects"], window_photos)
    return count_penalty + orientation_penalty + aspect_penalty * 2.0


def plan_sheet_count(photo_count: int, target_slots: int = DEFAULT_TARGET_SLOTS) -> int:
    """Sheets needed to place ``photo_count`` photos at ``target_slots`` per sheet."""
    try:
        count = max(0, int(photo_count))
    except Exception:
        return 0
    try:
        slots = max(1, int(target_slots))
    except Exception:
        slots = DEFAULT_TARGET_SLOTS
    return (count + slots - 1) // slots


def _select_template(
    templates: list[dict[str, Any]],
    profiles: dict[str, dict[str, Any]],
    window_photos: list[dict[str, Any]],
    use_counts: dict[str, int],
) -> int:
    """Pick the template that best fits the next photo window.

    Strict PSD-first: as soon as any PSD has usable slots, only PSDs are
    considered - JPG/PNG templates are never mixed in, even when a PSD has fewer
    slots than the batch (the leftover photos simply continue on the next sheet).
    JPG/PNG is used only when no PSD at all has usable slots. Within the PSD pool,
    fit (slot count, P/L mix, aspect ratios) decides, and PSDs may repeat while
    they stay the best match instead of cycling through the folder.
    """
    if not window_photos:
        psd_indexes = [
            index
            for index, template in enumerate(templates)
            if _is_psd(template) and (profiles.get(template["path"]) or {}).get("slot_count", 0) > 0
        ]
        pool = psd_indexes or list(range(len(templates)))
        return min(pool, key=lambda i: (use_counts.get(templates[i]["path"], 0), i))

    window_portrait = sum(1 for p in window_photos if p["orientation"] == "portrait")
    window_landscape = sum(1 for p in window_photos if p["orientation"] == "landscape")

    psd_indexes = [
        index
        for index, template in enumerate(templates)
        if _is_psd(template) and (profiles.get(template["path"]) or {}).get("slot_count", 0) > 0
    ]
    pool: list[int] = psd_indexes or list(range(len(templates)))

    def score(index: int) -> tuple[float, int]:
        template = templates[index]
        profile = profiles.get(template["path"]) or profile_template([])
        total = _fit_score(profile, window_photos, window_portrait, window_landscape)
        reuse_penalty = REUSE_PENALTY_PSD if _is_psd(template) else REUSE_PENALTY_OTHER
        if use_counts.get(template["path"], 0):
            total += reuse_penalty
        return total, index

    return min(pool, key=score)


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
<<<<<<< HEAD
    expected_slots: int | None = None,
    target_slots: int = DEFAULT_TARGET_SLOTS,
=======
    smart_crop: bool = True,
>>>>>>> 2b0be6f (Part 3: Add smart face-aware cropping and align preview crop math)
) -> list[Spread]:
    """Build spread dicts with batch-aware template selection.

    Photos are consumed in their original folder/filename order. For each sheet the
    next window of up to ``target_slots`` photos is scored against every template
    profile (slot count, portrait/landscape mix, aspect ratios) and the best-fitting
    template - preferring ones not yet used in this build - is chosen. Photos are
    matched to slots orientation-first, and sheets are added as needed so no photo is
    silently dropped.

    Returns spreads compatible with project_io/exporter:
    {"template_path": str, "placements": [{"photo_id","photo_path","box",...}],
     "auto_build": {"slot_count", "expected_slots", "slot_shortfall", "photos_placed",
                    "orientation_matches", "portrait_slots", "landscape_slots",
                    "square_slots", "planned_sheets", "photo_total", "target_slots"}}
    """
    normalized_templates = _normalize_templates(templates)
    normalized_photos = _normalize_photos(photos)
    try:
        target_slots = max(1, int(target_slots))
    except Exception:
        target_slots = DEFAULT_TARGET_SLOTS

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

    # Detect slots lazily: PSDs first (the preferred pool), other formats only when
    # no PSD exposes a usable slot. Detectors are expensive on real templates.
    boxes_by_path: dict[str, list[list[int]]] = {}

    def ensure_boxes(path: str) -> list[list[int]]:
        if path not in boxes_by_path:
            boxes: list[list[int]] = []
            if slot_detector_fn is not None:
                try:
                    boxes = _normalize_boxes(slot_detector_fn(path))
                except Exception:
                    boxes = []
            boxes_by_path[path] = boxes
        return boxes_by_path[path]

    psd_paths = [t["path"] for t in normalized_templates if _is_psd(t)]
    other_paths = [t["path"] for t in normalized_templates if not _is_psd(t)]
    for path in psd_paths:
        ensure_boxes(path)
    if not any(profile_template(ensure_boxes(path))["slot_count"] for path in psd_paths):
        for path in other_paths:
            ensure_boxes(path)

    profiles = {path: profile_template(boxes) for path, boxes in boxes_by_path.items()}
    detected_counts = [profile["slot_count"] for profile in profiles.values() if profile["slot_count"]]
    if expected_slots is not None:
        expected = max(1, int(expected_slots))
    else:
        expected = _typical_slot_count(detected_counts)

    # Conservative fallback when detection fails entirely.
    fallback = [[0, 0, 10800, 3600]] if not normalized_photos else [[0, 0, 5400, 3600], [5400, 0, 5400, 3600]]

    queue: list[int] = list(range(len(normalized_photos)))  # folder order preserved
    photo_use_counts: dict[int, int] = {index: 0 for index in range(len(normalized_photos))}
    template_use_counts: dict[str, int] = {path: 0 for path in boxes_by_path}
    spreads: list[Spread] = []
    spread_used_sets: list[set[int]] = []

    # Phase A: consume the photo queue in order, choosing the best template per window.
    max_spreads = max(spread_count, 0) + len(normalized_photos) + len(normalized_templates)
    while queue and len(spreads) < max_spreads:
        window = queue[:target_slots]
        template = normalized_templates[
            _select_template(normalized_templates, profiles, [normalized_photos[i] for i in window], template_use_counts)
        ]
        boxes = boxes_by_path[template["path"]] or fallback
        # A template may expose more slots than the scoring window; allow filling them.
        candidates = queue[: max(target_slots, len(boxes))]
        placements: list[Placement] = []
        spread_used: set[int] = set()
        for slot_index, box in enumerate(boxes):
            photo_index = _pick_from_candidates(box, candidates, normalized_photos, photo_use_counts)
            if photo_index is None:
                break
<<<<<<< HEAD
            placements.append(_make_placement(slot_index, box, normalized_photos[photo_index]))
            candidates.remove(photo_index)
            queue.remove(photo_index)
            spread_used.add(photo_index)
            photo_use_counts[photo_index] += 1
=======
            photo = normalized_photos[photo_idx]
            zoom = 1.0
            pan_x = 0.0
            pan_y = 0.0
            if smart_crop:
                faces = detect_faces(photo["path"])
                if faces:
                    try:
                        oriented = open_photo(photo["path"])
                        photo_size = oriented.size
                        close = getattr(oriented, "close", None)
                        if callable(close):
                            close()
                    except Exception:
                        photo_size = (photo.get("width") or box[2], photo.get("height") or box[3])
                    zoom = SMART_CROP_ZOOM
                    pan_x, pan_y = compute_smart_crop_pan(
                        (int(photo_size[0]), int(photo_size[1])),
                        (int(box[2]), int(box[3])),
                        faces,
                        zoom=zoom,
                    )
            placements.append(
                {
                    "slot_index": slot_index,
                    "photo_id": photo["id"],
                    "photo_path": photo["path"],
                    "box": [int(v) for v in box],
                    "zoom": zoom,
                    "pan_x": pan_x,
                    "pan_y": pan_y,
                    "rotation": 0.0,
                }
            )
            used.add(photo_idx)
            if len(used) >= len(normalized_photos):
                # Photos exhausted: allow duplicates on next picks.
                used.clear()
>>>>>>> 2b0be6f (Part 3: Add smart face-aware cropping and align preview crop math)

        template_use_counts[template["path"]] = template_use_counts.get(template["path"], 0) + 1
        spreads.append({"template_path": template["path"], "placements": placements})
        spread_used_sets.append(spread_used)

    # Honor an explicit minimum sheet count without dropping any photo.
    while len(spreads) < spread_count:
        template = normalized_templates[
            _select_template(normalized_templates, profiles, [], template_use_counts)
        ]
        template_use_counts[template["path"]] = template_use_counts.get(template["path"], 0) + 1
        spreads.append({"template_path": template["path"], "placements": []})
        spread_used_sets.append(set())

    # Phase B: fill leftover slots with evenly reused photos (never duplicates first).
    if normalized_photos:
        for spread, spread_used in zip(spreads, spread_used_sets):
            boxes = boxes_by_path.get(spread["template_path"]) or fallback
            for slot_index, box in enumerate(boxes):
                if slot_index < len(spread["placements"]):
                    continue
                photo_index = _pick_reuse(box, normalized_photos, spread_used, photo_use_counts)
                if photo_index is None:
                    continue
                spread["placements"].append(_make_placement(slot_index, box, normalized_photos[photo_index]))
                spread_used.add(photo_index)
                photo_use_counts[photo_index] += 1

    # Per-sheet report metadata.
    planned_sheets = plan_sheet_count(len(normalized_photos), target_slots)
    for spread in spreads:
        boxes = boxes_by_path.get(spread["template_path"]) or fallback
        profile = profiles.get(spread["template_path"]) or profile_template([])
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
            "portrait_slots": profile["portrait"],
            "landscape_slots": profile["landscape"],
            "square_slots": profile["square"],
            "planned_sheets": planned_sheets,
            "photo_total": len(normalized_photos),
            "target_slots": target_slots,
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
                "Sheet %d: %d slot(s) (%dP/%dL/%dS), %d photo(s), %d orientation match(es)",
                sheet_index,
                meta["slot_count"],
                meta["portrait_slots"],
                meta["landscape_slots"],
                meta["square_slots"],
                meta["photos_placed"],
                meta["orientation_matches"],
            )

    return spreads


__all__ = ["build_album_spreads", "plan_sheet_count", "profile_template"]

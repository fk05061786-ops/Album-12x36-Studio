from __future__ import annotations

import logging
import math
from pathlib import Path
from typing import Any, Callable

from src.core.smart_crop import compute_smart_crop_pan, detect_faces, open_photo

Spread = dict[str, Any]
Placement = dict[str, Any]

# Width/height beyond this factor counts as a clear orientation.
ORIENTATION_TOLERANCE = 1.05
# Penalty used when a photo or slot has no usable dimensions.
UNKNOWN_RATIO_PENALTY = 0.35
# Orientation mismatch cost. One real mismatch (4.0) already outweighs the
# aspect-ratio term, so a portrait photo is never paired with a landscape slot
# just because the crop ratio is closer.
ORIENTATION_WEIGHT = 4.0
# Reuse penalties: PSD layouts repeat while they remain the best fit; a sliding
# window then forces diversity across consecutive sheets.
REUSE_PENALTY_PSD = 0.0
REUSE_PENALTY_OTHER = 3.0
# Consecutive sheets considered for template diversity.
RECENT_TEMPLATE_WINDOW = 3
RECENT_TEMPLATE_PENALTY = 6.0
# Default photo window used to choose a template for the next sheet.
DEFAULT_TARGET_SLOTS = 8
# Template pool policies for Auto-Build.
TEMPLATE_MODE_PSD_ONLY = "psd_only"
TEMPLATE_MODE_PREFER_PSD = "prefer_psd"
TEMPLATE_MODE_ALL = "all"
TEMPLATE_MODES = (TEMPLATE_MODE_PSD_ONLY, TEMPLATE_MODE_PREFER_PSD, TEMPLATE_MODE_ALL)
TEMPLATE_MODE_LABELS = {
    TEMPLATE_MODE_PSD_ONLY: "PSD Only (Recommended)",
    TEMPLATE_MODE_PREFER_PSD: "Prefer PSD, Allow JPG/PNG",
    TEMPLATE_MODE_ALL: "Allow All Supported Templates",
}
# A small zoom gives pan room so detected faces can actually be framed.
SMART_CROP_ZOOM = 1.05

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


def _pair_penalty(slot_box: list[int] | tuple[int, ...], photo: dict[str, Any]) -> float:
    """Cost of putting one photo in one slot: orientation first, aspect second."""
    slot_orientation = _slot_orientation(slot_box)
    slot_ratio = _aspect_ratio(slot_box[2], slot_box[3]) if len(slot_box) == 4 else None
    return (
        ORIENTATION_WEIGHT
        * _orientation_penalty(slot_orientation, str(photo.get("orientation") or "unknown"))
        + _ratio_penalty(slot_ratio, photo.get("aspect"))
    )


def _assignment(
    slot_boxes: list[list[int]],
    photos: list[dict[str, Any]],
    *,
    with_assignment: bool = False,
):
    """Minimum-cost one-to-one pairing of photos to slots.

    Only the first ``len(slot_boxes)`` photos compete, so a sheet can never pull
    a later serial ahead of an earlier one.  Returns the total penalty, or
    ``(penalty, [(slot_index, photo_offset), ...])`` when ``with_assignment``.
    """
    n_slots = len(slot_boxes)
    n_photos = len(photos)
    if not n_slots or not n_photos:
        return (0.0, []) if with_assignment else 0.0

    photo_list = list(photos[:n_slots]) if n_slots <= n_photos else list(photos)
    photo_count = len(photo_list)
    costs: dict[int, float] = {0: 0.0}
    paths: dict[int, tuple] | None = {0: ()} if with_assignment else None

    for slot_index, box in enumerate(slot_boxes):
        next_costs = dict(costs)  # a spare slot may stay empty
        next_paths = dict(paths) if with_assignment else None
        for mask, cost in costs.items():
            if mask.bit_count() >= photo_count:
                continue
            for photo_offset in range(photo_count):
                bit = 1 << photo_offset
                if mask & bit:
                    continue
                new_mask = mask | bit
                new_cost = cost + _pair_penalty(box, photo_list[photo_offset])
                if new_cost < next_costs.get(new_mask, math.inf):
                    next_costs[new_mask] = new_cost
                    if with_assignment:
                        next_paths[new_mask] = paths.get(mask, ()) + ((slot_index, photo_offset),)
        costs = next_costs
        if with_assignment:
            paths = next_paths

    full = (1 << photo_count) - 1
    if photo_count == n_slots:
        best_mask = full
    else:
        best_mask = min(
            (mask for mask in costs if mask.bit_count() == photo_count),
            key=lambda mask: costs[mask],
            default=0,
        )
    penalty = costs.get(best_mask, math.inf)
    if with_assignment:
        return penalty, list(paths.get(best_mask, ()))
    return penalty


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


def _pick_reuse(
    slot_box: list[int] | tuple[int, ...],
    photos: list[dict[str, Any]],
    spread_used: set[int],
    use_counts: dict[int, int],
    max_index: int | None = None,
    min_index: int = 0,
) -> int | None:
    """Best photo when every unique photo has been used; spreads reuse evenly.

    ``min_index``/``max_index`` keep a reused photo inside the sheet's serial
    block, so a duplicate can neither jump ahead of nor fall behind the album
    order.
    """
    if not photos:
        return None
    highest = len(photos) - 1 if max_index is None else min(max_index, len(photos) - 1)
    lowest = max(0, min_index)
    if highest < lowest:
        lowest, highest = 0, len(photos) - 1
    candidates = range(lowest, highest + 1)
    return min(
        candidates,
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
        if isinstance(item, (str, Path)):
            item = {"path": str(item)}
        if not isinstance(item, dict):
            logger.warning("Photo entry %d is not a dict/path and was skipped: %r", idx, item)
            continue
        path = str(item.get("path") or "")
        if not path:
            logger.warning("Photo entry %d has no path and was skipped: %r", idx, item)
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
                "serial": len(normalized) + 1,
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
    sizes: list[list[int]] = []
    orientations: list[str] = []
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
        sizes.append([width, height])
        orientations.append(orientation)
    return {
        "slot_count": len(aspects),
        "portrait": counts["portrait"],
        "landscape": counts["landscape"],
        "square": counts["square"],
        "aspects": aspects,
        "sizes": sizes,
        "orientations": orientations,
    }


def _profile_boxes(profile: dict[str, Any]) -> list[list[int]]:
    """Reconstruct slot boxes from a profile (origin is irrelevant for matching)."""
    sizes = profile.get("sizes")
    if sizes:
        return [[0, 0, int(w), int(h)] for w, h in sizes]
    return [[0, 0, int(round(aspect * 1000)), 1000] for aspect in profile.get("aspects") or []]


def _is_psd(template: dict[str, Any]) -> bool:
    return Path(template["path"]).suffix.lower() == ".psd"


def _fit_score(profile: dict[str, Any], window_photos: list[dict[str, Any]], target_slots: int | None = None) -> float:
    """Slot-count closeness plus the real orientation/aspect pairing cost.

    The pairing is solved as a one-to-one assignment, so a template with four
    portrait and four landscape slots scores zero for a mixed window regardless
    of the order the slots were detected in.  A portrait photo can only land in
    a landscape slot at the full ``ORIENTATION_WEIGHT`` cost.
    """
    if not profile["slot_count"]:
        # Unknown layout: the 2x2 fallback frame grid still holds four photos, so
        # prefer it when the batch is close to four - but never over a real match.
        return float(abs(4 - len(window_photos))) + 1.0
    target = len(window_photos)
    if target_slots:
        try:
            target = max(1, int(target_slots))
        except Exception:
            target = len(window_photos)
    count_penalty = abs(profile["slot_count"] - len(window_photos))
    target_penalty = abs(profile["slot_count"] - target) * 0.25
    orientation_penalty = 0.0
    if window_photos:
        want_p = sum(1 for p in window_photos if p.get("orientation") == "portrait")
        want_l = sum(1 for p in window_photos if p.get("orientation") == "landscape")
        orientation_penalty = abs(int(profile.get("portrait", 0)) - want_p) * 0.1
        orientation_penalty += abs(int(profile.get("landscape", 0)) - want_l) * 0.1
    return count_penalty + target_penalty + orientation_penalty + _assignment(_profile_boxes(profile), window_photos)


def _normalize_target_slots(target_slots: int | None, photo_count: int = 0) -> int:
    """Resolve Pics/Sheet target. Auto/invalid values pick a practical default."""
    try:
        slots = int(target_slots) if target_slots is not None else 0
    except Exception:
        slots = 0
    if slots > 0:
        return max(1, slots)
    # Auto: keep small albums compact, large albums efficient.
    if 0 < photo_count <= 16:
        return 4
    if 0 < photo_count <= 48:
        return 6
    return DEFAULT_TARGET_SLOTS


def plan_sheet_count(photo_count: int, target_slots: int = DEFAULT_TARGET_SLOTS) -> int:
    """Sheets needed to place ``photo_count`` photos at ``target_slots`` per sheet."""
    try:
        count = max(0, int(photo_count))
    except Exception:
        return 0
    slots = _normalize_target_slots(target_slots, count)
    return (count + slots - 1) // slots


def _normalize_template_mode(mode: str | None) -> str:
    key = str(mode or "").strip().lower().replace("-", "_").replace(" ", "_")
    if key in TEMPLATE_MODES:
        return key
    if key in ("psd", "psd_only_recommended", "only_psd"):
        return TEMPLATE_MODE_PSD_ONLY
    if key in ("prefer", "prefer_psd_allow_jpg_png", "prefer_psd"):
        return TEMPLATE_MODE_PREFER_PSD
    if key in ("any", "allow_all", "allow_all_supported_templates", "all_templates"):
        return TEMPLATE_MODE_ALL
    return TEMPLATE_MODE_PSD_ONLY


def _template_pool(
    templates: list[dict[str, Any]],
    profiles: dict[str, dict[str, Any]],
    template_mode: str,
) -> list[int]:
    """Indexes allowed to compete under the selected template policy."""
    if template_mode == TEMPLATE_MODE_ALL:
        return list(range(len(templates)))
    psd_indexes = [
        index
        for index, template in enumerate(templates)
        if _is_psd(template) and (profiles.get(template["path"]) or {}).get("slot_count", 0) > 0
    ]
    if template_mode == TEMPLATE_MODE_PREFER_PSD:
        return psd_indexes or list(range(len(templates)))
    # psd_only never falls back to JPG/PNG.
    return psd_indexes


def _select_template(
    templates: list[dict[str, Any]],
    profiles: dict[str, dict[str, Any]],
    window_photos: list[dict[str, Any]],
    use_counts: dict[str, int],
    template_mode: str = TEMPLATE_MODE_PSD_ONLY,
    recent_templates: list[str] | None = None,
    target_slots: int | None = None,
) -> int:
    """Pick the template that best fits the next photo window (or -1 if none).

    The pool follows ``template_mode``: PSD Only considers only PSDs with usable
    slots; Prefer PSD adds JPG/PNG only when no PSD has usable slots; Allow All
    lets every supported template compete. Within the pool, fit (slot count and
    the orientation/aspect assignment cost) decides, and PSDs may repeat while
    they stay best.
    """
    pool = _template_pool(templates, profiles, template_mode)
    if not pool:
        return -1

    if not window_photos:
        def empty_score(index: int):
            template = templates[index]
            profile = profiles.get(template["path"]) or profile_template([])
            t = max(1, int(target_slots or profile.get("slot_count") or 4))
            return (abs(int(profile.get("slot_count") or 0) - t), use_counts.get(template["path"], 0), index)
        return min(pool, key=empty_score)

    def mismatch(index: int) -> float:
        template = templates[index]
        profile = profiles.get(template["path"]) or profile_template([])
        return _assignment(_profile_boxes(profile), window_photos)

    # Strict orientation matching: when any template can place this exact serial
    # chunk with no portrait/landscape mismatch, prefer those. Keep rotation by
    # allowing unused alternatives when every zero-mismatch option was already used.
    zero = [i for i in pool if mismatch(i) == 0]
    if zero:
        unused_zero = [i for i in zero if not use_counts.get(templates[i]["path"], 0)]
        unused_any = [i for i in pool if not use_counts.get(templates[i]["path"], 0)]
        candidates = unused_zero or zero
        if not unused_zero and unused_any:
            candidates = list(dict.fromkeys(zero + unused_any))
    else:
        candidates = pool

    def score(index: int):
        template = templates[index]
        profile = profiles.get(template["path"]) or profile_template([])
        fit = _fit_score(profile, window_photos, target_slots=target_slots)
        used = 1 if use_counts.get(template["path"], 0) else 0
        recent = 1 if (recent_templates and template["path"] in recent_templates) else 0
        # Prefer unused, then not-recent, then best fit; keeps rotation/diversity
        # when multiple templates satisfy orientation/count requirements.
        return (used, recent, fit, index)

    return min(candidates, key=score)


def _typical_slot_count(counts: list[int]) -> int:
    """Median slot count: robust against one unusually dense or sparse template."""
    if not counts:
        return 4
    ordered = sorted(counts)
    return max(1, ordered[len(ordered) // 2])


def _make_placement(
    slot_index: int,
    box: list[int],
    photo: dict[str, Any],
    *,
    zoom: float = 1.0,
    pan_x: float = 0.0,
    pan_y: float = 0.0,
) -> Placement:
    return {
        "slot_index": slot_index,
        "photo_id": photo["id"],
        "photo_path": photo["path"],
        "box": [int(v) for v in box],
        "zoom": float(zoom),
        "pan_x": float(pan_x),
        "pan_y": float(pan_y),
        "rotation": 0.0,
    }


def _smart_crop_values(
    photo: dict[str, Any], box: list[int], smart_crop: bool
) -> tuple[float, float, float]:
    """Zoom/pan for one placement; failures degrade to a plain safe fit."""
    if not smart_crop:
        return 1.0, 0.0, 0.0
    faces = detect_faces(photo["path"])
    if not faces:
        return 1.0, 0.0, 0.0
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
    return zoom, pan_x, pan_y


def build_album_spreads(
    templates: list[Any],
    photos: list[Any],
    slot_detector_fn: Callable[..., list[list[int]]] | None = None,
    spread_count: int | None = None,
    expected_slots: int | None = None,
    target_slots: int = DEFAULT_TARGET_SLOTS,
    smart_crop: bool = True,
    template_mode: str = TEMPLATE_MODE_PSD_ONLY,
    fill_empty_slots: bool = True,
    overflow_to_staging: bool = False,
) -> list[Spread]:
    """Build spread dicts with batch-aware template selection.

    Photos are consumed in their exact input order as contiguous serial blocks:
    one sheet takes the next block of photos (at most one per detected slot) and
    never pulls a later serial ahead of an earlier one. Inside the block photos
    are paired one-to-one with slots, minimizing orientation mismatches and then
    aspect-ratio differences, so portrait ("khada") photos land in portrait slots
    whenever the template provides them. For each sheet the block is scored
    against every template profile (slot count, orientation pairing, aspect
    ratios) and the best-fitting allowed template is chosen. ``template_mode``
    controls the allowed pool: PSD Only (default), Prefer PSD (JPG/PNG only when
    no PSD has slots) or Allow All. Leftover slots are filled with bounded reuse
    (never a photo from a later serial block), so a detected slot is never left
    empty while photos exist.

    Set ``fill_empty_slots=False`` for Staging / Unplaced Only mode: no photo is
    repeated into leftover slots, every photo is used at most once, and photos
    that do not fit stay in the staging/unplaced pool (reported as
    ``staging_photo_ids``) instead of being forced into a slot. With
    ``overflow_to_staging=True`` and a positive ``spread_count``, the sheet
    count is capped at that plan and the remaining photos are left unplaced
    (they are never deleted, and can be parked on the canvas by the UI).

    Returns spreads compatible with project_io/exporter:
    {"template_path": str, "placements": [{"photo_id","photo_path","box",...}],
     "slots": [[x,y,w,h], ...],
     "auto_build": {"slot_count", "expected_slots", "slot_shortfall", "photos_placed",
                    "orientation_matches", "orientation_mismatches", "portrait_slots",
                    "landscape_slots", "square_slots", "planned_sheets", "photo_total",
                    "target_slots", "template_mode", "unsupported_template_warning",
                    "serial_start", "serial_end", "serial_block_photos",
                    "serial_order_preserved", "marker_slots", "marker_slot_indexes",
                    "unplaced_count", "fill_empty_slots", "staging_photo_ids"}}
    The final spread additionally carries ``unplaced_photo_ids``.
    """
    normalized_templates = _normalize_templates(templates)
    normalized_photos = _normalize_photos(photos)
    template_mode = _normalize_template_mode(template_mode)
    target_slots = _normalize_target_slots(target_slots, len(normalized_photos))

    if spread_count is None:
        spread_count = len(normalized_templates)
    try:
        spread_count = max(0, int(spread_count))
    except Exception:
        spread_count = len(normalized_templates)

    if spread_count == 0 and not normalized_photos:
        return []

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
    psd_with_slots = any(profile_template(ensure_boxes(path))["slot_count"] for path in psd_paths)
    # Allow All needs every profile; the PSD modes only need non-PSD profiles for
    # the documented fallback (Prefer PSD) - PSD Only never falls back.
    if template_mode == TEMPLATE_MODE_ALL or (template_mode == TEMPLATE_MODE_PREFER_PSD and not psd_with_slots):
        for path in other_paths:
            ensure_boxes(path)

    profiles = {path: profile_template(boxes) for path, boxes in boxes_by_path.items()}

    psd_with_slots = any(
        _is_psd(t) and (profiles.get(t["path"]) or {}).get("slot_count", 0) > 0
        for t in normalized_templates
    )
    if normalized_templates and template_mode == TEMPLATE_MODE_PSD_ONLY and not psd_with_slots:
        # Never silently fall back to JPG/PNG: report by returning no spreads.
        return []

    warning_parts: list[str] = []
    if not psd_with_slots:
        if template_mode == TEMPLATE_MODE_PREFER_PSD:
            warning_parts.append("No usable PSD templates; JPG/PNG templates were used instead.")
        elif template_mode == TEMPLATE_MODE_ALL:
            warning_parts.append("No usable PSD templates; all supported templates competed.")
    slotless_names = [
        Path(path).name for path, profile in profiles.items() if profile["slot_count"] == 0
    ]
    if slotless_names:
        shown = ", ".join(slotless_names[:5]) + ("..." if len(slotless_names) > 5 else "")
        warning_parts.append(
            f"{len(slotless_names)} template(s) have no detectable slots: {shown}"
        )
    template_warning = " ".join(warning_parts)

    detected_counts = [profile["slot_count"] for profile in profiles.values() if profile["slot_count"]]
    if expected_slots is not None:
        try:
            expected = max(1, int(expected_slots))
        except Exception:
            expected = target_slots
    else:
        expected = target_slots

    # Conservative fallback when detection fails entirely: a 2x2 frame grid keeps
    # JPG/PNG sheets populated instead of blank.
    fallback = (
        [[0, 0, 10800, 3600]]
        if not normalized_photos
        else [
            [0, 0, 5400, 1800],
            [5400, 0, 5400, 1800],
            [0, 1800, 5400, 1800],
            [5400, 1800, 5400, 1800],
        ]
    )

    queue: list[int] = list(range(len(normalized_photos)))  # folder order preserved
    photo_use_counts: dict[int, int] = {index: 0 for index in range(len(normalized_photos))}
    unique_placed: set[int] = set()
    template_use_counts: dict[str, int] = {path: 0 for path in boxes_by_path}
    spreads: list[Spread] = []
    spread_used_sets: list[set[int]] = []
    serial_ranges: list[tuple[int, int]] = []
    recent_templates: list[str] = []

    # Phase A: consume the photo queue as strict serial blocks.  A sheet takes the
    # next contiguous block of photos; inside that block photos are matched to
    # slots for orientation, but no photo is skipped or moved to another sheet.
    max_spreads = (
        max(0, spread_count)
        if overflow_to_staging and spread_count > 0
        else max(spread_count, 0) + len(normalized_photos) + len(normalized_templates) + 1
    )
    while queue and len(spreads) < max_spreads:
        window = queue[:target_slots]
        chosen = (
            _select_template(
                normalized_templates,
                profiles,
                [normalized_photos[i] for i in window],
                template_use_counts,
                template_mode,
                recent_templates,
                target_slots,
            )
            if normalized_templates
            else -1
        )
        if chosen >= 0:
            template = normalized_templates[chosen]
            template_path = template["path"]
            boxes = boxes_by_path.get(template_path) or fallback
            template_use_counts[template_path] = template_use_counts.get(template_path, 0) + 1
            recent_templates.append(template_path)
            if len(recent_templates) > RECENT_TEMPLATE_WINDOW:
                recent_templates.pop(0)
        elif not normalized_templates:
            # No templates at all: still place every photo on a safe frame.
            template_path = ""
            boxes = fallback
        else:
            # Non-empty template list with an empty pool is the documented
            # PSD-only "no usable slots" case, handled before this loop.
            break
        block_size = min(len(boxes), len(window))
        if block_size <= 0:
            block_size = 1
            boxes = fallback
        block = queue[:block_size]
        _, assignment = _assignment(
            boxes, [normalized_photos[i] for i in block], with_assignment=True
        )
        assigned_offsets = {offset for _, offset in assignment}
        free_slots = [
            slot for slot in range(len(boxes)) if slot not in {s for s, _ in assignment}
        ]
        for offset in range(len(block)):
            if offset in assigned_offsets or not free_slots:
                continue
            assignment.append((free_slots.pop(0), offset))
        assignment.sort()

        placements: list[Placement] = []
        spread_used: set[int] = set()
        slot_masks = {}
        if template_path.lower().endswith('.psd'):
            try:
                from src.core.slot_detector import detect_slot_masks
                slot_masks = detect_slot_masks(template_path, boxes) or {}
            except Exception:
                slot_masks = {}
        for slot_index, photo_offset in assignment:
            photo_index = block[photo_offset]
            photo = normalized_photos[photo_index]
            box = boxes[slot_index]
            zoom, pan_x, pan_y = _smart_crop_values(photo, box, smart_crop)
            placement = _make_placement(slot_index, box, photo, zoom=zoom, pan_x=pan_x, pan_y=pan_y)
            mask_meta = slot_masks.get(slot_index)
            if isinstance(mask_meta, dict) and mask_meta.get('mask_path'):
                placement['mask_path'] = mask_meta['mask_path']
                placement['mask_box'] = mask_meta.get('mask_box')
            placements.append(placement)
            spread_used.add(photo_index)
            unique_placed.add(photo_index)
            photo_use_counts[photo_index] += 1

        # The whole block is consumed: the next sheet starts at the next serial.
        del queue[:block_size]
        spreads.append(
            {
                "template_path": template_path,
                "placements": placements,
                "slots": [list(box) for box in boxes],
            }
        )
        spread_used_sets.append(spread_used)
        serial_ranges.append((block[0] + 1, block[-1] + 1))

    # Honor an explicit minimum sheet count without dropping any photo.
    while len(spreads) < spread_count:
        if normalized_templates:
            chosen = _select_template(
                normalized_templates, profiles, [], template_use_counts, template_mode, recent_templates, target_slots
            )
            if chosen < 0:
                break
            template = normalized_templates[chosen]
            template_path = template["path"]
            boxes = boxes_by_path.get(template_path) or fallback
            template_use_counts[template_path] = template_use_counts.get(template_path, 0) + 1
            recent_templates.append(template_path)
            if len(recent_templates) > RECENT_TEMPLATE_WINDOW:
                recent_templates.pop(0)
        else:
            template_path = ""
            boxes = fallback
        spreads.append(
            {
                "template_path": template_path,
                "placements": [],
                "slots": [list(box) for box in boxes],
            }
        )
        spread_used_sets.append(set())
        serial_ranges.append((0, 0))

    # Phase B: fill leftover slots with evenly reused photos.  Reuse stays inside
    # the sheet's serial block, so a duplicate cannot break the album order.
    # Staging / Unplaced Only mode skips this phase entirely: a photo is never
    # repeated into an empty slot, and the leftovers stay available in the tray.
    if normalized_photos and fill_empty_slots:
        for spread, spread_used, (serial_start, serial_end) in zip(
            spreads, spread_used_sets, serial_ranges
        ):
            boxes = spread.get("slots") or boxes_by_path.get(spread["template_path"]) or fallback
            max_index = (serial_end - 1) if serial_end else len(normalized_photos) - 1
            min_index = (serial_start - 1) if serial_start else 0
            filled = {
                int(item.get("slot_index", -1))
                for item in spread["placements"]
                if isinstance(item, dict)
            }
            for slot_index, box in enumerate(boxes):
                if slot_index in filled:
                    continue
                photo_index = _pick_reuse(
                    box,
                    normalized_photos,
                    spread_used,
                    photo_use_counts,
                    max_index=max_index,
                    min_index=min_index,
                )
                if photo_index is None:
                    continue
                spread["placements"].append(
                    _make_placement(slot_index, box, normalized_photos[photo_index])
                )
                spread_used.add(photo_index)
                photo_use_counts[photo_index] += 1
            spread["placements"].sort(key=lambda item: int(item.get("slot_index", 0)))

    # Per-sheet report metadata.
    planned_sheets = plan_sheet_count(len(normalized_photos), target_slots)
    orientation_by_id = {photo["id"]: photo["orientation"] for photo in normalized_photos}
    unplaced_indexes = [index for index in range(len(normalized_photos)) if index not in unique_placed]
    unplaced_ids = [normalized_photos[index]["id"] for index in unplaced_indexes]
    for spread_index, spread in enumerate(spreads):
        boxes = spread.get("slots") or boxes_by_path.get(spread["template_path"]) or fallback
        profile = profiles.get(spread["template_path"]) or profile_template([])
        placements = spread["placements"]
        matches = 0
        mismatches = 0
        for placement in placements:
            photo_orientation = orientation_by_id.get(placement["photo_id"], "unknown")
            slot_orientation = _slot_orientation(placement["box"])
            if slot_orientation == photo_orientation:
                matches += 1
            elif _orientation_penalty(slot_orientation, photo_orientation):
                mismatches += 1
        filled = {
            int(item.get("slot_index", -1))
            for item in placements
            if isinstance(item, dict)
        }
        marker_slots = [index for index in range(len(boxes)) if index not in filled]
        serial_start, serial_end = serial_ranges[spread_index]
        spread["auto_build"] = {
            "slot_count": len(boxes),
            "expected_slots": expected,
            "slot_shortfall": max(0, expected - len(boxes)),
            "photos_placed": len(placements),
            "orientation_matches": matches,
            "orientation_mismatches": mismatches,
            "portrait_slots": profile["portrait"],
            "landscape_slots": profile["landscape"],
            "square_slots": profile["square"],
            "planned_sheets": planned_sheets,
            "photo_total": len(normalized_photos),
            "target_slots": target_slots,
            "template_mode": template_mode,
            "unsupported_template_warning": template_warning,
            "serial_start": serial_start,
            "serial_end": serial_end,
            "serial_block_photos": max(0, serial_end - serial_start + 1) if serial_start else 0,
            "serial_order_preserved": True,
            "marker_slots": len(marker_slots),
            "marker_slot_indexes": marker_slots[:12],
            "unplaced_count": len(unplaced_ids),
            "fill_empty_slots": bool(fill_empty_slots),
            "overflow_to_staging": bool(overflow_to_staging),
            "staging_photo_ids": (
                list(unplaced_ids) if (not fill_empty_slots or overflow_to_staging) else []
            ),
        }
    if spreads:
        spreads[-1]["auto_build"]["unplaced_photo_ids"] = unplaced_ids

    empty_sheets = [
        sheet_index for sheet_index, spread in enumerate(spreads, start=1) if not spread["placements"]
    ]
    if empty_sheets:
        logger.warning(
            "%d sheet(s) have no photo placements: %s",
            len(empty_sheets),
            empty_sheets[:12],
        )
    marker_total = sum(spread["auto_build"]["marker_slots"] for spread in spreads)
    if marker_total:
        logger.warning("%d detected slot(s) stayed empty (marker kept visible)", marker_total)
    if unplaced_ids:
        logger.warning("%d photo(s) could not be placed: %s", len(unplaced_ids), unplaced_ids[:12])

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


__all__ = [
    "TEMPLATE_MODE_ALL",
    "TEMPLATE_MODE_LABELS",
    "TEMPLATE_MODE_PREFER_PSD",
    "TEMPLATE_MODE_PSD_ONLY",
    "TEMPLATE_MODES",
    "build_album_spreads",
    "plan_sheet_count",
    "profile_template",
]

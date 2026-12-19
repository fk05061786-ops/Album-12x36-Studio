from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

Spread = dict[str, Any]
Placement = dict[str, Any]


def _photo_orientation(width: int | None, height: int | None) -> str:
    if not width or not height:
        return "unknown"
    if width > height * 1.05:
        return "landscape"
    if height > width * 1.05:
        return "portrait"
    return "square"


def _slot_orientation(box: list[int] | tuple[int, ...]) -> str:
    if len(box) != 4:
        return "unknown"
    _, _, w, h = box
    if w > h * 1.05:
        return "landscape"
    if h > w * 1.05:
        return "portrait"
    return "square"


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
        normalized.append(
            {
                "id": str(item.get("id") or f"photo-{idx}"),
                "path": path,
                "name": str(item.get("name") or Path(path).stem),
                "width": width,
                "height": height,
                "orientation": _photo_orientation(width, height),
            }
        )
    return normalized


def _pick_photo_index(
    slot_box: list[int] | tuple[int, ...],
    photos: list[dict[str, Any]],
    used: set[int],
) -> int | None:
    if not photos:
        return None
    slot_ori = _slot_orientation(slot_box)

    def score(idx: int) -> tuple[int, int]:
        photo = photos[idx]
        ori = photo.get("orientation", "unknown")
        # Prefer unused, then orientation match, then keep stable order.
        used_penalty = 1 if idx in used else 0
        if slot_ori == "unknown" or ori == "unknown" or ori == "square" or slot_ori == "square":
            ori_penalty = 0
        else:
            ori_penalty = 0 if ori == slot_ori else 1
        return (used_penalty, ori_penalty)

    candidates = list(range(len(photos)))
    candidates.sort(key=lambda i: (score(i), i))
    chosen = candidates[0]
    # If every photo is used, allow reuse by picking best orientation match overall.
    if chosen in used and len(used) < len(photos):
        for idx in candidates:
            if idx not in used:
                chosen = idx
                break
    return chosen


def build_album_spreads(
    templates: list[Any],
    photos: list[Any],
    slot_detector_fn: Callable[..., list[list[int]]] | None = None,
    spread_count: int | None = None,
) -> list[Spread]:
    """Build spread dicts by assigning photos into template slots.

    Returns spreads compatible with project_io/exporter:
    {"template_path": str, "placements": [{"photo_id","photo_path","box","zoom","pan_x","pan_y","rotation"}]}
    """
    normalized_templates = _normalize_templates(templates)
    normalized_photos = _normalize_photos(photos)

    if spread_count is None:
        spread_count = len(normalized_templates)
    try:
        spread_count = max(0, int(spread_count))
    except Exception:
        spread_count = len(normalized_templates)

    if spread_count == 0:
        return []

    if not normalized_templates:
        # No templates: return empty spreads so caller can still create sheets.
        return [{"template_path": "", "placements": []} for _ in range(spread_count)]

    spreads: list[Spread] = []
    used: set[int] = set()

    for i in range(spread_count):
        template = normalized_templates[i % len(normalized_templates)]
        template_path = template["path"]
        boxes: list[list[int]] = []
        if slot_detector_fn is not None:
            try:
                boxes = list(slot_detector_fn(template_path) or [])
            except Exception:
                boxes = []
        if not boxes:
            # Conservative fallback grid when detector is unavailable/fails.
            boxes = [[0, 0, 10800, 3600]] if not normalized_photos else [[0, 0, 5400, 3600], [5400, 0, 5400, 3600]]

        placements: list[Placement] = []
        for slot_index, box in enumerate(boxes):
            if len(box) != 4:
                continue
            photo_idx = _pick_photo_index(box, normalized_photos, used)
            if photo_idx is None:
                break
            photo = normalized_photos[photo_idx]
            placements.append(
                {
                    "slot_index": slot_index,
                    "photo_id": photo["id"],
                    "photo_path": photo["path"],
                    "box": [int(v) for v in box],
                    "zoom": 1.0,
                    "pan_x": 0.0,
                    "pan_y": 0.0,
                    "rotation": 0.0,
                }
            )
            used.add(photo_idx)
            if len(used) >= len(normalized_photos):
                # Photos exhausted: allow duplicates on next picks.
                used.clear()

        spreads.append({"template_path": template_path, "placements": placements})

    return spreads


__all__ = ["build_album_spreads"]

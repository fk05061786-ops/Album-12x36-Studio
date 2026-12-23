"""PSD layer inspection and background / photo-zone / foreground separation.

The compositor keeps the original layer order, visibility (including hidden
groups), masks and blend modes by letting psd-tools composite subsets of the
same layer stack. Client photos are then placed between the rendered background
and the foreground overlay.

All functions here are PySide6-free core logic.
"""

from __future__ import annotations

import hashlib
import json
import logging
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

logger = logging.getLogger(__name__)

SHEET_WIDTH_PX = 10800
SHEET_HEIGHT_PX = 3600
DEFAULT_CACHE_DIR = "cache"
PREVIEW_MAX_SIZE = (2700, 900)
# A layer must be mostly inside a slot and must cover a good part of it to count
# as a photo placeholder (rejects full-page backgrounds and small text layers).
PLACEHOLDER_CONTAINMENT = 0.55
PLACEHOLDER_COVERAGE = 0.45

_RASTER_KINDS = {
    "pixel",
    "shape",
    "type",
    "smartobject",
    "solidcolor",
    "gradientfill",
    "patternfill",
}
_NORMAL_BLENDS = {"NORMAL", "PASS_THROUGH", "PASSTHROUGH"}

__all__ = [
    "DEFAULT_CACHE_DIR",
    "PREVIEW_MAX_SIZE",
    "build_layer_plan",
    "cached_layer_previews",
    "inspect_psd_layers",
    "layer_warnings",
    "plan_layer_split",
]


# ---------------------------------------------------------------------------
# Layer inspection
# ---------------------------------------------------------------------------


def _layer_depth(layer) -> int:
    depth = 0
    parent = getattr(layer, "parent", None)
    while parent is not None:
        depth += 1
        parent = getattr(parent, "parent", None)
    return depth


def _effective_visible(layer) -> bool:
    """A child inside a hidden group is effectively hidden."""
    node = layer
    while node is not None:
        if not getattr(node, "visible", True):
            return False
        node = getattr(node, "parent", None)
    return True


def _blend_name(layer) -> str:
    try:
        return str(layer.blend_mode).split(".")[-1].upper()
    except Exception:
        return "NORMAL"


def _has_effects(layer) -> bool:
    try:
        effects = layer.effects
        return bool(effects) and len(effects) > 0
    except Exception:
        return False


def _has_mask(layer) -> bool:
    try:
        return bool(layer.has_mask())
    except Exception:
        return False


def _bbox(layer) -> list[int] | None:
    try:
        box = layer.bbox
    except Exception:
        box = None
    if not box or len(box) != 4:
        return None
    try:
        return [int(v) for v in box]
    except Exception:
        return None


def _record_for(layer, index: int) -> dict[str, Any]:
    kind = str(getattr(layer, "kind", "pixel") or "pixel").lower()
    return {
        "index": index,
        "name": str(getattr(layer, "name", "") or ""),
        "kind": kind,
        "visible": _effective_visible(layer),
        "own_visible": bool(getattr(layer, "visible", True)),
        "opacity": int(getattr(layer, "opacity", 255) or 255),
        "blend_mode": _blend_name(layer),
        "bbox": _bbox(layer),
        "has_mask": _has_mask(layer),
        "clipping": bool(getattr(layer, "clipping", False)),
        "has_effects": _has_effects(layer),
        "depth": _layer_depth(layer),
        "is_group": kind == "group",
    }


def layer_warnings(records: list[dict[str, Any]]) -> list[str]:
    """Human-readable warnings for unsupported/partially supported PSD features."""
    warnings: list[str] = []
    visible = [record for record in records if record["visible"] and not record["is_group"]]
    if not records:
        warnings.append("PSD has no layers; only a flattened preview is available.")
        return warnings
    if len(visible) <= 1:
        warnings.append("PSD has a single visible raster layer (flattened); photo layering is unavailable.")
    for record in visible:
        name = record["name"] or "(unnamed)"
        kind = record["kind"]
        if kind not in _RASTER_KINDS and kind != "group":
            warnings.append(
                f"Adjustment/non-raster layer '{name}' ({kind}) is rendered only inside the flattened composite."
            )
        elif kind == "type":
            warnings.append(f"Text layer '{name}' is rasterized into the composite.")
        elif kind == "smartobject":
            warnings.append(f"Smart Object '{name}' is used as-is; its contents are not replaced.")
        if record["has_effects"]:
            warnings.append(f"Layer effects on '{name}' may render differently after layer separation.")
        if record["blend_mode"] not in _NORMAL_BLENDS:
            warnings.append(
                f"Blend mode {record['blend_mode']} on '{name}' may render differently after layer separation."
            )
    # Keep order, drop duplicates.
    return list(dict.fromkeys(warnings))


@lru_cache(maxsize=32)
def _inspect_cached(path: str, mtime_ns: int, size: int) -> dict[str, Any]:
    from psd_tools import PSDImage

    psd = PSDImage.open(path)
    records = [_record_for(layer, index) for index, layer in enumerate(psd.descendants())]
    try:
        color_mode = int(psd.color_mode)
    except Exception:
        color_mode = str(psd.color_mode)
    return {
        "path": path,
        "width": int(psd.width),
        "height": int(psd.height),
        "color_mode": color_mode,
        "depth": int(getattr(psd, "depth", 8) or 8),
        "layer_count": len(records),
        "layers": records,
        "warnings": layer_warnings(records),
    }


def inspect_psd_layers(template_path: str | Path) -> dict[str, Any]:
    """Return document info, a flat layer summary (bottom-to-top) and warnings."""
    path = Path(template_path).expanduser().resolve()
    stat = path.stat()
    return _inspect_cached(str(path), stat.st_mtime_ns, stat.st_size)


# ---------------------------------------------------------------------------
# Layer planning (pure, testable without psd-tools)
# ---------------------------------------------------------------------------


def _intersection(a: list[int], b: list[int]) -> int:
    left, top = max(a[0], b[0]), max(a[1], b[1])
    right, bottom = min(a[0] + a[2], b[0] + b[2]), min(a[1] + a[3], b[1] + b[3])
    if right <= left or bottom <= top:
        return 0
    return (right - left) * (bottom - top)


def _slot_fit(layer_box: list[int], slot_box: list[int]) -> tuple[float, float]:
    """(fraction of the layer inside the slot, fraction of the slot covered)."""
    layer_area = max(1, layer_box[2] * layer_box[3])
    slot_area = max(1, slot_box[2] * slot_box[3])
    overlap = _intersection(layer_box, slot_box)
    return overlap / layer_area, overlap / slot_area


def plan_layer_split(
    records: Iterable[dict[str, Any]],
    slots: Iterable[Iterable[int]] | None,
) -> dict[str, Any]:
    """Pure planner over layer records (document space).

    Returns ``mode`` ("layered" or "flat_base"), the ``split_index`` (topmost
    placeholder layer), foreground layer indexes and warnings.
    """
    records = list(records)
    visible = [r for r in records if r.get("visible", True) and r.get("kind") != "group"]
    warnings: list[str] = []
    slot_boxes: list[list[int]] = []
    for slot in slots or []:
        box = list(slot)[:4]
        if len(box) == 4 and box[2] > 0 and box[3] > 0:
            slot_boxes.append([int(v) for v in box])

    if not visible:
        warnings.append("No visible layers; using the flattened composite.")
        return {"mode": "flat_base", "split_index": None, "foreground_indexes": [], "warnings": warnings}
    if not slot_boxes:
        warnings.append("No photo slots detected; cannot place photos between PSD layers.")
        return {"mode": "flat_base", "split_index": None, "foreground_indexes": [], "warnings": warnings}

    placeholder: set[int] = set()
    last_base_is_placeholder = False
    for record in visible:
        box = record.get("bbox")
        if not box or len(box) != 4:
            last_base_is_placeholder = False
            continue
        if record.get("clipping"):
            # A clipped child belongs to the layer it clips to.
            if last_base_is_placeholder:
                placeholder.add(int(record["index"]))
            continue
        best_containment = 0.0
        best_coverage = 0.0
        for slot in slot_boxes:
            containment, coverage = _slot_fit(box, slot)
            if containment > best_containment:
                best_containment, best_coverage = containment, coverage
        is_placeholder = best_containment >= PLACEHOLDER_CONTAINMENT and best_coverage >= PLACEHOLDER_COVERAGE
        last_base_is_placeholder = is_placeholder
        if is_placeholder:
            placeholder.add(int(record["index"]))

    if not placeholder:
        warnings.append(
            "Could not match any layer to the detected photo slots; using the flattened composite."
        )
        return {"mode": "flat_base", "split_index": None, "foreground_indexes": [], "warnings": warnings}

    split_index = max(placeholder)
    foreground = [int(r["index"]) for r in visible if int(r["index"]) > split_index]
    return {
        "mode": "layered",
        "split_index": split_index,
        "foreground_indexes": foreground,
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# Rendering the split composites
# ---------------------------------------------------------------------------


def _scale_slots_to_doc(slots: Iterable[Iterable[int]], width: int, height: int) -> list[list[int]]:
    scaled: list[list[int]] = []
    for box in slots or []:
        values = list(box)[:4]
        if len(values) != 4:
            continue
        x, y, w, h = (int(v) for v in values)
        scaled.append(
            [
                int(round(x * width / SHEET_WIDTH_PX)),
                int(round(y * height / SHEET_HEIGHT_PX)),
                max(1, int(round(w * width / SHEET_WIDTH_PX))),
                max(1, int(round(h * height / SHEET_HEIGHT_PX))),
            ]
        )
    return scaled


def _cache_paths(
    template_path: Path,
    mtime_ns: int,
    size: int,
    slots: list[list[int]],
    cache_dir: str | Path,
) -> dict[str, Path]:
    slots_key = hashlib.sha1(json.dumps(slots, sort_keys=True).encode("utf-8")).hexdigest()[:10]
    digest = hashlib.sha1(
        f"{template_path}|{mtime_ns}|{size}|{slots_key}".encode("utf-8")
    ).hexdigest()[:16]
    stem = "".join(ch if ch.isalnum() else "_" for ch in template_path.stem)[:40] or "template"
    base = Path(cache_dir) / f"psd_{stem}_{digest}"
    return {
        "background": base.with_name(base.name + "_bg.png"),
        "foreground": base.with_name(base.name + "_fg.png"),
        "background_preview": base.with_name(base.name + "_bg_preview.png"),
        "foreground_preview": base.with_name(base.name + "_fg_preview.png"),
    }


def _save_atomic(image, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    image.save(tmp, "PNG")
    tmp.replace(path)


def _save_preview(image, path: Path) -> None:
    preview = image.copy()
    preview.thumbnail(PREVIEW_MAX_SIZE)
    _save_atomic(preview, path)


def _is_group(layer) -> bool:
    try:
        check = getattr(layer, "is_group", None)
        if callable(check):
            return bool(check())
        return str(getattr(layer, "kind", "") or "").lower() == "group"
    except Exception:
        return False


def _composite_subset(psd, keep_visible: set[int]) -> Any:
    """Composite the PSD with only ``keep_visible`` layer indexes visible.

    Visibility is changed in memory only; the PSD file is never written.
    Groups keep their own visibility: they are containers, so hiding one would
    also hide every kept child inside it.
    """
    layers = list(psd.descendants())
    saved = [(layer, bool(getattr(layer, "visible", True))) for layer in layers]
    try:
        for index, (layer, was_visible) in enumerate(saved):
            if _is_group(layer):
                layer.visible = was_visible
            else:
                layer.visible = was_visible and index in keep_visible
        return psd.composite(force=True)
    finally:
        for layer, was_visible in saved:
            layer.visible = was_visible


def _render_split(
    template_path: Path,
    mtime_ns: int,
    size: int,
    records: list[dict[str, Any]],
    split_index: int,
    slots: list[list[int]],
    cache_dir: str | Path,
) -> dict[str, Any]:
    from PIL import Image
    from psd_tools import PSDImage

    paths = _cache_paths(template_path, mtime_ns, size, slots, cache_dir)
    if paths["background"].is_file() and paths["foreground_preview"].is_file():
        foreground = str(paths["foreground"]) if paths["foreground"].is_file() else None
        return {
            "background_image": str(paths["background"]),
            "foreground_image": foreground,
            "background_preview": str(paths["background_preview"]),
            "foreground_preview": str(paths["foreground_preview"]),
        }

    visible_indexes = {int(r["index"]) for r in records if r["visible"] and r["kind"] != "group"}
    background_keep = {index for index in visible_indexes if index <= split_index}
    foreground_keep = {index for index in visible_indexes if index > split_index}

    psd = PSDImage.open(template_path)
    background = _composite_subset(psd, background_keep)
    if background is None:
        logger.warning("PSD background composite failed for %s", template_path)
        return {}
    background = background.convert("RGBA")
    _save_atomic(background, paths["background"])
    _save_preview(background, paths["background_preview"])
    del background

    foreground = _composite_subset(psd, foreground_keep)
    if foreground is not None:
        foreground = foreground.convert("RGBA")
        # Fully transparent overlay: nothing above the photo zone.
        if foreground.getchannel("A").getextrema()[1] == 0:
            foreground = None
    if foreground is not None:
        _save_atomic(foreground, paths["foreground"])
        _save_preview(foreground, paths["foreground_preview"])
        del foreground
    else:
        # Marker so the cache hit check above works for templates without a foreground.
        _save_atomic(Image.new("RGBA", (1, 1), (0, 0, 0, 0)), paths["foreground_preview"])

    return {
        "background_image": str(paths["background"]),
        "foreground_image": str(paths["foreground"]) if paths["foreground"].is_file() else None,
        "background_preview": str(paths["background_preview"]),
        "foreground_preview": str(paths["foreground_preview"]),
    }


def build_layer_plan(
    template_path: str | Path,
    slots: Iterable[Iterable[int]] | None = None,
    cache_dir: str | Path = DEFAULT_CACHE_DIR,
    render: bool = True,
) -> dict[str, Any]:
    """Inspect a PSD and split it into background / foreground around the photo zone.

    ``slots`` are 12x36 sheet-space boxes (manual overrides are honored when they
    are omitted). ``render=False`` only plans and reports warnings without
    compositing anything - useful for the UI, which can use cached previews.
    """
    path = Path(template_path).expanduser().resolve()
    stat = path.stat()
    info = inspect_psd_layers(path)
    if slots is None:
        try:
            from src.core.slot_detector import detect_slots

            slots = detect_slots(path, fallback=False)
        except Exception:
            slots = []
    slot_list = [list(s)[:4] for s in (slots or []) if len(list(s)) == 4]
    doc_slots = _scale_slots_to_doc(slot_list, info["width"], info["height"])
    plan = plan_layer_split(info["layers"], doc_slots)
    warnings = list(info["warnings"]) + list(plan["warnings"])
    result: dict[str, Any] = {
        "mode": plan["mode"],
        "background_image": None,
        "foreground_image": None,
        "background_preview": None,
        "foreground_preview": None,
        "warnings": warnings,
        "split_index": plan["split_index"],
        "layer_count": info["layer_count"],
        "document_size": [info["width"], info["height"]],
    }
    if plan["mode"] != "layered":
        return result
    if render:
        rendered = _render_split(
            path,
            stat.st_mtime_ns,
            stat.st_size,
            info["layers"],
            int(plan["split_index"]),
            slot_list,
            cache_dir,
        )
        result.update(rendered)
    return result


def cached_layer_previews(
    template_path: str | Path,
    slots: Iterable[Iterable[int]] | None = None,
    cache_dir: str | Path = DEFAULT_CACHE_DIR,
) -> dict[str, str] | None:
    """Return cached preview paths for a layered PSD, or None when not rendered yet."""
    try:
        plan = build_layer_plan(template_path, slots=slots, cache_dir=cache_dir, render=False)
    except Exception:
        return None
    if plan["mode"] != "layered":
        return None
    path = Path(template_path).expanduser().resolve()
    stat = path.stat()
    slot_list = [list(s)[:4] for s in (slots or [])]
    if slots is None:
        try:
            from src.core.slot_detector import detect_slots

            slot_list = detect_slots(path, fallback=False)
        except Exception:
            slot_list = []
    paths = _cache_paths(path, stat.st_mtime_ns, stat.st_size, slot_list, cache_dir)
    if not paths["background_preview"].is_file():
        return None
    return {
        "background_preview": str(paths["background_preview"]),
        "foreground_preview": str(paths["foreground_preview"])
        if paths["foreground_preview"].is_file()
        else "",
    }

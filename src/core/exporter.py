from __future__ import annotations

import logging
import os
import re
import tempfile
from pathlib import Path
from typing import Any, Callable

from src.core.photo_enhancement import apply_enhancement
from src.core.photo_manager import open_photo

SHEET_WIDTH_PX = 10800   # 36 inches * 300 DPI
SHEET_HEIGHT_PX = 3600   # 12 inches * 300 DPI
SHEET_DPI = 300
MAX_ZOOM = 4.0
# Foreground cleanup: a flat opaque fill covering a whole photo box is an empty
# placeholder kept above the layer split, so it must not hide the photo.
FILL_OPAQUE_MIN = 0.9
FILL_DOMINANT_MIN = 0.85
FILL_COLOR_TOLERANCE = 12
FILL_MAX_COLORS = 256

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[int, int, str], None]

EXPORT_FORMATS = ("jpeg", "png", "tiff", "pdf")
_FORMAT_ALIASES = {
    "jpg": "jpeg",
    "jpeg": "jpeg",
    "png": "png",
    "tif": "tiff",
    "tiff": "tiff",
    "pdf": "pdf",
}
_FORMAT_EXTENSIONS = {"jpeg": ".jpg", "png": ".png", "tiff": ".tif", "pdf": ".pdf"}
_FORMAT_PIL_NAMES = {"jpeg": "JPEG", "png": "PNG", "tiff": "TIFF", "pdf": "PDF"}
_INVALID_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_WINDOWS_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


class ExportError(RuntimeError):
    """Raised when an export cannot be written or fails post-write validation."""


def _load_pil():
    try:
        from PIL import Image, ImageOps
    except ImportError as exc:
        raise RuntimeError(
            "Pillow is required for export. Install it on Windows with: "
            "pip install -r requirements.txt"
        ) from exc
    return Image, ImageOps


def _placement_mask(item: dict, slot_box, fitted_rect: tuple[int, int, int, int], Image):
    """Optional soft/feather mask for a placement (slot index or explicit mask_path)."""
    mask_path = item.get("mask_path") or item.get("slot_mask_path")
    if not mask_path:
        return None
    try:
        from pathlib import Path
        p = Path(str(mask_path))
        if not p.is_file():
            return None
        with Image.open(p) as m:
            mask = m.convert("L")
            # Slot box defines where mask applies; fitted_rect is the pasted photo rect.
            x, y, w, h = [int(v) for v in slot_box[:4]]
            x = max(0, x); y = max(0, y); w = max(1, w); h = max(1, h)
            if mask.size != (w, h):
                mask = mask.resize((w, h), Image.Resampling.LANCZOS)
            px, py, pw, ph = fitted_rect
            canvas_mask = Image.new("L", (SHEET_WIDTH_PX, SHEET_HEIGHT_PX), 0)
            # Clip mask to the fitted photo area so only photo pixels show.
            photo_mask = Image.new("L", (SHEET_WIDTH_PX, SHEET_HEIGHT_PX), 0)
            photo_mask.paste(255, (px, py, px + pw, py + ph))
            slot_mask = Image.new("L", (SHEET_WIDTH_PX, SHEET_HEIGHT_PX), 0)
            slot_mask.paste(mask, (x, y))
            from PIL import ImageChops
            return ImageChops.multiply(slot_mask, photo_mask)
    except Exception:
        return None


def _fit_placement(img, box, zoom: float, pan_x: float, pan_y: float, rotation: float, Image, ImageOps):
    x, y, w, h = (int(round(float(v))) for v in box)
    # Keep every placement strictly inside the 12x36 sheet.
    x = max(0, min(x, SHEET_WIDTH_PX - 1))
    y = max(0, min(y, SHEET_HEIGHT_PX - 1))
    w = max(1, min(w, SHEET_WIDTH_PX - x))
    h = max(1, min(h, SHEET_HEIGHT_PX - y))
    if w <= 0 or h <= 0:
        return None

    fitted = img
    rotation = float(rotation or 0.0) % 360.0
    # Snap near-quarter turns so upright portraits are never sheared sideways.
    quarter = round(rotation / 90.0)
    if abs(rotation - quarter * 90.0) < 1.0:
        rotation = (quarter * 90.0) % 360.0
    if rotation:
        # Negative angle matches the canvas: Qt rotates clockwise, PIL counter-clockwise.
        fitted = fitted.rotate(-rotation, expand=True, resample=Image.Resampling.BICUBIC)
    fitted = ImageOps.fit(fitted.convert("RGB"), (w, h), method=Image.Resampling.LANCZOS)

    zoom_factor = max(1.0, min(MAX_ZOOM, float(zoom or 1.0)))
    pan_x_val = float(pan_x or 0.0)
    pan_y_val = float(pan_y or 0.0)
    if zoom_factor > 1.0 or pan_x_val or pan_y_val:
        zw, zh = int(round(w * zoom_factor)), int(round(h * zoom_factor))
        fitted = ImageOps.fit(fitted, (max(w, zw), max(h, zh)), method=Image.Resampling.LANCZOS)
        # Pan is an offset from the centred crop and is clamped inside the slot.
        max_x = max(0, fitted.width - w)
        max_y = max(0, fitted.height - h)
        left = int(round(max(0.0, min(float(max_x), max_x / 2 + pan_x_val))))
        top = int(round(max(0.0, min(float(max_y), max_y / 2 + pan_y_val))))
        fitted = fitted.crop((left, top, left + w, top + h))

    return fitted, (x, y), (x, y, w, h)


def _paste_overlay(canvas, image, Image) -> None:
    overlay = image.convert("RGBA").resize((canvas.width, canvas.height), Image.Resampling.LANCZOS)
    canvas.paste(overlay, (0, 0), mask=overlay)


def _draw_slot_marker(canvas, box, Image, color=(255, 152, 0, 255), width: int = 10) -> None:
    """Draw a visible marker so an unfilled or unreadable slot is never silently blank."""
    try:
        x, y, w, h = (int(round(float(v))) for v in box)
    except (TypeError, ValueError):
        return
    x = max(0, min(x, canvas.width - 1))
    y = max(0, min(y, canvas.height - 1))
    w = max(1, min(w, canvas.width - x))
    h = max(1, min(h, canvas.height - y))
    from PIL import ImageDraw

    overlay = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    stroke = max(1, min(int(width), max(1, w // 4), max(1, h // 4)))
    draw.rectangle([x, y, x + w - 1, y + h - 1], outline=color, width=stroke)
    cross = max(2, stroke // 2)
    draw.line([x, y, x + w - 1, y + h - 1], fill=color, width=cross)
    draw.line([x + w - 1, y, x, y + h - 1], fill=color, width=cross)
    canvas.paste(overlay, (0, 0), mask=overlay)


def _clear_flat_fills(overlay, boxes, Image):
    """Erase flat opaque foreground fills that fully cover a photo box.

    Some PSDs keep the empty photo placeholder above the layer-split point, so
    the foreground overlay would paint the placeholder colour over the client
    photo. When a box is fully covered by one opaque flat colour, only that
    colour is erased: frames, text and ornaments drawn on top stay visible.
    """
    from PIL import ImageChops

    if overlay is None:
        return None
    if overlay.mode != "RGBA":
        overlay = overlay.convert("RGBA")
    rgb = overlay.convert("RGB")
    alpha = overlay.getchannel("A")
    for raw_box in boxes or []:
        if not raw_box or len(raw_box) != 4:
            continue
        try:
            x, y, w, h = (int(round(float(v))) for v in raw_box)
        except (TypeError, ValueError):
            continue
        left, top = max(0, x), max(0, y)
        right, bottom = min(overlay.width, x + w), min(overlay.height, y + h)
        if right - left < 2 or bottom - top < 2:
            continue
        box = (left, top, right, bottom)
        region_alpha = alpha.crop(box)
        total = region_alpha.width * region_alpha.height
        if sum(region_alpha.histogram()[250:]) / total < FILL_OPAQUE_MIN:
            continue
        region = rgb.crop(box)
        # Many colours mean real artwork, not a flat placeholder fill.
        colors = region.getcolors(maxcolors=FILL_MAX_COLORS)
        if not colors:
            continue
        count, color = max(colors)
        if count / total < FILL_DOMINANT_MIN:
            continue
        opaque = region_alpha.point(lambda v: 255 if v >= 250 else 0)
        same_color = (
            ImageChops.difference(region, Image.new("RGB", region.size, color))
            .convert("L")
            .point(lambda v: 255 if v <= FILL_COLOR_TOLERANCE else 0)
        )
        alpha.paste(0, box, ImageChops.multiply(opaque, same_color))
    overlay.putalpha(alpha)
    return overlay


def _apply_template(canvas, template_path: str | Path, Image) -> Any | None:
    """Paste the template base under the photos.

    Returns a foreground overlay (RGBA, canvas-sized) that must be pasted above
    the photos, or None when there is nothing above the photo zone.
    """
    tpl_path = Path(template_path)
    if not template_path or not tpl_path.exists():
        return None

    suffix = tpl_path.suffix.lower()
    if suffix in {".png", ".jpg", ".jpeg"}:
        with Image.open(tpl_path) as tpl:
            _paste_overlay(canvas, tpl.copy(), Image)
        return None

    if suffix == ".psd":
        try:
            from src.core import psd_compositor
        except ImportError as exc:
            raise RuntimeError(
                "psd-tools is required to composite .psd templates. Install it "
                "on Windows with: pip install -r requirements.txt"
            ) from exc

        plan = None
        try:
            plan = psd_compositor.build_layer_plan(tpl_path)
        except Exception as exc:  # a bad PSD must never abort the export
            logger.warning("PSD layer plan failed for %s: %s", tpl_path, exc)
        if plan and plan.get("mode") == "layered" and plan.get("background_image"):
            with Image.open(plan["background_image"]) as background:
                _paste_overlay(canvas, background.copy(), Image)
            foreground_path = plan.get("foreground_image")
            if foreground_path and Path(foreground_path).is_file():
                with Image.open(foreground_path) as foreground:
                    return foreground.convert("RGBA").resize(
                        (canvas.width, canvas.height), Image.Resampling.LANCZOS
                    )
            return None

        # Fallback (flattened or inseparable PSD): composite under the photos.
        try:
            from psd_tools import PSDImage
        except ImportError as exc:
            raise RuntimeError(
                "psd-tools is required to composite .psd templates. Install it "
                "on Windows with: pip install -r requirements.txt"
            ) from exc

        psd = PSDImage.open(tpl_path)
        composite = psd.composite()
        if composite is None:
            # Some PSDs have no stored preview; force a full composite.
            try:
                composite = psd.composite(force=True)
            except Exception:
                composite = None
        if composite is not None:
            _paste_overlay(canvas, composite, Image)
    return None


def normalize_format(fmt: str | None) -> str:
    """Map jpg/tif/... aliases to one of EXPORT_FORMATS."""
    key = str(fmt or "jpeg").strip().lower().lstrip(".")
    normalized = _FORMAT_ALIASES.get(key)
    if normalized is None:
        raise ValueError(
            f"Unsupported export format: {fmt!r} (use {', '.join(EXPORT_FORMATS)})"
        )
    return normalized


def sanitize_client_name(name: str | None) -> str:
    """Safe Windows filename stem for a client/project name."""
    cleaned = _INVALID_FILENAME_CHARS.sub("", str(name or ""))
    cleaned = cleaned.strip().strip(".").strip()
    if not cleaned:
        return "album"
    if cleaned.upper().split(".")[0] in _WINDOWS_RESERVED_NAMES:
        cleaned = f"_{cleaned}"
    return cleaned[:80]


def srgb_profile_bytes() -> bytes | None:
    """Embedded sRGB ICC profile bytes (single source: color_management)."""
    from src.core.color_management import get_srgb_profile_bytes

    return get_srgb_profile_bytes()


def _pdf_page_count(path: Path) -> int:
    data = path.read_bytes()
    if not data.startswith(b"%PDF"):
        raise ValueError("not a PDF file")
    return len(re.findall(rb"/Type\s*/Page(?!s)", data))


def validate_exported_file(
    path: str | Path,
    expected_size: tuple[int, int] | None = None,
    expected_format: str | None = None,
    expected_pages: int | None = None,
    expected_dpi: int | None = SHEET_DPI,
) -> bool:
    """True only for a complete, readable export with the expected geometry."""
    target = Path(path)
    try:
        if not target.is_file() or target.stat().st_size <= 0:
            return False
        fmt = str(expected_format or "").upper()
        if fmt == "PDF":
            pages = _pdf_page_count(target)
            return expected_pages is None or pages == int(expected_pages)
        from PIL import Image

        with Image.open(target) as image:
            if fmt and image.format != fmt:
                return False
            if expected_size is not None and tuple(image.size) != tuple(expected_size):
                return False
            if expected_dpi is not None:
                dpi = image.info.get("dpi")
                if not dpi:
                    return False
                if abs(float(dpi[0]) - expected_dpi) > 1.0 or abs(float(dpi[1]) - expected_dpi) > 1.0:
                    return False
            # Full decode: truncated pixel data raises here instead of passing.
            image.load()
        return True
    except Exception:
        return False


def _atomic_save(
    final_path: Path,
    save: Callable[[Path], None],
    expected_format: str,
    expected_size: tuple[int, int] | None = None,
    expected_pages: int | None = None,
) -> Path:
    """Write to a temp file, validate it, then os.replace into the final path."""
    final_path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        prefix=final_path.stem + ".", suffix=".tmp" + final_path.suffix, dir=str(final_path.parent)
    )
    os.close(fd)
    temp = Path(temp_name)
    try:
        save(temp)
        if not validate_exported_file(
            temp,
            expected_size=expected_size,
            expected_format=expected_format,
            expected_pages=expected_pages,
        ):
            raise ExportError(f"Export validation failed for {final_path.name}")
        os.replace(temp, final_path)
    except Exception:
        try:
            temp.unlink()
        except OSError:
            pass
        raise
    return final_path


def _save_raster(canvas, final_path: Path, fmt: str, quality: int) -> Path:
    pil_name = _FORMAT_PIL_NAMES[fmt]
    icc_profile = srgb_profile_bytes()
    options: dict[str, Any] = {"dpi": (SHEET_DPI, SHEET_DPI)}
    if icc_profile:
        options["icc_profile"] = icc_profile
    if fmt == "jpeg":
        options["quality"] = max(70, min(100, int(quality or 95)))
        # 4:4:4 keeps fine print text and detail crisp.
        options["subsampling"] = 0
    elif fmt == "tiff":
        options["compression"] = "tiff_lzw"

    def save(temp: Path) -> None:
        canvas.save(temp, pil_name, **options)

    return _atomic_save(
        final_path, save, pil_name, expected_size=(SHEET_WIDTH_PX, SHEET_HEIGHT_PX)
    )


def _save_pdf(pages: list, final_path: Path) -> Path:
    if not pages:
        raise ExportError("No pages to export")

    def save(temp: Path) -> None:
        first, rest = pages[0], pages[1:]
        first.save(
            temp,
            "PDF",
            resolution=float(SHEET_DPI),
            save_all=True,
            append_images=rest,
        )

    return _atomic_save(final_path, save, "PDF", expected_pages=len(pages))


def _render_spread(spread: dict, Image, ImageOps):
    template_path = spread.get("template_path", "") if isinstance(spread, dict) else ""
    placements = spread.get("placements", []) if isinstance(spread, dict) else []
    stored_slots = spread.get("slots") if isinstance(spread, dict) else None
    canvas = Image.new("RGBA", (SHEET_WIDTH_PX, SHEET_HEIGHT_PX), (255, 255, 255, 255))
    # Template artwork is the base layer; photos go between base and foreground.
    foreground = _apply_template(canvas, template_path or "", Image)
    marker_boxes: list[list[int]] = []
    for item in placements:
        if not isinstance(item, dict):
            continue
        photo_path = item.get("photo_path") or item.get("path")
        box = item.get("box")
        if not photo_path or not box or len(box) != 4:
            if box and len(box) == 4:
                marker_boxes.append(box)
            continue
        try:
            with open_photo(photo_path) as img:
                # Per-photo enhancement is stored on the placement; a failure
                # here returns the original image and never drops the slot.
                enhancement = item.get("enhancement")
                enhanced = (
                    apply_enhancement(img, enhancement)
                    if isinstance(enhancement, dict)
                    else img
                )
                fitted = _fit_placement(
                    enhanced,
                    box,
                    item.get("zoom", 1.0),
                    item.get("pan_x", 0.0),
                    item.get("pan_y", 0.0),
                    item.get("rotation", 0.0),
                    Image,
                    ImageOps,
                )
        except Exception as exc:
            # A broken photo must not abort the whole export or vanish silently.
            logger.warning("Photo could not be rendered (%s): %s", photo_path, exc)
            fitted = None
        if fitted is not None:
            photo, (px, py), _ = fitted
            mask = _placement_mask(item, box, (px, py, photo.width, photo.height), Image)
            if mask is not None:
                # Mask is full-canvas sized; paste photo to a temp layer then alpha-composite.
                layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
                photo_rgba = photo.convert("RGBA")
                photo_rgba.putalpha(mask.crop((px, py, px + photo.width, py + photo.height)))
                layer.paste(photo_rgba, (px, py))
                canvas.alpha_composite(layer)
            else:
                canvas.paste(photo, (px, py))
        else:
            marker_boxes.append(box)
    if foreground is not None:
        # Empty placeholder fills kept above the split must not hide photos.
        foreground = _clear_flat_fills(
            foreground,
            [item.get("box") for item in placements if isinstance(item, dict)],
            Image,
        )
    if foreground is not None:
        # Frames, borders, text and ornaments sit above the client photos.
        canvas.paste(foreground, (0, 0), mask=foreground)
    # Keep detected-but-unfilled slots visible for the operator.
    if isinstance(stored_slots, list) and stored_slots:
        filled = set()
        for position, item in enumerate(placements):
            if not isinstance(item, dict):
                continue
            try:
                filled.add(int(item.get("slot_index", position)))
            except (TypeError, ValueError):
                filled.add(position)
        for slot_index, slot in enumerate(stored_slots):
            if slot_index not in filled and isinstance(slot, (list, tuple)) and len(slot) == 4:
                marker_boxes.append(list(slot))
    for box in marker_boxes:
        _draw_slot_marker(canvas, box, Image)
    return canvas


def render_12x36_sheet(
    template_path: str,
    photo_placements: list[dict],
    output_path: str,
    quality: int = 95,
) -> Path:
    """Render one spread to a validated 10800x3600 @ 300 DPI JPEG."""
    Image, ImageOps = _load_pil()
    canvas = _render_spread(
        {"template_path": template_path, "placements": photo_placements}, Image, ImageOps
    )
    if getattr(canvas, "mode", "") != "RGB":
        canvas = canvas.convert("RGB")
    return _save_raster(canvas, Path(output_path), "jpeg", quality)


def export_unplaced_photos(
    project_data: dict[str, Any],
    output_dir: str | Path,
    all_photo_paths: list[str] | None = None,
) -> list[Path]:
    """Copy client photos that are not placed on any sheet into <output>/Unplaced.

    ``all_photo_paths`` is the loaded photo folder (preferred). Older projects
    may instead carry ``photo_paths`` or ``unplaced_photos`` in their JSON.
    Files are copied, never moved, so the original folder stays untouched.
    """
    from src.core.photo_manager import copy_unplaced_photos

    raw_candidates: list[str] = [str(raw) for raw in (all_photo_paths or []) if raw]
    if not raw_candidates:
        for key in ("photo_paths", "unplaced_photos"):
            value = project_data.get(key)
            if isinstance(value, (list, tuple)):
                raw_candidates.extend(str(item) for item in value if item)
    if not raw_candidates:
        return []

    candidates: list[str] = []
    seen: set[str] = set()
    for raw in raw_candidates:
        key = os.path.normcase(os.path.abspath(raw))
        if key not in seen:
            seen.add(key)
            candidates.append(raw)

    placed: list[str] = []
    for spread in project_data.get("spreads") or []:
        if not isinstance(spread, dict):
            continue
        for item in spread.get("placements") or []:
            if isinstance(item, dict):
                raw = item.get("photo_path") or item.get("path")
                if raw:
                    placed.append(str(raw))
    return copy_unplaced_photos(candidates, placed, Path(output_dir) / "Unplaced")


def export_project_sheets(
    project_data: dict[str, Any],
    output_dir: str | Path,
    progress_callback: ProgressCallback | None = None,
    quality: int = 95,
    fmt: str = "jpeg",
    client_name: str | None = None,
    all_photo_paths: list[str] | None = None,
) -> list[Path]:
    """Export every spread as JPEG/PNG/TIFF sheets or one multi-page PDF.

    Files are validated after writing and only then moved into place, so a
    returned path is always a complete 10800x3600 @ 300 DPI export. Any loaded
    photo that is not placed on a sheet is copied to <output>/Unplaced.
    """
    export_format = normalize_format(fmt)
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)

    spreads = [s for s in (project_data.get("spreads") or []) if isinstance(s, dict)]
    if not spreads:
        return []
    client = sanitize_client_name(client_name or project_data.get("name") or "album")
    Image, ImageOps = _load_pil()
    total = len(spreads)

    if export_format == "pdf":
        pages = []
        for index, spread in enumerate(spreads, start=1):
            if progress_callback:
                progress_callback(index, total, f"Rendering PDF page {index}/{total}")
            pages.append(_render_spread(spread, Image, ImageOps))
        pdf_path = output / f"{client}_album.pdf"
        if progress_callback:
            progress_callback(total, total, str(pdf_path))
        _save_pdf(pages, pdf_path)
        export_unplaced_photos(project_data, output, all_photo_paths)
        return [pdf_path]

    exported: list[Path] = []
    for index, spread in enumerate(spreads, start=1):
        out_path = output / f"{client}_sheet_{index:02d}{_FORMAT_EXTENSIONS[export_format]}"
        if progress_callback:
            progress_callback(index, total, str(out_path))
        canvas = _render_spread(spread, Image, ImageOps)
        if getattr(canvas, "mode", "") != "RGB":
            canvas = canvas.convert("RGB")
        _save_raster(canvas, out_path, export_format, quality)
        exported.append(out_path)
    export_unplaced_photos(project_data, output, all_photo_paths)
    return exported


__all__ = [
    "EXPORT_FORMATS",
    "ExportError",
    "SHEET_DPI",
    "SHEET_HEIGHT_PX",
    "SHEET_WIDTH_PX",
    "MAX_ZOOM",
    "export_project_sheets",
    "export_unplaced_photos",
    "normalize_format",
    "render_12x36_sheet",
    "sanitize_client_name",
    "srgb_profile_bytes",
    "validate_exported_file",
]

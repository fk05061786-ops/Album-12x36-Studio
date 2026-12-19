from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Callable

from src.core.photo_manager import open_photo

SHEET_WIDTH_PX = 10800   # 36 inches * 300 DPI
SHEET_HEIGHT_PX = 3600   # 12 inches * 300 DPI
MAX_ZOOM = 4.0

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[int, int, str], None]


def _load_pil():
    try:
        from PIL import Image, ImageOps
    except ImportError as exc:
        raise RuntimeError(
            "Pillow is required for export. Install it on Windows with: "
            "pip install -r requirements.txt"
        ) from exc
    return Image, ImageOps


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


def render_12x36_sheet(
    template_path: str,
    photo_placements: list[dict],
    output_path: str,
    quality: int = 95,
) -> Path:
    Image, ImageOps = _load_pil()
    canvas = Image.new("RGB", (SHEET_WIDTH_PX, SHEET_HEIGHT_PX), (255, 255, 255))

    # Template artwork is the base layer; photos go between base and foreground.
    foreground = _apply_template(canvas, template_path, Image)

    for item in photo_placements:
        photo_path = item.get("photo_path") or item.get("path")
        box = item.get("box")
        if not photo_path or not box or len(box) != 4:
            continue
        with open_photo(photo_path) as img:
            fitted = _fit_placement(
                img,
                box,
                item.get("zoom", 1.0),
                item.get("pan_x", 0.0),
                item.get("pan_y", 0.0),
                item.get("rotation", 0.0),
                Image,
                ImageOps,
            )
            if fitted is not None:
                photo, (px, py), _ = fitted
                canvas.paste(photo, (px, py))

    if foreground is not None:
        # Frames, borders, text and ornaments sit above the client photos.
        canvas.paste(foreground, (0, 0), mask=foreground)

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    q = max(70, min(100, int(quality or 95)))
    canvas.save(out, "JPEG", quality=q, dpi=(300, 300))
    return out


def export_project_sheets(
    project_data: dict[str, Any],
    output_dir: str | Path,
    progress_callback: ProgressCallback | None = None,
    quality: int = 95,
) -> list[Path]:
    """Export every spread in a project to a 300 DPI 12x36 JPG sheet."""
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)

    spreads = project_data.get("spreads", []) or []
    exported: list[Path] = []
    total = len(spreads)
    for index, spread in enumerate(spreads, start=1):
        template_path = spread.get("template_path", "") if isinstance(spread, dict) else ""
        placements = spread.get("placements", []) if isinstance(spread, dict) else []
        out_path = output / f"sheet_{index:02d}.jpg"
        if progress_callback:
            progress_callback(index, total, str(out_path))
        Image, ImageOps = _load_pil()
        canvas = Image.new("RGB", (SHEET_WIDTH_PX, SHEET_HEIGHT_PX), (255, 255, 255))
        # Template artwork is the base layer; photos go between base and foreground.
        foreground = _apply_template(canvas, template_path or "", Image)
        for item in placements:
            photo_path = item.get("photo_path") or item.get("path")
            box = item.get("box")
            if not photo_path or not box or len(box) != 4:
                continue
            with open_photo(photo_path) as img:
                fitted = _fit_placement(
                    img,
                    box,
                    item.get("zoom", 1.0),
                    item.get("pan_x", 0.0),
                    item.get("pan_y", 0.0),
                    item.get("rotation", 0.0),
                    Image,
                    ImageOps,
                )
                if fitted is not None:
                    photo, (px, py), _ = fitted
                    canvas.paste(photo, (px, py))
        if foreground is not None:
            canvas.paste(foreground, (0, 0), mask=foreground)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        q = max(70, min(100, int(quality or 95)))
        canvas.save(out_path, "JPEG", quality=q, dpi=(300, 300))
        exported.append(out_path)
    return exported


__all__ = [
    "SHEET_WIDTH_PX",
    "SHEET_HEIGHT_PX",
    "MAX_ZOOM",
    "render_12x36_sheet",
    "export_project_sheets",
]

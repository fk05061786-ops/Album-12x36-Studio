from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

SHEET_WIDTH_PX = 10800   # 36 inches * 300 DPI
SHEET_HEIGHT_PX = 3600   # 12 inches * 300 DPI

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
    if rotation:
        fitted = fitted.rotate(float(rotation), expand=True, resample=Image.Resampling.BICUBIC)
    fitted = ImageOps.fit(fitted.convert("RGB"), (w, h), method=Image.Resampling.LANCZOS)

    zoom_factor = max(1.0, float(zoom or 1.0))
    pan_x_val = max(0.0, float(pan_x or 0.0))
    pan_y_val = max(0.0, float(pan_y or 0.0))
    if zoom_factor > 1.0 or pan_x_val or pan_y_val:
        zw, zh = int(round(w * zoom_factor)), int(round(h * zoom_factor))
        fitted = ImageOps.fit(fitted, (max(w, zw), max(h, zh)), method=Image.Resampling.LANCZOS)
        # Crop a slot-sized window from the zoomed image using pan offsets.
        left = int(round(min(max(0.0, pan_x_val), max(0, fitted.width - w))))
        top = int(round(min(max(0.0, pan_y_val), max(0, fitted.height - h))))
        fitted = fitted.crop((left, top, left + w, top + h))

    return fitted, (x, y), (x, y, w, h)


def _apply_template(canvas, template_path: str | Path, Image) -> None:
    tpl_path = Path(template_path)
    if not template_path or not tpl_path.exists():
        return

    suffix = tpl_path.suffix.lower()
    if suffix == ".png":
        with Image.open(tpl_path) as tpl:
            overlay = tpl.convert("RGBA").resize(
                (canvas.width, canvas.height), Image.Resampling.LANCZOS
            )
            canvas.paste(overlay, (0, 0), mask=overlay)
        return

    if suffix == ".psd":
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
        if composite is None:
            return
        overlay = composite.convert("RGBA").resize(
            (canvas.width, canvas.height), Image.Resampling.LANCZOS
        )
        canvas.paste(overlay, (0, 0), mask=overlay)


def render_12x36_sheet(
    template_path: str,
    photo_placements: list[dict],
    output_path: str,
    quality: int = 95,
) -> Path:
    Image, ImageOps = _load_pil()
    canvas = Image.new("RGB", (SHEET_WIDTH_PX, SHEET_HEIGHT_PX), (255, 255, 255))

    # Template artwork is the base layer; photos are pasted on top of it.
    _apply_template(canvas, template_path, Image)

    for item in photo_placements:
        photo_path = item.get("photo_path") or item.get("path")
        box = item.get("box")
        if not photo_path or not box or len(box) != 4:
            continue
        with Image.open(photo_path) as img:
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
        # Template artwork is the base layer; photos are pasted on top of it.
        _apply_template(canvas, template_path or "", Image)
        for item in placements:
            photo_path = item.get("photo_path") or item.get("path")
            box = item.get("box")
            if not photo_path or not box or len(box) != 4:
                continue
            with Image.open(photo_path) as img:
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
        out_path.parent.mkdir(parents=True, exist_ok=True)
        q = max(70, min(100, int(quality or 95)))
        canvas.save(out_path, "JPEG", quality=q, dpi=(300, 300))
        exported.append(out_path)
    return exported


__all__ = [
    "SHEET_WIDTH_PX",
    "SHEET_HEIGHT_PX",
    "render_12x36_sheet",
    "export_project_sheets",
]

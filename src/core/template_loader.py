from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Any

SUPPORTED_EXTENSIONS = {".png", ".psd", ".jpg", ".jpeg"}
TARGET_RATIO = 3.0  # 36x12
RATIO_TOLERANCE = 0.12
DEFAULT_THUMB_MAX_SIZE = (540, 180)
DEFAULT_PREVIEW_MAX_SIZE = (2700, 900)


def _is_12x36(width: int | None, height: int | None) -> bool:
    if not width or not height or height <= 0:
        return False
    ratio = width / height
    return abs(ratio - TARGET_RATIO) <= RATIO_TOLERANCE


def _thumb_name(src: Path) -> str:
    stat = src.stat()
    key = f"{src.resolve()}:{stat.st_mtime_ns}:{stat.st_size}"
    return hashlib.sha1(key.encode("utf-8")).hexdigest() + ".jpg"


def _read_size(path: Path) -> tuple[int | None, int | None]:
    suffix = path.suffix.lower()
    if suffix in {".png", ".jpg", ".jpeg"}:
        from PIL import Image

        with Image.open(path) as img:
            return img.width, img.height
    if suffix == ".psd":
        from psd_tools import PSDImage

        psd = PSDImage.open(str(path))
        return int(psd.width), int(psd.height)
    return None, None


def _to_rgb(image: Any):
    """Normalize PNG/PSD modes (RGBA, CMYK, 16-bit, LAB, etc.) to RGB for JPEG."""
    from PIL import Image

    if image.mode == "RGB":
        return image

    # 16-bit modes like I;16, RGB;16 can be downscaled by Pillow when converting via point.
    if "16" in str(getattr(image, "mode", "")):
        image = image.point(lambda v: v * (255.0 / 65535.0))
        image = image.convert("L") if image.mode.startswith("I") else image.convert("RGB")

    if image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info):
        rgba = image.convert("RGBA")
        background = Image.new("RGB", rgba.size, (255, 255, 255))
        background.paste(rgba, mask=rgba.split()[-1])
        return background

    if image.mode == "CMYK":
        return image.convert("RGB")

    if image.mode != "RGB":
        return image.convert("RGB")
    return image


def _render_thumbnail(path: Path):
    from PIL import Image

    suffix = path.suffix.lower()
    if suffix == ".psd":
        from psd_tools import PSDImage

        psd = PSDImage.open(str(path))
        image = psd.composite()
        if image is None:
            try:
                image = psd.composite(force=True)
            except Exception:
                image = None
        if image is None:
            # Fallback for PSDs without a composite preview.
            image = Image.new("RGB", (max(1, int(psd.width)), max(1, int(psd.height))), (255, 255, 255))
        return image
    return Image.open(path)


def _make_thumbnail(src: Path, cache_dir: Path, max_size: tuple[int, int]) -> str | None:
    thumb_path = cache_dir / _thumb_name(src)
    if thumb_path.exists():
        return str(thumb_path)

    image = _render_thumbnail(src)
    try:
        rgb = _to_rgb(image)
        rgb.thumbnail(max_size, _resample_lanczos())
        cache_dir.mkdir(parents=True, exist_ok=True)
        rgb.save(thumb_path, "JPEG", quality=85)
    finally:
        close = getattr(image, "close", None)
        if callable(close):
            close()
    return str(thumb_path)


def _resample_lanczos():
    from PIL import Image

    return getattr(getattr(Image, "Resampling", Image), "LANCZOS")


def render_template_image(path: str | Path):
    """Return an open PIL image of the template artwork (PSD composited, PNG loaded)."""
    return _render_thumbnail(Path(path))


def template_preview(
    path: str | Path,
    cache_dir: str | Path = "cache",
    max_size: tuple[int, int] = DEFAULT_PREVIEW_MAX_SIZE,
) -> str:
    """Return a path to a displayable preview image of a template.

    PNGs are returned unchanged. PSDs are composited, downscaled and cached as PNG
    (alpha preserved) so the canvas can show the real PSD artwork instead of a blank
    or generic layout. The cache key includes the file mtime/size, so edits refresh it.
    """
    src = Path(path)
    if src.suffix.lower() != ".psd":
        return str(src)

    cache = Path(cache_dir)
    stat = src.stat()
    key = f"{src.resolve()}:{stat.st_mtime_ns}:{stat.st_size}:preview:{max_size[0]}x{max_size[1]}"
    preview_path = cache / (hashlib.sha1(key.encode("utf-8")).hexdigest() + ".png")
    if preview_path.exists():
        return str(preview_path)

    image = render_template_image(src)
    try:
        rgba = image.convert("RGBA")
        rgba.thumbnail(max_size, _resample_lanczos())
        cache.mkdir(parents=True, exist_ok=True)
        rgba.save(preview_path, "PNG")
    finally:
        close = getattr(image, "close", None)
        if callable(close):
            close()
    return str(preview_path)


def _iter_template_files(root: Path, recursive: bool) -> list[Path]:
    files: list[Path] = []
    if recursive:
        # os.walk + onerror keeps the scan alive when a subfolder is unreadable,
        # where Path.rglob would abort the whole folder with PermissionError.
        for dirpath, _dirnames, filenames in os.walk(root, onerror=lambda _exc: None):
            base = Path(dirpath)
            files.extend(base / name for name in filenames if Path(name).suffix.lower() in SUPPORTED_EXTENSIONS)
    else:
        files = [p for p in root.iterdir() if p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS]
    return sorted(files, key=lambda p: str(p.relative_to(root)).lower())


def scan_templates(
    folder: str | Path,
    cache_dir: str | Path = "cache",
    thumb_max_size: tuple[int, int] = DEFAULT_THUMB_MAX_SIZE,
    only_12x36: bool = True,
    recursive: bool = True,
) -> list[dict[str, Any]]:
    """Scan a folder for PNG/PSD templates and return template info dicts.

    Each dict contains: name, path, format, width, height, is_12x36, thumbnail, error.
    Scans recursively (case-insensitive by suffix normalization) so PSD/PNG files in
    nested folders are discovered. Thumbnails are cached as low-res JPEGs in cache_dir.
    PSDs are loaded via psd_tools.PSDImage.open() and normalized to RGB for thumbnail caching.
    """
    root = Path(folder)
    cache = Path(cache_dir)
    if not root.exists() or not root.is_dir():
        return []
    cache.mkdir(parents=True, exist_ok=True)

    templates: list[dict[str, Any]] = []
    for path in _iter_template_files(root, recursive):

        info: dict[str, Any] = {
            "name": path.stem,
            "path": str(path.resolve()),
            "format": path.suffix.lstrip(".").lower(),
            "width": None,
            "height": None,
            "is_12x36": False,
            "thumbnail": None,
            "error": None,
        }

        try:
            width, height = _read_size(path)
            info["width"] = width
            info["height"] = height
            info["is_12x36"] = _is_12x36(width, height)
        except Exception as exc:
            info["error"] = f"metadata: {exc}"

        # Never silently drop a valid-looking PSD/template on minor ratio drift.
        # Keep it when ratio is close enough, or when metadata could not be read
        # but the file extension is supported (surface the error instead).
        keep = True
        if only_12x36:
            if info["width"] and info["height"]:
                keep = info["is_12x36"] or abs((info["width"] / info["height"]) - TARGET_RATIO) <= (RATIO_TOLERANCE * 2)
            else:
                keep = True
        if not keep:
            continue

        try:
            info["thumbnail"] = _make_thumbnail(path, cache, thumb_max_size)
        except Exception as exc:
            info["error"] = f"{info['error']}; thumbnail: {exc}" if info["error"] else f"thumbnail: {exc}"

        templates.append(info)

    return templates


__all__ = ["scan_templates", "template_preview", "render_template_image", "SUPPORTED_EXTENSIONS", "TARGET_RATIO"]

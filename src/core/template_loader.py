from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

SUPPORTED_EXTENSIONS = {".png", ".psd"}
TARGET_RATIO = 3.0  # 36x12
RATIO_TOLERANCE = 0.06
DEFAULT_THUMB_MAX_SIZE = (540, 180)


def _is_12x36(width: int | None, height: int | None) -> bool:
    if not width or not height or height <= 0:
        return False
    return abs((width / height) - TARGET_RATIO) <= RATIO_TOLERANCE


def _thumb_name(src: Path) -> str:
    stat = src.stat()
    key = f"{src.resolve()}:{stat.st_mtime_ns}:{stat.st_size}"
    return hashlib.sha1(key.encode("utf-8")).hexdigest() + ".jpg"


def _read_size(path: Path) -> tuple[int | None, int | None]:
    suffix = path.suffix.lower()
    if suffix == ".png":
        from PIL import Image

        with Image.open(path) as img:
            return img.width, img.height
    if suffix == ".psd":
        from psd_tools import PSDImage  # optional dependency at runtime

        psd = PSDImage.open(path)
        return int(psd.width), int(psd.height)
    return None, None


def _render_thumbnail(path: Path):
    suffix = path.suffix.lower()
    if suffix == ".psd":
        from psd_tools import PSDImage  # optional dependency at runtime

        psd = PSDImage.open(path)
        image = psd.composite()
        if image is None:
            from PIL import Image

            # Fallback for PSDs without a composite preview.
            image = Image.new("RGB", (psd.width, psd.height), (255, 255, 255))
        return image
    from PIL import Image

    return Image.open(path)


def _make_thumbnail(src: Path, cache_dir: Path, max_size: tuple[int, int]) -> str | None:
    from PIL import Image

    thumb_path = cache_dir / _thumb_name(src)
    if thumb_path.exists():
        return str(thumb_path)

    image = _render_thumbnail(src)
    try:
        rgba = image.convert("RGBA")
        background = Image.new("RGB", rgba.size, (255, 255, 255))
        alpha = rgba.split()[-1]
        background.paste(rgba, mask=alpha)
        background.thumbnail(max_size, Image.Resampling.LANCZOS)
        cache_dir.mkdir(parents=True, exist_ok=True)
        background.save(thumb_path, "JPEG", quality=85)
    finally:
        close = getattr(image, "close", None)
        if callable(close):
            close()
    return str(thumb_path)


def scan_templates(
    folder: str | Path,
    cache_dir: str | Path = "cache",
    thumb_max_size: tuple[int, int] = DEFAULT_THUMB_MAX_SIZE,
    only_12x36: bool = True,
) -> list[dict[str, Any]]:
    """Scan a folder for PNG/PSD templates and return template info dicts.

    Each dict contains: name, path, format, width, height, is_12x36, thumbnail.
    Thumbnails are cached as low-res JPEGs in cache_dir.
    """
    root = Path(folder)
    cache = Path(cache_dir)
    if not root.exists() or not root.is_dir():
        return []

    templates: list[dict[str, Any]] = []
    for path in sorted(root.iterdir()):
        if not path.is_file():
            continue
        suffix = path.suffix.lower()
        if suffix not in SUPPORTED_EXTENSIONS:
            continue

        info: dict[str, Any] = {
            "name": path.stem,
            "path": str(path.resolve()),
            "format": suffix.lstrip("."),
            "width": None,
            "height": None,
            "is_12x36": False,
            "thumbnail": None,
        }

        try:
            width, height = _read_size(path)
            info["width"] = width
            info["height"] = height
            info["is_12x36"] = _is_12x36(width, height)
        except Exception:
            # Keep the template discoverable even if metadata read fails.
            width, height = None, None

        if only_12x36 and not info["is_12x36"]:
            continue

        try:
            info["thumbnail"] = _make_thumbnail(path, cache, thumb_max_size)
        except Exception:
            info["thumbnail"] = None

        templates.append(info)

    return templates


__all__ = ["scan_templates", "SUPPORTED_EXTENSIONS", "TARGET_RATIO"]

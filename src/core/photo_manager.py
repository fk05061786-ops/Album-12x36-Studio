from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

SUPPORTED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff"}
DEFAULT_THUMB_MAX_SIZE = (360, 360)


def _photo_id(path: Path) -> str:
    return hashlib.sha1(str(path.resolve()).encode("utf-8")).hexdigest()[:16]


def _thumb_name(src: Path) -> str:
    stat = src.stat()
    key = f"{src.resolve()}:{stat.st_mtime_ns}:{stat.st_size}"
    return hashlib.sha1(key.encode("utf-8")).hexdigest() + ".jpg"


def _orientation(width: int, height: int) -> str:
    if width > height:
        return "landscape"
    if height > width:
        return "portrait"
    return "square"


def _iter_photo_files(root: Path, recursive: bool) -> list[Path]:
    if recursive:
        candidates = (p for p in root.rglob("*") if p.is_file())
    else:
        candidates = (p for p in root.iterdir() if p.is_file())
    return sorted(
        (p for p in candidates if p.suffix.lower() in SUPPORTED_EXTENSIONS),
        key=lambda p: str(p.relative_to(root)).lower(),
    )


def open_photo(path: str | Path, convert_color: bool = True):
    """Open a photo with EXIF orientation applied (and sRGB colour by default).

    The source file is only read - never modified. Caller must close the result.
    Pass ``convert_color=False`` to keep the original embedded colour profile.
    """
    from PIL import Image, ImageOps

    img = Image.open(path)
    try:
        oriented = ImageOps.exif_transpose(img)
    except Exception:
        # Corrupt/missing EXIF should not block the photo.
        oriented = img
    if oriented is not img:
        img.close()
    if not convert_color:
        return oriented
    try:
        from src.core.color_management import convert_to_srgb

        converted = convert_to_srgb(oriented)
    except Exception:
        return oriented
    if converted is not oriented:
        oriented.close()
    return converted


def _open_oriented_image(path: Path):
    return open_photo(path)


def _make_thumbnail(src: Path, cache_dir: Path, max_size: tuple[int, int]) -> tuple[str | None, int | None, int | None]:
    from PIL import Image

    thumb_path = cache_dir / _thumb_name(src)
    image = _open_oriented_image(src)
    try:
        width, height = image.size
        if not thumb_path.exists():
            rgba = image.convert("RGBA")
            background = Image.new("RGB", rgba.size, (255, 255, 255))
            alpha = rgba.split()[-1]
            background.paste(rgba, mask=alpha)
            background.thumbnail(max_size, Image.Resampling.LANCZOS)
            cache_dir.mkdir(parents=True, exist_ok=True)
            background.save(thumb_path, "JPEG", quality=85)
        return str(thumb_path), width, height
    finally:
        close = getattr(image, "close", None)
        if callable(close):
            close()


def scan_photos(
    folder: str | Path,
    cache_dir: str | Path = "cache",
    thumb_max_size: tuple[int, int] = DEFAULT_THUMB_MAX_SIZE,
    recursive: bool = False,
) -> list[dict[str, Any]]:
    """Scan a folder for client photos and return photo info dicts.

    Each dict contains: id, name, path, width, height, orientation, thumbnail.
    Thumbnails are cached as low-res JPEGs in cache_dir. EXIF orientation is
    respected so rotated camera photos display correctly.
    """
    root = Path(folder)
    cache = Path(cache_dir)
    if not root.exists() or not root.is_dir():
        return []

    photos: list[dict[str, Any]] = []
    for path in _iter_photo_files(root, recursive):
        info: dict[str, Any] = {
            "id": _photo_id(path),
            "name": path.stem,
            "path": str(path.resolve()),
            "width": None,
            "height": None,
            "orientation": "square",
            "thumbnail": None,
        }

        try:
            thumbnail, width, height = _make_thumbnail(path, cache, thumb_max_size)
            info["thumbnail"] = thumbnail
            info["width"] = width
            info["height"] = height
            if width and height:
                info["orientation"] = _orientation(width, height)
        except Exception:
            # Unreadable/corrupt image: keep entry out of the usable list.
            continue

        photos.append(info)

    return photos


__all__ = ["scan_photos", "open_photo", "SUPPORTED_EXTENSIONS"]

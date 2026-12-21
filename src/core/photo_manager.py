from __future__ import annotations

import hashlib
import logging
import os
from pathlib import Path
from typing import Any, Callable

SUPPORTED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}
DEFAULT_THUMB_MAX_SIZE = (360, 360)

ProgressCallback = Callable[[int, int, str], None]

logger = logging.getLogger(__name__)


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


def _path_key(path: Path) -> str:
    """Normalized path key used to suppress duplicate photos."""
    resolved = str(path.resolve())
    return resolved.casefold() if os.name == "nt" else resolved


def _iter_photo_files(root: Path, recursive: bool) -> list[Path]:
    """Deterministic photo file list; unreadable folders are logged and skipped."""
    files: list[Path] = []
    if recursive:
        def _on_error(exc: OSError) -> None:
            logger.warning("Skipping unreadable photo folder: %s", exc)

        for dirpath, _dirnames, filenames in os.walk(root, onerror=_on_error):
            base = Path(dirpath)
            for name in filenames:
                candidate = base / name
                if candidate.suffix.lower() in SUPPORTED_EXTENSIONS:
                    files.append(candidate)
    else:
        try:
            candidates = list(root.iterdir())
        except OSError as exc:
            logger.warning("Cannot read photo folder %s: %s", root, exc)
            candidates = []
        files = [
            p for p in candidates if p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS
        ]

    unique: dict[str, Path] = {}
    for path in sorted(files, key=lambda p: str(p.relative_to(root)).lower()):
        unique.setdefault(_path_key(path), path)
    return list(unique.values())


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
    progress_callback: ProgressCallback | None = None,
) -> list[dict[str, Any]]:
    """Scan a folder for client photos and return photo info dicts.

    Each dict contains: id, name, path, width, height, orientation,
    relative_folder ("" for the root, "Haldi/Selects" style otherwise), thumbnail.
    Thumbnails are cached as low-res JPEGs in cache_dir. EXIF orientation and
    colour management are applied. With ``recursive=True`` nested folders are
    walked safely (unreadable directories are skipped) and duplicate paths are
    suppressed. ``progress_callback(current, total, path)`` is optional.
    """
    root = Path(folder)
    cache = Path(cache_dir)
    if not root.exists() or not root.is_dir():
        return []

    files = _iter_photo_files(root, recursive)
    total = len(files)
    photos: list[dict[str, Any]] = []
    for current, path in enumerate(files, start=1):
        if progress_callback is not None:
            progress_callback(current, total, str(path))

        try:
            relative_folder = path.parent.relative_to(root).as_posix()
        except ValueError:
            relative_folder = ""
        if relative_folder == ".":
            relative_folder = ""
        info: dict[str, Any] = {
            "id": _photo_id(path),
            "name": path.stem,
            "path": str(path.resolve()),
            "width": None,
            "height": None,
            "orientation": "square",
            "relative_folder": relative_folder,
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


def copy_unplaced_photos(
    photo_paths: list[str | Path],
    used_paths: list[str | Path] | set[str],
    dest_folder: str | Path,
) -> list[Path]:
    """Copy unused client photos into ``dest_folder`` (originals are never moved).

    Returns the destination paths. Existing files are never overwritten: a
    numbered suffix is used when a different file already has that name.
    """
    import shutil

    destination = Path(dest_folder)
    used = {_path_key(Path(path)) for path in used_paths or []}
    copied: list[Path] = []
    for raw in photo_paths or []:
        source = Path(raw)
        if not source.is_file() or _path_key(source) in used:
            continue
        destination.mkdir(parents=True, exist_ok=True)
        target = destination / source.name
        counter = 1
        while target.exists():
            try:
                same_file = target.stat().st_size == source.stat().st_size
            except OSError:
                same_file = False
            if same_file:
                break  # already copied
            target = destination / f"{source.stem}_{counter}{source.suffix}"
            counter += 1
        if not target.exists():
            shutil.copy2(source, target)
        copied.append(target)
    return copied


__all__ = ["scan_photos", "open_photo", "copy_unplaced_photos", "SUPPORTED_EXTENSIONS"]

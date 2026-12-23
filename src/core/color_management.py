"""ICC colour management helpers built on Pillow's ImageCms.

Client photos may be tagged with AdobeRGB, Display P3, ProPhoto or even a CMYK
press profile. Everything in this application works in sRGB, so images are
converted on the way in - source files are only ever read.
"""

from __future__ import annotations

import io
import logging
from functools import lru_cache
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# Description fragments that identify an sRGB profile.
SRGB_DESCRIPTION_HINTS = ("srgb", "iec61966")

__all__ = [
    "SRGB_DESCRIPTION_HINTS",
    "convert_to_srgb",
    "get_srgb_profile",
    "get_srgb_profile_bytes",
    "inspect_icc_profile",
]


def _load_imagecms():
    try:
        from PIL import ImageCms
    except ImportError:
        return None
    return ImageCms


@lru_cache(maxsize=1)
def get_srgb_profile():
    """Cached Pillow sRGB CmsProfile (None when ImageCms is unavailable)."""
    imagecms = _load_imagecms()
    if imagecms is None:
        return None
    return imagecms.createProfile("sRGB")


@lru_cache(maxsize=1)
def get_srgb_profile_bytes() -> bytes | None:
    """Cached sRGB ICC profile bytes, shared by every exporter."""
    imagecms = _load_imagecms()
    profile = get_srgb_profile()
    if imagecms is None or profile is None:
        return None
    try:
        return imagecms.ImageCmsProfile(profile).tobytes()
    except Exception:
        return None


def _coerce_image(image_or_path):
    """Return (image, should_close) for a PIL image or a file path."""
    if isinstance(image_or_path, (str, Path)):
        from PIL import Image

        return Image.open(image_or_path), True
    return image_or_path, False


def _profile_description(imagecms, profile) -> str:
    try:
        return (profile.profile.profile_description or "").strip()
    except Exception:
        return ""


def _profile_color_space(imagecms, profile) -> str:
    try:
        return (profile.profile.xcolor_space or "").strip()
    except Exception:
        return ""


def inspect_icc_profile(image_or_path) -> dict[str, Any]:
    """Lightweight ICC metadata for an image or image path."""
    image, should_close = _coerce_image(image_or_path)
    try:
        data = (getattr(image, "info", {}) or {}).get("icc_profile")
        result: dict[str, Any] = {
            "has_profile": bool(data),
            "description": "",
            "color_space": "",
            "mode": image.mode,
            "warnings": [],
        }
        if not data:
            result["warnings"].append("No embedded ICC profile; image is treated as sRGB")
            return result
        imagecms = _load_imagecms()
        if imagecms is None:
            result["warnings"].append("ImageCms unavailable; embedded ICC profile cannot be inspected")
            return result
        try:
            profile = imagecms.ImageCmsProfile(io.BytesIO(data))
            description = _profile_description(imagecms, profile)
            color_space = _profile_color_space(imagecms, profile)
            if not description and not color_space:
                raise ValueError("empty or unreadable ICC profile")
            result["description"] = description
            result["color_space"] = color_space
        except Exception as exc:
            result["warnings"].append(f"Unreadable ICC profile: {exc}")
        return result
    finally:
        if should_close:
            image.close()


def _is_srgb_profile(image, imagecms) -> bool:
    data = (getattr(image, "info", {}) or {}).get("icc_profile")
    if not data:
        return False
    try:
        profile = imagecms.ImageCmsProfile(io.BytesIO(data))
    except Exception:
        return False
    description = _profile_description(imagecms, profile).lower()
    color_space = _profile_color_space(imagecms, profile).upper()
    return color_space == "RGB" and any(hint in description for hint in SRGB_DESCRIPTION_HINTS)


def _has_alpha(image) -> bool:
    return image.mode in ("RGBA", "LA", "PA") or (
        image.mode == "P" and "transparency" in (image.info or {})
    )


def _carry_info(source, target) -> None:
    """Keep non-ICC metadata from the source image on the converted image."""
    if source is target:
        return
    for key, value in (getattr(source, "info", {}) or {}).items():
        if key in ("icc_profile", "color_warnings"):
            continue
        target.info.setdefault(key, value)


def _finalize(source, converted, warnings: list[str]):
    _carry_info(source, converted)
    srgb = get_srgb_profile_bytes()
    if srgb:
        converted.info["icc_profile"] = srgb
    else:
        converted.info.pop("icc_profile", None)
        warnings.append("sRGB ICC profile unavailable; export will be untagged")
    if warnings:
        converted.info["color_warnings"] = list(warnings)
        for warning in warnings:
            logger.warning(warning)
    return converted


def _convert_cmyk(image, icc: bytes | None, imagecms, warnings: list[str]):
    from PIL import Image, ImageChops

    if imagecms is not None and icc:
        try:
            source = imagecms.ImageCmsProfile(io.BytesIO(icc))
            return imagecms.profileToProfile(
                image, source, get_srgb_profile(), renderingIntent=0, outputMode="RGB"
            )
        except Exception as exc:
            warnings.append(f"CMYK ICC conversion failed ({exc}); used fallback")
    else:
        warnings.append("CMYK image without embedded profile converted with fallback")

    # Ink approximation: R = (255 - C) * (255 - K) / 255 (never treat CMYK as RGB).
    cyan, magenta, yellow, black = image.split()
    paper = Image.new("L", image.size, 255)
    black_inverse = ImageChops.subtract(paper, black)
    red = ImageChops.multiply(ImageChops.subtract(paper, cyan), black_inverse)
    green = ImageChops.multiply(ImageChops.subtract(paper, magenta), black_inverse)
    blue = ImageChops.multiply(ImageChops.subtract(paper, yellow), black_inverse)
    return Image.merge("RGB", (red, green, blue))


def convert_to_srgb(image, *, allow_fallback: bool = True):
    """Return an sRGB RGB/RGBA version of ``image`` (the input is not modified).

    - already-sRGB RGB/RGBA images are returned unchanged (no redundant transform)
    - non-sRGB RGB profiles (AdobeRGB, Display P3, ProPhoto, LAB...) are converted
    - CMYK uses its embedded profile, or a clearly warned ink fallback
    - untagged images are treated as sRGB
    - malformed profiles fall back safely with a warning instead of raising
    """
    imagecms = _load_imagecms()
    icc = (getattr(image, "info", {}) or {}).get("icc_profile")
    warnings: list[str] = []

    if image.mode == "CMYK":
        converted = _convert_cmyk(image, icc, imagecms, warnings)
        return _finalize(image, converted, warnings)

    # Palette images with transparency keep their alpha when normalized.
    if image.mode == "P" and "transparency" in (image.info or {}):
        image = image.convert("RGBA")
    target_mode = "RGBA" if _has_alpha(image) else "RGB"

    if icc and imagecms is not None:
        if image.mode in ("RGB", "RGBA") and _is_srgb_profile(image, imagecms):
            # Already sRGB: only normalize the mode, never re-transform.
            converted = image if image.mode == target_mode else image.convert(target_mode)
            return _finalize(image, converted, warnings)
        try:
            source = imagecms.ImageCmsProfile(io.BytesIO(icc))
            if _has_alpha(image):
                alpha = image.getchannel("A")
                rgb = image.convert("RGB")
                converted = imagecms.profileToProfile(
                    rgb, source, get_srgb_profile(), renderingIntent=0, outputMode="RGB"
                )
                converted.putalpha(alpha)
            else:
                converted = imagecms.profileToProfile(
                    image, source, get_srgb_profile(), renderingIntent=0, outputMode="RGB"
                )
            return _finalize(image, converted, warnings)
        except Exception as exc:
            warnings.append(f"ICC conversion failed ({exc}); image treated as sRGB")
    elif icc and imagecms is None:
        warnings.append("ImageCms unavailable; embedded ICC profile ignored")

    if not allow_fallback and icc:
        raise ValueError("ICC conversion failed and allow_fallback is False")

    converted = image if image.mode == target_mode else image.convert(target_mode)
    return _finalize(image, converted, warnings)

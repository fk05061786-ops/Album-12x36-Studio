"""Photo enhancement: brightness, contrast, saturation, sharpness adjustments.

PySide6-free core logic. Pillow (PIL.ImageEnhance) is imported lazily; when it
is unavailable the enhancement functions return the input unchanged so the rest
of the pipeline keeps working without the optional dependency.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

MIN_FACTOR = 0.0
MAX_FACTOR = 4.0
DEFAULT_FACTOR = 1.0


class EnhanceMode(str, Enum):
    NONE = "none"
    CUSTOM = "custom"
    AUTO = "auto"
    VIVID = "vivid"
    PORTRAIT = "portrait"
    LANDSCAPE = "landscape"
    BLACK_AND_WHITE = "black_and_white"
    SEPIA = "sepia"


PRESETS: dict[EnhanceMode, dict[str, float]] = {
    EnhanceMode.NONE: {"brightness": 1.0, "contrast": 1.0, "saturation": 1.0, "sharpness": 1.0},
    EnhanceMode.AUTO: {"brightness": 1.05, "contrast": 1.10, "saturation": 1.05, "sharpness": 1.10},
    EnhanceMode.VIVID: {"brightness": 1.00, "contrast": 1.25, "saturation": 1.40, "sharpness": 1.15},
    EnhanceMode.PORTRAIT: {"brightness": 1.05, "contrast": 1.05, "saturation": 0.95, "sharpness": 1.05},
    EnhanceMode.LANDSCAPE: {"brightness": 1.00, "contrast": 1.15, "saturation": 1.25, "sharpness": 1.20},
    EnhanceMode.BLACK_AND_WHITE: {"brightness": 1.00, "contrast": 1.10, "saturation": 0.00, "sharpness": 1.10},
    EnhanceMode.SEPIA: {"brightness": 1.05, "contrast": 1.05, "saturation": 0.50, "sharpness": 1.00},
}

__all__ = [
    "MIN_FACTOR",
    "MAX_FACTOR",
    "DEFAULT_FACTOR",
    "EnhanceMode",
    "PRESETS",
    "Enhancement",
    "apply_enhancement",
    "enhance_photo",
    "clamp_factor",
]


def clamp_factor(value: float) -> float:
    """Clamp an enhancement factor into the valid range."""
    return max(MIN_FACTOR, min(MAX_FACTOR, float(value)))


@dataclass
class Enhancement:
    """Enhancement state for a photo; stored in placements.

    ``mode`` selects a preset; when ``CUSTOM`` the per-factor values are used
    directly. All factors default to 1.0 (no change).
    """

    mode: str = EnhanceMode.NONE
    brightness: float = DEFAULT_FACTOR
    contrast: float = DEFAULT_FACTOR
    saturation: float = DEFAULT_FACTOR
    sharpness: float = DEFAULT_FACTOR

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "brightness": self.brightness,
            "contrast": self.contrast,
            "saturation": self.saturation,
            "sharpness": self.sharpness,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "Enhancement":
        data = dict(data or {})
        raw_mode = data.get("mode", EnhanceMode.NONE)
        mode = raw_mode.value if hasattr(raw_mode, "value") else str(raw_mode)
        return cls(
            mode=mode,
            brightness=clamp_factor(data.get("brightness", DEFAULT_FACTOR)),
            contrast=clamp_factor(data.get("contrast", DEFAULT_FACTOR)),
            saturation=clamp_factor(data.get("saturation", DEFAULT_FACTOR)),
            sharpness=clamp_factor(data.get("sharpness", DEFAULT_FACTOR)),
        )


def _load_enhance():
    """Lazy-load PIL.ImageEnhance; None when Pillow is not installed."""
    try:
        from PIL import ImageEnhance

        return ImageEnhance
    except ImportError:
        return None


def _preset_factors(mode: str, enhancement: Enhancement) -> dict[str, float]:
    try:
        enum_mode = EnhanceMode(mode)
    except ValueError:
        enum_mode = EnhanceMode.CUSTOM
    if enum_mode in PRESETS and enum_mode not in (EnhanceMode.NONE, EnhanceMode.CUSTOM):
        return dict(PRESETS[enum_mode])
    return {
        "brightness": enhancement.brightness,
        "contrast": enhancement.contrast,
        "saturation": enhancement.saturation,
        "sharpness": enhancement.sharpness,
    }


def apply_enhancement(image: Any, enhancement: Enhancement | dict[str, Any] | None = None) -> Any:
    """Apply brightness/contrast/saturation/sharpness to a PIL image.

    Returns the (possibly new) PIL image. When Pillow is unavailable, the mode
    is NONE, or every factor is 1.0, the input image is returned unchanged.
    """
    if enhancement is None:
        return image
    if isinstance(enhancement, dict):
        enhancement = Enhancement.from_dict(enhancement)

    if enhancement.mode == EnhanceMode.NONE and all(
        getattr(enhancement, attr) == DEFAULT_FACTOR
        for attr in ("brightness", "contrast", "saturation", "sharpness")
    ):
        return image

    ImageEnhance = _load_enhance()
    if ImageEnhance is None:
        return image

    try:
        img = image.convert("RGB")
        factors = _preset_factors(enhancement.mode, enhancement)
        changed = False
        for attr in ("brightness", "contrast", "saturation", "sharpness"):
            factor = clamp_factor(factors.get(attr, DEFAULT_FACTOR))
            if factor != DEFAULT_FACTOR:
                enhancer = getattr(ImageEnhance, attr.capitalize())(img)
                img = enhancer.enhance(factor)
                changed = True
        return img if changed else image
    except Exception:
        return image


def enhance_photo(
    path: str | Path, enhancement: Enhancement | dict[str, Any] | None = None
) -> Any | None:
    """Open a photo (EXIF-oriented), apply enhancement, return the PIL image.

    The caller must close the returned image. Returns None when the file cannot
    be read or Pillow is unavailable.
    """
    from src.core.photo_manager import open_photo

    try:
        with open_photo(path) as img:
            result = apply_enhancement(img, enhancement)
            if result is not img:
                result = result.copy()
            return result
    except Exception:
        return None

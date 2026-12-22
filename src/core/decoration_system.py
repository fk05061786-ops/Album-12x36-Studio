"""Decoration system: stickers, frames, text overlays, and masks for 12x36 sheets.

PySide6-free core logic. Defines decoration types, placements, validation, and a
small builtin decoration library. All data is serializable to project JSON.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any

SHEET_WIDTH_PX = 10800
SHEET_HEIGHT_PX = 3600
MIN_DECORATION_PX = 20
MIN_OPACITY = 0.0
MAX_OPACITY = 1.0
DEFAULT_OPACITY = 1.0
DEFAULT_SCALE = 1.0


class DecorationType(str, Enum):
    STICKER = "sticker"
    FRAME = "frame"
    TEXT = "text"
    MASK = "mask"


@dataclass
class Decoration:
    """One decoration instance placed on a sheet.

    ``asset_path`` points to a sticker/frame image file, or holds the text
    content for ``TEXT`` decorations. ``box`` is in 12x36 sheet pixels.
    """

    decoration_type: str = DecorationType.STICKER
    asset_path: str = ""
    box: list[int] = field(default_factory=lambda: [0, 0, 200, 200])
    rotation: float = 0.0
    opacity: float = DEFAULT_OPACITY
    scale: float = DEFAULT_SCALE
    z_order: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "decoration_type": self.decoration_type,
            "asset_path": self.asset_path,
            "box": list(self.box),
            "rotation": float(self.rotation),
            "opacity": float(self.opacity),
            "scale": float(self.scale),
            "z_order": int(self.z_order),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "Decoration":
        data = dict(data or {})
        raw_type = data.get("decoration_type", DecorationType.STICKER)
        dec_type = raw_type.value if hasattr(raw_type, "value") else str(raw_type)
        return cls(
            decoration_type=dec_type,
            asset_path=str(data.get("asset_path", "")),
            box=[int(v) for v in (data.get("box") or [0, 0, 200, 200])[:4]],
            rotation=float(data.get("rotation", 0.0) or 0.0),
            opacity=clamp_opacity(data.get("opacity", DEFAULT_OPACITY)),
            scale=clamp_scale(data.get("scale", DEFAULT_SCALE)),
            z_order=int(data.get("z_order", 0) or 0),
        )


def clamp_opacity(value: float) -> float:
    return max(MIN_OPACITY, min(MAX_OPACITY, float(value)))


def clamp_scale(value: float) -> float:
    return max(0.01, float(value))


def validate_decoration_box(box: list[int]) -> list[int] | None:
    """Clamp a decoration box into the 12x36 sheet; None when too small."""
    x, y, w, h = (int(round(float(v))) for v in box[:4])
    w = max(MIN_DECORATION_PX, min(w, SHEET_WIDTH_PX))
    h = max(MIN_DECORATION_PX, min(h, SHEET_HEIGHT_PX))
    x = max(0, min(x, SHEET_WIDTH_PX - w))
    y = max(0, min(y, SHEET_HEIGHT_PX - h))
    if w < MIN_DECORATION_PX or h < MIN_DECORATION_PX:
        return None
    return [x, y, w, h]


class DecorationLibrary:
    """Builtin decoration library: name -> Decoration template."""

    def __init__(self) -> None:
        self._decorations: dict[str, Decoration] = {}

    def add(self, name: str, decoration: Decoration) -> None:
        self._decorations[str(name)] = decoration

    def get(self, name: str) -> Decoration | None:
        return self._decorations.get(str(name))

    def list_names(self) -> list[str]:
        return sorted(self._decorations)

    def __contains__(self, name: str) -> bool:
        return str(name) in self._decorations


def builtin_library() -> DecorationLibrary:
    """Return a library with a small set of builtin decoration templates."""
    lib = DecorationLibrary()
    lib.add(
        "gold_frame",
        Decoration(
            decoration_type=DecorationType.FRAME,
            asset_path="assets/frames/gold_frame.png",
            box=[0, 0, 10800, 3600],
            opacity=0.9,
            z_order=100,
        ),
    )
    lib.add(
        "wreath_sticker",
        Decoration(
            decoration_type=DecorationType.STICKER,
            asset_path="assets/stickers/wreath.png",
            box=[0, 0, 600, 600],
            opacity=1.0,
            z_order=50,
        ),
    )
    lib.add(
        "date_text",
        Decoration(
            decoration_type=DecorationType.TEXT,
            asset_path="DD/MM/YYYY",
            box=[0, 0, 400, 120],
            opacity=1.0,
            z_order=200,
        ),
    )
    lib.add(
        "vignette_mask",
        Decoration(
            decoration_type=DecorationType.MASK,
            asset_path="assets/masks/vignette.png",
            box=[0, 0, 10800, 3600],
            opacity=0.4,
            z_order=300,
        ),
    )
    return lib


__all__ = [
    "SHEET_WIDTH_PX",
    "SHEET_HEIGHT_PX",
    "MIN_DECORATION_PX",
    "MIN_OPACITY",
    "MAX_OPACITY",
    "DEFAULT_OPACITY",
    "DEFAULT_SCALE",
    "DecorationType",
    "Decoration",
    "clamp_opacity",
    "clamp_scale",
    "validate_decoration_box",
    "DecorationLibrary",
    "builtin_library",
]

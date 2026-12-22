"""Export presets and validation for 12x36 print outputs.

PySide6-free core logic. Keeps print/export constraints explicit and testable.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

SHEET_WIDTH_PX = 10800
SHEET_HEIGHT_PX = 3600
DEFAULT_DPI = 300
DEFAULT_JPEG_QUALITY = 95


@dataclass(frozen=True)
class ExportPreset:
    name: str
    width_px: int = SHEET_WIDTH_PX
    height_px: int = SHEET_HEIGHT_PX
    dpi: int = DEFAULT_DPI
    quality: int = DEFAULT_JPEG_QUALITY
    color_mode: str = "RGB"
    format: str = "JPEG"

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "width_px": self.width_px,
            "height_px": self.height_px,
            "dpi": self.dpi,
            "quality": self.quality,
            "color_mode": self.color_mode,
            "format": self.format,
        }


PRESETS = {
    "print_300": ExportPreset(name="print_300", dpi=300, quality=95),
    "proof_150": ExportPreset(name="proof_150", dpi=150, quality=90),
    "web_preview": ExportPreset(name="web_preview", dpi=96, quality=85),
}


def get_preset(name: str | None) -> ExportPreset:
    return PRESETS.get(str(name or "print_300"), PRESETS["print_300"])


def validate_export_settings(
    width_px: int = SHEET_WIDTH_PX,
    height_px: int = SHEET_HEIGHT_PX,
    dpi: int = DEFAULT_DPI,
    quality: int = DEFAULT_JPEG_QUALITY,
) -> dict[str, Any]:
    errors = []
    if int(width_px) != SHEET_WIDTH_PX or int(height_px) != SHEET_HEIGHT_PX:
        errors.append(f"size must be {SHEET_WIDTH_PX}x{SHEET_HEIGHT_PX}px")
    if int(dpi) <= 0:
        errors.append("dpi must be > 0")
    if not (1 <= int(quality) <= 100):
        errors.append("quality must be 1..100")
    return {"ok": not errors, "errors": errors}


def output_path_for_sheet(output_dir: str | Path, index: int, ext: str = ".jpg") -> Path:
    out = Path(output_dir)
    suffix = ext if ext.startswith(".") else f".{ext}"
    return out / f"sheet_{int(index):02d}{suffix}"


def plan_export(project_data: dict[str, Any], output_dir: str | Path, preset_name: str = "print_300") -> dict[str, Any]:
    preset = get_preset(preset_name)
    spreads = project_data.get("spreads", []) if isinstance(project_data, dict) else []
    if not isinstance(spreads, list):
        spreads = []
    files = [str(output_path_for_sheet(output_dir, i + 1, ".jpg")) for i in range(len(spreads))]
    validation = validate_export_settings(preset.width_px, preset.height_px, preset.dpi, preset.quality)
    return {
        "preset": preset.to_dict(),
        "count": len(files),
        "files": files,
        "validation": validation,
    }


__all__ = [
    "SHEET_WIDTH_PX",
    "SHEET_HEIGHT_PX",
    "DEFAULT_DPI",
    "DEFAULT_JPEG_QUALITY",
    "ExportPreset",
    "PRESETS",
    "get_preset",
    "validate_export_settings",
    "output_path_for_sheet",
    "plan_export",
]

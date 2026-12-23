from __future__ import annotations

import json
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
SHEET_SIZE = "12x36"
PIXEL_SIZE = "10800x3600"
DPI = "300 dpi"

DEFAULT_PROJECT_NAME = "Untitled Album"


def create_new_project(name: str = DEFAULT_PROJECT_NAME, spread_count: int = 1) -> dict[str, Any]:
    """Return a fresh versioned project dict with empty 12x36 spreads."""
    if spread_count < 1:
        spread_count = 1
    return {
        "version": SCHEMA_VERSION,
        "name": name or DEFAULT_PROJECT_NAME,
        "sheet_size": {
            "label": SHEET_SIZE,
            "pixels": PIXEL_SIZE,
            "dpi": DPI,
            "width_px": 10800,
            "height_px": 3600,
        },
        "spreads": [
            {"template_path": "", "placements": []} for _ in range(spread_count)
        ],
    }


def save_project(project_data: dict[str, Any], output_path: str | Path) -> Path:
    """Save project data to a local JSON file atomically."""
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    from src.utils.fs_ops import atomic_write_text

    atomic_write_text(path, json.dumps(project_data, ensure_ascii=False, indent=2))
    return path


def load_project(input_path: str | Path) -> dict[str, Any]:
    """Load a saved project JSON file."""
    path = Path(input_path)
    with path.open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise ValueError("Project file must contain a JSON object")
    return data


def _collect_paths(project_data: dict[str, Any]) -> list[str]:
    paths: list[str] = []
    for spread in project_data.get("spreads", []) or []:
        if not isinstance(spread, dict):
            continue
        template = spread.get("template_path")
        if isinstance(template, str) and template:
            paths.append(template)
        for placement in spread.get("placements", []) or []:
            if not isinstance(placement, dict):
                continue
            photo_path = placement.get("photo_path")
            if isinstance(photo_path, str) and photo_path:
                paths.append(photo_path)
    return paths


def normalize_slot_layout(slots: Any) -> list[list[int]]:
    """Backward-compatible [x, y, w, h] slot list; malformed entries are dropped."""
    layout: list[list[int]] = []
    for box in slots or []:
        if not isinstance(box, (list, tuple)) or len(box) < 4:
            continue
        try:
            x, y, w, h = (int(round(float(value))) for value in box[:4])
        except (TypeError, ValueError):
            continue
        if w <= 0 or h <= 0:
            continue
        layout.append([x, y, w, h])
    return layout


def get_spread_slots(spread: Any) -> list[list[int]]:
    """Persisted manual slot layout for a spread ([] for older project files)."""
    if not isinstance(spread, dict):
        return []
    return normalize_slot_layout(spread.get("slots"))


def set_spread_slots(spread: Any, slots: Any) -> None:
    """Store a spread's slot layout, removing the key when there is nothing to keep."""
    if not isinstance(spread, dict):
        return
    layout = normalize_slot_layout(slots)
    if layout:
        spread["slots"] = layout
    else:
        spread.pop("slots", None)


def validate_missing_paths(project_data: dict[str, Any]) -> list[str]:
    """Return project template/photo paths that no longer exist on disk."""
    missing: list[str] = []
    seen: set[str] = set()
    for raw in _collect_paths(project_data):
        path = Path(raw)
        if path.is_file() or raw in seen:
            continue
        seen.add(raw)
        missing.append(raw)
    return missing


__all__ = [
    "SCHEMA_VERSION",
    "SHEET_SIZE",
    "PIXEL_SIZE",
    "DPI",
    "create_new_project",
    "get_spread_slots",
    "normalize_slot_layout",
    "save_project",
    "set_spread_slots",
    "load_project",
    "validate_missing_paths",
]

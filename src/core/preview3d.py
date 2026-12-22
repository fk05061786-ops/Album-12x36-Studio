"""3D album preview data/logic (PySide6-free).

Provides deterministic page-turn geometry and exportable preview-frame data for
future Qt/OpenGL/WebView renderers. No GUI dependency.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

SHEET_RATIO = 3.0  # 12x36 spread ratio


def clamp01(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


@dataclass(frozen=True)
class PageTurnState:
    spread_index: int
    progress: float  # 0..1
    angle_deg: float
    direction: str  # 'next' | 'prev' | 'idle'

    def to_dict(self) -> dict[str, Any]:
        return {
            "spread_index": self.spread_index,
            "progress": self.progress,
            "angle_deg": self.angle_deg,
            "direction": self.direction,
        }


def compute_page_turn(spread_index: int, total_spreads: int, progress: float, direction: str = "next") -> PageTurnState:
    total = max(0, int(total_spreads))
    idx = 0 if total == 0 else max(0, min(int(spread_index), total - 1))
    p = clamp01(progress)
    dir_norm = "prev" if direction == "prev" else ("next" if direction == "next" else "idle")
    if dir_norm == "idle" or total <= 1:
        angle = 0.0
        dir_norm = "idle"
    else:
        sign = -1.0 if dir_norm == "next" else 1.0
        angle = sign * 180.0 * p
    return PageTurnState(spread_index=idx, progress=p, angle_deg=angle, direction=dir_norm)


def spread_frame(spread: dict[str, Any], width: int = 1200, height: int = 400) -> dict[str, Any]:
    """Return a normalized frame description for a renderer."""
    w = max(1, int(width))
    h = max(1, int(height))
    # Fit ratio into requested box.
    target_h = int(round(w / SHEET_RATIO))
    if target_h <= h:
        draw_w, draw_h = w, target_h
        x, y = 0, (h - target_h) // 2
    else:
        draw_w = int(round(h * SHEET_RATIO))
        draw_h = h
        x, y = (w - draw_w) // 2, 0
    placements = spread.get("placements") if isinstance(spread, dict) else []
    if not isinstance(placements, list):
        placements = []
    return {
        "template_path": str((spread or {}).get("template_path") or ""),
        "viewport": {"width": w, "height": h},
        "sheet_rect": {"x": x, "y": y, "width": draw_w, "height": draw_h},
        "placement_count": len(placements),
    }


def preview_sequence(project: dict[str, Any], width: int = 1200, height: int = 400) -> list[dict[str, Any]]:
    spreads = project.get("spreads") if isinstance(project, dict) else []
    if not isinstance(spreads, list):
        spreads = []
    frames = []
    for i, spread in enumerate(spreads):
        frame = spread_frame(spread if isinstance(spread, dict) else {}, width=width, height=height)
        frame["index"] = i
        frames.append(frame)
    return frames


__all__ = [
    "SHEET_RATIO",
    "PageTurnState",
    "clamp01",
    "compute_page_turn",
    "spread_frame",
    "preview_sequence",
]

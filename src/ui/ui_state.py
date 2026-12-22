"""Pure UI state helpers (no PySide6).

Keeps selection/navigation logic testable in Termux/headless mode.
"""

from __future__ import annotations

from typing import Any


def clamp_index(index: int, total: int) -> int:
    if total <= 0:
        return 0
    return max(0, min(int(index), total - 1))


def next_index(index: int, total: int) -> int:
    if total <= 0:
        return 0
    return min(total - 1, int(index) + 1)


def prev_index(index: int, total: int) -> int:
    if total <= 0:
        return 0
    return max(0, int(index) - 1)


def visible_page_window(total: int, current: int, radius: int = 2) -> list[int]:
    """Return a small window of spread indexes around current (for strip/pager)."""
    if total <= 0:
        return []
    cur = clamp_index(current, total)
    r = max(0, int(radius))
    start = max(0, cur - r)
    end = min(total - 1, cur + r)
    return list(range(start, end + 1))


def summarize_selection(spread: dict[str, Any] | None, slot_index: int | None = None) -> dict[str, Any]:
    spread = dict(spread or {})
    placements = spread.get("placements") if isinstance(spread.get("placements"), list) else []
    selected = None
    if slot_index is not None and 0 <= int(slot_index) < len(placements):
        selected = dict(placements[int(slot_index)])
    return {
        "template_path": str(spread.get("template_path") or ""),
        "placement_count": len(placements),
        "selected_slot": None if slot_index is None else int(slot_index),
        "selected_photo": (selected or {}).get("photo_path"),
    }


__all__ = ["clamp_index", "next_index", "prev_index", "visible_page_window", "summarize_selection"]

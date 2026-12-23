"""QUndoCommand classes for the application-wide undo stack.

Commands store small JSON-friendly snapshots (placement dicts, slot boxes,
sheet dicts) - never QPixmap or PIL images - so the stack stays light.
"""

from __future__ import annotations

import json
import time
from typing import Any

from PySide6.QtGui import QUndoCommand

# Consecutive adjustments within this window are merged into one undo step.
MERGE_WINDOW_SECONDS = 1.5

__all__ = [
    "InsertSheetCommand",
    "MoveSheetCommand",
    "PlacementCommand",
    "RemoveSheetCommand",
    "ReplaceSpreadsCommand",
    "SlotLayoutCommand",
    "SlotOverrideCommand",
]


def _copy(data: Any) -> Any:
    return json.loads(json.dumps(data)) if data is not None else None


def _placement_key(placement: dict | None) -> str | None:
    if not placement:
        return None
    return json.dumps(placement, sort_keys=True, default=str)


def _single_slot_change(before: list[list[int]], after: list[list[int]]) -> bool:
    if len(before) != len(after) or not before:
        return False
    return sum(1 for old, new in zip(before, after) if old != new) == 1


class WindowCommand(QUndoCommand):
    """Base command that refreshes the window after each apply."""

    def __init__(self, window, text: str):
        super().__init__(text)
        self._window = window

    def _refresh(self, spread_index: int, keep_slot: int | None = None) -> None:
        self._window._refresh_after_command(spread_index, keep_slot=keep_slot)


class PlacementCommand(WindowCommand):
    """Place / replace / clear / adjust a photo in one slot."""

    MERGE_ID = 1002

    def __init__(
        self,
        window,
        spread_index: int,
        slot_index: int,
        before: dict | None,
        after: dict | None,
        text: str,
        mergeable: bool = False,
    ):
        super().__init__(window, text)
        self._spread_index = int(spread_index)
        self._slot_index = int(slot_index)
        self._before = _copy(before)
        self._after = _copy(after)
        self._mergeable = bool(mergeable)
        self._timestamp = time.monotonic()
        self._first = True

    def id(self) -> int:
        return self.MERGE_ID if self._mergeable else -1

    def mergeWith(self, other: QUndoCommand) -> bool:
        if not self._mergeable or not isinstance(other, PlacementCommand):
            return False
        if other._spread_index != self._spread_index or other._slot_index != self._slot_index:
            return False
        if other._timestamp - self._timestamp > MERGE_WINDOW_SECONDS:
            return False
        if _placement_key(self._after) != _placement_key(other._before):
            return False
        self._after = other._after
        self._timestamp = other._timestamp
        return True

    def _apply(self, placement: dict | None) -> None:
        self._window._apply_placement_state(self._spread_index, self._slot_index, placement)
        if 0 <= self._slot_index < self._window.canvas.slot_count():
            self._window.selected_slot = self._slot_index
            self._window.canvas.select_slot(self._slot_index)
        self._window._sync_inspector()

    def redo(self) -> None:
        if self._first:
            self._first = False
            return
        self._apply(self._after)

    def undo(self) -> None:
        self._apply(self._before)


class SlotLayoutCommand(WindowCommand):
    """Add / delete / move / resize of the manual slot layout."""

    MERGE_ID = 1001

    def __init__(
        self,
        window,
        spread_index: int,
        before: list[list[int]],
        after: list[list[int]],
        text: str = "Edit slot layout",
        mergeable: bool = True,
    ):
        super().__init__(window, text)
        self._spread_index = int(spread_index)
        self._before = [list(box) for box in before]
        self._after = [list(box) for box in after]
        self._mergeable = bool(mergeable) and _single_slot_change(self._before, self._after)
        self._timestamp = time.monotonic()
        self._first = True

    def id(self) -> int:
        return self.MERGE_ID if self._mergeable else -1

    def mergeWith(self, other: QUndoCommand) -> bool:
        if not self._mergeable or not isinstance(other, SlotLayoutCommand):
            return False
        if other._spread_index != self._spread_index:
            return False
        if other._timestamp - self._timestamp > MERGE_WINDOW_SECONDS:
            return False
        if self._after != other._before:
            return False
        self._after = other._after
        self._timestamp = other._timestamp
        return True

    def redo(self) -> None:
        if self._first:
            self._first = False
            return
        self._window._apply_slot_layout_state(self._spread_index, self._after)

    def undo(self) -> None:
        self._window._apply_slot_layout_state(self._spread_index, self._before)


class SlotOverrideCommand(WindowCommand):
    """Save or reset a template's JSON slot override (with its placements)."""

    def __init__(
        self,
        window,
        template_path: str,
        before_override: list[list[int]] | None,
        after_override: list[list[int]] | None,
        before_placements: list[dict],
        after_placements: list[dict],
        text: str,
        before_slots: list[list[int]] | None = None,
        after_slots: list[list[int]] | None = None,
    ):
        super().__init__(window, text)
        self._template_path = str(template_path)
        self._before_override = _copy(before_override)
        self._after_override = _copy(after_override)
        self._before_placements = _copy(before_placements) or []
        self._after_placements = _copy(after_placements) or []
        self._before_slots = _copy(before_slots)
        self._after_slots = _copy(after_slots)
        self._spread_index = int(window.current_spread)

    def _apply(
        self,
        override: list[list[int]] | None,
        placements: list[dict],
        slots: list[list[int]] | None,
    ) -> None:
        from src.core.slot_overrides import delete_slot_override, save_slot_override

        if override is None:
            delete_slot_override(self._template_path)
        else:
            save_slot_override(self._template_path, override)
        spreads = self._window.project.get("spreads") or []
        if 0 <= self._spread_index < len(spreads):
            spreads[self._spread_index]["placements"] = _copy(placements) or []
            if slots is not None:
                from src.utils.project_io import set_spread_slots

                set_spread_slots(spreads[self._spread_index], slots)
        self._refresh(self._spread_index)

    def redo(self) -> None:
        self._apply(self._after_override, self._after_placements, self._after_slots)

    def undo(self) -> None:
        self._apply(self._before_override, self._before_placements, self._before_slots)


class InsertSheetCommand(WindowCommand):
    def __init__(self, window, index: int, spread: dict, text: str = "Add sheet"):
        super().__init__(window, text)
        self._index = int(index)
        self._spread = _copy(spread) or {"template_path": "", "placements": []}

    def redo(self) -> None:
        spreads = self._window.project.setdefault("spreads", [])
        index = max(0, min(self._index, len(spreads)))
        spreads.insert(index, _copy(self._spread))
        self._refresh(index)

    def undo(self) -> None:
        spreads = self._window.project.get("spreads") or []
        if 0 <= self._index < len(spreads):
            del spreads[self._index]
        self._refresh(max(0, self._index - 1))


class RemoveSheetCommand(WindowCommand):
    def __init__(self, window, index: int, text: str = "Delete sheet"):
        super().__init__(window, text)
        self._index = int(index)
        spreads = window.project.get("spreads") or []
        self._spread = _copy(spreads[index]) if 0 <= index < len(spreads) else None

    def redo(self) -> None:
        spreads = self._window.project.get("spreads") or []
        if 0 <= self._index < len(spreads):
            del spreads[self._index]
        self._refresh(max(0, self._index - 1))

    def undo(self) -> None:
        if self._spread is None:
            return
        spreads = self._window.project.setdefault("spreads", [])
        index = max(0, min(self._index, len(spreads)))
        spreads.insert(index, _copy(self._spread))
        self._refresh(index)


class MoveSheetCommand(WindowCommand):
    def __init__(self, window, from_index: int, to_index: int, text: str = "Move sheet"):
        super().__init__(window, text)
        self._from = int(from_index)
        self._to = int(to_index)

    def _move(self, source: int, target: int) -> None:
        spreads = self._window.project.get("spreads") or []
        if not 0 <= source < len(spreads) or not 0 <= target < len(spreads):
            return
        spreads.insert(target, spreads.pop(source))
        self._refresh(target)

    def redo(self) -> None:
        self._move(self._from, self._to)

    def undo(self) -> None:
        self._move(self._to, self._from)


class ReplaceSpreadsCommand(WindowCommand):
    """Auto-Build and other bulk replacements of the whole spread list."""

    def __init__(self, window, before: list[dict], after: list[dict], text: str = "Replace spreads"):
        super().__init__(window, text)
        self._before = _copy(before) or []
        self._after = _copy(after) or []

    def _apply(self, spreads: list[dict]) -> None:
        self._window.project["spreads"] = _copy(spreads) or []
        self._refresh(0)

    def redo(self) -> None:
        self._apply(self._after)

    def undo(self) -> None:
        self._apply(self._before)

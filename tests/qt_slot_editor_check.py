"""Offscreen Qt check for the manual slot editor.

Run with:
    QT_QPA_PLATFORM=offscreen python tests/qt_slot_editor_check.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

app = QApplication([])

from src.core import slot_overrides  # noqa: E402
from src.ui.canvas_view import CanvasView  # noqa: E402
from src.ui.main_window import MainWindow  # noqa: E402


def check_canvas_editor() -> None:
    view = CanvasView()
    view.resize(1400, 520)
    view.show()
    changed: list[list[list[int]]] = []
    view.slots_changed.connect(lambda boxes: changed.append([list(b) for b in boxes]))

    view.set_slots([[100, 100, 1000, 800], [2000, 200, 1200, 900]])
    assert view.slot_count() == 2
    view.set_slot_edit_mode(True)
    assert view.slot_edit_mode()
    view.fit_canvas()
    app.processEvents()

    # Select by clicking the slot body.
    center = view.mapFromScene(view._slots[1].rect().center())
    QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=center)
    assert view.selected_slot() == 1, view.selected_slot()

    # Add a slot.
    index = view.add_slot()
    assert index == 2 and view.slot_count() == 3
    assert changed and len(changed[-1]) == 3

    # Move the selected slot with a real mouse drag.
    before = view.slot_box(2)
    start = view.mapFromScene(view._slots[2].rect().center())
    QTest.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseMove(view.viewport(), QPoint(start.x() + 30, start.y() + 15))
    QTest.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(start.x() + 30, start.y() + 15))
    after = view.slot_box(2)
    assert after != before, (before, after)

    # Resize using the bottom-right handle.
    view.select_slot(2)
    before = view.slot_box(2)
    handle = view._slots[2].handle_rects()["br"].center()
    start = view.mapFromScene(handle)
    QTest.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseMove(view.viewport(), QPoint(start.x() + 25, start.y() + 25))
    QTest.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(start.x() + 25, start.y() + 25))
    resized = view.slot_box(2)
    assert resized[2] > before[2] and resized[3] > before[3], (before, resized)

    # Numeric editing + clamping.
    view.set_slot_box(0, [10700, 3500, 5000, 5000])
    box = view.slot_box(0)
    assert box[0] + box[2] <= 10800 and box[1] + box[3] <= 3600, box

    # Undo / redo.
    view.undo_slot_edit()
    assert view.slot_box(0) == [100, 100, 1000, 800], view.slot_box(0)
    view.redo_slot_edit()
    assert view.slot_box(0) == box

    # Delete the selected slot.
    count = view.slot_count()
    view.select_slot(1)
    view.delete_slot()
    assert view.slot_count() == count - 1

    # Leaving edit mode restores the normal drag mode.
    view.set_slot_edit_mode(False)
    assert not view.slot_edit_mode()
    view.close()


def check_main_window_workflow() -> None:
    import src.ui.main_window as main_window_module

    # Never touch the operator's real preferences or override folder in a test.
    main_window_module.save_preferences = lambda _prefs: None
    with tempfile.TemporaryDirectory() as tmp:
        override_dir = Path(tmp) / "overrides"
        original_dir = slot_overrides.default_override_dir
        slot_overrides.default_override_dir = lambda: override_dir
        from src.core import recovery

        original_recovery_dir = recovery.default_recovery_dir
        recovery.default_recovery_dir = lambda: Path(tmp) / "recovery"
        try:
            from PIL import Image

            template = Path(tmp) / "template.png"
            Image.new("RGBA", (3000, 1000), (0, 0, 0, 0)).save(template)

            window = MainWindow()
            window.project["spreads"] = [{"template_path": str(template), "placements": []}]
            window.current_spread = 0
            window._select_spread(0)

            window.edit_slots_btn.setChecked(True)
            app.processEvents()
            assert window.canvas.slot_edit_mode()
            assert window.add_slot_btn.isEnabled() and window.save_slots_btn.isEnabled()
            assert not window._action_clear_slot.isEnabled()

            window._add_slot()
            window._add_slot()
            assert window.canvas.slot_count() == 2

            window.slot_x_spin.setValue(250)
            window.slot_w_spin.setValue(1500)
            assert window.canvas.slot_box(window.selected_slot)[:3] == [250, window.slot_y_spin.value(), 1500]

            # A placement in slot 2 must follow its slot when slot 1 is deleted.
            window.project["spreads"][0]["placements"] = [
                {"slot_index": 1, "photo_id": "p", "photo_path": "", "box": window.canvas.slot_box(1)}
            ]
            window.canvas.select_slot(0)
            window.canvas.delete_slot(0)
            assert window.canvas.slot_count() == 1

            window._save_slot_layout()
            assert slot_overrides.has_slot_override(template, override_dir)
            assert window.canvas.slot_count() == 1
            placements = window.project["spreads"][0]["placements"]
            assert len(placements) == 1 and placements[0]["slot_index"] == 0, placements

            # Re-selecting the spread reloads the saved manual layout.
            window._select_spread(0)
            assert window.canvas.slot_count() == 1

            # Reset asks for confirmation; auto-answer Yes.
            original_question = QMessageBox.question
            QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
            try:
                window._reset_slot_layout()
            finally:
                QMessageBox.question = original_question
            assert not slot_overrides.has_slot_override(template, override_dir)

            window.edit_slots_btn.setChecked(False)
            window.close()
        finally:
            slot_overrides.default_override_dir = original_dir
            recovery.default_recovery_dir = original_recovery_dir


check_canvas_editor()
check_main_window_workflow()
print("QT_SLOT_EDITOR_CHECK_PASSED")

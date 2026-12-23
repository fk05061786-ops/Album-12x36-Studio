"""Offscreen Qt check for the application-wide undo/redo stack.

Run with:
    QT_QPA_PLATFORM=offscreen python tests/qt_undo_redo_check.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PIL import Image
from PySide6.QtWidgets import QApplication, QMessageBox

app = QApplication([])

from src.core import slot_overrides  # noqa: E402
from src.ui.main_window import MainWindow  # noqa: E402


def step(name: str) -> None:
    print(f"[undo-check] {name}", flush=True)


def main() -> None:
    import src.ui.main_window as main_window_module

    # Never touch the operator's real preferences or override folder.
    main_window_module.save_preferences = lambda _prefs: None
    with tempfile.TemporaryDirectory() as tmp:
        temp = Path(tmp)
        override_dir = temp / "overrides"
        original_override_dir = slot_overrides.default_override_dir
        slot_overrides.default_override_dir = lambda: override_dir
        from src.core import recovery

        original_recovery_dir = recovery.default_recovery_dir
        recovery.default_recovery_dir = lambda: temp / "recovery"
        try:
            template = temp / "template.png"
            Image.new("RGBA", (3000, 1000), (0, 0, 0, 0)).save(template)
            photo_dir = temp / "photos"
            photo_dir.mkdir()
            photo = photo_dir / "photo.jpg"
            Image.new("RGB", (800, 1200), (180, 90, 60)).save(photo)

            window = MainWindow()
            from src.core.photo_manager import scan_photos

            window.photos = scan_photos(str(photo_dir), cache_dir=temp / "cache")
            window._refresh_photo_list()
            window.project["spreads"] = [{"template_path": str(template), "placements": []}]
            window.current_spread = 0
            window._select_spread(0)
            window.undo_stack.clear()
            assert not window.undo_action.isEnabled()
            assert window.undo_stack.count() == 0

            # ---------- slot layout edits ----------
            step("slot layout edits")
            window.edit_slots_btn.setChecked(True)
            window._add_slot()
            window._add_slot()
            assert window.canvas.slot_count() == 2
            assert window.undo_stack.count() == 2, window.undo_stack.count()
            window.undo_stack.undo()
            assert window.canvas.slot_count() == 1
            window.undo_stack.undo()
            assert window.canvas.slot_count() == 0
            window.undo_stack.redo()
            assert window.canvas.slot_count() == 1
            window.undo_stack.redo()
            assert window.canvas.slot_count() == 2

            # Consecutive numeric geometry changes merge into one command.
            window.selected_slot = 0
            window.canvas.select_slot(0)
            original_box = window.canvas.slot_box(0)
            count = window.undo_stack.count()
            window.canvas.set_slot_box(0, [100, 100, 1000, 800])
            window.canvas.set_slot_box(0, [150, 120, 1100, 850])
            assert window.undo_stack.count() == count + 1, window.undo_stack.count()
            window.undo_stack.undo()
            assert window.canvas.slot_box(0) == original_box, window.canvas.slot_box(0)

            # ---------- photo placement / crop / clear ----------
            step("photo placement")
            window.selected_slot = 1
            window.canvas.select_slot(1)
            window._assign_photo_to_slot(1, str(photo), keep_existing_adjustments=False)
            assert "Used: 1" in window.photo_count_label.text(), window.photo_count_label.text()
            assert window.undo_stack.undoText() == "Place photo", window.undo_stack.undoText()
            assert "Place photo" in window.undo_action.toolTip(), window.undo_action.toolTip()
            window.undo_stack.undo()
            assert "Used: 0" in window.photo_count_label.text(), window.photo_count_label.text()
            assert window._placement_for_slot(1) is None
            window.undo_stack.redo()
            assert "Used: 1" in window.photo_count_label.text()
            assert window._placement_for_slot(1) is not None

            # Zoom/pan spin changes merge; rotation is a separate step.
            count = window.undo_stack.count()
            window.zoom_spin.setValue(1.5)
            window.zoom_spin.setValue(1.8)
            assert window.undo_stack.count() == count + 1, window.undo_stack.count()
            window.undo_stack.undo()
            assert window._placement_for_slot(1)["zoom"] == 1.0, window._placement_for_slot(1)

            window.zoom_spin.setValue(2.0)
            window.rotate_selected_slot()
            assert window.undo_stack.count() == count + 2, window.undo_stack.count()
            window.undo_stack.undo()
            assert window._placement_for_slot(1)["rotation"] == 0.0
            window.undo_stack.redo()
            assert window._placement_for_slot(1)["rotation"] != 0.0

            # Clear + undo restores the placement.
            window.clear_selected_slot()
            assert window._placement_for_slot(1) is None
            window.undo_stack.undo()
            assert window._placement_for_slot(1) is not None

            # ---------- sheet operations ----------
            step("sheet operations")
            window.add_sheet()
            assert len(window.project["spreads"]) == 2
            window.undo_stack.undo()
            assert len(window.project["spreads"]) == 1
            window.undo_stack.redo()
            assert len(window.project["spreads"]) == 2

            window.current_spread = 0
            window.duplicate_sheet()
            assert len(window.project["spreads"]) == 3 and window.current_spread == 1
            window.delete_sheet()
            assert len(window.project["spreads"]) == 2
            window.undo_stack.undo()
            assert len(window.project["spreads"]) == 3
            window.move_sheet_right()
            assert window.current_spread == 2
            window.undo_stack.undo()
            assert window.current_spread == 1

            # ---------- slot override save/reset are undoable ----------
            step("slot override save/reset")
            window.current_spread = 0
            window._select_spread(0)
            # Reselecting a sheet reloads detected slots, so recreate one unsaved edit.
            window._add_slot()
            assert window.canvas.slot_count() >= 1
            step("save layout")
            window._save_slot_layout()
            assert slot_overrides.has_slot_override(template)
            step("undo save")
            window.undo_stack.undo()
            assert not slot_overrides.has_slot_override(template)
            step("redo save")
            window.undo_stack.redo()
            assert slot_overrides.has_slot_override(template)

            original_question = QMessageBox.question
            QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
            try:
                step("reset layout")
                window._reset_slot_layout()
            finally:
                QMessageBox.question = original_question
            assert not slot_overrides.has_slot_override(template)
            step("undo reset")
            window.undo_stack.undo()
            assert slot_overrides.has_slot_override(template)

            # ---------- project reset clears the stack ----------
            step("project reset")
            window.new_project()
            assert window.undo_stack.count() == 0
            assert not window.undo_action.isEnabled()
            window.close()
        finally:
            slot_overrides.default_override_dir = original_override_dir
            recovery.default_recovery_dir = original_recovery_dir

    print("QT_UNDO_REDO_CHECK_PASSED")


main()

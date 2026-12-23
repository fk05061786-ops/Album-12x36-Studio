"""Offscreen Qt check for autosave and crash recovery.

Run with:
    QT_QPA_PLATFORM=offscreen python tests/qt_recovery_check.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PIL import Image
from PySide6.QtWidgets import QApplication, QFileDialog

app = QApplication([])

from src.core import recovery  # noqa: E402
from src.core.photo_manager import scan_photos  # noqa: E402
from src.ui.main_window import MainWindow  # noqa: E402


def step(name: str) -> None:
    print(f"[recovery-check] {name}", flush=True)


def main() -> None:
    import src.ui.main_window as main_window_module

    main_window_module.save_preferences = lambda _prefs: None
    with tempfile.TemporaryDirectory() as tmp:
        temp = Path(tmp)
        original_recovery_dir = recovery.default_recovery_dir
        recovery.default_recovery_dir = lambda: temp / "recovery"
        try:
            template = temp / "template.png"
            Image.new("RGBA", (3000, 1000), (0, 0, 0, 0)).save(template)
            photo_dir = temp / "photos"
            photo_dir.mkdir()
            photo = photo_dir / "photo.jpg"
            Image.new("RGB", (800, 1200), (180, 90, 60)).save(photo)

            # ---------- autosave only when dirty ----------
            step("autosave gating")
            window = MainWindow()
            window._prompt_recovery = lambda payload: "cancel"
            window.photos = scan_photos(str(photo_dir), cache_dir=temp / "cache")
            window._refresh_photo_list()
            window.project["spreads"] = [{"template_path": str(template), "placements": []}]
            window.current_spread = 0
            window._select_spread(0)
            window.undo_stack.clear()
            window._force_dirty = False

            recovery.clear_recovery_files()
            window._autosave_recovery()  # clean project: no snapshot
            assert recovery.find_latest_recovery() is None

            window.edit_slots_btn.setChecked(True)
            window._add_slot()
            assert window._is_dirty()
            window._autosave_recovery()
            payload = recovery.find_latest_recovery()
            assert payload is not None and payload["sheet_count"] == 1, payload

            # Autosave never touches the normal project file.
            project_file = temp / "album.json"
            project_file.write_text('{"keep": true}', encoding="utf-8")
            window.project["project_path"] = str(project_file)
            window._autosave_recovery()
            assert project_file.read_text(encoding="utf-8") == '{"keep": true}'

            # ---------- Save Project clears recovery ----------
            step("save clears recovery")
            saved_path = temp / "saved.json"
            original_dialog = QFileDialog.getSaveFileName
            QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (str(saved_path), ""))
            try:
                window.save_project()
            finally:
                QFileDialog.getSaveFileName = original_dialog
            assert saved_path.is_file()
            assert recovery.find_latest_recovery() is None
            assert window.undo_stack.isClean()
            window.close()

            # ---------- recovery dialog flows ----------
            step("recovery cancel")
            project = {
                "version": 1,
                "name": "Recovered",
                "spreads": [
                    {
                        "template_path": str(template),
                        "placements": [{"slot_index": 0, "photo_path": str(photo)}],
                    }
                ],
            }
            recovery.save_recovery_snapshot(project, original_path=str(temp / "original.json"))
            window = MainWindow()
            window._prompt_recovery = lambda payload: "cancel"
            window._check_startup_recovery()
            assert recovery.find_latest_recovery() is not None
            window.close()  # clean close would clear it, so assert before closing
            # After closing a clean window recovery is cleared; recreate for discard.
            recovery.save_recovery_snapshot(project, original_path=str(temp / "original.json"))

            step("recovery discard")
            window = MainWindow()
            window._prompt_recovery = lambda payload: "discard"
            window._check_startup_recovery()
            assert recovery.find_latest_recovery() is None
            window.close()

            step("recovery recover")
            recovery.save_recovery_snapshot(project, original_path=str(temp / "original.json"))
            window = MainWindow()
            window._prompt_recovery = lambda payload: "recover"
            window._check_startup_recovery()
            assert window._is_dirty()
            assert window.project["spreads"][0]["template_path"] == str(template)
            assert window.project["spreads"][0]["placements"][0]["photo_path"] == str(photo)
            assert window.project.get("project_path") == str(temp / "original.json")
            assert not (temp / "original.json").exists()  # never overwritten
            assert window.undo_stack.count() == 0
            window.close()

            # ---------- corrupt recovery JSON never crashes startup ----------
            step("corrupt recovery")
            recovery_dir = temp / "recovery"
            recovery_dir.mkdir(parents=True, exist_ok=True)
            (recovery_dir / "recovery.json").write_text("{broken", encoding="utf-8")
            window = MainWindow()
            prompts = []
            window._prompt_recovery = lambda payload: prompts.append(payload) or "cancel"
            window._check_startup_recovery()
            assert prompts == []
            window.close()
        finally:
            recovery.default_recovery_dir = original_recovery_dir

    print("QT_RECOVERY_CHECK_PASSED")


main()

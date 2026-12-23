"""Offscreen Qt check for photo search, sorting and filtering.

Run with:
    QT_QPA_PLATFORM=offscreen python tests/qt_photo_list_check.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtWidgets import QApplication

app = QApplication([])

from src.ui.main_window import MainWindow  # noqa: E402


def labels(window) -> list[str]:
    return [window.photo_list.item(i).text() for i in range(window.photo_list.count())]


def visible_names(window) -> list[str]:
    return [label.replace("✓ ", "") for label in labels(window)]


def main() -> None:
    import src.ui.main_window as main_window_module

    main_window_module.save_preferences = lambda _prefs: None

    window = MainWindow()
    window.photos = [
        {"id": "d", "name": "delta", "path": "C:/shoot/delta.jpg", "relative_folder": ""},
        {"id": "a", "name": "alpha", "path": "C:/shoot/alpha.jpg", "relative_folder": ""},
        {"id": "e", "name": "echo", "path": "C:/shoot/echo.jpg", "relative_folder": ""},
        {"id": "b", "name": "bravo", "path": "C:/shoot/bravo.jpg", "relative_folder": ""},
        {"id": "c", "name": "charlie", "path": "C:/shoot/charlie.jpg", "relative_folder": ""},
        {"id": "h", "name": "h1", "path": "C:/shoot/Haldi/h1.jpg", "relative_folder": "Haldi"},
    ]
    window.project["spreads"] = [
        {
            "template_path": "",
            "placements": [
                {"slot_index": 0, "photo_path": "C:/shoot/bravo.jpg"},
                {"slot_index": 1, "photo_path": "C:/shoot/delta.jpg"},
            ],
        }
    ]
    window.current_spread = 0
    window.photo_sort.setCurrentIndex(0)
    window._refresh_photo_list()

    # Folder order, used indicators, full-project counter.
    assert labels(window) == ["✓ delta", "alpha", "echo", "✓ bravo", "charlie", "h1"], labels(window)
    assert "✓ bravo" in labels(window) and "✓ delta" in labels(window)
    assert (
        window.photo_count_label.text() == "Photos: 6 total | Used: 2 | Remaining: 4"
    ), window.photo_count_label.text()

    # Name A-Z / Z-A.
    window.photo_sort.setCurrentIndex(1)
    assert visible_names(window) == ["alpha", "bravo", "charlie", "delta", "echo", "h1"], visible_names(window)
    window.photo_sort.setCurrentIndex(2)
    assert visible_names(window) == ["h1", "echo", "delta", "charlie", "bravo", "alpha"], visible_names(window)

    # Remaining First keeps folder order inside each group.
    window.photo_sort.setCurrentIndex(3)
    assert visible_names(window) == ["alpha", "echo", "charlie", "h1", "delta", "bravo"], visible_names(window)

    # Used First.
    window.photo_sort.setCurrentIndex(4)
    assert visible_names(window) == ["delta", "bravo", "alpha", "echo", "charlie", "h1"], visible_names(window)

    # Search is case-insensitive and does not change the counter.
    window.photo_sort.setCurrentIndex(0)
    window.photo_search.setText("CHAR")
    assert visible_names(window) == ["charlie"], visible_names(window)
    assert window.photo_count_label.text() == "Photos: 6 total | Used: 2 | Remaining: 4"

    # Search also matches relative folder names.
    window.photo_search.setText("haldi")
    assert visible_names(window) == ["h1"], visible_names(window)

    # Clearing the search restores the full list.
    window.photo_search.clear()
    assert len(labels(window)) == 6

    # Combined with Remaining Only.
    window.photo_search.setText("a")
    window.remaining_only_check.setChecked(True)
    assert visible_names(window) == ["alpha", "charlie", "h1"], visible_names(window)

    # Hide Used is mutually exclusive with Remaining Only.
    window.hide_used_check.setChecked(True)
    assert not window.remaining_only_check.isChecked()
    assert "bravo" not in visible_names(window) and "delta" not in visible_names(window)

    window.hide_used_check.setChecked(False)
    window.photo_search.clear()
    assert len(labels(window)) == 6

    # Empty photo list is safe.
    window.photos = []
    window._refresh_photo_list()
    assert labels(window) == []
    assert window.photo_count_label.text() == "Photos: 0 total | Used: 0 | Remaining: 0"

    window.close()
    print("QT_PHOTO_LIST_CHECK_PASSED")


main()

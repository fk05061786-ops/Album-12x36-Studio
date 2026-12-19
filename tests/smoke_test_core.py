"""Standalone headless smoke test for core modules (no GUI/external libs needed)."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.core import auto_album, exporter, photo_manager, slot_detector, template_loader  # noqa: E402
from src.utils import project_io  # noqa: E402


def check(name: str, fn) -> None:
    fn()
    print(f"PASS {name}")


def check_no_pyside():
    assert "PySide6" not in sys.modules


def check_template_loader():
    assert template_loader.scan_templates("/no/such/folder") == []
    assert template_loader.scan_templates("/no/such/folder", recursive=True) == []
    assert ".png" in template_loader.SUPPORTED_EXTENSIONS
    assert ".psd" in template_loader.SUPPORTED_EXTENSIONS


def check_photo_manager():
    assert photo_manager.scan_photos("/no/such/folder") == []
    assert photo_manager.scan_photos("/no/such/folder", recursive=True) == []
    assert {".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff"} <= photo_manager.SUPPORTED_EXTENSIONS


def check_project_io():
    project = project_io.create_new_project("Smoke", spread_count=2)
    assert project["version"] == project_io.SCHEMA_VERSION
    with tempfile.TemporaryDirectory() as td:
        path = project_io.save_project(project, Path(td) / "p.json")
        assert project_io.load_project(path) == project


def check_slot_detector():
    for count in (2, 3, 4, 6):
        grid = slot_detector.preset_grid(count)
        assert len(grid) == count
        for x, y, w, h in grid:
            assert 0 <= x <= slot_detector.SHEET_WIDTH_PX - w
            assert 0 <= y <= slot_detector.SHEET_HEIGHT_PX - h
    assert slot_detector.detect_slots("/no/such.png", expected_count=4) == slot_detector.preset_grid(4)


def check_exporter():
    assert (exporter.SHEET_WIDTH_PX, exporter.SHEET_HEIGHT_PX) == (10800, 3600)
    assert callable(exporter.render_12x36_sheet)
    assert callable(exporter.export_project_sheets)


def check_auto_album():
    spreads = auto_album.build_album_spreads(
        templates=[{"name": "T", "path": "/tmp/t.png"}],
        photos=[{"id": "1", "path": "/tmp/p.jpg", "width": 4000, "height": 3000}],
        slot_detector_fn=lambda _p: [[0, 0, 5400, 3600], [5400, 0, 5400, 3600]],
        spread_count=1,
    )
    assert len(spreads) == 1
    assert spreads[0]["template_path"] == "/tmp/t.png"
    assert spreads[0]["placements"][0]["photo_path"] == "/tmp/p.jpg"
    assert spreads[0]["placements"][0]["slot_index"] == 0


if __name__ == "__main__":
    check("no PySide6 at import", check_no_pyside)
    check("template_loader", check_template_loader)
    check("photo_manager", check_photo_manager)
    check("project_io", check_project_io)
    check("slot_detector", check_slot_detector)
    check("exporter", check_exporter)
    check("auto_album", check_auto_album)
    print("ALL_CORE_SMOKE_TESTS_PASSED")

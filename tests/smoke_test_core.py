"""Standalone headless smoke test for core modules (no GUI/external libs needed)."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.core import (  # noqa: E402
    auto_album,
    exporter,
    photo_manager,
    slot_detector,
    slot_overrides,
    template_loader,
)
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
    assert ".jpg" in template_loader.SUPPORTED_EXTENSIONS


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


def check_slot_overrides():
    import json

    with tempfile.TemporaryDirectory() as tmp:
        template = Path(tmp) / "my template.psd"
        template.write_bytes(b"not a real psd")
        override_dir = Path(tmp) / "overrides"

        # Nothing saved yet.
        assert slot_overrides.load_slot_override(template, override_dir) is None
        assert slot_overrides.has_slot_override(template, override_dir) is False

        # Validation: clamp to sheet, enforce minimum size, skip garbage.
        validated = slot_overrides.validate_slots(
            [
                [100, 50, 1000, 800],
                [-50, -40, 1200, 900],
                [10700, 3590, 800, 400],
                [10, 10, 5, 5],
                ["bad"],
            ]
        )
        assert validated[0] == [100, 50, 1000, 800], validated
        assert validated[1] == [0, 0, 1200, 900], validated
        assert validated[2] == [10000, 3200, 800, 400], validated
        assert validated[3] == [10, 10, 20, 20], validated
        assert len(validated) == 4, validated

        # Same template name in another folder must not collide.
        other = Path(tmp) / "sub" / "my template.psd"
        other.parent.mkdir()
        other.write_bytes(b"x")
        assert slot_overrides.override_path_for(template, override_dir) != slot_overrides.override_path_for(
            other, override_dir
        )

        # Save / load round-trip.
        saved = slot_overrides.save_slot_override(
            template, [[10, 20, 300, 400], [500, 600, 700, 800]], override_dir=override_dir
        )
        assert saved.is_file() and saved.parent == override_dir
        assert slot_overrides.has_slot_override(template, override_dir)
        loaded = slot_overrides.load_slot_override(template, override_dir)
        assert loaded == [[10, 20, 300, 400], [500, 600, 700, 800]], loaded

        # detect_slots prefers the override and can bypass it for raw detection.
        original_dir = slot_overrides.default_override_dir
        slot_overrides.default_override_dir = lambda: override_dir
        try:
            assert slot_detector.detect_slots(template) == loaded
            assert slot_detector.detect_slots(template, use_overrides=False) != loaded
        finally:
            slot_overrides.default_override_dir = original_dir

        # Corrupted / empty JSON falls back cleanly instead of crashing.
        import logging

        logging.disable(logging.WARNING)
        try:
            saved.write_text("{not valid json", encoding="utf-8")
            assert slot_overrides.load_slot_override(template, override_dir) is None
            saved.write_text(json.dumps({"slots": []}), encoding="utf-8")
            assert slot_overrides.load_slot_override(template, override_dir) is None
        finally:
            logging.disable(logging.NOTSET)

        # Empty layouts are refused.
        try:
            slot_overrides.save_slot_override(template, [], override_dir=override_dir)
        except ValueError:
            pass
        else:
            raise AssertionError("empty layout should not be saved")

        # Delete is idempotent.
        slot_overrides.save_slot_override(template, [[1, 2, 300, 400]], override_dir=override_dir)
        assert slot_overrides.delete_slot_override(template, override_dir) is True
        assert slot_overrides.delete_slot_override(template, override_dir) is False
        assert slot_overrides.load_slot_override(template, override_dir) is None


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


def check_auto_album_matching():
    photos = [
        {
            "id": f"p{i}",
            "path": f"/tmp/p{i}.jpg",
            "width": 4000 if i % 2 else 6000,
            "height": 6000 if i % 2 else 4000,
        }
        for i in range(24)
    ]
    eight_slots = [
        [0, 0, 2700, 1800],
        [2700, 0, 2700, 1800],
        [5400, 0, 2700, 1800],
        [8100, 0, 2700, 1800],
        [0, 1800, 1350, 1800],
        [1350, 1800, 1350, 1800],
        [2700, 1800, 1350, 1800],
        [4050, 1800, 1350, 1800],
    ]
    templates = [{"name": f"T{i}", "path": f"/tmp/t{i}.psd"} for i in range(3)]

    spreads = auto_album.build_album_spreads(
        templates, photos, slot_detector_fn=lambda _p: eight_slots, spread_count=3
    )
    assert len(spreads) == 3
    placed = [p["photo_id"] for spread in spreads for p in spread["placements"]]
    assert len(placed) == 24 and len(set(placed)) == 24
    assert sum(spread["auto_build"]["orientation_matches"] for spread in spreads) == 24
    assert all(spread["auto_build"]["slot_count"] == 8 for spread in spreads)

    # Templates with fewer slots than expected must add sheets, not drop photos.
    def small(_path):
        return eight_slots[:4]

    # The shortfall warning is expected here; keep the smoke output clean.
    import logging

    logging.disable(logging.WARNING)
    try:
        spreads = auto_album.build_album_spreads(
            templates, photos, slot_detector_fn=small, spread_count=3, expected_slots=8
        )
    finally:
        logging.disable(logging.NOTSET)
    placed = [p["photo_id"] for spread in spreads for p in spread["placements"]]
    assert len(spreads) > 3
    assert len(set(placed)) == 24
    assert any(spread["auto_build"]["slot_shortfall"] for spread in spreads)


def check_auto_album_batch_selection():
    # 4 portrait + 4 landscape slots vs 8 landscape-only slots.
    mixed_slots = [
        [i * 1350, 0, 1350, 1800] for i in range(4)
    ] + [
        [i * 2700, 1800, 2700, 1800] for i in range(4)
    ]
    landscape_slots = [[i * 1350, 0, 1350, 900] for i in range(8)]

    def detector(path):
        return mixed_slots if path.endswith("mixed.psd") else landscape_slots

    templates = [{"name": "8L", "path": "/tmp/8L.psd"}, {"name": "4P4L", "path": "/tmp/mixed.psd"}]
    window = [
        {"id": f"p{i}", "path": f"/tmp/p{i}.jpg", "width": 4000, "height": 6000}
        for i in range(4)
    ] + [
        {"id": f"l{i}", "path": f"/tmp/l{i}.jpg", "width": 6000, "height": 4000}
        for i in range(4)
    ]

    spreads = auto_album.build_album_spreads(
        templates, window, slot_detector_fn=detector, spread_count=2, target_slots=8
    )
    # The 4P+4L window must pick the 4P+4L template over the 8L one.
    assert spreads[0]["template_path"] == "/tmp/mixed.psd", spreads[0]["template_path"]
    assert spreads[0]["auto_build"]["orientation_matches"] == 8
    # The unused template is preferred for the next sheet.
    assert spreads[1]["template_path"] == "/tmp/8L.psd", spreads[1]["template_path"]

    profile = auto_album.profile_template(mixed_slots)
    assert profile["slot_count"] == 8
    assert (profile["portrait"], profile["landscape"], profile["square"]) == (4, 4, 0)
    assert len(profile["aspects"]) == 8


def check_auto_album_psd_first():
    portrait_slots = [[i * 1350, 0, 1350, 1800] for i in range(8)]
    landscape_slots = [[i * 1350, 0, 1350, 900] for i in range(8)]
    mixed_slots = [[0, 0, 1350, 1800]] + [[i * 1350, 0, 1350, 900] for i in range(1, 8)]
    small_psd_slots = [[i * 2700, 0, 2700, 1800] for i in range(4)]

    def detector(path):
        name = Path(path).name
        if name == "portrait.psd":
            return portrait_slots
        if name == "small.psd":
            return small_psd_slots
        if name == "empty.psd":
            return []
        if name == "b.psd":
            return mixed_slots
        return landscape_slots

    landscape_batch = [
        {"id": f"l{i}", "path": f"/tmp/l{i}.jpg", "width": 6000, "height": 4000} for i in range(8)
    ]

    # PSD-first: a covering PSD wins even when the JPG fits the batch better.
    spreads = auto_album.build_album_spreads(
        [{"path": "/tmp/match.jpg"}, {"path": "/tmp/portrait.psd"}],
        landscape_batch,
        slot_detector_fn=detector,
        spread_count=1,
        target_slots=8,
    )
    assert spreads[0]["template_path"] == "/tmp/portrait.psd", spreads[0]["template_path"]

    # PSD reuse: the well-fitting PSD repeats across sheets instead of switching.
    big_batch = [
        {"id": f"l{i}", "path": f"/tmp/l{i}.jpg", "width": 6000, "height": 4000} for i in range(16)
    ]
    spreads = auto_album.build_album_spreads(
        [{"path": "/tmp/a.psd"}, {"path": "/tmp/b.psd"}],
        big_batch,
        slot_detector_fn=detector,
        spread_count=2,
        target_slots=8,
    )
    assert [s["template_path"] for s in spreads] == ["/tmp/a.psd", "/tmp/a.psd"], [
        s["template_path"] for s in spreads
    ]

    # Strict PSD-only: even a 4-slot PSD is used for an 8-photo batch instead of the JPG.
    spreads = auto_album.build_album_spreads(
        [{"path": "/tmp/match.jpg"}, {"path": "/tmp/small.psd"}],
        landscape_batch,
        slot_detector_fn=detector,
        spread_count=1,
        target_slots=8,
    )
    assert spreads[0]["template_path"] == "/tmp/small.psd", spreads[0]["template_path"]

    # JPG is used only when no PSD has usable slots.
    spreads = auto_album.build_album_spreads(
        [{"path": "/tmp/match.jpg"}, {"path": "/tmp/empty.psd"}],
        landscape_batch,
        slot_detector_fn=detector,
        spread_count=1,
        target_slots=8,
    )
    assert spreads[0]["template_path"] == "/tmp/match.jpg", spreads[0]["template_path"]

    # Sheet planning: N photos at 8 per sheet -> ceil(N / 8).
    assert auto_album.plan_sheet_count(73) == 10
    assert auto_album.plan_sheet_count(0) == 0
    assert auto_album.plan_sheet_count(8) == 1
    assert auto_album.plan_sheet_count(9) == 2
    spreads = auto_album.build_album_spreads(
        [{"path": "/tmp/portrait.psd"}],
        landscape_batch,
        slot_detector_fn=detector,
        spread_count=1,
        target_slots=8,
    )
    meta = spreads[0]["auto_build"]
    assert meta["planned_sheets"] == 1, meta
    assert meta["photo_total"] == 8, meta
    assert meta["target_slots"] == 8, meta


if __name__ == "__main__":
    check("no PySide6 at import", check_no_pyside)
    check("template_loader", check_template_loader)
    check("photo_manager", check_photo_manager)
    check("project_io", check_project_io)
    check("slot_detector", check_slot_detector)
    check("slot_overrides", check_slot_overrides)
    check("exporter", check_exporter)
    check("auto_album", check_auto_album)
    check("auto_album matching", check_auto_album_matching)
    check("auto_album batch selection", check_auto_album_batch_selection)
    check("auto_album PSD-first", check_auto_album_psd_first)
    print("ALL_CORE_SMOKE_TESTS_PASSED")

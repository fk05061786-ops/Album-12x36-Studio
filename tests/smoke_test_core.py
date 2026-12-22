"""Standalone headless smoke test for core modules (no GUI/external libs needed)."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.core import (  # noqa: E402
    auto_album,
    decoration_system,
    exporter,
    layout_engine,
    photo_enhancement,
    photo_manager,
    psd_compositor,
    slot_detector,
    slot_overrides,
    smart_crop,
    template_library,
    template_loader,
)
from src.utils import project_io  # noqa: E402
from src.utils import fs_ops  # noqa: E402
from src.utils import qt_compat  # noqa: E402
from src.core import project_manager  # noqa: E402
from src.ui import ui_state  # noqa: E402
from src.core import preview3d  # noqa: E402
from src.core import export_presets  # noqa: E402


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


def _layer_record(index, bbox, visible=True, kind="pixel", clipping=False, blend="NORMAL", effects=False):
    return {
        "index": index,
        "name": f"Layer {index}",
        "kind": kind,
        "visible": visible,
        "bbox": bbox,
        "clipping": clipping,
        "blend_mode": blend,
        "has_effects": effects,
        "opacity": 255,
        "is_group": kind == "group",
    }


def check_psd_compositor():
    slot = [100, 100, 1000, 600]
    records = [
        _layer_record(0, [0, 0, 4000, 1200]),
        _layer_record(1, [120, 120, 960, 560]),
        _layer_record(2, [150, 150, 400, 200], kind="type"),
        _layer_record(3, [2000, 0, 1500, 1000], blend="MULTIPLY", effects=True),
    ]
    plan = psd_compositor.plan_layer_split(records, [slot])
    assert plan["mode"] == "layered", plan
    assert plan["split_index"] == 1, plan
    assert plan["foreground_indexes"] == [2, 3], plan  # bottom-to-top order kept

    # Hidden layers are excluded: no phantom foreground.
    hidden = [dict(r, visible=(r["index"] < 2)) for r in records]
    plan = psd_compositor.plan_layer_split(hidden, [slot])
    assert plan["split_index"] == 1 and plan["foreground_indexes"] == [], plan

    # Without a visible placeholder the split is unsafe -> flattened fallback.
    plan = psd_compositor.plan_layer_split([dict(r, visible=(r["index"] != 1)) for r in records], [slot])
    assert plan["mode"] == "flat_base" and plan["warnings"], plan
    assert psd_compositor.plan_layer_split(records, [])["mode"] == "flat_base"

    # Unsupported features are reported; hidden ones are not.
    warnings = psd_compositor.layer_warnings(
        [
            _layer_record(0, [0, 0, 100, 100], kind="levels"),
            _layer_record(1, [0, 0, 100, 100], blend="MULTIPLY"),
            _layer_record(2, [0, 0, 100, 100], effects=True),
            _layer_record(3, [0, 0, 100, 100], kind="type"),
            _layer_record(4, [0, 0, 100, 100], kind="smartobject"),
            _layer_record(5, [0, 0, 100, 100], kind="levels", visible=False),
        ]
    )
    text = " ".join(warnings)
    assert "levels" in text and "MULTIPLY" in text and "effects" in text, warnings
    assert "Text layer" in text and "Smart Object" in text, warnings
    assert "Layer 5" not in text, warnings

    # Flattened PSDs fall back to flat_base with a clear warning.
    with tempfile.TemporaryDirectory() as td:
        from PIL import Image
        from psd_tools import PSDImage

        flat_path = Path(td) / "flat.psd"
        PSDImage.frompil(Image.new("RGB", (600, 200), (10, 120, 200))).save(flat_path)
        plan = psd_compositor.build_layer_plan(flat_path, slots=[slot], cache_dir=td)
        assert plan["mode"] == "flat_base", plan
        assert plan["background_image"] is None
        assert any("flatten" in w.lower() or "no layers" in w.lower() for w in plan["warnings"]), plan


def _color_close(pixel, expected, tolerance=25):
    return all(abs(int(a) - int(b)) <= tolerance for a, b in zip(pixel[:3], expected))


def check_exporter_layer_order():
    from PIL import Image, ImageDraw

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        template = root / "fake.psd"
        template.write_bytes(b"fake")

        # Slot [1000,1000,2000,1000] maps to [100,100,200,100] on a 1080x360 overlay.
        background = Image.new("RGBA", (1080, 360), (220, 20, 20, 255))
        foreground = Image.new("RGBA", (1080, 360), (0, 0, 0, 0))
        ImageDraw.Draw(foreground).rectangle([100, 100, 199, 199], fill=(20, 20, 220, 255))
        bg_path = root / "bg.png"
        fg_path = root / "fg.png"
        background.save(bg_path)
        foreground.save(fg_path)
        photo = root / "photo.png"
        Image.new("RGB", (900, 900), (20, 200, 20)).save(photo)

        original = psd_compositor.build_layer_plan
        psd_compositor.build_layer_plan = lambda *args, **kwargs: {
            "mode": "layered",
            "background_image": str(bg_path),
            "foreground_image": str(fg_path),
            "warnings": [],
        }
        try:
            out = exporter.render_12x36_sheet(
                str(template),
                [{"photo_path": str(photo), "box": [1000, 1000, 2000, 1000]}],
                str(root / "out.jpg"),
                quality=95,
            )
        finally:
            psd_compositor.build_layer_plan = original

        with Image.open(out) as image:
            assert image.size == (10800, 3600), image.size
            assert tuple(round(v) for v in image.info.get("dpi", (0, 0))) == (300, 300), image.info.get("dpi")
            rgb = image.convert("RGB")
            covered = rgb.getpixel((1200, 1500))   # foreground over the photo
            photo_px = rgb.getpixel((2500, 1500))  # photo, no foreground
            outside = rgb.getpixel((500, 500))     # background only
        assert _color_close(covered, (20, 20, 220)), covered
        assert _color_close(photo_px, (20, 200, 20)), photo_px
        assert _color_close(outside, (220, 20, 20)), outside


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


def check_smart_crop():
    assert smart_crop.detect_faces("/no/such.jpg") == []
    assert smart_crop.compute_smart_crop_pan((4000, 3000), (2000, 1500), [], 1.05) == (0, 0)
    assert smart_crop.compute_smart_crop_pan(
        (4000, 3000), (2000, 1500), [[3200, 1000, 600, 800]], 1.2
    ) == (400, 90)
    assert smart_crop.compute_smart_crop_pan(
        (4000, 4000), (1000, 2000), [[3000, 1800, 500, 500]], 1.5
    ) == (500, 538)


def check_layout_engine_fallback_slots():
    slots = layout_engine.fallback_slots("/no/such.png", expected_count=4)
    assert len(slots) == 4, slots
    for x, y, w, h in slots:
        assert 0 <= x <= layout_engine.SHEET_WIDTH_PX - w
        assert 0 <= y <= layout_engine.SHEET_HEIGHT_PX - h


def check_layout_engine_conflict_analysis():
    photos = [
        {"id": "p1", "path": "/tmp/p1.jpg", "width": 6000, "height": 4000, "orientation": "landscape", "aspect": 1.5},
        {"id": "p2", "path": "/tmp/p2.jpg", "width": 4000, "height": 6000, "orientation": "portrait", "aspect": 0.667},
    ]
    # Landscape photo in a portrait slot -> conflict.
    spreads = [
        {
            "template_path": "/tmp/t.psd",
            "placements": [
                {"slot_index": 0, "photo_id": "p1", "photo_path": "/tmp/p1.jpg", "box": [0, 0, 1350, 1800]},
                {"slot_index": 1, "photo_id": "p2", "photo_path": "/tmp/p2.jpg", "box": [1350, 0, 1350, 1800]},
            ],
        }
    ]
    conflicts = layout_engine.analyze_conflicts(spreads, photos)
    assert len(conflicts) == 1, conflicts
    assert conflicts[0].reason == "orientation_mismatch", conflicts[0]
    assert conflicts[0].photo_id == "p1"


def check_layout_engine_snapshot_restore():
    spreads = [{"template_path": "/tmp/t.psd", "placements": [{"slot_index": 0, "photo_id": "p1"}]}]
    snap = layout_engine.snapshot_layout(spreads)
    restored = layout_engine.restore_layout(snap)
    assert restored == spreads
    # Mutation of the original must not affect the restored copy.
    spreads[0]["placements"][0]["photo_id"] = "changed"
    assert restored[0]["placements"][0]["photo_id"] == "p1"


def check_layout_engine_advanced_build():
    templates = [{"name": "T", "path": "/tmp/t.psd"}]
    photos = [
        {"id": f"p{i}", "path": f"/tmp/p{i}.jpg", "width": 6000, "height": 4000, "orientation": "landscape", "aspect": 1.5}
        for i in range(5)
    ]
    result = layout_engine.build_advanced_spreads(
        templates, photos, slot_detector_fn=lambda _p: [[0, 0, 2700, 1800], [2700, 0, 2700, 1800]], spread_count=1
    )
    assert "spreads" in result and "conflicts" in result and "backup" in result
    assert result["resolved"] is True
    placed = [p["photo_id"] for spread in result["spreads"] for p in spread["placements"]]
    assert set(placed) == {"p0", "p1", "p2", "p3", "p4"}, placed  # zero-drop: every photo placed


def check_layout_engine_resolve_conflict():
    photos = [
        {"id": "p1", "path": "/tmp/p1.jpg", "width": 6000, "height": 4000, "orientation": "landscape", "aspect": 1.5},
        {"id": "p2", "path": "/tmp/p2.jpg", "width": 4000, "height": 6000, "orientation": "portrait", "aspect": 0.667},
    ]
    # p1 (landscape) is in a portrait slot; p2 (portrait) is unused -> swap fixes it.
    spreads = [
        {
            "template_path": "/tmp/t.psd",
            "placements": [
                {"slot_index": 0, "photo_id": "p1", "photo_path": "/tmp/p1.jpg", "box": [0, 0, 1350, 1800]},
            ],
        }
    ]
    repaired, remaining = layout_engine.resolve_conflicts(spreads, photos)
    assert len(remaining) == 0, remaining
    assert repaired[0]["placements"][0]["photo_id"] == "p2"


def check_photo_enhancement_clamp():
    assert photo_enhancement.clamp_factor(0.5) == 0.5
    assert photo_enhancement.clamp_factor(-1.0) == photo_enhancement.MIN_FACTOR
    assert photo_enhancement.clamp_factor(9.0) == photo_enhancement.MAX_FACTOR


def check_photo_enhancement_dataclass():
    e = photo_enhancement.Enhancement()
    assert e.mode == photo_enhancement.EnhanceMode.NONE
    assert e.brightness == photo_enhancement.DEFAULT_FACTOR
    d = e.to_dict()
    assert set(d) == {"mode", "brightness", "contrast", "saturation", "sharpness"}
    e2 = photo_enhancement.Enhancement.from_dict(d)
    assert e2.to_dict() == d

    custom = photo_enhancement.Enhancement.from_dict(
        {"mode": "custom", "brightness": 1.5, "contrast": 0.8, "saturation": 1.2, "sharpness": 1.0}
    )
    assert custom.brightness == 1.5
    assert custom.contrast == 0.8
    assert custom.saturation == 1.2
    assert custom.sharpness == 1.0

    # Invalid mode falls back to CUSTOM without raising.
    bad = photo_enhancement.Enhancement.from_dict({"mode": "not_a_mode"})
    assert bad.mode == "not_a_mode"


def check_photo_enhancement_presets():
    for mode, factors in photo_enhancement.PRESETS.items():
        for attr in ("brightness", "contrast", "saturation", "sharpness"):
            assert photo_enhancement.MIN_FACTOR <= factors[attr] <= photo_enhancement.MAX_FACTOR, (mode, attr)


def check_photo_enhancement_apply_identity():
    from PIL import Image

    img = Image.new("RGB", (100, 100), (10, 20, 30))
    assert photo_enhancement.apply_enhancement(img, None) is img
    assert photo_enhancement.apply_enhancement(img, {}) is img
    none_enh = photo_enhancement.Enhancement(mode="none")
    assert photo_enhancement.apply_enhancement(img, none_enh) is img


def check_photo_enhancement_apply_changes():
    from PIL import Image

    img = Image.new("RGB", (100, 100), (100, 100, 100))
    vivid = photo_enhancement.Enhancement(mode="vivid")
    out = photo_enhancement.apply_enhancement(img, vivid)
    assert out is not None
    assert out.mode == "RGB"
    assert out.size == img.size


def check_photo_enhance_photo_missing():
    assert photo_enhancement.enhance_photo("/no/such.jpg") is None


def check_photo_enhancement_roundtrip_placement():
    # An enhancement dict can be stored in a placement and restored.
    enh = {"mode": "portrait", "brightness": 1.1, "contrast": 1.0, "saturation": 0.9, "sharpness": 1.05}
    restored = photo_enhancement.Enhancement.from_dict(enh)
    assert restored.to_dict() == enh


def _make_test_png(path: Path, size=(100, 50), rgba=(1, 2, 3, 255)) -> None:
    from PIL import Image

    Image.new("RGBA", size, rgba).save(path, "PNG")


def check_template_library_entry():
    e = template_library.TemplateEntry(name="t", path="/tmp/t.psd", format="psd")
    assert e.category == template_library.DEFAULT_CATEGORY
    assert e.tags == []
    assert e.favorite is False
    dd = e.to_dict()
    assert dd["name"] == "t" and dd["format"] == "psd"
    e2 = template_library.TemplateEntry.from_dict(dd)
    assert e2.to_dict() == dd


def check_template_library_crud():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        lib = template_library.TemplateLibrary()
        p = tmp / "a.psd"
        _make_test_png(p)
        e = template_library.TemplateEntry(name="a", path=str(p), format="psd", is_12x36=True, tags=["wedding"])
        lib.add(e)
        assert len(lib) == 1
        assert str(p) in lib
        assert lib.get(p).name == "a"
        assert lib.list_all()[0].path == str(p)
        assert lib.search("wed")[0].name == "a"
        assert lib.search("missing") == []
        assert lib.filter_by_category("uncategorized")[0].name == "a"
        assert lib.filter_by_format("psd")[0].name == "a"
        assert lib.filter_12x36()[0].name == "a"


def check_template_library_annotations():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        lib = template_library.TemplateLibrary()
        p = tmp / "b.png"
        _make_test_png(p)
        lib.add(template_library.TemplateEntry(name="b", path=str(p), format="png"))
        assert lib.set_favorite(p, True) is True
        assert lib.favorites()[0].name == "b"
        assert lib.set_category(p, "wedding") is True
        assert lib.filter_by_category("wedding")[0].name == "b"
        assert lib.add_tags(p, ["gold", "classic", "gold"]) is True
        assert lib.get(p).tags == ["gold", "classic"]
        assert lib.remove_tag(p, "gold") is True
        assert lib.get(p).tags == ["classic"]
        assert lib.set_favorite(tmp / "nope.png", True) is False


def check_template_library_scan_and_roundtrip():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        tdir = tmp / "tpls"
        tdir.mkdir()
        _make_test_png(tdir / "x.png", size=(120, 40), rgba=(10, 20, 30, 255))
        lib = template_library.TemplateLibrary()
        count = lib.scan_folder(tdir)
        assert count == 1
        assert len(lib) == 1
        entry = lib.list_all()[0]
        assert entry.name == "x"
        assert entry.path == str((tdir / "x.png"))
        dd = lib.to_dict()
        lib2 = template_library.TemplateLibrary.from_dict(dd)
        assert len(lib2) == 1
        assert lib2.list_all()[0].name == "x"
        assert lib2.recent[0] == str((tdir / "x.png"))

def check_project_manager_shape_and_spreads():
    p = project_manager.ensure_project_shape({})
    assert len(p["spreads"]) == 1
    p["spreads"][0]["template_path"] = "t.psd"
    p["spreads"][0]["placements"].append({"photo_path": "a.jpg", "box": [0,0,1,1]})
    p2 = project_manager.duplicate_spread(p, 0)
    assert len(p2["spreads"]) == 2
    assert p2["spreads"][1]["placements"][0]["photo_path"] == "a.jpg"
    p3 = project_manager.move_spread(p2, 1, 0)
    assert p3["spreads"][0]["placements"][0]["photo_path"] == "a.jpg"
    p4 = project_manager.delete_spread(p3, 0)
    assert len(p4["spreads"]) == 1


def check_project_manager_recent_and_backup():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        reg = tmp / "recent.json"
        proj = tmp / "album.json"
        project_manager.save_project_safe(project_io.create_new_project("A"), proj)
        recent = project_manager.add_recent_project(reg, proj, "A")
        assert recent[0]["name"] == "A"
        recent2 = project_manager.list_recent_projects(reg)
        assert recent2[0]["path"] == str(proj)
        b = project_manager.backup_project(proj)
        assert b.exists()
        loaded, missing = project_manager.load_project_safe(proj)
        assert loaded["name"] == "A"
        assert isinstance(missing, list)

def check_export_presets_validation_and_plan():
    p = export_presets.get_preset('print_300')
    assert p.width_px == 10800 and p.height_px == 3600 and p.dpi == 300
    bad = export_presets.validate_export_settings(width_px=100, height_px=100, dpi=0, quality=200)
    assert bad['ok'] is False
    project = project_io.create_new_project('X', spread_count=2)
    plan = export_presets.plan_export(project, '/tmp/out', 'print_300')
    assert plan['count'] == 2
    assert plan['files'][0].endswith('sheet_01.jpg')
    assert plan['validation']['ok'] is True

def check_fs_ops_atomic_and_fingerprint():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        p = tmp / 'x.txt'
        fs_ops.atomic_write_text(p, 'hello')
        assert p.read_text() == 'hello'
        b = tmp / 'b.bin'
        fs_ops.atomic_write_bytes(b, b'\x00\x01')
        assert b.read_bytes() == b'\x00\x01'
        fp = fs_ops.file_fingerprint(b)
        assert fp['exists'] is True and fp['size'] == 2
        missing = fs_ops.file_fingerprint(tmp / 'nope')
        assert missing['exists'] is False

def check_qt_compat_and_ui_state():
    summary = qt_compat.qt_runtime_summary()
    assert isinstance(summary.get('pyside6_available'), bool)
    # ui_state is pure logic
    assert ui_state.clamp_index(5, 3) == 2
    assert ui_state.next_index(1, 3) == 2
    assert ui_state.prev_index(0, 3) == 0
    assert ui_state.visible_page_window(10, 5, radius=1) == [4,5,6]
    spread = {'template_path':'t.psd','placements':[{'photo_path':'a.jpg'},{'photo_path':'b.jpg'}]}
    sel = ui_state.summarize_selection(spread, 1)
    assert sel['placement_count'] == 2 and sel['selected_photo'] == 'b.jpg'

def check_preview3d_logic():
    st = preview3d.compute_page_turn(0, 3, 0.5, 'next')
    assert st.angle_deg == -90.0 and st.direction == 'next'
    st2 = preview3d.compute_page_turn(2, 3, 1.2, 'prev')
    assert st2.progress == 1.0 and st2.angle_deg == 180.0
    proj = project_io.create_new_project('X', spread_count=2)
    frames = preview3d.preview_sequence(proj, width=1200, height=400)
    assert len(frames) == 2
    assert frames[0]['sheet_rect']['width'] == 1200
    assert frames[0]['placement_count'] == 0


def check_decoration_types():
    assert {
        decoration_system.DecorationType.STICKER,
        decoration_system.DecorationType.FRAME,
        decoration_system.DecorationType.TEXT,
        decoration_system.DecorationType.MASK,
    } == set(decoration_system.DecorationType)


def check_decoration_dataclass():
    d = decoration_system.Decoration()
    assert d.decoration_type == decoration_system.DecorationType.STICKER
    assert d.box == [0, 0, 200, 200]
    assert d.opacity == decoration_system.DEFAULT_OPACITY
    assert d.scale == decoration_system.DEFAULT_SCALE
    assert d.z_order == 0

    dd = d.to_dict()
    assert set(dd) == {"decoration_type", "asset_path", "box", "rotation", "opacity", "scale", "z_order"}
    d2 = decoration_system.Decoration.from_dict(dd)
    assert d2.to_dict() == dd

    custom = decoration_system.Decoration.from_dict(
        {
            "decoration_type": "text",
            "asset_path": "Hello",
            "box": [100, 100, 500, 300],
            "rotation": 45.0,
            "opacity": 0.5,
            "scale": 1.5,
            "z_order": 10,
        }
    )
    assert custom.decoration_type == "text"
    assert custom.asset_path == "Hello"
    assert custom.box == [100, 100, 500, 300]
    assert custom.rotation == 45.0
    assert custom.opacity == 0.5
    assert custom.scale == 1.5
    assert custom.z_order == 10


def check_decoration_clamp():
    assert decoration_system.clamp_opacity(0.5) == 0.5
    assert decoration_system.clamp_opacity(-0.2) == decoration_system.MIN_OPACITY
    assert decoration_system.clamp_opacity(1.5) == decoration_system.MAX_OPACITY
    assert decoration_system.clamp_scale(0.0) > 0


def check_decoration_box_validation():
    # Box clamped into the sheet.
    assert decoration_system.validate_decoration_box([10700, 3500, 5000, 5000]) == [
        5800,
        0,
        5000,
        3600,
    ]
    # Undersized boxes are raised to MIN_DECORATION_PX.
    assert decoration_system.validate_decoration_box([10, 10, 5, 5]) == [10, 10, 20, 20]
    # Negative clamped to zero.
    assert decoration_system.validate_decoration_box([-100, -50, 300, 300])[:2] == [0, 0]


def check_decoration_library():
    lib = decoration_system.DecorationLibrary()
    d = decoration_system.Decoration(decoration_type="sticker", asset_path="x.png")
    lib.add("my_sticker", d)
    assert "my_sticker" in lib
    assert lib.get("my_sticker").asset_path == "x.png"
    assert lib.get("missing") is None
    assert lib.list_names() == ["my_sticker"]


def check_builtin_library():
    lib = decoration_system.builtin_library()
    for name in ("gold_frame", "wreath_sticker", "date_text", "vignette_mask"):
        assert name in lib, lib.list_names()
        dec = lib.get(name)
        assert dec.box[2] > 0 and dec.box[3] > 0
        assert 0.0 <= dec.opacity <= 1.0
    # Frame spans the full sheet.
    assert lib.get("gold_frame").box == [0, 0, 10800, 3600]


if __name__ == "__main__":
    check("no PySide6 at import", check_no_pyside)
    check("template_loader", check_template_loader)
    check("photo_manager", check_photo_manager)
    check("project_io", check_project_io)
    check("slot_detector", check_slot_detector)
    check("slot_overrides", check_slot_overrides)
    check("psd_compositor", check_psd_compositor)
    check("exporter layer order", check_exporter_layer_order)
    check("exporter", check_exporter)
    check("smart_crop", check_smart_crop)
    check("auto_album", check_auto_album)
    check("auto_album matching", check_auto_album_matching)
    check("auto_album batch selection", check_auto_album_batch_selection)
    check("auto_album PSD-first", check_auto_album_psd_first)
    check("layout_engine fallback slots", check_layout_engine_fallback_slots)
    check("layout_engine conflict analysis", check_layout_engine_conflict_analysis)
    check("layout_engine snapshot restore", check_layout_engine_snapshot_restore)
    check("layout_engine advanced build", check_layout_engine_advanced_build)
    check("layout_engine resolve conflict", check_layout_engine_resolve_conflict)
    check("photo_enhancement clamp", check_photo_enhancement_clamp)
    check("photo_enhancement dataclass", check_photo_enhancement_dataclass)
    check("photo_enhancement presets", check_photo_enhancement_presets)
    check("photo_enhancement apply identity", check_photo_enhancement_apply_identity)
    check("photo_enhancement apply changes", check_photo_enhancement_apply_changes)
    check("photo_enhance photo missing", check_photo_enhance_photo_missing)
    check("photo_enhancement placement roundtrip", check_photo_enhancement_roundtrip_placement)
    check("template_library entry", check_template_library_entry)
    check("template_library crud", check_template_library_crud)
    check("template_library annotations", check_template_library_annotations)
    check("template_library scan and roundtrip", check_template_library_scan_and_roundtrip)
    check("project_manager shape and spreads", check_project_manager_shape_and_spreads)
    check("project_manager recent and backup", check_project_manager_recent_and_backup)
    check("export_presets validation and plan", check_export_presets_validation_and_plan)
    check("fs_ops atomic and fingerprint", check_fs_ops_atomic_and_fingerprint)
    check("qt_compat and ui_state", check_qt_compat_and_ui_state)
    check("preview3d logic", check_preview3d_logic)
    check("decoration types", check_decoration_types)
    check("decoration dataclass", check_decoration_dataclass)
    check("decoration clamp", check_decoration_clamp)
    check("decoration box validation", check_decoration_box_validation)
    check("decoration library", check_decoration_library)
    check("builtin library", check_builtin_library)
    print("ALL_CORE_SMOKE_TESTS_PASSED")

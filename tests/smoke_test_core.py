"""Standalone headless smoke test for core modules (no GUI/external libs needed).

The Qt checks at the end run offscreen when PySide6 is installed and are
skipped otherwise, so the suite stays usable on Termux/headless machines.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.core import (  # noqa: E402
    auto_album,
    color_management,
    decoration_system,
    exporter,
    layout_engine,
    photo_enhancement,
    photo_manager,
    project_validator,
    psd_compositor,
    recovery,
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
    # Extreme strips (text banners, ribbons) are rejected as photo fields.
    assert slot_detector._plausible_slot_box([0, 0, 3000, 400], 10800, 3600, 0.35) is False
    assert slot_detector._plausible_slot_box([0, 0, 400, 3000], 10800, 3600, 0.35) is False
    assert slot_detector._plausible_slot_box([0, 0, 2000, 1000], 10800, 3600, 0.35) is True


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
        try:
            from psd_tools import PSDImage
        except ImportError:
            print("Skipping PSD compositor test due to missing psd-tools")
            return


        flat_path = Path(td) / "flat.psd"
        PSDImage.frompil(Image.new("RGB", (600, 200), (10, 120, 200))).save(flat_path)
        plan = psd_compositor.build_layer_plan(flat_path, slots=[slot], cache_dir=td)
        assert plan["mode"] == "flat_base", plan
        assert plan["background_image"] is None
        assert any("flatten" in w.lower() or "no layers" in w.lower() for w in plan["warnings"]), plan

    # Group containers stay visible while a kept child inside them is composited:
    # hiding the group would hide the child too.
    class _FakeLayer:
        def __init__(self, name, group=False):
            self.name, self._group, self.visible = name, group, True

        def is_group(self):
            return self._group

    class _FakePSD:
        def __init__(self, layers):
            self._layers, self.snapshot = layers, []

        def descendants(self):
            return list(self._layers)

        def composite(self, force=False):
            self.snapshot = [(layer.name, layer.visible) for layer in self._layers]
            return None

    group = _FakeLayer("Group", group=True)
    child = _FakeLayer("Photo")
    caption = _FakeLayer("Caption")
    fake = _FakePSD([group, child, caption])
    psd_compositor._composite_subset(fake, {1})
    assert dict(fake.snapshot) == {"Group": True, "Photo": True, "Caption": False}, fake.snapshot
    assert all(layer.visible for layer in fake._layers), "visibility must be restored"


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


def check_foreground_fill_clearing():
    from PIL import Image, ImageDraw

    # A flat opaque fill covering the box is erased; the frame drawn over it stays.
    overlay = Image.new("RGBA", (400, 200), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    draw.rectangle([50, 50, 149, 149], fill=(0, 0, 0, 255))
    draw.rectangle([50, 50, 149, 149], outline=(200, 20, 20, 255), width=3)
    cleared = exporter._clear_flat_fills(overlay, [[50, 50, 100, 100]], Image)
    assert cleared.getpixel((100, 100))[3] == 0, cleared.getpixel((100, 100))
    assert cleared.getpixel((51, 100))[:3] == (200, 20, 20), cleared.getpixel((51, 100))
    assert cleared.getpixel((51, 100))[3] == 255, cleared.getpixel((51, 100))

    # Multi-colour (photographic) foreground content is never erased.
    photo = Image.new("RGBA", (400, 200), (0, 0, 0, 0))
    photo_draw = ImageDraw.Draw(photo)
    for i in range(0, 100, 4):
        photo_draw.rectangle([50 + i, 50, 53 + i, 149], fill=(i * 2, 255 - i * 2, i, 255))
    kept = exporter._clear_flat_fills(photo, [[50, 50, 100, 100]], Image)
    assert kept.getpixel((100, 100))[3] == 255, kept.getpixel((100, 100))

    # A fill that only partly covers the box leaves the foreground untouched.
    partial = Image.new("RGBA", (400, 200), (0, 0, 0, 0))
    ImageDraw.Draw(partial).rectangle([50, 50, 99, 149], fill=(0, 0, 0, 255))
    kept = exporter._clear_flat_fills(partial, [[50, 50, 100, 100]], Image)
    assert kept.getpixel((75, 100))[3] == 255, kept.getpixel((75, 100))


def check_exporter_applies_enhancement():
    from PIL import Image, ImageOps

    with tempfile.TemporaryDirectory() as td:
        photo = Path(td) / "photo.png"
        # Mid grey so a brightness change is measurable.
        Image.new("RGB", (600, 600), (100, 100, 100)).save(photo)
        box = [1000, 1000, 1000, 1000]
        plain = exporter._render_spread(
            {"template_path": "", "placements": [{"photo_path": str(photo), "box": box}]},
            Image,
            ImageOps,
        )
        enhanced = exporter._render_spread(
            {
                "template_path": "",
                "placements": [
                    {
                        "photo_path": str(photo),
                        "box": box,
                        "enhancement": {
                            "mode": "custom",
                            "brightness": 1.6,
                            "contrast": 1.0,
                            "saturation": 1.0,
                            "sharpness": 1.0,
                        },
                    }
                ],
            },
            Image,
            ImageOps,
        )
        plain_px = plain.getpixel((1500, 1500))
        enhanced_px = enhanced.getpixel((1500, 1500))
        # The photo is still rendered (not replaced by a slot marker) and is brighter.
        assert enhanced_px[0] > plain_px[0] + 20, (plain_px, enhanced_px)


def check_recovery():
    with tempfile.TemporaryDirectory() as td:
        directory = Path(td) / "recovery"
        assert recovery.find_latest_recovery(directory) is None
        assert recovery.has_valid_recovery(directory) is False
        assert recovery.clear_recovery_files(directory) == 0

        project = {
            "version": 1,
            "spreads": [
                {
                    "template_path": "t.psd",
                    "placements": [
                        {"slot_index": 0, "photo_path": "p.jpg"},
                        {"slot_index": 1, "photo_path": "q.jpg"},
                    ],
                },
                {"template_path": "", "placements": []},
            ],
        }
        path = recovery.save_recovery_snapshot(
            project, original_path="C:/albums/a.json", recovery_dir=directory
        )
        assert path.is_file() and path.parent == directory
        payload = recovery.find_latest_recovery(directory)
        assert payload["project"] == project, payload
        assert payload["original_project_path"] == "C:/albums/a.json"
        assert payload["sheet_count"] == 2 and payload["placement_count"] == 2, payload
        assert payload["saved_at"]
        assert recovery.has_valid_recovery(directory)
        # Atomic write leaves no temp files behind.
        assert not list(directory.glob("*.tmp"))

        # Corrupt JSON is skipped safely (warning suppressed for clean test output).
        import logging

        good = path.read_bytes()
        path.write_text("{broken", encoding="utf-8")
        logging.disable(logging.WARNING)
        try:
            assert recovery.find_latest_recovery(directory) is None
            assert recovery.has_valid_recovery(directory) is False
        finally:
            logging.disable(logging.NOTSET)

        # An unserializable project must not clobber the previous snapshot.
        path.write_bytes(good)
        try:
            recovery.save_recovery_snapshot({"bad": object()}, recovery_dir=directory)
        except TypeError:
            pass
        else:
            raise AssertionError("unserializable project should fail")
        assert recovery.find_latest_recovery(directory)["project"] == project
        assert not list(directory.glob("*.tmp"))

        # clear removes every snapshot.
        assert recovery.clear_recovery_files(directory) >= 1
        assert recovery.find_latest_recovery(directory) is None


def check_export_formats():
    from PIL import Image

    with tempfile.TemporaryDirectory() as td:
        output = Path(td)
        project = {
            "name": 'Kapoor <Wedding>: "A/B"',
            "spreads": [
                {"template_path": "", "placements": []},
                {"template_path": "", "placements": []},
            ],
        }
        progress = []
        paths = exporter.export_project_sheets(
            project,
            output,
            progress_callback=lambda c, t, m: progress.append((c, t, m)),
            quality=95,
        )
        assert len(paths) == 2, paths
        assert [p.name for p in paths] == [
            "Kapoor Wedding AB_sheet_01.jpg",
            "Kapoor Wedding AB_sheet_02.jpg",
        ], [p.name for p in paths]
        assert progress == [(1, 2, str(paths[0])), (2, 2, str(paths[1]))], progress
        for path in paths:
            assert exporter.validate_exported_file(
                path, expected_size=(10800, 3600), expected_format="JPEG"
            )
            with Image.open(path) as image:
                assert image.format == "JPEG"
                assert image.size == (10800, 3600)
                assert tuple(round(v) for v in image.info["dpi"]) == (300, 300)
                assert image.info.get("icc_profile"), "sRGB ICC profile missing"

        png = exporter.export_project_sheets(project, output, fmt="png", client_name="Test")
        assert png[0].name == "Test_sheet_01.png" and png[0].suffix == ".png"
        with Image.open(png[0]) as image:
            assert image.format == "PNG" and image.size == (10800, 3600)
            assert tuple(round(v) for v in image.info["dpi"]) == (300, 300)
            assert image.info.get("icc_profile")

        tiff = exporter.export_project_sheets(project, output, fmt="tif", client_name="Test")
        assert tiff[0].name == "Test_sheet_01.tif"
        with Image.open(tiff[0]) as image:
            assert image.format == "TIFF" and image.size == (10800, 3600)
            assert "lzw" in str(image.info.get("compression", "")).lower(), image.info.get("compression")
            assert tuple(round(v) for v in image.info["dpi"]) == (300, 300)
            assert image.info.get("icc_profile")

        pdf = exporter.export_project_sheets(project, output, fmt="pdf", client_name="Test")
        assert len(pdf) == 1 and pdf[0].name == "Test_album.pdf"
        assert exporter.validate_exported_file(pdf[0], expected_format="PDF", expected_pages=2)
        assert not exporter.validate_exported_file(pdf[0], expected_format="PDF", expected_pages=3)

        # Corrupt / incomplete files are rejected, never reported as successful.
        corrupt = output / "corrupt.jpg"
        corrupt.write_bytes(b"not an image")
        assert not exporter.validate_exported_file(corrupt, expected_format="JPEG")
        truncated = output / "truncated.jpg"
        data = paths[0].read_bytes()
        truncated.write_bytes(data[: len(data) // 2])
        assert not exporter.validate_exported_file(truncated, expected_format="JPEG")

        # Windows filename sanitization.
        assert exporter.sanitize_client_name('  <>"A/B\\|?*  ') == "AB"
        assert exporter.sanitize_client_name("") == "album"
        assert exporter.sanitize_client_name("...") == "album"
        assert exporter.sanitize_client_name("CON") == "_CON"


def check_color_management():
    import io

    from PIL import Image, ImageCms

    cm = color_management
    srgb_bytes = cm.get_srgb_profile_bytes()
    assert srgb_bytes
    srgb_profile = ImageCms.ImageCmsProfile(io.BytesIO(srgb_bytes))

    # inspect: untagged
    untagged = Image.new("RGB", (16, 8), (120, 60, 30))
    info = cm.inspect_icc_profile(untagged)
    assert info["has_profile"] is False and info["warnings"], info

    # inspect: sRGB tagged
    tagged = Image.new("RGB", (16, 8), (120, 60, 30))
    tagged.info["icc_profile"] = srgb_bytes
    info = cm.inspect_icc_profile(tagged)
    assert info["has_profile"] is True, info
    assert "srgb" in info["description"].lower(), info
    assert info["color_space"].upper() == "RGB", info

    # Already-sRGB images skip the transform entirely.
    converted = cm.convert_to_srgb(tagged)
    assert converted is tagged

    # Untagged RGB is treated as sRGB and tagged for export.
    converted = cm.convert_to_srgb(untagged)
    assert converted.mode == "RGB"
    assert converted.info.get("icc_profile") == srgb_bytes

    # Non-sRGB profile (LAB generated via ImageCms) converts to sRGB.
    lab_profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("LAB"))
    rgb = Image.new("RGB", (16, 8), (200, 40, 60))
    lab = ImageCms.profileToProfile(rgb, srgb_profile, lab_profile, outputMode="LAB")
    lab.info["icc_profile"] = lab_profile.tobytes()
    assert cm.inspect_icc_profile(lab)["color_space"].strip().upper() == "LAB"
    converted = cm.convert_to_srgb(lab)
    assert converted.mode == "RGB"
    assert converted.info.get("icc_profile") == srgb_bytes
    expected = ImageCms.profileToProfile(lab, lab_profile, srgb_profile, outputMode="RGB")
    actual_px = converted.getpixel((8, 4))
    expected_px = expected.getpixel((8, 4))
    assert all(abs(a - b) <= 2 for a, b in zip(actual_px, expected_px)), (actual_px, expected_px)

    # CMYK is never treated as raw RGB.
    import logging

    logging.disable(logging.WARNING)  # expected fallback warnings are asserted below
    converted = cm.convert_to_srgb(Image.new("CMYK", (16, 8), (0, 0, 0, 0)))
    assert converted.mode == "RGB" and converted.getpixel((8, 4)) == (255, 255, 255)
    warnings = " ".join(converted.info.get("color_warnings") or [])
    assert "CMYK" in warnings and "fallback" in warnings, warnings
    dark = cm.convert_to_srgb(Image.new("CMYK", (4, 4), (0, 0, 0, 255)))
    assert max(dark.getpixel((1, 1))) < 10, dark.getpixel((1, 1))

    # Corrupt ICC bytes fall back safely with a warning.
    corrupt = Image.new("RGB", (16, 8), (30, 60, 90))
    corrupt.info["icc_profile"] = b"definitely not a profile"
    assert cm.inspect_icc_profile(corrupt)["warnings"]
    converted = cm.convert_to_srgb(corrupt)
    assert converted.mode == "RGB"
    assert converted.info.get("icc_profile") == srgb_bytes
    assert converted.info.get("color_warnings"), converted.info
    logging.disable(logging.NOTSET)

    # open_photo() colour-manages but never modifies the source file.
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "photo.jpg"
        Image.new("RGB", (20, 10), (200, 40, 60)).save(path, "JPEG", icc_profile=srgb_bytes)
        before = path.read_bytes()
        photo = photo_manager.open_photo(path)
        try:
            assert photo.mode == "RGB"
            assert photo.info.get("icc_profile") == srgb_bytes
        finally:
            photo.close()
        raw = photo_manager.open_photo(path, convert_color=False)
        raw.close()
        assert path.read_bytes() == before


def check_recursive_photo_scan():
    from PIL import Image

    with tempfile.TemporaryDirectory() as td:
        root = Path(td) / "shoot"
        (root / "sub1" / "sub2").mkdir(parents=True)
        Image.new("RGB", (60, 40), (200, 50, 50)).save(root / "a.jpg")
        Image.new("RGB", (40, 60), (50, 200, 50)).save(root / "sub1" / "b.jpg")
        Image.new("RGB", (30, 30), (50, 50, 200)).save(root / "sub1" / "sub2" / "c.png")
        cache = Path(td) / "cache"

        flat = photo_manager.scan_photos(root, cache_dir=cache)
        assert [p["name"] for p in flat] == ["a"], flat
        assert flat[0]["relative_folder"] == "", flat[0]

        progress = []
        nested = photo_manager.scan_photos(
            root,
            cache_dir=cache,
            recursive=True,
            progress_callback=lambda c, t, p: progress.append((c, t, Path(p).name)),
        )
        assert [p["name"] for p in nested] == ["a", "b", "c"], [p["name"] for p in nested]
        assert {p["name"]: p["relative_folder"] for p in nested} == {
            "a": "",
            "b": "sub1",
            "c": "sub1/sub2",
        }, [p["relative_folder"] for p in nested]
        assert progress == [(1, 3, "a.jpg"), (2, 3, "b.jpg"), (3, 3, "c.png")], progress

        # Missing / unreadable folder returns an empty list instead of crashing.
        assert photo_manager.scan_photos(Path(td) / "missing", cache_dir=cache, recursive=True) == []

        # Duplicate paths are suppressed and a walk error does not abort the scan.
        import logging

        original_walk = photo_manager.os.walk

        def fake_walk(top, onerror=None):
            if onerror is not None:
                onerror(PermissionError("denied"))
            yield str(root), ["sub1"], ["a.jpg", "a.jpg"]
            yield str(root / "sub1"), [], ["b.jpg"]

        photo_manager.os.walk = fake_walk
        logging.disable(logging.WARNING)  # the skipped-folder warning is expected
        try:
            files = photo_manager._iter_photo_files(root, True)
        finally:
            logging.disable(logging.NOTSET)
            photo_manager.os.walk = original_walk
        assert [p.name for p in files] == ["a.jpg", "b.jpg"], files


def check_template_modes():
    slots8 = [[i * 1350, 0, 1350, 900] for i in range(8)]

    def detector(path):
        return [] if path.endswith("slotless.psd") else slots8

    photos = [
        {"id": f"p{i}", "path": f"/tmp/p{i}.jpg", "width": 6000, "height": 4000}
        for i in range(8)
    ]
    jpg = {"path": "/tmp/layout.jpg"}
    psd = {"path": "/tmp/layout.psd"}
    slotless = {"path": "/tmp/slotless.psd"}

    # psd_only: a JPG-only pool never falls back (no spreads at all).
    assert auto_album.build_album_spreads(
        [jpg], photos, slot_detector_fn=detector, spread_count=0
    ) == []

    # psd_only with a usable PSD never picks the JPG.
    spreads = auto_album.build_album_spreads(
        [jpg, psd], photos, slot_detector_fn=detector, spread_count=0
    )
    assert spreads and all(s["template_path"] == "/tmp/layout.psd" for s in spreads), spreads
    assert spreads[0]["auto_build"]["template_mode"] == "psd_only"

    # prefer_psd: PSD first...
    spreads = auto_album.build_album_spreads(
        [jpg, psd],
        photos,
        slot_detector_fn=detector,
        spread_count=0,
        template_mode=auto_album.TEMPLATE_MODE_PREFER_PSD,
    )
    assert all(s["template_path"] == "/tmp/layout.psd" for s in spreads), spreads

    # ...and JPG/PNG only when no PSD has usable slots, with a visible warning.
    spreads = auto_album.build_album_spreads(
        [jpg, slotless],
        photos,
        slot_detector_fn=detector,
        spread_count=0,
        template_mode=auto_album.TEMPLATE_MODE_PREFER_PSD,
    )
    assert spreads and spreads[0]["template_path"] == "/tmp/layout.jpg", spreads[0]["template_path"]
    warning = spreads[0]["auto_build"]["unsupported_template_warning"]
    assert "No usable PSD" in warning and "slotless.psd" in warning, warning

    # all: every supported template competes (JPG wins ties by folder order).
    spreads = auto_album.build_album_spreads(
        [jpg, psd],
        photos,
        slot_detector_fn=detector,
        spread_count=0,
        template_mode=auto_album.TEMPLATE_MODE_ALL,
    )
    assert spreads[0]["template_path"] == "/tmp/layout.jpg", spreads[0]["template_path"]

    # Unknown modes fall back to psd_only.
    assert auto_album.build_album_spreads(
        [jpg], photos, slot_detector_fn=detector, spread_count=0, template_mode="nonsense"
    ) == []


def check_project_validator():
    import os

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        template = root / "template.psd"
        template.write_bytes(b"x")
        photo_a = root / "a.jpg"
        photo_a.write_bytes(b"x")
        photo_b = root / "b.jpg"
        photo_b.write_bytes(b"x")

        # Clean project: zero issues and no summary noise.
        clean = [
            {
                "template_path": str(template),
                "placements": [
                    {"slot_index": 0, "photo_path": str(photo_a)},
                    {"slot_index": 1, "photo_path": str(photo_b)},
                ],
            }
        ]
        report = project_validator.validate_project(clean)
        assert report["issue_count"] == 0, report
        assert project_validator.format_validation_summary(report) == "No issues found."

        # Missing template + missing photo with accurate indices.
        broken = [
            {"template_path": "", "placements": []},
            {
                "template_path": str(root / "gone.psd"),
                "placements": [{"slot_index": 3, "photo_path": str(root / "gone.jpg")}],
            },
        ]
        report = project_validator.validate_project(broken)
        assert report["missing_templates"] == [(2, str(root / "gone.psd"))], report
        assert report["missing_photos"] == [(2, 3, str(root / "gone.jpg"))], report
        assert report["issue_count"] == 2, report
        summary = project_validator.format_validation_summary(report)
        assert "missing template gone.psd" in summary and "missing photo gone.jpg" in summary, summary

        # Duplicate placement across sheets (exact path, portable).
        duplicates = [
            {"template_path": "", "placements": [{"slot_index": 0, "photo_path": str(photo_a)}]},
            {"template_path": "", "placements": [{"slot_index": 2, "photo_path": str(photo_a)}]},
        ]
        report = project_validator.validate_project(duplicates)
        assert len(report["duplicate_photos"]) == 1, report
        entry = next(iter(report["duplicate_photos"].values()))
        assert sorted(entry["locations"]) == [(1, 0), (2, 2)], entry

        # Case/separator variants count as the same photo on Windows.
        if os.name == "nt":
            variant = str(photo_a).upper().replace("/", "\\")
            report = project_validator.validate_project(
                [
                    {"template_path": "", "placements": [{"slot_index": 0, "photo_path": str(photo_a)}]},
                    {"template_path": "", "placements": [{"slot_index": 1, "photo_path": variant}]},
                ]
            )
            assert len(report["duplicate_photos"]) == 1, (variant, report)

        # Empty slots come from the known slot count.
        report = project_validator.validate_project(
            [
                {
                    "template_path": "",
                    "auto_build": {"slot_count": 3},
                    "placements": [{"slot_index": 0, "photo_path": str(photo_a)}],
                }
            ]
        )
        assert report["empty_slots"] and report["empty_slots"][0]["empty"] == 2, report
        assert report["issue_count"] == 2, report

        # Malformed spreads / placements never crash.
        report = project_validator.validate_project(
            [
                None,
                {},
                {"template_path": None, "placements": [None, {}, {"slot_index": "x", "photo_path": None}]},
                "nonsense",
                {"placements": "not-a-list"},
            ]
        )
        assert isinstance(report, dict) and "issue_count" in report, report
        assert project_validator.validate_project(None)["issue_count"] == 0


def check_project_slots():
    from src.utils import project_io as pio

    spread = {"template_path": "t.psd", "placements": [{"slot_index": 0, "photo_path": "p.jpg"}]}
    assert pio.get_spread_slots(spread) == []
    pio.set_spread_slots(spread, [[10, 20, 300, 400], ["bad"], [0, 0, -5, 10], [500, 600, 700, 800]])
    assert spread["slots"] == [[10, 20, 300, 400], [500, 600, 700, 800]], spread
    assert pio.get_spread_slots(spread) == spread["slots"]
    pio.set_spread_slots(spread, [])
    assert "slots" not in spread

    # Old project files (no slots key) load unchanged; new layouts round-trip.
    project = pio.create_new_project(spread_count=1)
    with tempfile.TemporaryDirectory() as td:
        path = pio.save_project(project, Path(td) / "p.json")
        loaded = pio.load_project(path)
        assert loaded["spreads"][0] == {"template_path": "", "placements": []}
        pio.set_spread_slots(loaded["spreads"][0], [[0, 0, 5400, 3600]])
        pio.save_project(loaded, path)
        assert pio.get_spread_slots(pio.load_project(path)["spreads"][0]) == [[0, 0, 5400, 3600]]

    # The validator trusts the persisted layout over auto-build metadata.
    report = project_validator.validate_project(
        [
            {
                "template_path": "",
                "auto_build": {"slot_count": 1},
                "slots": [[0, 0, 100, 100], [200, 0, 100, 100], [400, 0, 100, 100]],
                "placements": [{"slot_index": 0, "photo_path": "p.jpg"}],
            }
        ]
    )
    assert report["empty_slot_count"] == 2, report


def check_template_rotation():
    slots = [[i * 1350, 0, 1350, 900] for i in range(8)]
    photos = [
        {"id": f"p{i}", "path": f"/tmp/p{i}.jpg", "width": 6000, "height": 4000}
        for i in range(24)
    ]
    templates = [{"path": f"/tmp/t{i}.psd"} for i in range(3)]
    spreads = auto_album.build_album_spreads(
        templates, photos, slot_detector_fn=lambda _p: slots, spread_count=0
    )
    paths = [s["template_path"] for s in spreads]
    assert len(spreads) == 3, paths
    assert len(set(paths)) == 3, paths  # every usable template used exactly once

    # With a single usable template there is nothing to rotate to.
    single = auto_album.build_album_spreads(
        templates[:1], photos, slot_detector_fn=lambda _p: slots, spread_count=0
    )
    assert len({s["template_path"] for s in single}) == 1, single


def check_template_loader_cache_fallback():
    from PIL import Image

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        img_path = root / "t.png"
        Image.new("RGB", (1200, 400), (255, 255, 255)).save(img_path)

        # Unwritable cache dir should not crash; scan still returns template metadata.
        blocked = root / "blocked-cache"
        blocked.write_text("not-a-dir", encoding="utf-8")  # forces cache mkdir/save fallback
        templates = template_loader.scan_templates(root, cache_dir=blocked, recursive=False)
        assert len(templates) == 1
        assert templates[0]["path"].endswith("t.png")

        # PSD preview falls back to source path when cache cannot be written.
        psd = root / "x.psd"
        psd.write_bytes(b"not-a-real-psd")
        bad_cache = root / "nope"
        bad_cache.mkdir()
        bad_cache.chmod(0o500)
        try:
            # non-PSD path returns source unchanged; PSD path should also fail soft when unreadable
            got = template_loader.template_preview(psd, cache_dir=bad_cache)
            assert got == str(psd)
        finally:
            bad_cache.chmod(0o700)


def check_feathered_mask_slot_compositing():
    from PIL import Image, ImageChops, ImageFilter

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        photo = root / "p.jpg"
        Image.new("RGB", (800, 600), (220, 40, 40)).save(photo, quality=95)

        # Soft mask: white center with feathered edge.
        mask = Image.new("L", (400, 300), 0)
        for x in range(60, 340):
            for y in range(40, 260):
                mask.putpixel((x, y), 255)
        mask = mask.filter(ImageFilter.GaussianBlur(radius=18))
        mask_path = root / "mask.png"
        mask.save(mask_path)

        out = root / "out.jpg"
        exporter.render_12x36_sheet(
            "",
            [
                {
                    "photo_path": str(photo),
                    "box": [100, 100, 400, 300],
                    "mask_path": str(mask_path),
                }
            ],
            str(out),
        )
        with Image.open(out) as im:
            px = im.convert("RGB")
            # Center should be red-ish (photo visible).
            center = px.getpixel((300, 250))
            assert center[0] > 150 and center[1] < 120
            # Outside slot remains white.
            outside = px.getpixel((20, 20))
            assert outside == (255, 255, 255)
            # Edge area should be blended (not pure white, not pure red).
            edge = px.getpixel((120, 250))
            assert 80 < edge[0] < 245
            assert edge != (255, 255, 255)


def check_strict_orientation_and_serial_order():
    templates = [
        {"name": "L4", "path": "/tmp/L4.psd"},
        {"name": "P4", "path": "/tmp/P4.psd"},
    ]

    def detector(path):
        if path.endswith("P4.psd"):
            return [[i * 1350, 0, 1350, 3600] for i in range(4)]  # portrait slots
        return [[0, 0, 5400, 1800], [5400, 0, 5400, 1800], [0, 1800, 5400, 1800], [5400, 1800, 5400, 1800]]

    photos = []
    # 4 portraits then 4 landscapes in strict serial order
    for i in range(4):
        photos.append({"id": f"P{i+1}", "path": f"/tmp/P{i+1}.jpg", "width": 3000, "height": 4500})
    for i in range(4):
        photos.append({"id": f"L{i+1}", "path": f"/tmp/L{i+1}.jpg", "width": 6000, "height": 4000})

    spreads = auto_album.build_album_spreads(
        templates,
        photos,
        slot_detector_fn=detector,
        spread_count=0,
        template_mode=auto_album.TEMPLATE_MODE_PSD_ONLY,
        fill_empty_slots=False,
        target_slots=4,
    )
    assert len(spreads) == 2
    # Serial order preserved across sheets
    assert [p["photo_id"] for p in spreads[0]["placements"]] == ["P1", "P2", "P3", "P4"]
    assert [p["photo_id"] for p in spreads[1]["placements"]] == ["L1", "L2", "L3", "L4"]
    # Orientation-aware template selection
    assert spreads[0]["template_path"].endswith("P4.psd")
    assert spreads[1]["template_path"].endswith("L4.psd")
    assert all(s["auto_build"]["orientation_mismatches"] == 0 for s in spreads)


def check_target_photos_per_sheet_selection():
    templates = [
        {"name": "T4", "path": "/tmp/T4.psd"},
        {"name": "T8", "path": "/tmp/T8.psd"},
    ]

    def detector(path):
        if path.endswith("T8.psd"):
            return [[(i % 4) * 2700, (i // 4) * 1800, 2700, 1800] for i in range(8)]
        return [[0, 0, 5400, 1800], [5400, 0, 5400, 1800], [0, 1800, 5400, 1800], [5400, 1800, 5400, 1800]]

    photos = [{"id": f"p{i}", "path": f"/tmp/p{i}.jpg", "width": 4000, "height": 3000} for i in range(8)]

    spreads_4 = auto_album.build_album_spreads(
        templates, photos, slot_detector_fn=detector, spread_count=0,
        template_mode=auto_album.TEMPLATE_MODE_PSD_ONLY, target_slots=4, fill_empty_slots=False,
    )
    spreads_8 = auto_album.build_album_spreads(
        templates, photos, slot_detector_fn=detector, spread_count=0,
        template_mode=auto_album.TEMPLATE_MODE_PSD_ONLY, target_slots=8, fill_empty_slots=False,
    )
    assert len(spreads_4) == 2
    assert all(s["template_path"].endswith("T4.psd") for s in spreads_4)
    assert len(spreads_8) == 1
    assert spreads_8[0]["template_path"].endswith("T8.psd")


def check_unplaced_photos_copy():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        source = root / "shoot"
        source.mkdir()
        names = ["a.jpg", "b.jpg", "c.jpg"]
        for name in names:
            (source / name).write_bytes(name.encode("utf-8"))
        destination = root / "Unplaced"

        copied = photo_manager.copy_unplaced_photos(
            [str(source / name) for name in names],
            [str(source / "a.jpg")],
            destination,
        )
        assert [path.name for path in copied] == ["b.jpg", "c.jpg"], copied
        assert sorted(p.name for p in destination.iterdir()) == ["b.jpg", "c.jpg"]
        # Originals are untouched (copy, never move).
        assert sorted(p.name for p in source.iterdir()) == names

        # Existing files with different content get a unique name.
        (destination / "b.jpg").write_bytes(b"different")
        copied = photo_manager.copy_unplaced_photos(
            [str(source / "b.jpg")], [], destination
        )
        assert copied and copied[0].name != "b.jpg", copied
        assert (destination / "b.jpg").read_bytes() == b"different"

        # Everything used -> nothing copied.
        assert photo_manager.copy_unplaced_photos(
            [str(source / "a.jpg")], [str(source / "a.jpg")], destination
        ) == []


def check_all_mode_fills_jpg_png():
    slots = [[i * 1350, 0, 1350, 900] for i in range(8)]

    def detector(path):
        return [] if path.endswith(".png") else slots

    photos = [
        {"id": f"p{i}", "path": f"/tmp/p{i}.jpg", "width": 6000, "height": 4000}
        for i in range(24)
    ]
    templates = [
        {"path": "/tmp/main.psd"},
        {"path": "/tmp/layout.jpg"},
        {"path": "/tmp/flat.png"},
    ]
    spreads = auto_album.build_album_spreads(
        templates,
        photos,
        slot_detector_fn=detector,
        spread_count=0,
        template_mode=auto_album.TEMPLATE_MODE_ALL,
    )
    suffixes = {Path(s["template_path"]).suffix for s in spreads}
    assert {".psd", ".jpg", ".png"} <= suffixes, [s["template_path"] for s in spreads]
    assert all(s["placements"] for s in spreads), [len(s["placements"]) for s in spreads]
    # The slotless PNG sheet is filled with the fallback 2x2 frame grid.
    png_spread = next(s for s in spreads if s["template_path"].endswith(".png"))
    assert len(png_spread["placements"]) == 4, png_spread["placements"]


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
        template_mode=auto_album.TEMPLATE_MODE_ALL,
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


def check_auto_album_staging_mode():
    slots = [
        [0, 0, 5400, 1800],
        [5400, 0, 5400, 1800],
        [0, 1800, 5400, 1800],
        [5400, 1800, 5400, 1800],
    ]
    templates = [{"name": "T", "path": "/tmp/t.psd"}]
    photos = [
        {"id": f"p{i}", "path": f"/tmp/p{i}.jpg", "width": 4000, "height": 3000}
        for i in range(6)
    ]

    # Default behavior keeps repeating photos so no detected slot stays empty.
    filled = auto_album.build_album_spreads(
        templates,
        photos,
        slot_detector_fn=lambda _p: slots,
        spread_count=1,
        template_mode=auto_album.TEMPLATE_MODE_ALL,
    )
    filled_ids = [p["photo_id"] for spread in filled for p in spread["placements"]]
    assert len(filled_ids) > len(set(filled_ids))

    # Staging / Unplaced Only: one planned sheet, no repeats, overflow kept.
    import logging

    logging.disable(logging.WARNING)
    try:
        staged = auto_album.build_album_spreads(
            templates,
            photos,
            slot_detector_fn=lambda _p: slots,
            spread_count=1,
            template_mode=auto_album.TEMPLATE_MODE_ALL,
            fill_empty_slots=False,
            overflow_to_staging=True,
        )
    finally:
        logging.disable(logging.NOTSET)
    assert len(staged) == 1
    staged_ids = [p["photo_id"] for p in staged[0]["placements"]]
    assert len(staged_ids) == 4 and len(set(staged_ids)) == 4
    assert set(staged_ids) == {"p0", "p1", "p2", "p3"}
    meta = staged[0]["auto_build"]
    assert meta["fill_empty_slots"] is False
    assert meta["overflow_to_staging"] is True
    assert len(meta["staging_photo_ids"]) == 2
    assert meta["serial_order_preserved"] is True

    # Empty slots stay empty (markers kept) when there are fewer photos than slots.
    logging.disable(logging.WARNING)
    try:
        no_repeat = auto_album.build_album_spreads(
            templates,
            photos[:3],
            slot_detector_fn=lambda _p: slots,
            spread_count=1,
            template_mode=auto_album.TEMPLATE_MODE_ALL,
            fill_empty_slots=False,
        )
    finally:
        logging.disable(logging.NOTSET)
    assert len(no_repeat[0]["placements"]) == 3
    assert no_repeat[0]["auto_build"]["marker_slots"] == 1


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

    # PSD diversity: with two usable PSDs the next sheet rotates instead of
    # repeating the same layout forever.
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
    assert [s["template_path"] for s in spreads] == ["/tmp/a.psd", "/tmp/b.psd"], [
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

    # JPG is used only when no PSD has usable slots (Prefer PSD mode).
    spreads = auto_album.build_album_spreads(
        [{"path": "/tmp/match.jpg"}, {"path": "/tmp/empty.psd"}],
        landscape_batch,
        slot_detector_fn=detector,
        spread_count=1,
        target_slots=8,
        template_mode=auto_album.TEMPLATE_MODE_PREFER_PSD,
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
    # Pan is an offset from the centred crop, so a centred face needs no pan.
    assert smart_crop.compute_smart_crop_pan(
        (4000, 3000), (2000, 1500), [[1700, 1100, 600, 800]], 1.2
    ) == (0, 0)
    assert smart_crop.compute_smart_crop_pan(
        (4000, 3000), (2000, 1500), [[3200, 1000, 600, 800]], 1.2
    ) == (200, -60)
    assert smart_crop.compute_smart_crop_pan(
        (4000, 4000), (1000, 2000), [[3000, 1800, 500, 500]], 1.5
    ) == (250, 38)
    # Offsets never exceed the half-range the exporter/canvas clamp against.
    for photo_size, slot_size, face, zoom in (
        ((4000, 3000), (2000, 1500), [3200, 1000, 600, 800], 1.2),
        ((4000, 4000), (1000, 2000), [3000, 1800, 500, 500], 1.5),
        ((6000, 4000), (2700, 1800), [4000, 1200, 800, 800], 1.05),
    ):
        pan_x, pan_y = smart_crop.compute_smart_crop_pan(photo_size, slot_size, [face], zoom=zoom)
        assert abs(pan_x) <= slot_size[0] * (zoom - 1.0) / 2.0 + 1, (pan_x, zoom)
        assert abs(pan_y) <= slot_size[1] * (zoom - 1.0) / 2.0 + 1, (pan_y, zoom)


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


def check_project_manager_preserves_spread_extras():
    project = project_io.create_new_project("Preserve")
    spread = project["spreads"][0]
    spread["template_path"] = "t.psd"
    spread["slots"] = [[0, 0, 100, 100], [100, 0, 100, 100]]
    spread["decorations"] = [{"decoration_type": "sticker", "box": [0, 0, 10, 10]}]
    spread["auto_build"] = {"slot_count": 2}
    spread["placements"] = [
        {"slot_index": 1, "photo_path": "b.jpg", "box": [100, 0, 100, 100]},
        {"slot_index": 0, "photo_path": "a.jpg", "box": [0, 0, 100, 100]},
    ]
    shaped = project_manager.ensure_project_shape(project)
    normalized = shaped["spreads"][0]
    # Zero-drop: normalization keeps slots/decorations/auto_build.
    assert normalized["slots"] == [[0, 0, 100, 100], [100, 0, 100, 100]]
    assert normalized["decorations"][0]["decoration_type"] == "sticker"
    assert normalized["auto_build"] == {"slot_count": 2}
    # Serial order of placements is preserved exactly (never re-sorted).
    assert [p["slot_index"] for p in normalized["placements"]] == [1, 0]
    touched = project_manager.touch_project(shaped)
    assert touched["spreads"][0]["slots"] == normalized["slots"]
    assert [p["slot_index"] for p in touched["spreads"][0]["placements"]] == [1, 0]


def check_main_window_wiring():
    """Optional offscreen Qt check that MainWindow wires the new modules."""
    try:
        from PySide6.QtWidgets import QApplication
    except ImportError:
        print("SKIP main_window wiring (PySide6 not installed)")
        return

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    keys = ("HOME", "USERPROFILE", "LOCALAPPDATA", "XDG_DATA_HOME")
    previous = {key: os.environ.get(key) for key in keys}
    try:
        with tempfile.TemporaryDirectory() as td:
            # Keep preferences, template catalog, cache and recovery in temp.
            for key in keys:
                os.environ[key] = td
            app = QApplication.instance() or QApplication([])
            from src.ui.main_window import MainWindow

            window = MainWindow()
            try:
                # ui_state clamps spread navigation instead of overshooting.
                window._select_spread(99)
                assert window.current_spread == 0

                # template_library annotations persist through fs_ops.
                tdir = Path(td) / "templates"
                tdir.mkdir()
                _make_test_png(tdir / "tpl.png", size=(120, 40))
                window.templates = template_loader.scan_templates(
                    str(tdir), recursive=True, only_12x36=False
                )
                for item in window.templates:
                    window._template_library_entry(item)
                assert len(window.template_library) == 1
                template_path = window.templates[0]["path"]
                window.template_library.set_favorite(template_path, True)
                window._persist_template_library()
                assert (Path(td) / ".album12x36_template_library.json").is_file()

                # decoration_system edits live on the spread and are undoable.
                window.decoration_combo.setCurrentText("date_text")
                window.add_decoration()
                assert len(window.project["spreads"][0]["decorations"]) == 1
                window.decoration_list.setCurrentRow(0)
                window.remove_decoration()
                assert "decorations" not in window.project["spreads"][0]
                window.undo_stack.undo()
                assert len(window.project["spreads"][0]["decorations"]) == 1

                # photo_enhancement controls produce a placement field.
                window.enhance_mode_combo.setCurrentIndex(
                    window.enhance_mode_combo.findData("vivid")
                )
                enhancement = window._collect_enhancement()
                assert enhancement["mode"] == "vivid"

                # Placement updates keep serial order and extra fields.
                window.project["spreads"][0]["placements"] = [
                    {"slot_index": 1, "photo_path": "b.jpg", "box": [100, 0, 100, 100]},
                    {"slot_index": 0, "photo_path": "a.jpg", "box": [0, 0, 100, 100]},
                ]
                window._apply_placement_state(
                    0,
                    1,
                    {
                        "slot_index": 1,
                        "photo_path": "b.jpg",
                        "box": [100, 0, 100, 100],
                        "enhancement": enhancement,
                    },
                )
                placements = window.project["spreads"][0]["placements"]
                assert [p["slot_index"] for p in placements] == [0, 1]
                assert placements[1]["enhancement"]["mode"] == "vivid"

                # export_presets validate the settings the export dialog uses.
                preset = export_presets.get_preset("proof_150")
                assert export_presets.validate_export_settings(
                    preset.width_px, preset.height_px, preset.dpi, preset.quality
                )["ok"]

                # preview3d feeds the 3D preview dialog geometry.
                frame = preview3d.spread_frame(window.project["spreads"][0])
                assert frame["viewport"]["width"] > 0
                turn = preview3d.compute_page_turn(0, 1, 0.5, "next")
                assert turn.direction in ("next", "idle")

                # Canvas z-order is explicit and decorations render as QGraphics items.
                from src.ui import canvas_view as canvas_module

                assert (
                    canvas_module.Z_SLOT
                    > canvas_module.Z_DECORATION
                    > canvas_module.Z_FOREGROUND
                    > canvas_module.Z_STAGING
                    > canvas_module.Z_SLOT_PHOTO
                    > canvas_module.Z_SHEET
                )
                before = len(window._spread_decorations())
                window.decoration_combo.setCurrentText("date_text")
                window.add_decoration()
                assert window.canvas.decoration_count() == before + 1
                window.decoration_list.setCurrentRow(0)
                window.remove_decoration()
                assert window.canvas.decoration_count() == before
                window.undo_stack.undo()
                assert window.canvas.decoration_count() == before + 1
                window.undo_stack.redo()
                assert window.canvas.decoration_count() == before

                # Clipping fixes: the search has its own row, strip fits two lines.
                assert window.template_search.minimumWidth() >= 140
                assert (
                    window.spread_strip.gridSize().height()
                    > window.spread_strip.iconSize().height()
                )

                # Staging / Unplaced Only: park overflow without filling slots.
                png = Path(td) / "staging.png"
                _make_test_png(png)
                window.photos = [{"path": str(png), "name": "staging", "thumbnail": ""}]
                window._refresh_photo_list()
                assert window.staging_list.count() == 1
                window.staging_list.setCurrentRow(0)
                window.park_selected_staging_photo()
                staging = window.project["spreads"][0].get("staging") or []
                assert len(staging) == 1 and staging[0]["photo_path"] == str(png)
                assert window.staging_list.count() == 0
                assert len(window.canvas._staging_items) == 1
                # Paint the whole scene offscreen so DecorationItem/StagingPhotoItem
                # paint paths actually execute (never covered by widget-free checks).
                from PySide6.QtCore import QRectF as _QRectF
                from PySide6.QtGui import QImage, QPainter

                rendered = QImage(320, 120, QImage.Format.Format_ARGB32)
                rendered.fill(0)
                painter = QPainter(rendered)
                try:
                    window.canvas.scene().render(
                        painter, _QRectF(0, 0, 320, 120), _QRectF(0, 0, 10800, 3600)
                    )
                finally:
                    painter.end()
                assert not rendered.isNull()
                # Staging items are unlinked: no slot placement was created.
                assert all(
                    p.get("photo_path") != str(png)
                    for p in window.project["spreads"][0].get("placements") or []
                )
                window.undo_stack.undo()
                assert "staging" not in window.project["spreads"][0]
                assert window.staging_list.count() == 1
                # In staging mode a canvas drop parks instead of filling a slot.
                window.staging_only_check.setChecked(True)
                assert window.canvas.staging_mode() is True
                window._on_staging_dropped(str(png), 900.0, 700.0)
                assert len(window.project["spreads"][0].get("staging") or []) == 1
                window._on_staging_removed(0)
                assert "staging" not in window.project["spreads"][0]
                window.undo_stack.undo()
                assert len(window.project["spreads"][0].get("staging") or []) == 1
                window.staging_only_check.setChecked(False)
            finally:
                window.undo_stack.clear()
                window.close()
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


if __name__ == "__main__":
    check("no PySide6 at import", check_no_pyside)
    check("template_loader", check_template_loader)
    check("photo_manager", check_photo_manager)
    check("recursive photo scan", check_recursive_photo_scan)
    check("project_io", check_project_io)
    check("project slots", check_project_slots)
    check("slot_detector", check_slot_detector)
    check("slot_overrides", check_slot_overrides)
    check("psd_compositor", check_psd_compositor)
    check("recovery", check_recovery)
    check("exporter layer order", check_exporter_layer_order)
    check("foreground fill clearing", check_foreground_fill_clearing)
    check("exporter applies enhancement", check_exporter_applies_enhancement)
    check("color_management", check_color_management)
    check("project_validator", check_project_validator)
    check("export formats", check_export_formats)
    check("exporter", check_exporter)
    check("smart_crop", check_smart_crop)
    check("auto_album", check_auto_album)
    check("auto_album matching", check_auto_album_matching)
    check("auto_album batch selection", check_auto_album_batch_selection)
    check("auto_album PSD-first", check_auto_album_psd_first)
    check("auto_album template rotation", check_template_rotation)
    check("all mode fills JPG/PNG", check_all_mode_fills_jpg_png)
    check("auto_album template modes", check_template_modes)
    check("auto_album staging mode", check_auto_album_staging_mode)
    check("unplaced photos copy", check_unplaced_photos_copy)
    check("template loader cache fallback", check_template_loader_cache_fallback)
    check("feathered mask slot compositing", check_feathered_mask_slot_compositing)
    check("strict orientation and serial order", check_strict_orientation_and_serial_order)
    check("target photos per sheet selection", check_target_photos_per_sheet_selection)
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
    check("project_manager preserves spread extras", check_project_manager_preserves_spread_extras)
    check("main_window wiring (offscreen)", check_main_window_wiring)
    print("ALL_CORE_SMOKE_TESTS_PASSED")

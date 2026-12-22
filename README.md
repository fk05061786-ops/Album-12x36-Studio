# Album 12x36 Studio

Local-first Python project for building 12x36 inch wedding/event album sheets from local PSD/PNG templates and local photo folders.

## Status (Termux mobile pass)

- Core logic is implemented in `src/core/` and kept PySide6-free for headless testing.
- Parts 1-12 mobile-compatible core/data slices have code + smoke tests in this repo history.
- Windows GUI runtime, PSD visual QA on Windows, and PyInstaller packaging remain **PC_PENDING / NOT_RUN** in this Termux environment.

## Print contract

- Sheet: `12x36 inches`
- Output: `10800 x 3600 px` (300 DPI), RGB JPEG (quality 95 default)

## Key modules

- `src/core/template_loader.py` - template scan/metadata/preview helpers
- `src/core/photo_manager.py` - photo scan/EXIF-safe open helpers
- `src/core/slot_detector.py` / `slot_overrides.py` - slot detection and manual override persistence
- `src/core/smart_crop.py` / `auto_album.py` / `layout_engine.py` - crop/auto-build/conflict-aware layout
- `src/core/photo_enhancement.py` / `decoration_system.py` - enhancement + decoration data
- `src/core/template_library.py` - template catalog/search/tags/favorites/recent (Part 7)
- `src/core/project_manager.py` - project shape/spread ops/recent/backup helpers (Part 8)
- `src/core/export_presets.py` - export preset/validation/planning (Part 9)
- `src/core/exporter.py` - 12x36 render/export (Pillow/psd-tools lazy)
- `src/core/preview3d.py` - 3D preview geometry/sequence logic (Part 12, no GUI)
- `src/utils/project_io.py` / `fs_ops.py` - JSON project IO (atomic save) + fs helpers (Part 10)
- `src/utils/qt_compat.py` / `src/ui/ui_state.py` - Qt-safe runtime probe and pure UI state helpers (Part 11)
- `src/ui/*` - PySide6 UI (Windows runtime)

## Headless checks (Termux)

```sh
python3 -m py_compile $(find src tests -name '*.py' -print | sort)
python3 tests/smoke_test_core.py
```

## Windows handoff

See `README_WINDOWS.md` and `WINDOWS_HANDOFF.md`.

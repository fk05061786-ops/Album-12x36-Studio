# Changelog

## Unreleased / mobile Termux pass

### Part 7 - Template Library (core)
- Added `src/core/template_library.py` for template catalog entries, search/filter, favorites, tags, recent list, folder scan, and JSON roundtrip.
- Added smoke coverage in `tests/smoke_test_core.py`.

### Part 8 - Project Management (core)
- Added `src/core/project_manager.py` for project shape normalization, spread duplicate/move/delete (keeps at least one spread), recent-project registry, backups, and safe load/save.
- Preserves spread order and existing placement data (zero-drop oriented).

### Part 9 - Professional Export (core)
- Added `src/core/export_presets.py` for print/proof/web preset metadata, 12x36/300DPI validation, and export path planning.
- Existing exporter keeps 10800x3600 JPG export contract.

### Part 10 - Performance & Stability (core/utils)
- Added `src/utils/fs_ops.py` (atomic text/bytes writes, file fingerprint helper).
- `src/utils/project_io.py` now saves project JSON atomically.
- Added smoke coverage.

### Part 11 - Qt UI core/non-GUI helpers
- Added `src/utils/qt_compat.py` to detect/report PySide6 availability without importing PySide6 at module import time.
- Added `src/ui/ui_state.py` for pure selection/paging/summary helpers (testable headless).
- Actual Qt widgets/windows behavior remains Windows-only verification.

### Part 12 - 3D Album Preview data/logic
- Added `src/core/preview3d.py` for deterministic page-turn geometry and preview frame/sequence data (no GUI dependency).
- Real 3D rendering/integration is PC_PENDING.

## Validation
- `python3 -m py_compile $(find src tests -name '*.py' -print | sort)` PASS
- `python3 tests/smoke_test_core.py` PASS (`ALL_CORE_SMOKE_TESTS_PASSED`)
- Windows GUI/PSD visual/PyInstaller checks: **PC_PENDING / NOT_RUN** (Termux)

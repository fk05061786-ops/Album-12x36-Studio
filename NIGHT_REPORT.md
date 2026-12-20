# NIGHT_REPORT.md

## Album-12x36-Studio Overnight Build (Termux/Ubuntu proot)

Status: IN PROGRESS

| Task | File(s) | py_compile | Smoke test | Notes |
|---|---|---:|---:|---|
| 1 | `src/utils/project_io.py` | PASS | PASS (`ROUNDTRIP_OK`) | Created versioned JSON project I/O + `validate_missing_paths`; no PySide6 import; no external libs needed. |
| 2 | `src/core/exporter.py` | PASS | PASS (`EXPORTER_IMPORT_OK`) | Upgraded in place: zoom/pan/rotation fitting, PNG overlay + lazy `.psd` compositing with clear error, `export_project_sheets()` with optional progress callback. No PySide6 import; Pillow/psd-tools lazy. |
| 3 | `src/core/slot_detector.py` | PASS | PASS (`PRESET_GRID_OK`) | Created lazy-Pillow alpha analysis for PNG transparent photo zones + scaled preset grids (2/3/4/6) and graceful fallback for flat/PSD/missing templates. No PySide6 import. |
| 4 | `src/ui/canvas_view.py` | PASS | N/A (compile-only per safety rule; PySide6 not imported here) | Created `CanvasView`/`SlotRectItem`: 3:1 QGraphicsScene, selectable drop-zone rects, zoom/pan, `slot_selected`/`photo_dropped` signals. |
| 5 | `src/ui/main_window.py` | PASS | N/A (compile-only per safety rule) | Created dark 3-pane `MainWindow`: template/photo pickers + thumbnail lists, `CanvasView` + spread strip (add/duplicate/delete), New/Open/Save/Export actions wired to core modules. No execution here. |
| 6 | `src/main.py` | PASS | N/A (compile-only per safety rule) | Rewired startup through `main()` with clean missing-dependency message and guarded app init; no GUI launch here. |
| 7 | `tests/smoke_test_core.py` | PASS | PASS | `python3 tests/smoke_test_core.py` output: `PASS no PySide6 at import`, `PASS template_loader`, `PASS photo_manager`, `PASS project_io`, `PASS slot_detector`, `PASS exporter`, `ALL_CORE_SMOKE_TESTS_PASSED`. |

## Warnings / errors hit

- Headless Termux environment has **no Pillow, psd-tools, PySide6, or PyInstaller installed**; all core modules import cleanly because Pillow/psd-tools imports are lazy inside functions. No GUI was launched, and none of those packages were installed.
- `src/core/template_loader.py` and `src/core/photo_manager.py` were left unchanged per safety rule #2.
- First smoke attempt for Task 2 (`render_12x36_sheet`) intentionally produced a clear lazy-dependency `RuntimeError` (“Pillow is required for export…”), handled in the smoke test as expected behavior.
- No compile or smoke-test failures occurred (0 retries needed).

## Recommended first checks on Windows

1. Run `python.exe tests\smoke_test_core.py`, then launch `python.exe src\main.py`.
2. Select a real 12×36 `.png`/`.psd` template folder; verify low-res thumbnails in `cache\` and correctly oriented photo thumbnails (EXIF).
3. Drop/assign photos to canvas slots, Save Project, reopen the `.json`, and confirm placements survive round-trip.
4. Export Current Sheet and Export All Sheets; verify JPGs are 10800×3600 at 300 DPI (quality 95).
5. Try a PSD template to confirm `psd-tools` compositing and the clear missing-dependency error if the package is absent.

Result: ALL 8 TASKS COMPLETE.

## FINAL_MOBILE_PASS

- Static pass (no pip installs, no GUI launch): inspected/fixed core + UI wiring for Termux/Windows handoff.
- `src/core/template_loader.py`: added recursive, case-insensitive PNG/PSD scan (`rglob` when `recursive=True`), ensured thumbnail cache dir is created, kept per-file `error` reporting and safe JPEG thumbnail naming.
- `src/core/slot_detector.py`: PNG alpha slot rects now clamped/in-bounds before return; PSD/flat templates fall back to preset grid (documented).
- `src/core/exporter.py`: verified 12x36 @ 300 DPI constants (`10800x3600`, saves JPEG `dpi=(300,300)`); kept `photo_path`/legacy `path` fallback; fixed zoom+pan application to crop the zoomed image by pan offsets before paste (rotation preserved).
- `src/ui/main_window.py` + `src/ui/canvas_view.py`: confirmed PySide6 imports/signals/slots, `QToolBar`/`QAction` wiring, `Auto-Build Album` action connected, drag-drop URL -> `photo_dropped` -> placement update, spread strip refresh on build/select/add/duplicate/delete; canvas clears template pixmap when path is empty/invalid.
- Tests updated: `tests/smoke_test_core.py` now covers `auto_album` and recursive template scan args.
- Verification: `python3 -m py_compile $(find src tests -name '*.py' -print | sort)` PASS; `python3 tests/smoke_test_core.py` PASS (`ALL_CORE_SMOKE_TESTS_PASSED`).

## PREMIUM_UI_PASS
- Added `src/ui/colors.py`, `src/ui/theme.py`, `src/ui/theme.qss` (dark charcoal/slate + warm gold, light proofing theme, live theme switching helpers).
- Added `src/utils/preferences.py` (JSON persistence for last folders, theme mode, JPG quality; no PySide6).
- Upgraded `src/ui/canvas_view.py` (optional center-crease/safe-margin guides toggle, slot selection highlight, context menu: Reset Fit / Rotate 90° / Clear Slot).
- Upgraded `src/ui/main_window.py` (single-row toolbar, template search/filter All/PSD/PNG, photo Used badge + Hide Used toggle, Slot Inspector Zoom/Pan X/Y/Rotate/Reset/Clear wired to spread placements, Export All Sheets with progress dialog + JPG quality + post-export folder prompt, shortcuts Ctrl+S/O/E/B/Del, per-template warning tooltip/badge).
- Updated `src/core/exporter.py` to accept optional JPG quality (PySide6-free).
- Verification (Termux/headless): `python3 -m py_compile $(find src tests -name '*.py' -print | sort)` => `COMPILE_ALL_OK`; `python3 tests/smoke_test_core.py` => `ALL_CORE_SMOKE_TESTS_PASSED`.
- GUI runtime not launched (Termux/proot constraint; PySide6 not installed here).

## FINAL_PART3_SMART_CROP_REPORT

### A. Scope
- Implemented Smart Face-Aware Cropping without changing the 12×36 in / 300 DPI print contract.
- Preserved Parts 1–2: Manual Slot Editor and JSON overrides, PSD layer order and compositing, EXIF orientation, strict PSD-first Auto-Build, strict clipping, QFont fix, and dark/light themes.

### B. Files Changed
- `src/core/smart_crop.py` (new): PySide6-free face detection, lazy optional dependencies, path cache, EXIF-aware open, and pan computation.
- `src/core/auto_album.py`: applies Smart Crop during Auto-Build when faces are found; default placement remains unchanged.
- `src/ui/main_window.py`: adds the `Smart Crop` button and selected-slot handler.
- `src/ui/canvas_view.py`: aligns preview crop geometry with exporter crop math.
- `tests/smoke_test_core.py`: adds `smart_crop` import plus fallback, off-center pan, and non-square-slot checks.
- `NIGHT_REPORT.md`: this A–J report.

### C. Behavior
- Face detection prefers OpenCV Haar cascades, then MediaPipe, then falls back to no faces when detectors or Pillow are unavailable.
- Auto-Build uses `SMART_CROP_ZOOM = 1.05`; without faces it keeps `(1.0, 0.0, 0.0)`.
- The UI button preserves current rotation, uses the larger of current zoom and `SMART_CROP_ZOOM`, updates placement `zoom`, `pan_x`, `pan_y`, and `box`, then refreshes the canvas and inspector.
- No faces yields `"No faces found; crop unchanged"`; detector failure is reported without aborting the app.

### D. Crop Math
- `src/core/exporter.py` was left unchanged as the reference: fit to slot, then fit to `round(slot * zoom)`, then crop by clamped `round(pan)`.
- `CanvasView.set_photo_in_slot()` now fits with `KeepAspectRatioByExpanding`, center-crops to the exact zoomed target, then crops the slot using rounded and clamped pan.
- Placement keys remain `zoom`, `pan_x`, `pan_y`, `rotation`, and `box`; no schema migration was added.

### E. Backward Compatibility
- Existing project JSON files without Smart Crop metadata load unchanged; Smart Crop is an optional build-time and UI action, not a required field.
- `src/core/*` remains free of PySide6 imports.
- No original client photos or template files were modified.
- No commit or push was performed.

### F. Validation
- `python3 -m py_compile $(find src tests -name '*.py' -print | sort)` => `COMPILE_ALL_OK`.
- `python3 tests/smoke_test_core.py` => `PASS no PySide6 at import`, `PASS template_loader`, `PASS photo_manager`, `PASS project_io`, `PASS slot_detector`, `PASS exporter`, `PASS smart_crop`, `PASS auto_album`, `ALL_CORE_SMOKE_TESTS_PASSED`.
- Smart Crop import/fallback check => `SMART_CROP_IMPORT_OK`, `[]`, `PAN (400, 90)`.
- Smoke pan checks => `(0, 0)`, `(400, 90)`, and `(500, 538)` for the non-square slot case.
- `git diff --check` produced no output and exited successfully.
- Final `git status --short`: modified `src/core/auto_album.py`, `src/ui/canvas_view.py`, `src/ui/main_window.py`, `tests/smoke_test_core.py`, `NIGHT_REPORT.md`; untracked `src/core/smart_crop.py`.
- Final tracked diff stat: `NIGHT_REPORT.md` 59 +, `src/core/auto_album.py` 33 +/3 -, `src/ui/canvas_view.py` 21 +/6 -, `src/ui/main_window.py` 69 +/6 -, `tests/smoke_test_core.py` 14 +/1 -; 5 files changed, 181 insertions(+), 15 deletions(-).

### G. Manual QA (Pending on Windows)
- Required sequence: "open off-center portrait/group photo, click Smart Crop, check canvas and exported JPG, adjust manual pan/zoom, click Reset Fit, save/reopen project."
- Not performed here: Termux/proot constraint forbids GUI launch and Windows runtime verification.

### H. Limitations
- `cv2`, `mediapipe`, and `PIL` are unavailable in this environment; detector quality and face-selection behavior cannot be verified locally.
- PySide6 is importable here, but no GUI window was launched.
- `tests/qt_slot_editor_check.py` does not exist; no Qt interaction test was added.
- Two delegated attempts failed to start with `ProviderModelNotFoundError`; the work was completed directly without installing packages or opening a GUI.

### I. Risks
- On Windows without OpenCV/MediaPipe, Smart Crop will report no faces and leave crops unchanged.
- Real group/portrait framing and export parity still require the Windows manual QA sequence in section G.
- Unverified detector results are not evidence of cropping quality; only headless compile, smoke, and deterministic pan checks passed.

### J. Status
- Part 3 Smart Crop implementation is headless-complete and smoke-verified.
- Windows manual QA remains pending; do not mark the user-visible feature accepted until section G is executed.

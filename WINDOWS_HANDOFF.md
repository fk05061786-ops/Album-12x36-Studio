# Windows Handoff (PC_REQUIRED)

This handoff is for finishing and validating Windows-only runtime behavior after the Termux/mobile core pass.

## 1) Environment
- Windows 10/11
- Python 3.12 (`C:\Users\asus\AppData\Local\Programs\Python\Python312\python.exe`)
- Install deps:
  ```bat
  C:\Users\asus\AppData\Local\Programs\Python\Python312\python.exe -m pip install -r requirements.txt
  ```

## 2) Run checks
```bat
C:\Users\asus\AppData\Local\Programs\Python\Python312\python.exe -m py_compile src\main.py
C:\Users\asus\AppData\Local\Programs\Python\Python312\python.exe tests\smoke_test_core.py
C:\Users\asus\AppData\Local\Programs\Python\Python312\python.exe src\main.py
```

## 3) Must-verify Windows behaviors (PC_PENDING)
- PySide6 GUI launches without import/runtime errors.
- Template/photo pickers, drag-drop, spread strip, slot selection, inspector controls.
- PSD templates render with correct background/foreground layer behavior (frames above photos).
- Auto-build preserves serial order and zero-drop behavior; no photos silently skipped.
- Smart Crop / manual crop / zoom / pan / rotation parity with export.
- Save/Open project roundtrip including missing-path reporting.
- Export Current/All sheets: `10800x3600`, 300 DPI, JPG quality setting honored.
- Recent projects/backups UX (new core helpers added) wired and validated.

## 4) Mobile pass completed (safe on Termux)
- Part 7: template library core (`src/core/template_library.py`)
- Part 8: project management core (`src/core/project_manager.py`)
- Part 9: export presets/planning (`src/core/export_presets.py`)
- Part 10: atomic fs ops + atomic project save (`src/utils/fs_ops.py`, `src/utils/project_io.py`)
- Part 11: Qt compat probe + pure UI state (`src/utils/qt_compat.py`, `src/ui/ui_state.py`)
- Part 12: 3D preview data/logic (`src/core/preview3d.py`)

## 5) Packaging (PC only)
```bat
C:\Users\asus\AppData\Local\Programs\Python\Python312\python.exe -m PyInstaller --noconfirm --clean --onefile --name Album12x36Studio src\main.py
```
Then smoke-run `dist\Album12x36Studio.exe`.

## 6) Status labels
- Termux/headless checks: PASS (py_compile + smoke tests)
- Windows GUI/visual/packaging: **PC_PENDING / NOT_RUN**

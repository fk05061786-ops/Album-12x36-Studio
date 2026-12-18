# AGENTS.md — Album-12x36-Studio

## Overview
Windows desktop application for fast local 12×36 inch wedding/event album design using existing local `.PSD` and `.PNG` templates and client photo folders. Zero cloud uploads; all storage stays local.

## Target Environment
- **Development (Phase 1):** Termux / Ubuntu proot via OpenCode — write modular Python code, core logic, and headless tests only. Do NOT launch `PySide6` GUI windows inside Termux/Ubuntu proot.
- **Execution & Packaging (Phase 2):** Windows PC (`Python 3.12`, `PySide6`, `Pillow`, `psd-tools`, `PyInstaller`).

## Architecture Rules
1. Keep **core logic** (`src/core/`) independent of `PySide6` so it can be tested headlessly.
2. **Print Spec:** 12×36 inch spread at **300 DPI** = `10800 × 3600 px` RGB JPG (quality 95+).
3. **Templates:** Support `.png` (transparent frame cutouts) and `.psd` (layer-based via `psd-tools`). Cache low-res thumbnails in `cache/`.
4. **Projects:** Save/load album state as local `.json` files referencing local photo paths.

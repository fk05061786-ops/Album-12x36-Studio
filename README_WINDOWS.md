# Album 12x36 Studio — Windows 10/11 Setup

All design work stays local on the PC. No uploads.

## 1. Python 3.12

This project targets this interpreter:

```bat
C:\Users\asus\AppData\Local\Programs\Python\Python312\python.exe --version
```

If missing, install Python 3.12 from python.org and select “Add Python to PATH” during setup.

## 2. Install dependencies

Open Command Prompt in the project folder (`Album-12x36-Studio`) and run:

```bat
C:\Users\asus\AppData\Local\Programs\Python\Python312\python.exe -m pip install -r requirements.txt
```

## 3. Run the app

From the same folder:

```bat
C:\Users\asus\AppData\Local\Programs\Python\Python312\python.exe src\main.py
```

Quick headless core check (GUI not required):

```bat
C:\Users\asus\AppData\Local\Programs\Python\Python312\python.exe tests\smoke_test_core.py
```

## 4. Build a standalone `.exe` with PyInstaller

```bat
C:\Users\asus\AppData\Local\Programs\Python\Python312\python.exe -m PyInstaller --noconfirm --clean --onefile --name Album12x36Studio src\main.py
```

Output: `dist\Album12x36Studio.exe`

First-run checks on Windows:
1. Pick a real 12×36 `.png`/`.psd` template folder in the left pane.
2. Pick a client photo folder in the right pane (subfolders included).
3. Confirm thumbnails appear with correct orientation (EXIF).
4. Save a project JSON, reopen it, and check paths/ spreads.
5. Export one sheet at 300 DPI and verify the JPG opens at 10800×3600.

## Mobile-pass status (Termux)
- Parts 7-12 mobile-compatible core/data slices completed with headless smoke tests.
- Windows GUI runtime, real PSD visual QA, and PyInstaller packaging: **PC_PENDING / NOT_RUN** on Termux.
- See `WINDOWS_HANDOFF.md` for the full PC checklist.

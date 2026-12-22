"""Qt availability helpers (no PySide6 import at module import time).

This keeps core/tests import-safe on Termux/headless environments where PySide6
may be missing. GUI code can use these helpers before attempting Qt imports.
"""

from __future__ import annotations

import importlib.util
from typing import Any


def pyside6_available() -> bool:
    return importlib.util.find_spec("PySide6") is not None


def qt_runtime_summary() -> dict[str, Any]:
    available = pyside6_available()
    info: dict[str, Any] = {"pyside6_available": available, "binding": None, "version": None}
    if not available:
        return info
    try:
        import PySide6  # type: ignore

        info["binding"] = "PySide6"
        info["version"] = getattr(PySide6, "__version__", None)
    except Exception as exc:
        info["error"] = str(exc)
    return info


__all__ = ["pyside6_available", "qt_runtime_summary"]

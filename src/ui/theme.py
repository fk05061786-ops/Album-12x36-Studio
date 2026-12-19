from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QApplication

from src.ui.colors import palette


def _qss_path() -> Path:
    return Path(__file__).with_name("theme.qss")


def build_stylesheet(mode: str = "dark") -> str:
    tokens = palette(mode)
    qss = _qss_path().read_text(encoding="utf-8")
    for key, value in tokens.items():
        qss = qss.replace(f"@{key}@", value)
    return qss


def apply_theme(app: QApplication, mode: str = "dark") -> str:
    """Apply dark/light theme to the QApplication. Returns normalized mode."""
    normalized = "light" if str(mode).lower() == "light" else "dark"
    app.setStyleSheet(build_stylesheet(normalized))
    return normalized

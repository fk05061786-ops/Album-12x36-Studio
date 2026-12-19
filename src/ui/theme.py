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


def _ensure_positive_app_font(app: QApplication) -> None:
    """Guarantee the application font has a point size > 0.

    A stylesheet or platform theme that sets only a pixel size leaves
    QFont.pointSize() == -1; Qt code that later re-applies the font by point
    size then emits "QFont::setPointSize: Point size <= 0 (-1)".
    """
    font = app.font()
    if font.pointSizeF() > 0:
        return
    pixel_size = font.pixelSize()
    dpi = 96.0
    screen = app.primaryScreen()
    if screen is not None:
        dpi = float(screen.logicalDotsPerInch()) or 96.0
    points = (pixel_size * 72.0 / dpi) if pixel_size > 0 else 9.0
    font.setPointSizeF(max(1.0, round(points, 2)))
    app.setFont(font)


def apply_theme(app: QApplication, mode: str = "dark") -> str:
    """Apply dark/light theme to the QApplication. Returns normalized mode."""
    normalized = "light" if str(mode).lower() == "light" else "dark"
    _ensure_positive_app_font(app)
    app.setStyleSheet(build_stylesheet(normalized))
    return normalized

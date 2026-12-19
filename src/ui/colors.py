from __future__ import annotations

# Central color tokens. Keep this file UI-only (no PySide6 needed).

DARK = {
    "bg": "#1c1d20",
    "surface": "#25262a",
    "surface_alt": "#2d2f34",
    "border": "#3d4046",
    "text": "#eceae6",
    "muted": "#a8a39a",
    "accent": "#c8a45d",      # warm gold
    "accent_hover": "#d8b86f",
    "accent_text": "#1a1a18",
    "danger": "#d96a5a",
    "selection": "#4a3f28",
    "canvas_bg": "#151618",
}

LIGHT = {
    "bg": "#f4f1ec",
    "surface": "#fbf9f6",
    "surface_alt": "#efeae2",
    "border": "#d6d0c6",
    "text": "#2b2a28",
    "muted": "#6f6a63",
    "accent": "#b88a3a",
    "accent_hover": "#c79a4a",
    "accent_text": "#ffffff",
    "danger": "#c85448",
    "selection": "#efe2c8",
    "canvas_bg": "#ddd8d0",
}


def palette(mode: str) -> dict[str, str]:
    return dict(LIGHT if str(mode).lower() == "light" else DARK)

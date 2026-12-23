from __future__ import annotations

import json
from pathlib import Path
from typing import Any

DEFAULT_PREFS: dict[str, Any] = {
    "last_template_dir": "",
    "last_photo_dir": "",
    "last_export_dir": "",
    "theme_mode": "dark",
    "jpg_quality": 95,
    "include_subfolders": False,
    "template_selection_mode": "psd_only",
    "recent_projects": [],
}


def _prefs_path(path: str | Path | None = None) -> Path:
    if path:
        return Path(path)
    return Path.home() / ".album12x36_prefs.json"


def load_preferences(path: str | Path | None = None) -> dict[str, Any]:
    prefs = dict(DEFAULT_PREFS)
    p = _prefs_path(path)
    if not p.exists():
        return prefs
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return prefs
    if not isinstance(data, dict):
        return prefs
    for key in DEFAULT_PREFS:
        if key in data and data[key] is not None:
            prefs[key] = data[key]
    # normalize
    prefs["theme_mode"] = "light" if str(prefs.get("theme_mode", "dark")).lower() == "light" else "dark"
    try:
        q = int(prefs.get("jpg_quality", 95))
    except Exception:
        q = 95
    prefs["jpg_quality"] = max(70, min(100, q))
    for key in ("last_template_dir", "last_photo_dir", "last_export_dir"):
        prefs[key] = str(prefs.get(key) or "")
    prefs["include_subfolders"] = bool(prefs.get("include_subfolders"))
    recent = prefs.get("recent_projects")
    prefs["recent_projects"] = [str(item) for item in recent if item] if isinstance(recent, list) else []
    return prefs


def save_preferences(prefs: dict[str, Any], path: str | Path | None = None) -> Path:
    merged = dict(DEFAULT_PREFS)
    merged.update(prefs or {})
    merged = load_preferences.__wrapped_normalize__(merged) if False else merged  # no-op guard
    # normalize via load logic expectations
    merged["theme_mode"] = "light" if str(merged.get("theme_mode", "dark")).lower() == "light" else "dark"
    try:
        merged["jpg_quality"] = max(70, min(100, int(merged.get("jpg_quality", 95))))
    except Exception:
        merged["jpg_quality"] = 95
    for key in ("last_template_dir", "last_photo_dir", "last_export_dir"):
        merged[key] = str(merged.get(key) or "")
    p = _prefs_path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


__all__ = ["DEFAULT_PREFS", "load_preferences", "save_preferences"]

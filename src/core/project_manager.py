"""Project management helpers: recent projects, backups, spread ops.

PySide6-free core logic. Handles project metadata, recent-project registry,
backup snapshots, and spread manipulation while preserving serial order and
zero-drop placement data.
"""

from __future__ import annotations

import copy
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from src.utils.project_io import create_new_project, load_project, save_project, validate_missing_paths

MAX_RECENT = 20
BACKUP_DIR_NAME = "backups"


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def ensure_project_shape(project: dict[str, Any] | None) -> dict[str, Any]:
    """Return a project dict with required top-level keys present."""
    base = create_new_project()
    data = dict(base)
    data.update(dict(project or {}))
    data.setdefault("version", base["version"])
    data.setdefault("name", base["name"])
    data.setdefault("sheet_size", copy.deepcopy(base["sheet_size"]))
    spreads = data.get("spreads")
    if not isinstance(spreads, list) or not spreads:
        spreads = copy.deepcopy(base["spreads"])
    normalized = []
    for spread in spreads:
        if not isinstance(spread, dict):
            normalized.append({"template_path": "", "placements": []})
            continue
        item = dict(spread)
        placements = item.get("placements")
        if not isinstance(placements, list):
            placements = []
        # Keep every other spread key (slots, decorations, auto_build, ...):
        # normalization must never drop persisted layout or placement data.
        item["template_path"] = str(item.get("template_path") or "")
        item["placements"] = [dict(p) for p in placements if isinstance(p, dict)]
        normalized.append(item)
    data["spreads"] = normalized
    meta = data.get("meta")
    if not isinstance(meta, dict):
        meta = {}
    meta.setdefault("created_at", _now_iso())
    meta.setdefault("updated_at", meta["created_at"])
    data["meta"] = meta
    return data


def touch_project(project: dict[str, Any], name: str | None = None) -> dict[str, Any]:
    """Update metadata timestamps/name in-place and return project."""
    p = ensure_project_shape(project)
    if name is not None:
        p["name"] = str(name) or p["name"]
    p["meta"]["updated_at"] = _now_iso()
    p["meta"].setdefault("created_at", p["meta"]["updated_at"])
    return p


def duplicate_spread(project: dict[str, Any], index: int) -> dict[str, Any]:
    """Duplicate spread at index, inserting copy after it. Preserves order."""
    p = ensure_project_shape(project)
    spreads = p["spreads"]
    if index < 0 or index >= len(spreads):
        raise IndexError("spread index out of range")
    spreads.insert(index + 1, copy.deepcopy(spreads[index]))
    touch_project(p)
    return p


def move_spread(project: dict[str, Any], from_index: int, to_index: int) -> dict[str, Any]:
    """Move spread while preserving relative order of others."""
    p = ensure_project_shape(project)
    spreads = p["spreads"]
    if not (0 <= from_index < len(spreads)) or not (0 <= to_index < len(spreads)):
        raise IndexError("spread index out of range")
    item = spreads.pop(from_index)
    spreads.insert(to_index, item)
    touch_project(p)
    return p


def delete_spread(project: dict[str, Any], index: int) -> dict[str, Any]:
    """Delete spread but keep at least one empty spread (zero-drop safety for structure)."""
    p = ensure_project_shape(project)
    spreads = p["spreads"]
    if index < 0 or index >= len(spreads):
        raise IndexError("spread index out of range")
    spreads.pop(index)
    if not spreads:
        spreads.append({"template_path": "", "placements": []})
    touch_project(p)
    return p


def list_recent_projects(registry_path: str | Path) -> list[dict[str, Any]]:
    path = Path(registry_path)
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []
    items = data.get("recent", []) if isinstance(data, dict) else []
    out = []
    seen = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        p = str(item.get("path") or "").strip()
        if not p or p in seen:
            continue
        seen.add(p)
        out.append({"path": p, "name": str(item.get("name") or Path(p).stem), "opened_at": str(item.get("opened_at") or "")})
    return out[:MAX_RECENT]


def add_recent_project(registry_path: str | Path, project_path: str | Path, name: str | None = None) -> list[dict[str, Any]]:
    reg = Path(registry_path)
    reg.parent.mkdir(parents=True, exist_ok=True)
    recent = list_recent_projects(reg)
    p = str(Path(project_path))
    recent = [r for r in recent if r.get("path") != p]
    recent.insert(0, {"path": p, "name": str(name or Path(p).stem), "opened_at": _now_iso()})
    recent = recent[:MAX_RECENT]
    reg.write_text(json.dumps({"version": 1, "recent": recent}, ensure_ascii=False, indent=2), encoding="utf-8")
    return recent


def backup_project(project_path: str | Path, backup_root: str | Path | None = None) -> Path:
    """Copy project JSON to a timestamped backup file. Returns backup path."""
    src = Path(project_path)
    if not src.exists():
        raise FileNotFoundError(src)
    root = Path(backup_root) if backup_root else src.parent / BACKUP_DIR_NAME
    root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    dest = root / f"{src.stem}.{stamp}{src.suffix or '.json'}"
    shutil.copy2(src, dest)
    return dest


def load_project_safe(input_path: str | Path) -> tuple[dict[str, Any], list[str]]:
    """Load + normalize project and report missing asset paths."""
    data = ensure_project_shape(load_project(input_path))
    return data, validate_missing_paths(data)


def save_project_safe(project_data: dict[str, Any], output_path: str | Path, make_backup: bool = False) -> Path:
    """Normalize then save; optionally backup existing target first."""
    out = Path(output_path)
    if make_backup and out.exists():
        backup_project(out)
    normalized = touch_project(project_data)
    return save_project(normalized, out)


__all__ = [
    "MAX_RECENT",
    "ensure_project_shape",
    "touch_project",
    "duplicate_spread",
    "move_spread",
    "delete_spread",
    "list_recent_projects",
    "add_recent_project",
    "backup_project",
    "load_project_safe",
    "save_project_safe",
]

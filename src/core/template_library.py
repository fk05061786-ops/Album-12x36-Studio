"""PSD/PNG template library: catalog, categories, favorites, tags, search.

PySide6-free core logic. Manages a template catalog with metadata, supports
categories, favorites, tags, text search, and recent templates. Integrates
with psd_compositor.inspect_psd_layers for PSD layer info and warnings, and
with slot_detector for slot counts. All data is serializable to project JSON.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from src.core.slot_detector import detect_slots, preset_grid
from src.core.template_loader import scan_templates, SUPPORTED_EXTENSIONS

DEFAULT_CATEGORY = "uncategorized"
RECENT_LIMIT = 50


@dataclass
class TemplateEntry:
    """One catalogued template with metadata and user annotations."""

    name: str
    path: str
    format: str
    width: int | None = None
    height: int | None = None
    is_12x36: bool = False
    category: str = DEFAULT_CATEGORY
    tags: list[str] = field(default_factory=list)
    favorite: bool = False
    slot_count: int = 0
    thumbnail: str | None = None
    error: str | None = None
    psd_warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "path": self.path,
            "format": self.format,
            "width": self.width,
            "height": self.height,
            "is_12x36": self.is_12x36,
            "category": self.category,
            "tags": list(self.tags),
            "favorite": self.favorite,
            "slot_count": self.slot_count,
            "thumbnail": self.thumbnail,
            "error": self.error,
            "psd_warnings": list(self.psd_warnings),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "TemplateEntry":
        data = dict(data or {})
        return cls(
            name=str(data.get("name", "")),
            path=str(data.get("path", "")),
            format=str(data.get("format", "")),
            width=data.get("width"),
            height=data.get("height"),
            is_12x36=bool(data.get("is_12x36", False)),
            category=str(data.get("category", DEFAULT_CATEGORY)),
            tags=list(data.get("tags") or []),
            favorite=bool(data.get("favorite", False)),
            slot_count=int(data.get("slot_count", 0) or 0),
            thumbnail=data.get("thumbnail"),
            error=data.get("error"),
            psd_warnings=list(data.get("psd_warnings") or []),
        )


class TemplateLibrary:
    """Catalogue of templates keyed by resolved path."""

    def __init__(self) -> None:
        self._entries: dict[str, TemplateEntry] = {}
        self.recent: list[str] = []

    # ------------------------------------------------------------------ #
    # Core CRUD
    # ------------------------------------------------------------------ #
    def add(self, entry: TemplateEntry) -> None:
        self._entries[str(Path(entry.path))] = entry
        self._touch_recent(entry.path)

    def get(self, path: str | Path) -> TemplateEntry | None:
        return self._entries.get(str(Path(path)))

    def list_all(self) -> list[TemplateEntry]:
        return list(self._entries.values())

    def __len__(self) -> int:
        return len(self._entries)

    def __contains__(self, path: str | Path) -> bool:
        return str(Path(path)) in self._entries

    # ------------------------------------------------------------------ #
    # Filtering / search
    # ------------------------------------------------------------------ #
    def search(self, query: str) -> list[TemplateEntry]:
        q = (query or "").strip().lower()
        if not q:
            return self.list_all()
        matches = []
        for entry in self._entries.values():
            haystack = f"{entry.name} {entry.path} {' '.join(entry.tags)} {entry.category}".lower()
            if q in haystack:
                matches.append(entry)
        return matches

    def filter_by_category(self, category: str) -> list[TemplateEntry]:
        cat = (category or "").strip().lower()
        if not cat or cat == "all":
            return self.list_all()
        return [e for e in self._entries.values() if e.category.lower() == cat]

    def filter_by_format(self, fmt: str) -> list[TemplateEntry]:
        f = (fmt or "").strip().lower()
        if not f or f == "all":
            return self.list_all()
        return [e for e in self._entries.values() if e.format.lower() == f]

    def filter_12x36(self) -> list[TemplateEntry]:
        return [e for e in self._entries.values() if e.is_12x36]

    def favorites(self) -> list[TemplateEntry]:
        return [e for e in self._entries.values() if e.favorite]

    # ------------------------------------------------------------------ #
    # Annotations
    # ------------------------------------------------------------------ #
    def set_favorite(self, path: str | Path, favorite: bool) -> bool:
        entry = self.get(path)
        if entry is None:
            return False
        entry.favorite = bool(favorite)
        return True

    def set_category(self, path: str | Path, category: str) -> bool:
        entry = self.get(path)
        if entry is None:
            return False
        entry.category = str(category or DEFAULT_CATEGORY)
        return True

    def add_tags(self, path: str | Path, tags: list[str]) -> bool:
        entry = self.get(path)
        if entry is None:
            return False
        existing = set(entry.tags)
        for tag in tags or []:
            tag = str(tag).strip()
            if tag and tag not in existing:
                entry.tags.append(tag)
                existing.add(tag)
        return True

    def remove_tag(self, path: str | Path, tag: str) -> bool:
        entry = self.get(path)
        if entry is None:
            return False
        tag = str(tag).strip()
        entry.tags = [t for t in entry.tags if t != tag]
        return True

    # ------------------------------------------------------------------ #
    # Scanning / serialization
    # ------------------------------------------------------------------ #
    def scan_folder(
        self,
        folder: str | Path,
        expected_slots: int | None = None,
        slot_detector_fn=None,
    ) -> int:
        """Scan a folder for templates and add/update catalogue entries.

        Returns the number of entries added or updated.
        """
        count = 0
        for info in scan_templates(folder, recursive=True, only_12x36=False):
            path = str(info.get("path", ""))
            if not path:
                continue
            entry = self.get(path)
            is_new = entry is None
            if entry is None:
                entry = TemplateEntry(
                    name=str(info.get("name", Path(path).stem)),
                    path=path,
                    format=str(info.get("format", Path(path).suffix.lstrip("."))),
                    width=info.get("width"),
                    height=info.get("height"),
                    is_12x36=bool(info.get("is_12x36", False)),
                    thumbnail=info.get("thumbnail"),
                    error=info.get("error"),
                )
            # Slot count from detection (no preset fallback: real slots only).
            slots = detect_slots(path, fallback=False, use_overrides=False) if slot_detector_fn is None else slot_detector_fn(path)
            entry.slot_count = len(slots)
            self._entries[str(Path(path))] = entry
            self._touch_recent(path)
            count += 1
        return count

    def _touch_recent(self, path: str | Path) -> None:
        p = str(Path(path))
        if p in self.recent:
            self.recent.remove(p)
        self.recent.insert(0, p)
        self.recent = self.recent[:RECENT_LIMIT]

    def to_dict(self) -> dict[str, Any]:
        return {
            "entries": [e.to_dict() for e in self._entries.values()],
            "recent": list(self.recent),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "TemplateLibrary":
        data = dict(data or {})
        lib = cls()
        lib.recent = list(data.get("recent") or [])
        for item in data.get("entries") or []:
            entry = TemplateEntry.from_dict(item if isinstance(item, dict) else None)
            if entry.path:
                lib._entries[str(Path(entry.path))] = entry
        return lib


__all__ = [
    "SUPPORTED_EXTENSIONS",
    "DEFAULT_CATEGORY",
    "RECENT_LIMIT",
    "TemplateEntry",
    "TemplateLibrary",
]

from __future__ import annotations

from pathlib import Path
from typing import Any

SHEET_WIDTH_PX = 10800
SHEET_HEIGHT_PX = 3600
MIN_BOX_PX = 200
MAX_BOXES = 12


def preset_grid(count: int, sheet_width: int = SHEET_WIDTH_PX, sheet_height: int = SHEET_HEIGHT_PX) -> list[list[int]]:
    """Return a simple slot grid for the requested number of photos (2/3/4/6+)."""
    count = max(1, int(count))
    if count <= 2:
        cols, rows = count, 1
    elif count <= 4:
        cols, rows = 2, 2
    elif count <= 6:
        cols, rows = 3, 2
    else:
        cols = 4
        rows = (count + cols - 1) // cols

    slot_w = sheet_width // cols
    slot_h = sheet_height // rows
    return [
        [col * slot_w, row * slot_h, slot_w, slot_h]
        for row in range(rows)
        for col in range(cols)
    ][:count]


def _detect_alpha_boxes(path: Path) -> list[list[int]]:
    from PIL import Image

    with Image.open(path) as img:
        if "A" not in img.getbands():
            return []
        alpha = img.getchannel("A")

        # Transparent areas are candidate photo drop zones; opaque areas are frame art.
        opaque = alpha.point(lambda v: 255 if v >= 8 else 0)
        if opaque.getbbox() is None:
            return []

        transparent = alpha.point(lambda v: 255 if v <= 8 else 0)
        bbox = transparent.getbbox()
        if bbox is None:
            return []

        left, top, right, bottom = bbox
        width, height = right - left, bottom - top
        if width < MIN_BOX_PX or height < MIN_BOX_PX:
            return []

        # Scan columns/rows for transparent runs to split multi-slot templates.
        columns = [int(v) for v in transparent.resize((width, 1)).getdata()]
        rows = [int(v) for v in transparent.resize((1, height)).getdata()]
        col_runs = _runs(columns, width)
        row_runs = _runs(rows, height)

        if len(col_runs) > len(row_runs):
            return [[left + start, top, end - start, height] for start, end in col_runs]
        if len(row_runs) > 1:
            return [[left, top + start, width, end - start] for start, end in row_runs]
        return [[left, top, width, height]]


def _runs(values: list[int], length: int) -> list[tuple[int, int]]:
    runs: list[tuple[int, int]] = []
    start: int | None = None
    for index, value in enumerate(values + [0]):
        active = value > 0
        if active and start is None:
            start = index
        elif not active and start is not None:
            if index - start >= MIN_BOX_PX:
                runs.append((start, min(index, length)))
            start = None
    return runs[:MAX_BOXES]


def detect_slots(
    template_path: str | Path,
    expected_count: int = 0,
    sheet_width: int = SHEET_WIDTH_PX,
    sheet_height: int = SHEET_HEIGHT_PX,
) -> list[list[int]]:
    """Detect photo slots in a 12x36 PNG template, falling back to a preset grid.

    PNG alpha transparency is used when available. PSD slot detection is not attempted
    headlessly here (complex layered masks); callers should pass expected_count so the
    preset grid matches the intended layout.
    """
    path = Path(template_path)
    if path.exists() and path.suffix.lower() == ".png":
        try:
            boxes = _detect_alpha_boxes(path)
            if boxes:
                scale_x = sheet_width / max(1, _image_width(path))
                scale_y = sheet_height / max(1, _image_height(path))
                scaled = [
                    [
                        max(0, int(round(x * scale_x))),
                        max(0, int(round(y * scale_y))),
                        max(1, int(round(w * scale_x))),
                        max(1, int(round(h * scale_y))),
                    ]
                    for x, y, w, h in boxes
                ]
                # Keep only sane, in-bounds rects.
                clamped: list[list[int]] = []
                for x, y, w, h in scaled:
                    if x >= sheet_width or y >= sheet_height:
                        continue
                    w = min(w, sheet_width - x)
                    h = min(h, sheet_height - y)
                    if w >= MIN_BOX_PX and h >= MIN_BOX_PX:
                        clamped.append([x, y, w, h])
                if clamped:
                    if expected_count:
                        return clamped[: max(1, int(expected_count))]
                    return clamped
        except Exception:
            pass

    count = max(1, int(expected_count or 4))
    return preset_grid(count, sheet_width, sheet_height)


def _image_width(path: Path) -> int:
    from PIL import Image

    with Image.open(path) as img:
        return img.width


def _image_height(path: Path) -> int:
    from PIL import Image

    with Image.open(path) as img:
        return img.height


__all__ = ["preset_grid", "detect_slots", "SHEET_WIDTH_PX", "SHEET_HEIGHT_PX"]

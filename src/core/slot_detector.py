from __future__ import annotations

from functools import lru_cache
from pathlib import Path

SHEET_WIDTH_PX = 10800
SHEET_HEIGHT_PX = 3600
MIN_BOX_PX = 200
MAX_BOXES = 12

# Layer names that usually mark a photo drop zone in album templates.
PHOTO_LAYER_HINTS = (
    "photo",
    "image",
    "img",
    "picture",
    "pic",
    "placeholder",
    "slot",
    "frame",
    "mask",
    "portrait",
    "photograph",
)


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


def _detect_alpha_boxes(img) -> list[list[int]]:
    """Find photo windows in a template image using its alpha transparency."""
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


def _clamp_box(box, doc_width: int, doc_height: int) -> list[int] | None:
    left, top, right, bottom = (int(round(float(v))) for v in box)
    left, top = max(0, left), max(0, top)
    right, bottom = min(doc_width, right), min(doc_height, bottom)
    width, height = right - left, bottom - top
    if width < MIN_BOX_PX or height < MIN_BOX_PX:
        return None
    return [left, top, width, height]


def _overlap_ratio(a: list[int], b: list[int]) -> float:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    left, top = max(ax, bx), max(ay, by)
    right, bottom = min(ax + aw, bx + bw), min(ay + ah, by + bh)
    if right <= left or bottom <= top:
        return 0.0
    intersection = (right - left) * (bottom - top)
    smaller = min(aw * ah, bw * bh)
    return intersection / smaller if smaller else 0.0


def _is_uniform_fill(layer, doc_width: int, doc_height: int) -> bool:
    """True when a pixel layer is a flat colour block (a typical empty photo placeholder)."""
    left, top, right, bottom = layer.bbox
    width, height = right - left, bottom - top
    if width < MIN_BOX_PX // 2 or height < MIN_BOX_PX // 2:
        return False
    # Skip huge design panels: decoding them is slow and they are rarely slots.
    if width * height > doc_width * doc_height * 0.3:
        return False
    image = layer.topil()
    if image is None:
        return False
    try:
        if image.width <= 0 or image.height <= 0:
            return False
        extrema = image.convert("RGB").getextrema()
        return all(low == high for low, high in extrema)
    finally:
        close = getattr(image, "close", None)
        if callable(close):
            close()


@lru_cache(maxsize=64)
def _detect_psd_layout(
    path_str: str, mtime_ns: int, file_size: int
) -> tuple[int, int, tuple[tuple[int, int, int, int], ...]]:
    """Extract slot boxes from a PSD's layer structure (document coordinates)."""
    from psd_tools import PSDImage

    psd = PSDImage.open(path_str)
    doc_width, doc_height = int(psd.width or 0), int(psd.height or 0)
    if doc_width <= 0 or doc_height <= 0:
        return 0, 0, ()

    candidates: list[tuple[int, list[int]]] = []

    def add(raw_box, priority: int) -> None:
        box = _clamp_box(raw_box, doc_width, doc_height)
        if box is not None:
            candidates.append((priority, box))

    for layer in psd.descendants():
        try:
            bbox = getattr(layer, "bbox", None)
            if not bbox:
                continue
            name = str(getattr(layer, "name", "") or "").lower()
            kind = str(getattr(layer, "kind", "") or "")
            if any(hint in name for hint in PHOTO_LAYER_HINTS):
                # Named placeholders/groups are the strongest signal.
                add(bbox, 3)
            elif kind == "smartobject":
                add(bbox, 2)
            elif bool(getattr(layer, "clipping", False)):
                # Clipped layers are usually the photo layer above a frame mask.
                add(bbox, 2)
            elif kind == "pixel" and getattr(layer, "visible", True) and _is_uniform_fill(layer, doc_width, doc_height):
                # Flat colour blocks are the classic empty photo placeholder.
                add(bbox, 1)
        except Exception:
            continue

    candidates.sort(key=lambda entry: (-entry[0], entry[1][2] * entry[1][3]))
    accepted: list[list[int]] = []
    for _priority, box in candidates:
        if any(_overlap_ratio(box, kept) >= 0.8 for kept in accepted):
            continue
        accepted.append(box)
        if len(accepted) >= MAX_BOXES:
            break
    return doc_width, doc_height, tuple(tuple(box) for box in accepted)


def _scale_boxes(
    boxes,
    source_width: int,
    source_height: int,
    sheet_width: int,
    sheet_height: int,
) -> list[list[int]]:
    scale_x = sheet_width / max(1, source_width)
    scale_y = sheet_height / max(1, source_height)
    scaled: list[list[int]] = []
    for x, y, width, height in boxes:
        left = max(0, int(round(x * scale_x)))
        top = max(0, int(round(y * scale_y)))
        box_width = max(1, int(round(width * scale_x)))
        box_height = max(1, int(round(height * scale_y)))
        if left >= sheet_width or top >= sheet_height:
            continue
        box_width = min(box_width, sheet_width - left)
        box_height = min(box_height, sheet_height - top)
        if box_width >= MIN_BOX_PX and box_height >= MIN_BOX_PX:
            scaled.append([left, top, box_width, box_height])
    return scaled


def detect_slots(
    template_path: str | Path,
    expected_count: int = 0,
    sheet_width: int = SHEET_WIDTH_PX,
    sheet_height: int = SHEET_HEIGHT_PX,
) -> list[list[int]]:
    """Detect photo slots in a 12x36 PNG/PSD template, falling back to a preset grid.

    PNG templates use alpha transparency. PSD templates use their layer structure:
    name hints (photo/placeholder/frame/...), smart objects, clipping masks and flat
    colour placeholder layers. The preset grid is only used when nothing is detected.
    """
    path = Path(template_path)
    boxes: list[list[int]] = []
    source_width = source_height = 0

    if path.exists() and path.suffix.lower() == ".png":
        try:
            from PIL import Image

            with Image.open(path) as img:
                source_width, source_height = img.width, img.height
                boxes = _detect_alpha_boxes(img)
        except Exception:
            boxes = []
    elif path.exists() and path.suffix.lower() == ".psd":
        try:
            stat = path.stat()
            source_width, source_height, boxes = _detect_psd_layout(
                str(path.resolve()), stat.st_mtime_ns, stat.st_size
            )
        except Exception:
            boxes = []

    if boxes and source_width and source_height:
        scaled = _scale_boxes(boxes, source_width, source_height, sheet_width, sheet_height)
        if scaled:
            if expected_count:
                return scaled[: max(1, int(expected_count))]
            return scaled

    count = max(1, int(expected_count or 4))
    return preset_grid(count, sheet_width, sheet_height)


__all__ = ["preset_grid", "detect_slots", "SHEET_WIDTH_PX", "SHEET_HEIGHT_PX"]

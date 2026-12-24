from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from src.core.slot_overrides import load_slot_override

SHEET_WIDTH_PX = 10800
SHEET_HEIGHT_PX = 3600
MIN_BOX_PX = 200
MAX_BOXES = 12

# Composite placeholder analysis runs on a downscaled copy for speed.
MAX_ANALYSIS_WIDTH = 1350
PLACEHOLDER_MIN_FRACTION = 0.003  # of the whole sheet
PLACEHOLDER_MAX_FRACTION = 0.35
# A photo field joined to the page border can exceed the component limit; after
# splitting it into rectangles a single slot may legitimately cover most of a
# 2-up sheet, so the carved pieces get a wider allowance.
PLACEHOLDER_MAX_FRACTION_SPLIT = 0.6
PLACEHOLDER_FILL_RATIO = 0.85  # component pixels / bounding box area
PLACEHOLDER_DOMINANT_FRACTION = 0.6  # most common colour share inside a placeholder
MAX_RECTS_PER_COMPONENT = 6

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
    """Find photo windows in a template image using alpha transparency.

    Includes soft/feathered alpha: semi-transparent pixels are treated as part of
    the photo window so feathered edges are not clipped to a hard inner box.
    """
    if "A" not in img.getbands():
        return []
    alpha = img.getchannel("A")
    opaque = alpha.point(lambda v: 255 if v >= 250 else 0)
    if opaque.getbbox() is None:
        return []

    # Consider transparent + semi-transparent as candidate window (feather-safe).
    transparent = alpha.point(lambda v: 255 if v <= 245 else 0)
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


class _UnionFind:
    """Tiny union-find used to label flat colour regions."""

    def __init__(self) -> None:
        self.parent: list[int] = []

    def add(self) -> int:
        self.parent.append(len(self.parent))
        return len(self.parent) - 1

    def find(self, label: int) -> int:
        parent = self.parent
        root = label
        while parent[root] != root:
            root = parent[root]
        while parent[label] != root:
            parent[label], label = root, parent[label]
        return root

    def union(self, a: int, b: int) -> None:
        root_a, root_b = self.find(a), self.find(b)
        if root_a != root_b:
            self.parent[root_b] = root_a


def _is_strong_color(key: tuple[int, int, int]) -> bool:
    """Dark or saturated colours are placeholder fills, not page background."""
    red, green, blue = (channel * 16 + 8 for channel in key)
    return max(red, green, blue) <= 110 or (max(red, green, blue) - min(red, green, blue)) >= 40


def _component_mask(run_rows, union_find: _UnionFind, root: int, bounds: list[int]) -> bytearray:
    """Binary mask of one connected component inside its bounding box."""
    left, top, right, bottom = bounds
    width, height = right - left, bottom - top
    mask = bytearray(width * height)
    for y in range(top, bottom):
        row_offset = (y - top) * width
        for label, start, end, _key in run_rows[y]:
            if union_find.find(label) != root:
                continue
            start, end = max(start, left), min(end, right)
            if end > start:
                mask[row_offset + start - left : row_offset + end - left] = b"\x01" * (end - start)
    return mask


def _largest_rectangle(mask: bytearray, width: int, height: int) -> list[int] | None:
    """Largest all-ones rectangle in a binary mask (histogram stack, O(w*h))."""
    heights = [0] * width
    best_area = 0
    best = [0, 0, 0, 0]
    for y in range(height):
        row = y * width
        for x in range(width):
            heights[x] = heights[x] + 1 if mask[row + x] else 0
        stack: list[int] = []
        for x in range(width + 1):
            current = heights[x] if x < width else 0
            while stack and heights[stack[-1]] >= current:
                bar_height = heights[stack.pop()]
                left = stack[-1] + 1 if stack else 0
                bar_width = x - left
                area = bar_width * bar_height
                if area > best_area:
                    best_area = area
                    best = [left, y - bar_height + 1, bar_width, bar_height]
            stack.append(x)
    return best if best_area else None


def _maximal_rectangles(
    run_rows,
    union_find: _UnionFind,
    root: int,
    bounds: list[int],
    limit: int,
) -> list[list[int]]:
    """Split an oversized component into disjoint maximal rectangles.

    A photo area that shares its colour with the page border forms one huge,
    non-rectangular component; the largest inscribed rectangles recover the
    actual photo fields instead of discarding the whole component.
    """
    left, top, right, bottom = bounds
    width, height = right - left, bottom - top
    if width <= 0 or height <= 0:
        return []
    mask = _component_mask(run_rows, union_find, root, bounds)
    rectangles: list[list[int]] = []
    for _ in range(max(1, limit)):
        rect = _largest_rectangle(mask, width, height)
        if rect is None:
            break
        x, y, rect_width, rect_height = rect
        for row in range(y, y + rect_height):
            offset = row * width + x
            mask[offset : offset + rect_width] = b"\x00" * rect_width
        rectangles.append([left + x, top + y, rect_width, rect_height])
    return rectangles


def _plausible_slot_box(
    box: list[int],
    width: int,
    height: int,
    max_fraction: float,
    reject_multiple_edges: bool = False,
) -> bool:
    """Geometry sanity check shared by detected components and carved rectangles."""
    x, y, box_width, box_height = box
    if box_width <= 0 or box_height <= 0:
        return False
    fraction = (box_width * box_height) / float(width * height)
    if not PLACEHOLDER_MIN_FRACTION <= fraction <= max_fraction:
        return False
    if box_width < width * 0.02 or box_height < height * 0.02:
        return False
    # Extreme strips are text bars, ribbons or frame edges, not photo fields.
    # 5:1 still allows a 10x2 inch panorama in a 12x36 spread; beyond that the
    # region is a banner (verified against real album templates).
    if not 0.2 <= box_width / float(box_height) <= 5.0:
        return False
    # Full-width/full-height strips are background or edge bars, not slots.
    if box_width >= width * 0.95 or box_height >= height * 0.95:
        return False
    if reject_multiple_edges:
        # A background chunk carved out of a corner touches several sheet edges;
        # a real photo field is enclosed by artwork on at least two opposite sides.
        edges = (x <= 1) + (y <= 1) + (x + box_width >= width - 1) + (y + box_height >= height - 1)
        if edges >= 2:
            return False
    return True



def _flat_region_boxes(image) -> list[list[int]]:
    """Find large flat-colour rectangular regions (photo placeholders) in a composite.

    A run-length connected component pass groups equal quantised colours; components
    are kept when they are big, rectangular, flat and not edge-to-edge strips.
    """
    from PIL import Image

    original_width, original_height = image.size
    img = image.convert("RGB")
    width, height = img.size
    if width <= 0 or height <= 0:
        return []

    scale = min(1.0, MAX_ANALYSIS_WIDTH / width)
    if scale < 1.0:
        # NEAREST keeps hard placeholder edges intact; smoothing merges adjacent boxes.
        img = img.resize(
            (max(1, round(width * scale)), max(1, round(height * scale))),
            Image.Resampling.NEAREST,
        )
        width, height = img.size

    raw = img.tobytes()
    keys = [(raw[i] >> 4, raw[i + 1] >> 4, raw[i + 2] >> 4) for i in range(0, len(raw), 3)]

    union_find = _UnionFind()
    run_rows: list[list[tuple[int, int, int, tuple[int, int, int]]]] = []
    previous: list[tuple[int, int, int, tuple[int, int, int]]] = []
    for y in range(height):
        row = y * width
        runs = []
        x = 0
        while x < width:
            key = keys[row + x]
            start = x
            while x < width and keys[row + x] == key:
                x += 1
            label = union_find.add()
            runs.append((label, start, x, key))
        for label, start, end, key in runs:
            for other, other_start, other_end, other_key in previous:
                if other_key == key and start < other_end and other_start < end:
                    union_find.union(label, other)
        run_rows.append(runs)
        previous = runs

    stats: dict[int, dict] = {}
    for y, runs in enumerate(run_rows):
        for label, start, end, key in runs:
            root = union_find.find(label)
            entry = stats.get(root)
            if entry is None:
                stats[root] = {"key": key, "area": end - start, "bounds": [start, y, end, y + 1]}
            else:
                entry["area"] += end - start
                bounds = entry["bounds"]
                bounds[0] = min(bounds[0], start)
                bounds[2] = max(bounds[2], end)
                bounds[3] = y + 1

    total = width * height
    candidates: list[tuple[int, list[int], tuple[int, int, int]]] = []
    for root, entry in stats.items():
        left, top, right, bottom = entry["bounds"]
        box_width, box_height = right - left, bottom - top
        if box_width <= 0 or box_height <= 0:
            continue
        area_fraction = entry["area"] / total
        if area_fraction > PLACEHOLDER_MAX_FRACTION:
            # Oversized component (photo field merged with the page border):
            # recover slot-sized rectangles instead of discarding it wholesale.
            for rect in _maximal_rectangles(
                run_rows, union_find, root, entry["bounds"], MAX_RECTS_PER_COMPONENT
            ):
                if _plausible_slot_box(
                    rect, width, height, PLACEHOLDER_MAX_FRACTION_SPLIT, reject_multiple_edges=True
                ):
                    candidates.append((rect[2] * rect[3], rect, entry["key"]))
            continue
        if area_fraction < PLACEHOLDER_MIN_FRACTION:
            continue
        if entry["area"] / (box_width * box_height) < PLACEHOLDER_FILL_RATIO:
            continue
        if not _plausible_slot_box(
            [left, top, box_width, box_height], width, height, PLACEHOLDER_MAX_FRACTION
        ):
            continue
        candidates.append((entry["area"], [left, top, box_width, box_height], entry["key"]))

    def is_flat(box: list[int]) -> bool:
        left, top, box_width, box_height = box
        crop = img.crop((left, top, left + box_width, top + box_height))
        colors = crop.getcolors(maxcolors=crop.width * crop.height)
        if not colors:
            return False
        # One colour must dominate: flat fills pass, gradients/photo content fail.
        dominant = max(count for count, _color in colors)
        return dominant / (crop.width * crop.height) >= PLACEHOLDER_DOMINANT_FRACTION

    candidates = [item for item in candidates if is_flat(item[1])]
    # Prefer dark/saturated placeholder fills, but keep neutral (white/grey) ones:
    # many album templates use plain white photo fields.
    candidates.sort(key=lambda item: (not _is_strong_color(item[2]), -item[0]))
    kept: list[tuple[int, list[int], tuple[int, int, int]]] = []
    for area, box, key in candidates:
        if any(_overlap_ratio(box, other) >= 0.85 for _, other, _ in kept):
            continue
        kept.append((area, box, key))
        if len(kept) >= MAX_BOXES:
            break
    kept.sort(key=lambda item: (item[1][1], item[1][0]))

    scale_x = original_width / width
    scale_y = original_height / height
    return [
        [
            int(round(box[0] * scale_x)),
            int(round(box[1] * scale_y)),
            max(1, int(round(box[2] * scale_x))),
            max(1, int(round(box[3] * scale_y))),
        ]
        for _, box, _ in kept
    ]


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


def _intersect_box(a, b) -> list[int] | None:
    left, top = max(int(a[0]), int(b[0])), max(int(a[1]), int(b[1]))
    right, bottom = min(int(a[2]), int(b[2])), min(int(a[3]), int(b[3]))
    if right <= left or bottom <= top:
        return None
    return [left, top, right, bottom]


def _clipping_boxes(psd) -> list[list[int]]:
    """Photo layers clipped inside a frame, intersected with their base layer.

    The intersection is the visible photo area: a full-sheet texture clipped to a
    frame yields the frame's rectangle, not the whole document.
    """
    found: list[list[int]] = []

    def walk(group) -> None:
        previous = None
        for layer in group:
            try:
                if getattr(layer, "clipping", False) and previous is not None:
                    layer_bbox = getattr(layer, "bbox", None)
                    previous_bbox = getattr(previous, "bbox", None)
                    if layer_bbox and previous_bbox:
                        intersection = _intersect_box(layer_bbox, previous_bbox)
                        if intersection is not None:
                            found.append(intersection)
                if hasattr(layer, "__iter__"):
                    walk(layer)
            except Exception:
                continue
            previous = layer

    walk(psd)
    return found


def _composite_boxes(psd) -> list[list[int]]:
    """Placeholder boxes read from the PSD composite (document coordinates)."""
    composite = None
    try:
        composite = psd.composite()
    except Exception:
        composite = None
    if composite is None:
        try:
            composite = psd.composite(force=True)
        except Exception:
            composite = None
    if composite is None:
        return []
    try:
        # The composite is document sized, so boxes are already in PSD coordinates.
        return _flat_region_boxes(composite)
    finally:
        close = getattr(composite, "close", None)
        if callable(close):
            close()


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
    """Extract slot boxes from a PSD (document coordinates).

    The composite is analysed first for flat placeholder rectangles; layer hints
    (named placeholders, smart objects, clipping masks, flat colour layers) are only
    used when the composite yields nothing.
    """
    from psd_tools import PSDImage

    psd = PSDImage.open(path_str)
    doc_width, doc_height = int(psd.width or 0), int(psd.height or 0)
    if doc_width <= 0 or doc_height <= 0:
        return 0, 0, ()

    boxes = _composite_boxes(psd)

    # Clipping masks are a strong structural signal; merge them with the
    # composite boxes instead of only using them when the composite finds nothing.
    for raw_box in _clipping_boxes(psd):
        box = _clamp_box(raw_box, doc_width, doc_height)
        if box is None:
            continue
        if not _plausible_slot_box(box, doc_width, doc_height, PLACEHOLDER_MAX_FRACTION_SPLIT):
            continue
        if any(_overlap_ratio(box, kept) >= 0.5 for kept in boxes):
            continue
        boxes.append(box)

    if not boxes:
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
        for _priority, box in candidates:
            if any(_overlap_ratio(box, kept) >= 0.8 for kept in boxes):
                continue
            boxes.append(box)
            if len(boxes) >= MAX_BOXES:
                break

    boxes.sort(key=lambda box: (box[1], box[0]))
    return doc_width, doc_height, tuple(tuple(box) for box in boxes)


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


def _merge_overlapping_boxes(boxes: list[list[int]], threshold: float = 0.6) -> list[list[int]]:
    """Drop boxes that mostly duplicate a larger one; keeps a stable reading order."""
    ordered = sorted(boxes, key=lambda box: box[2] * box[3], reverse=True)
    kept: list[list[int]] = []
    for box in ordered:
        if any(_overlap_ratio(box, other) >= threshold for other in kept):
            continue
        kept.append(box)
    kept.sort(key=lambda box: (box[1], box[0], -(box[2] * box[3])))
    return kept


def _slot_mask_cache_dir() -> Path:
    preferred = Path.home() / ".album12x36_cache" / "slot_masks"
    for candidate in (preferred, Path("cache") / "slot_masks"):
        try:
            candidate.mkdir(parents=True, exist_ok=True)
            return candidate
        except OSError:
            continue
    return preferred


def _alpha_is_soft(alpha) -> bool:
    # Soft/feathered alpha has meaningful semi-transparent coverage, not just hard 0/255.
    hist = alpha.histogram()
    total = sum(hist) or 1
    semi = sum(hist[8:248])
    return (semi / total) >= 0.01


def _extract_psd_slot_masks(path: Path, boxes: list[list[int]], source_width: int, source_height: int,
                            sheet_width: int, sheet_height: int) -> dict[int, dict[str, Any]]:
    """Best-effort extraction of soft alpha/mask shapes for detected PSD slots."""
    masks: dict[int, dict[str, Any]] = {}
    try:
        from psd_tools import PSDImage
    except Exception:
        return masks
    try:
        psd = PSDImage.open(str(path))
    except Exception:
        return masks
    doc_w = int(getattr(psd, "width", 0) or source_width or 0)
    doc_h = int(getattr(psd, "height", 0) or source_height or 0)
    if doc_w <= 0 or doc_h <= 0 or not boxes:
        return masks

    def to_sheet(box):
        sx = sheet_width / max(1, doc_w)
        sy = sheet_height / max(1, doc_h)
        return [int(round(box[0] * sx)), int(round(box[1] * sy)), max(1, int(round(box[2] * sx))), max(1, int(round(box[3] * sy)))]

    candidates = []
    try:
        layers = list(psd.descendants())
    except Exception:
        layers = []
    for layer in layers:
        try:
            kind = str(getattr(layer, "kind", "") or "").lower()
            name = str(getattr(layer, "name", "") or "").lower()
            bbox = getattr(layer, "bbox", None)
            if not bbox:
                continue
            raw_box = [int(bbox[0]), int(bbox[1]), int(bbox[2] - bbox[0]), int(bbox[3] - bbox[1])]
            if raw_box[2] < MIN_BOX_PX // 2 or raw_box[3] < MIN_BOX_PX // 2:
                continue
            hinted = any(h in name for h in PHOTO_LAYER_HINTS)
            has_mask = False
            try:
                has_mask = bool(layer.has_mask())
            except Exception:
                has_mask = False
            if not (hinted or has_mask or bool(getattr(layer, "clipping", False))):
                continue
            img = layer.topil()
            if img is None:
                continue
            alpha = img.split()[-1] if "A" in img.getbands() else None
            if alpha is None:
                # Try explicit mask
                try:
                    m = layer.mask
                    mask_img = getattr(m, "topil", lambda: None)() if m else None
                    if mask_img is not None:
                        alpha = mask_img.convert("L")
                except Exception:
                    alpha = None
            if alpha is None:
                continue
            if not (_alpha_is_soft(alpha) or has_mask):
                continue
            candidates.append((raw_box, alpha.copy(), hinted or has_mask))
        except Exception:
            continue

    cache_dir = _slot_mask_cache_dir()
    sheet_boxes = [to_sheet(b) for b in boxes]
    for idx, sbox in enumerate(sheet_boxes):
        best = None
        best_score = 0.0
        for raw_box, alpha, strong in candidates:
            sraw = to_sheet(raw_box)
            inter_left = max(sraw[0], sbox[0])
            inter_top = max(sraw[1], sbox[1])
            inter_right = min(sraw[0] + sraw[2], sbox[0] + sbox[2])
            inter_bottom = min(sraw[1] + sraw[3], sbox[1] + sbox[3])
            if inter_right <= inter_left or inter_bottom <= inter_top:
                continue
            inter = (inter_right - inter_left) * (inter_bottom - inter_top)
            area = max(1, sraw[2] * sraw[3])
            score = inter / area + (0.2 if strong else 0.0)
            if score > best_score:
                best_score = score
                best = (sraw, alpha)
        if best is None or best_score < 0.45:
            continue
        sraw, alpha = best
        try:
            mask_img = alpha.convert("L")
            # Resize mask to slot size; position is the slot box.
            mask_img = mask_img.resize((max(1, sbox[2]), max(1, sbox[3])))
            name = hashlib.sha1(f"{path.resolve()}:{idx}:{sbox}:{doc_w}x{doc_h}".encode()).hexdigest() + ".png"
            out = cache_dir / name
            if not out.exists():
                mask_img.save(out, "PNG")
            masks[idx] = {"mask_path": str(out), "mask_box": list(sbox), "feather": True}
        except Exception:
            continue
    return masks


def detect_slot_masks(
    template_path: str | Path,
    boxes: list[list[int]] | None = None,
    sheet_width: int = SHEET_WIDTH_PX,
    sheet_height: int = SHEET_HEIGHT_PX,
) -> dict[int, dict[str, Any]]:
    """Return slot-indexed soft mask metadata for a PSD template (best effort)."""
    path = Path(template_path)
    if not path.exists() or path.suffix.lower() != ".psd":
        return {}
    if boxes is None:
        boxes = detect_slots(path, fallback=False, sheet_width=sheet_width, sheet_height=sheet_height)
    if not boxes:
        return {}
    try:
        stat = path.stat()
        source_width, source_height, detected = _detect_psd_layout(
            str(path.resolve()), stat.st_mtime_ns, stat.st_size
        )
        # Use detected source size; boxes are already in sheet coords.
        if not source_width or not source_height:
            source_width, source_height = sheet_width, sheet_height
        # Extract masks against original doc boxes by reverse-scaling sheet boxes.
        scale_x = source_width / max(1, sheet_width)
        scale_y = source_height / max(1, sheet_height)
        doc_boxes = [[int(round(b[0] * scale_x)), int(round(b[1] * scale_y)), max(1, int(round(b[2] * scale_x))), max(1, int(round(b[3] * scale_y)))] for b in boxes]
        return _extract_psd_slot_masks(path, doc_boxes, source_width, source_height, sheet_width, sheet_height)
    except Exception:
        return {}


def detect_slots(
    template_path: str | Path,
    expected_count: int = 0,
    sheet_width: int = SHEET_WIDTH_PX,
    sheet_height: int = SHEET_HEIGHT_PX,
    fallback: bool = True,
    use_overrides: bool = True,
) -> list[list[int]]:
    """Detect photo slots in a 12x36 PNG/PSD template, falling back to a preset grid.

    PNG templates use alpha transparency. PSD templates analyse the composite for
    flat placeholder rectangles, then the layer structure (name hints, smart objects,
    clipping masks, flat colour layers). A saved manual override (JSON) wins over
    detection unless ``use_overrides`` is false. The preset grid is only used when
    nothing is detected and ``fallback`` is true; pass ``fallback=False`` when a
    generic grid would misrepresent the template (e.g. drawing it over a PSD
    composite).
    """
    if use_overrides:
        override = load_slot_override(template_path, sheet_width=sheet_width, sheet_height=sheet_height)
        if override:
            return override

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
    elif path.exists() and path.suffix.lower() in {".jpg", ".jpeg"}:
        # JPG templates have no alpha; look for flat placeholder rectangles instead.
        try:
            from PIL import Image

            with Image.open(path) as img:
                source_width, source_height = img.width, img.height
                boxes = _flat_region_boxes(img)
        except Exception:
            boxes = []

    if boxes and source_width and source_height:
        scaled = _scale_boxes(boxes, source_width, source_height, sheet_width, sheet_height)
        if scaled:
            scaled = _merge_overlapping_boxes(scaled)
            if expected_count:
                return scaled[: max(1, int(expected_count))]
            return scaled

    if not fallback:
        return []
    count = max(1, int(expected_count or 4))
    return preset_grid(count, sheet_width, sheet_height)


__all__ = ["preset_grid", "detect_slots", "SHEET_WIDTH_PX", "SHEET_HEIGHT_PX"]

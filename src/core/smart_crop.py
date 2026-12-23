from __future__ import annotations

import math
from importlib.util import find_spec
from pathlib import Path
from typing import Any

# Cache key: resolved path + mtime_ns + file size.
_FACE_CACHE: dict[tuple[str, int, int], list[list[int]]] = {}
_FACE_CACHE_MAX = 512
_DETECTOR_READY = False
_DETECTOR: tuple[str, Any] | None = None


def open_photo(image: Any):
    """Return an EXIF-oriented PIL image from a path or an existing PIL image."""
    from PIL import ImageOps

    if isinstance(image, (str, Path)):
        from PIL import Image

        raw = Image.open(image)
        oriented = ImageOps.exif_transpose(raw)
        if oriented is not raw:
            raw.close()
        return oriented
    return ImageOps.exif_transpose(image)


def _detector() -> tuple[str, Any] | None:
    global _DETECTOR_READY, _DETECTOR
    if _DETECTOR_READY:
        return _DETECTOR
    _DETECTOR_READY = True

    if find_spec("cv2") is not None:
        try:
            import cv2

            cascade_path = Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"
            if cascade_path.exists():
                _DETECTOR = ("cv2", cv2.CascadeClassifier(str(cascade_path)))
                return _DETECTOR
        except Exception:
            pass

    if find_spec("mediapipe") is not None:
        try:
            import mediapipe as mp

            detector = mp.solutions.face_detection.FaceDetection(min_detection_confidence=0.5)
            _DETECTOR = ("mediapipe", detector)
            return _DETECTOR
        except Exception:
            pass

    return None


def _pad_box(box: list[float], width: int, height: int) -> list[int]:
    x, y, w, h = box
    pad_x = max(1, int(round(w * 0.1)))
    pad_y = max(1, int(round(h * 0.1)))
    x1 = max(0, int(round(x - pad_x)))
    y1 = max(0, int(round(y - pad_y)))
    x2 = min(width, int(round(x + w + pad_x)))
    y2 = min(height, int(round(y + h + pad_y)))
    return [x1, y1, max(0, x2 - x1), max(0, y2 - y1)]


def _importance(box: list[float], width: int, height: int) -> float:
    x, y, w, h = box
    area = max(0.0, float(w)) * max(0.0, float(h))
    cx, cy = x + w / 2.0, y + h / 2.0
    radius = max(1.0, math.hypot(width / 2.0, height / 2.0))
    centrality = max(0.0, 1.0 - math.hypot(cx - width / 2.0, cy - height / 2.0) / radius)
    return area * (0.75 + 0.25 * centrality)


def detect_faces(image: Any) -> list[list[int]]:
    """Detect faces in a path or PIL image; never raises when detection is unavailable."""
    path_key: tuple[str, int, int] | None = None
    oriented = None
    try:
        if isinstance(image, (str, Path)):
            path = Path(image).resolve()
            if not path.is_file():
                return []
            stat = path.stat()
            path_key = (str(path), stat.st_mtime_ns, stat.st_size)
            cached = _FACE_CACHE.get(path_key)
            if cached is not None:
                return [list(box) for box in cached]

        oriented = open_photo(image)
        width, height = oriented.size
        backend = _detector()
        raw_boxes: list[list[float]] = []
        if backend is not None:
            import numpy as np

            rgb = np.asarray(oriented.convert("RGB"))
            if backend[0] == "cv2":
                import cv2

                gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
                found = backend[1].detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(24, 24))
                raw_boxes = [[float(v) for v in box] for box in found]
            else:
                result = backend[1].process(rgb)
                for detection in (result.detections if result else []):
                    rel = detection.location_data.relative_bounding_box
                    raw_boxes.append(
                        [
                            float(rel.xmin) * width,
                            float(rel.ymin) * height,
                            float(rel.width) * width,
                            float(rel.height) * height,
                        ]
                    )

        faces = [_pad_box(box, width, height) for box in raw_boxes]
        faces.sort(key=lambda box: _importance(box, width, height), reverse=True)
        if path_key is not None:
            if len(_FACE_CACHE) >= _FACE_CACHE_MAX:
                # Simple bound: face boxes are cheap to recompute if needed again.
                _FACE_CACHE.clear()
            _FACE_CACHE[path_key] = [list(box) for box in faces]
        return faces
    except Exception:
        return []
    finally:
        close = getattr(oriented, "close", None)
        if callable(close):
            close()


def _rotated_size(width: int, height: int, rotation: float) -> tuple[int, int]:
    angle = float(rotation or 0.0) % 360.0
    radians = math.radians(angle)
    return (
        int(round(abs(math.cos(radians)) * width + abs(math.sin(radians)) * height)),
        int(round(abs(math.sin(radians)) * width + abs(math.cos(radians)) * height)),
    )


def _rotate_box(box: list[float], width: int, height: int, rotation: float) -> list[float]:
    x, y, w, h = (float(v) for v in box)
    angle = float(rotation or 0.0) % 360.0
    if 45 <= angle < 135:
        return [y, width - (x + w), h, w]
    if 135 <= angle < 225:
        return [width - (x + w), height - (y + h), w, h]
    if 225 <= angle < 315:
        return [height - (y + h), x, h, w]

    radians = math.radians(angle)
    cos_a, sin_a = math.cos(radians), math.sin(radians)
    cx, cy = x + w / 2.0, y + h / 2.0
    dx, dy = cx - width / 2.0, cy - height / 2.0
    new_cx = width / 2.0 + cos_a * dx - sin_a * dy
    new_cy = height / 2.0 + sin_a * dx + cos_a * dy
    new_w = abs(cos_a) * w + abs(sin_a) * h
    new_h = abs(sin_a) * w + abs(cos_a) * h
    return [new_cx - new_w / 2.0, new_cy - new_h / 2.0, new_w, new_h]


def _clamp(value: float, low: float, high: float) -> float:
    return min(high, max(low, value))


def compute_smart_crop_pan(
    photo_size: tuple[int, int],
    slot_size: tuple[int, int],
    faces: list[list[int]] | None,
    zoom: float = 1.0,
    rotation: float = 0.0,
) -> tuple[int, int]:
    """Return exporter/canvas pan offsets that keep the important faces visible."""
    photo_w, photo_h = (max(1, int(round(float(v)))) for v in photo_size)
    slot_w, slot_h = (max(1, int(round(float(v)))) for v in slot_size)
    zoom_factor = max(1.0, float(zoom or 1.0))
    zoom_w = max(slot_w, int(round(slot_w * zoom_factor)))
    zoom_h = max(slot_h, int(round(slot_h * zoom_factor)))
    max_x = zoom_w - slot_w
    max_y = zoom_h - slot_h

    if not faces or (max_x == 0 and max_y == 0):
        return (0, 0)

    eff_w, eff_h = _rotated_size(photo_w, photo_h, rotation)
    scale = max(zoom_w / eff_w, zoom_h / eff_h)
    rendered_w, rendered_h = eff_w * scale, eff_h * scale
    offset_x = (rendered_w - zoom_w) / 2.0
    offset_y = (rendered_h - zoom_h) / 2.0

    mapped: list[list[float]] = []
    for face in faces:
        if len(face) != 4:
            continue
        mapped.append(_rotate_box(face, photo_w, photo_h, rotation))
    if not mapped:
        return (0, 0)

    weights = [_importance(box, eff_w, eff_h) for box in mapped]
    top_weight = max(weights) or 1.0
    selected = [box for box, weight in zip(mapped, weights) if weight >= top_weight * 0.4]
    if not selected:
        selected = [mapped[0]]

    union_x1 = min(box[0] for box in selected)
    union_y1 = min(box[1] for box in selected)
    union_x2 = max(box[0] + box[2] for box in selected)
    union_y2 = max(box[1] + box[3] for box in selected)
    # If the important group cannot fit, fall back to the single most important face.
    if (union_x2 - union_x1) * scale > slot_w or (union_y2 - union_y1) * scale > slot_h:
        selected = [mapped[0]]
        union_x1, union_y1 = selected[0][0], selected[0][1]
        union_x2 = selected[0][0] + selected[0][2]
        union_y2 = selected[0][1] + selected[0][3]

    center_x = (union_x1 + union_x2) / 2.0 * scale - offset_x
    center_y = (union_y1 + union_y2) / 2.0 * scale - offset_y
    # Pan is a signed offset from the centred crop: the exporter and the canvas
    # both add max/2 before clamping, so return the offset, not the absolute
    # crop coordinate, clamped to the half-range on each axis.
    pan_x = _clamp(center_x - zoom_w / 2.0, -(max_x / 2.0), max_x / 2.0)
    pan_y = _clamp(center_y - zoom_h / 2.0, -(max_y / 2.0), max_y / 2.0)
    return (int(round(pan_x)), int(round(pan_y)))


__all__ = ["open_photo", "detect_faces", "compute_smart_crop_pan"]

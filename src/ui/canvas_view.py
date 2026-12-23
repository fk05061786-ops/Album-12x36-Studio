from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QAction,
    QBrush,
    QColor,
    QFont,
    QFontMetricsF,
    QImage,
    QPen,
    QPixmap,
    QTransform,
)
from PySide6.QtWidgets import (
    QGraphicsItem,
    QGraphicsLineItem,
    QGraphicsPixmapItem,
    QGraphicsRectItem,
    QGraphicsScene,
    QGraphicsView,
    QMenu,
)

from src.core.exporter import MAX_ZOOM, SHEET_HEIGHT_PX, SHEET_WIDTH_PX
from src.core.template_loader import template_preview

# Safe margin: 0.25 inch inside trim at 300 DPI.
SAFE_MARGIN_PX = 75
# Print guides (12x36 @ 300 DPI): bleed is trimmed away, the safe zone must stay intact.
BLEED_PX = 75
SAFE_ZONE_PX = 150

# Manual slot editing: handle size in sheet pixels (visible when fitted).
HANDLE_SIZE = 140
MIN_EDIT_SLOT_PX = 100
MAX_UNDO_STEPS = 50

# Explicit scene z-order. Template artwork sits at the bottom, slot photos above
# it, free-floating staging photos above those, the PSD foreground frame above
# the artwork (stickers/text may sit above the frame), and interactive slot
# handles on top of everything.
Z_SHEET = -10
Z_SLOT_PHOTO = -1
Z_STAGING = 1
Z_FOREGROUND = 5
Z_DECORATION = 6
Z_SLOT = 10
Z_GUIDE = 20

_HANDLE_CURSORS = {
    "tl": Qt.CursorShape.SizeFDiagCursor,
    "br": Qt.CursorShape.SizeFDiagCursor,
    "tr": Qt.CursorShape.SizeBDiagCursor,
    "bl": Qt.CursorShape.SizeBDiagCursor,
    "t": Qt.CursorShape.SizeVerCursor,
    "b": Qt.CursorShape.SizeVerCursor,
    "l": Qt.CursorShape.SizeHorCursor,
    "r": Qt.CursorShape.SizeHorCursor,
    "move": Qt.CursorShape.SizeAllCursor,
}


def _pixmap_from_photo(path: str) -> QPixmap:
    """Load a photo with EXIF orientation applied (QPixmap alone ignores EXIF)."""
    try:
        from src.core.photo_manager import open_photo

        with open_photo(path) as img:
            rgba = img.convert("RGBA")
            data = rgba.tobytes("raw", "RGBA")
            image = QImage(
                data,
                rgba.width,
                rgba.height,
                rgba.width * 4,
                QImage.Format.Format_RGBA8888,
            )
            # copy() detaches from the Python bytes buffer before it is freed.
            return QPixmap.fromImage(image.copy())
    except Exception:
        return QPixmap(path)


class SlotRectItem(QGraphicsRectItem):
    """Selectable drop-zone rectangle bound to one photo slot."""

    def __init__(self, rect: QRectF, index: int):
        super().__init__(rect)
        self.slot_index = index
        self._selected = False
        self._editable = False
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, True)
        self.setAcceptHoverEvents(True)
        self.setZValue(Z_SLOT)
        self._apply_style()

    def set_selected_visual(self, selected: bool) -> None:
        self._selected = bool(selected)
        self._apply_style()
        self.update()

    def set_editable(self, editable: bool) -> None:
        self._editable = bool(editable)
        self._apply_style()
        self.update()

    def handle_rects(self) -> dict[str, QRectF]:
        """Corner/edge resize handles in item coordinates (sheet space)."""
        rect = self.rect()
        half = HANDLE_SIZE / 2
        cx, cy = rect.center().x(), rect.center().y()
        return {
            "tl": QRectF(rect.left() - half, rect.top() - half, HANDLE_SIZE, HANDLE_SIZE),
            "t": QRectF(cx - half, rect.top() - half, HANDLE_SIZE, HANDLE_SIZE),
            "tr": QRectF(rect.right() - half, rect.top() - half, HANDLE_SIZE, HANDLE_SIZE),
            "r": QRectF(rect.right() - half, cy - half, HANDLE_SIZE, HANDLE_SIZE),
            "br": QRectF(rect.right() - half, rect.bottom() - half, HANDLE_SIZE, HANDLE_SIZE),
            "b": QRectF(cx - half, rect.bottom() - half, HANDLE_SIZE, HANDLE_SIZE),
            "bl": QRectF(rect.left() - half, rect.bottom() - half, HANDLE_SIZE, HANDLE_SIZE),
            "l": QRectF(rect.left() - half, cy - half, HANDLE_SIZE, HANDLE_SIZE),
        }

    def _apply_style(self) -> None:
        if self._editable:
            if self._selected:
                self.setPen(QPen(QColor("#ffd24d"), 0))
                self.setBrush(QBrush(QColor(255, 210, 77, 35)))
            else:
                self.setPen(QPen(QColor("#00d1ff"), 0))
                self.setBrush(QBrush(QColor(0, 209, 255, 22)))
        elif self._selected:
            self.setPen(QPen(QColor("#d8b86f"), 10))
            self.setBrush(QBrush(QColor(216, 184, 111, 40)))
        else:
            self.setPen(QPen(QColor("#8a8f98"), 6))
            self.setBrush(QBrush(QColor(120, 130, 140, 18)))

    def paint(self, painter, option, widget=None):
        super().paint(painter, option, widget)
        if not self._editable:
            return
        painter.save()
        font = painter.font()
        font.setPixelSize(int(HANDLE_SIZE * 1.05))
        font.setBold(True)
        painter.setFont(font)
        label_rect = QRectF(
            self.rect().left() + 8,
            self.rect().top() + 8,
            HANDLE_SIZE * 2.1,
            HANDLE_SIZE * 1.25,
        )
        painter.fillRect(label_rect, QColor("#ffd24d"))
        painter.setPen(QColor("#0b0c0e"))
        painter.drawText(label_rect, Qt.AlignmentFlag.AlignCenter, str(self.slot_index + 1))
        if self._selected:
            painter.setBrush(QBrush(QColor("#ffffff")))
            painter.setPen(QPen(QColor("#0b0c0e"), 0))
            for handle in self.handle_rects().values():
                painter.drawRect(handle)
        painter.restore()

    def hoverEnterEvent(self, event):
        if not self._selected and not self._editable:
            self.setBrush(QBrush(QColor(200, 164, 93, 35)))
        super().hoverEnterEvent(event)

    def hoverLeaveEvent(self, event):
        self._apply_style()
        super().hoverLeaveEvent(event)


class StagingPhotoItem(QGraphicsPixmapItem):
    """A free-floating photo parked on the canvas, outside the slot grid.

    Staging items are deliberately unlinked from slots: they never fill an empty
    slot, never enter ``spread["placements"]`` and never affect the Unplaced
    folder export. They only keep an overflow photo visible and movable.
    """

    def __init__(self, index: int, pixmap: QPixmap):
        super().__init__(pixmap)
        self.staging_index = int(index)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, True)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, True)
        self.setZValue(Z_STAGING)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setToolTip("Staging photo (not linked to a slot) - drag to park, right-click to remove")


class DecorationItem(QGraphicsItem):
    """Paints one decoration (text, sticker, frame or mask) on the canvas.

    Image decorations stretch to their box for frames/masks and keep their
    aspect ratio for stickers; text decorations pick the largest font size that
    still fits the box. Missing assets draw a labelled dashed placeholder so a
    decoration is never silently invisible.
    """

    _TYPE_COLORS = {
        "sticker": "#d8b86f",
        "frame": "#c9a227",
        "text": "#7cc7a0",
        "mask": "#8a8f98",
    }

    def __init__(self, decoration: dict):
        super().__init__()
        data = dict(decoration or {})
        box = data.get("box") or [0, 0, 200, 200]
        try:
            x, y, width, height = (float(value) for value in box[:4])
        except (TypeError, ValueError):
            x, y, width, height = 0.0, 0.0, 200.0, 200.0
        self._rect = QRectF(x, y, max(1.0, width), max(1.0, height))
        self._kind = str(data.get("decoration_type") or "sticker").lower()
        self._asset = str(data.get("asset_path") or "")
        self._pixmap = QPixmap()
        self._scaled = QPixmap()
        if self._kind != "text" and self._asset and Path(self._asset).exists():
            self._pixmap = QPixmap(self._asset)
            if not self._pixmap.isNull():
                target = self._rect.size().toSize()
                mode = (
                    Qt.AspectRatioMode.IgnoreAspectRatio
                    if self._kind in ("frame", "mask")
                    else Qt.AspectRatioMode.KeepAspectRatio
                )
                self._scaled = self._pixmap.scaled(
                    max(1, target.width()),
                    max(1, target.height()),
                    mode,
                    Qt.TransformationMode.SmoothTransformation,
                )
        try:
            opacity = max(0.0, min(1.0, float(data.get("opacity", 1.0))))
        except (TypeError, ValueError):
            opacity = 1.0
        self.setOpacity(opacity)
        try:
            self.setRotation(float(data.get("rotation", 0.0) or 0.0))
        except (TypeError, ValueError):
            pass
        self.setTransformOriginPoint(self._rect.center())
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        try:
            z_order = int(data.get("z_order", 0) or 0)
        except (TypeError, ValueError):
            z_order = 0
        # Frames and masks sit just under the PSD foreground; stickers and text
        # sit just above it, but always below the interactive slot handles.
        base = Z_FOREGROUND - 0.5 if self._kind in ("frame", "mask") else Z_DECORATION
        self.setZValue(base + min(900, max(0, z_order)) / 1000.0)

    def boundingRect(self) -> QRectF:  # noqa: N802 - Qt API
        return self._rect

    def _fitted_font(self, width: float, height: float) -> QFont:
        font = QFont("Georgia")
        size = max(6, int(height * 0.55))
        font.setPixelSize(size)
        metrics = QFontMetricsF(font)
        text_width = metrics.horizontalAdvance(self._asset or "Text")
        if text_width > 0 and width > 0:
            size = max(6, min(size, int(size * (width * 0.92) / text_width)))
            font.setPixelSize(size)
        return font

    def paint(self, painter, option, widget=None):
        painter.save()
        color = QColor(self._TYPE_COLORS.get(self._kind, "#d8b86f"))
        if self._kind == "text":
            painter.setPen(color)
            painter.setFont(self._fitted_font(self._rect.width(), self._rect.height()))
            painter.drawText(
                self._rect,
                Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                self._asset or "Text",
            )
        elif not self._scaled.isNull():
            left = self._rect.x() + (self._rect.width() - self._scaled.width()) / 2.0
            top = self._rect.y() + (self._rect.height() - self._scaled.height()) / 2.0
            painter.drawPixmap(int(left), int(top), self._scaled)
        else:
            pen = QPen(color)
            pen.setWidth(6)
            pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.setBrush(QBrush(QColor(color.red(), color.green(), color.blue(), 26)))
            inner = self._rect.adjusted(6, 6, -6, -6)
            painter.drawRoundedRect(inner, 18, 18)
            label = self._asset or f"{self._kind} (no asset)"
            font = QFont("Georgia")
            font.setPixelSize(max(6, int(inner.height() * 0.35)))
            painter.setFont(font)
            painter.setPen(color)
            painter.drawText(
                inner,
                Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                Path(label).name if self._kind != "text" else label,
            )
        painter.restore()


class CanvasView(QGraphicsView):
    """12x36 canvas with photo slot rectangles, zoom/pan and drop support."""

    slot_selected = Signal(int)
    photo_dropped = Signal(int, str)
    slot_context_action = Signal(int, str)  # slot_index, action_name
    slots_changed = Signal(list)  # emitted after add/delete/move/resize/undo/redo
    photo_panned = Signal(int, float, float)  # slot_index, pan_x, pan_y (drag finished)
    staging_dropped = Signal(str, float, float)  # photo_path, scene_x, scene_y
    staging_moved = Signal(int, float, float)  # staging index, scene_x, scene_y
    staging_removed = Signal(int)  # staging index

    def __init__(self, parent=None):
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        from PySide6.QtGui import QPainter
        self.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self.setDragMode(type(self).DragMode.RubberBandDrag)
        self.setBackgroundBrush(QBrush(QColor("#151618")))
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self._sheet_item = QGraphicsPixmapItem()
        self._sheet_item.setPos(0, 0)
        self._sheet_item.setZValue(Z_SHEET)
        self._scene.addItem(self._sheet_item)

        # Foreground overlay of a layered PSD: above photos, below slot handles.
        self._foreground_item = QGraphicsPixmapItem()
        self._foreground_item.setZValue(Z_FOREGROUND)
        self._foreground_item.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self._scene.addItem(self._foreground_item)

        self._slots: list[SlotRectItem] = []
        self._photo_items: dict[int, QGraphicsPixmapItem] = {}
        self._photo_sources: dict[int, QPixmap] = {}
        self._slot_placements: dict[int, dict] = {}
        self._staging_items: list[StagingPhotoItem] = []
        self._decoration_items: list[DecorationItem] = []
        self._staging_mode = False
        self._staging_drag_index = -1
        self._staging_drag_origin = QPointF()
        self._staging_drag_start = QPointF()
        self._guide_items: list[QGraphicsItem] = []
        self._show_guides = False
        self._show_print_guides = False
        self._selected_slot = -1

        # Manual slot editing state.
        self._slot_edit_mode = False
        self._drag_handle: str | None = None
        self._drag_start = QPointF()
        self._drag_origin = QRectF()
        self._drag_snapshot: list[list[int]] = []
        self._undo_stack: list[list[list[int]]] = []
        self._redo_stack: list[list[list[int]]] = []
        # Drag-to-pan state (normal mode, over a placed photo).
        self._pan_drag_slot = -1
        self._pan_drag_start = QPointF()
        self._pan_drag_origin = (0.0, 0.0)
        self.set_slots([])

    def scene_rect(self) -> QRectF:
        return QRectF(0, 0, SHEET_WIDTH_PX, SHEET_HEIGHT_PX)

    # ---------- Guides ----------

    def set_guides_visible(self, visible: bool) -> None:
        self._show_guides = bool(visible)
        self._rebuild_guides()

    def guides_visible(self) -> bool:
        return self._show_guides

    def set_print_guides_visible(self, visible: bool) -> None:
        """Bleed (0.25 in) and safe-zone (0.5 in) overlays; export output is untouched."""
        self._show_print_guides = bool(visible)
        self._rebuild_guides()

    def print_guides_visible(self) -> bool:
        return self._show_print_guides

    def _add_guide_rect(self, inset: int, color: str, z_value: int) -> None:
        pen = QPen(QColor(color))
        pen.setWidth(3)
        pen.setStyle(Qt.PenStyle.DashLine)
        rect = QGraphicsRectItem(
            QRectF(inset, inset, SHEET_WIDTH_PX - inset * 2, SHEET_HEIGHT_PX - inset * 2)
        )
        rect.setPen(pen)
        rect.setBrush(QBrush(Qt.BrushStyle.NoBrush))
        rect.setZValue(z_value)
        rect.setOpacity(0.85)
        self._scene.addItem(rect)
        self._guide_items.append(rect)

    def _rebuild_guides(self) -> None:
        for item in self._guide_items:
            self._scene.removeItem(item)
        self._guide_items = []
        if not self._show_guides and not self._show_print_guides:
            return

        if self._show_guides:
            # Center crease line.
            crease_pen = QPen(QColor("#d8b86f"))
            crease_pen.setWidth(4)
            crease_pen.setStyle(Qt.PenStyle.DashLine)
            crease = QGraphicsLineItem(SHEET_WIDTH_PX / 2, 0, SHEET_WIDTH_PX / 2, SHEET_HEIGHT_PX)
            crease.setPen(crease_pen)
            crease.setZValue(Z_GUIDE)
            crease.setOpacity(0.9)
            self._scene.addItem(crease)
            self._guide_items.append(crease)

            # Safe margin rectangle.
            margin_pen = QPen(QColor("#7cc7a0"))
            margin_pen.setWidth(3)
            margin_pen.setStyle(Qt.PenStyle.DashLine)
            margin = QGraphicsRectItem(
                QRectF(
                    SAFE_MARGIN_PX,
                    SAFE_MARGIN_PX,
                    SHEET_WIDTH_PX - SAFE_MARGIN_PX * 2,
                    SHEET_HEIGHT_PX - SAFE_MARGIN_PX * 2,
                )
            )
            margin.setPen(margin_pen)
            margin.setBrush(QBrush(Qt.BrushStyle.NoBrush))
            margin.setZValue(Z_GUIDE)
            margin.setOpacity(0.75)
            self._scene.addItem(margin)
            self._guide_items.append(margin)

        if self._show_print_guides:
            # Orange = bleed (trimmed), blue = safe zone (keep text/faces inside).
            self._add_guide_rect(BLEED_PX, "#ff8c42", Z_GUIDE + 1)
            self._add_guide_rect(SAFE_ZONE_PX, "#3fa7ff", Z_GUIDE + 2)

    # ---------- Slots / template ----------

    def set_slots(self, boxes: list[list[int]]) -> None:
        self._undo_stack.clear()
        self._redo_stack.clear()
        self._rebuild_slots(boxes)

    def restore_slots(self, boxes: list[list[int]]) -> None:
        """Rebuild slots without recording local undo (the global QUndoStack owns history)."""
        self._rebuild_slots(boxes, fit=False)

    def clear_slot_edit_history(self) -> None:
        self._undo_stack.clear()
        self._redo_stack.clear()

    def _rebuild_slots(self, boxes: list[list[int]], fit: bool = True) -> None:
        for slot in self._slots:
            self._scene.removeItem(slot)
        self._slots = []
        for item in self._photo_items.values():
            self._scene.removeItem(item)
        self._photo_items.clear()
        self._photo_sources.clear()
        self._slot_placements.clear()
        self._selected_slot = -1

        for index, box in enumerate(boxes):
            if len(box) != 4:
                continue
            x, y, w, h = (int(v) for v in box)
            # Clamp to the 12x36 sheet so slots (and their photos) cannot float outside.
            x = max(0, min(x, SHEET_WIDTH_PX - 1))
            y = max(0, min(y, SHEET_HEIGHT_PX - 1))
            w = max(1, min(w, SHEET_WIDTH_PX - x))
            h = max(1, min(h, SHEET_HEIGHT_PX - y))
            slot = SlotRectItem(QRectF(x, y, w, h), index)
            slot.set_editable(self._slot_edit_mode)
            self._scene.addItem(slot)
            self._slots.append(slot)

        self._scene.setSceneRect(self.scene_rect())
        self._rebuild_guides()
        if fit:
            self.fitInView(self.scene_rect(), Qt.AspectRatioMode.KeepAspectRatio)

    def set_template(self, image_path: str) -> None:
        preview_path = ""
        foreground_path = ""
        if image_path:
            try:
                if Path(image_path).suffix.lower() == ".psd":
                    # Use split background/foreground previews when they are cached;
                    # the split is rendered by the exporter (full-size composites).
                    from src.core.psd_compositor import cached_layer_previews

                    previews = cached_layer_previews(image_path)
                    if previews:
                        preview_path = previews["background_preview"]
                        foreground_path = previews["foreground_preview"]
                    else:
                        preview_path = template_preview(image_path)
                else:
                    preview_path = template_preview(image_path)
            except Exception:
                # Never leave a stale template on screen when rendering fails.
                preview_path = "" if Path(image_path).suffix.lower() == ".psd" else image_path

        self._set_foreground(foreground_path)
        pixmap = QPixmap(preview_path) if preview_path else QPixmap()
        if pixmap.isNull():
            self._sheet_item.setPixmap(QPixmap())
            self._sheet_item.setTransform(QTransform())
            return

        # QPixmap cannot load PSD; template_preview supplies a composited PNG instead.
        # Map the preview onto the full sheet without allocating a 10800x3600 pixmap.
        self._sheet_item.setPixmap(pixmap)
        self._sheet_item.setTransform(
            QTransform.fromScale(
                SHEET_WIDTH_PX / max(1, pixmap.width()),
                SHEET_HEIGHT_PX / max(1, pixmap.height()),
            )
        )

    def _set_foreground(self, image_path: str) -> None:
        pixmap = QPixmap(image_path) if image_path else QPixmap()
        self._foreground_item.setPixmap(pixmap)
        if pixmap.isNull():
            self._foreground_item.setTransform(QTransform())
            return
        self._foreground_item.setTransform(
            QTransform.fromScale(
                SHEET_WIDTH_PX / max(1, pixmap.width()),
                SHEET_HEIGHT_PX / max(1, pixmap.height()),
            )
        )

    # ---------- Staging photos / decorations ----------

    def set_staging_mode(self, enabled: bool) -> None:
        """Route canvas drops to the staging layer instead of filling slots."""
        self._staging_mode = bool(enabled)

    def staging_mode(self) -> bool:
        return self._staging_mode

    def set_staging_items(self, items: list[dict]) -> None:
        """Rebuild the free-floating staging layer from spread["staging"]."""
        for item in self._staging_items:
            self._scene.removeItem(item)
        self._staging_items = []
        for index, data in enumerate(items or []):
            if not isinstance(data, dict):
                continue
            photo_path = str(data.get("photo_path") or data.get("path") or "")
            if not photo_path:
                continue
            pixmap = _pixmap_from_photo(photo_path)
            if pixmap.isNull():
                continue
            box = data.get("box") or [0, 0, 1200, 800]
            try:
                width = max(1, int(box[2]))
                height = max(1, int(box[3]))
                left = float(box[0])
                top = float(box[1])
            except (TypeError, ValueError, IndexError):
                width, height, left, top = 1200, 800, 0.0, 0.0
            scaled = pixmap.scaled(
                width,
                height,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            item = StagingPhotoItem(index, scaled)
            left = max(0.0, min(float(SHEET_WIDTH_PX - scaled.width()), left))
            top = max(0.0, min(float(SHEET_HEIGHT_PX - scaled.height()), top))
            item.setPos(left, top)
            self._scene.addItem(item)
            self._staging_items.append(item)

    def staging_positions(self) -> dict[int, tuple[float, float]]:
        return {
            item.staging_index: (float(item.pos().x()), float(item.pos().y()))
            for item in self._staging_items
        }

    def set_decorations(self, decorations: list[dict]) -> None:
        """Rebuild the decoration layer (text/sticker/frame/mask) for a spread."""
        for item in self._decoration_items:
            self._scene.removeItem(item)
        self._decoration_items = []
        for data in decorations or []:
            if not isinstance(data, dict):
                continue
            item = DecorationItem(data)
            self._scene.addItem(item)
            self._decoration_items.append(item)

    def decoration_count(self) -> int:
        return len(self._decoration_items)

    def slot_count(self) -> int:
        return len(self._slots)

    def selected_slot(self) -> int:
        return self._selected_slot

    def select_slot(self, slot_index: int) -> None:
        self._selected_slot = slot_index if 0 <= slot_index < len(self._slots) else -1
        for slot in self._slots:
            slot.set_selected_visual(slot.slot_index == self._selected_slot)

    # ---------- Manual slot editing ----------

    def slot_edit_mode(self) -> bool:
        return self._slot_edit_mode

    def set_slot_edit_mode(self, enabled: bool) -> None:
        self._slot_edit_mode = bool(enabled)
        self._drag_handle = None
        for slot in self._slots:
            slot.set_editable(self._slot_edit_mode)
        if self._slot_edit_mode:
            self.setDragMode(QGraphicsView.DragMode.NoDrag)
            self.viewport().setCursor(Qt.CursorShape.ArrowCursor)
            self.setFocus()
        else:
            self.setDragMode(QGraphicsView.DragMode.RubberBandDrag)
            self.viewport().setCursor(Qt.CursorShape.ArrowCursor)

    def slot_boxes(self) -> list[list[int]]:
        boxes: list[list[int]] = []
        for slot in self._slots:
            rect = slot.rect()
            boxes.append(
                [int(round(rect.x())), int(round(rect.y())), int(round(rect.width())), int(round(rect.height()))]
            )
        return boxes

    def slot_box(self, index: int) -> list[int] | None:
        if not 0 <= index < len(self._slots):
            return None
        rect = self._slots[index].rect()
        return [int(round(rect.x())), int(round(rect.y())), int(round(rect.width())), int(round(rect.height()))]

    @staticmethod
    def _clamped_rect(rect: QRectF, min_size: int = MIN_EDIT_SLOT_PX) -> QRectF:
        width = max(float(min_size), min(rect.width(), float(SHEET_WIDTH_PX)))
        height = max(float(min_size), min(rect.height(), float(SHEET_HEIGHT_PX)))
        x = max(0.0, min(rect.x(), SHEET_WIDTH_PX - width))
        y = max(0.0, min(rect.y(), SHEET_HEIGHT_PX - height))
        return QRectF(x, y, width, height)

    def set_slot_box(self, index: int, box: list[int], record: bool = True) -> None:
        """Numerically update one slot (used by the inspector spinboxes)."""
        if not 0 <= index < len(self._slots) or len(box) != 4:
            return
        rect = self._clamped_rect(QRectF(float(box[0]), float(box[1]), float(box[2]), float(box[3])))
        if self._slots[index].rect() == rect:
            return
        before = self.slot_boxes()
        self._slots[index].setRect(rect)
        if record:
            self._push_undo(before)
            self._emit_slots_changed()

    def add_slot(self) -> int:
        """Append a centred, offset slot; returns its index."""
        before = self.slot_boxes()
        width, height = 1800, 1200
        offset = (len(self._slots) % 5) * 150
        x = max(0, min((SHEET_WIDTH_PX - width) // 2 + offset, SHEET_WIDTH_PX - width))
        y = max(0, min((SHEET_HEIGHT_PX - height) // 2 + offset, SHEET_HEIGHT_PX - height))
        item = SlotRectItem(QRectF(x, y, width, height), len(self._slots))
        item.set_editable(True)
        self._scene.addItem(item)
        self._slots.append(item)
        self.select_slot(len(self._slots) - 1)
        self._push_undo(before)
        self._emit_slots_changed()
        return self._selected_slot

    def delete_slot(self, index: int | None = None) -> None:
        if index is None:
            index = self._selected_slot
        if not 0 <= index < len(self._slots):
            return
        before = self.slot_boxes()
        item = self._slots.pop(index)
        self._scene.removeItem(item)
        self._photo_items.pop(index, None)
        self._photo_sources.pop(index, None)
        self._slot_placements.pop(index, None)
        for key in sorted(k for k in self._photo_items if k > index):
            self._photo_items[key - 1] = self._photo_items.pop(key)
        for key in sorted(k for k in self._photo_sources if k > index):
            self._photo_sources[key - 1] = self._photo_sources.pop(key)
        for key in sorted(k for k in self._slot_placements if k > index):
            self._slot_placements[key - 1] = self._slot_placements.pop(key)
        for new_index, slot in enumerate(self._slots):
            slot.slot_index = new_index
        self.select_slot(min(index, len(self._slots) - 1))
        self._push_undo(before)
        self._emit_slots_changed()

    def undo_slot_edit(self) -> None:
        if not self._undo_stack:
            return
        self._redo_stack.append(self.slot_boxes())
        self._restore_slot_boxes(self._undo_stack.pop())

    def redo_slot_edit(self) -> None:
        if not self._redo_stack:
            return
        self._undo_stack.append(self.slot_boxes())
        self._restore_slot_boxes(self._redo_stack.pop())

    def can_undo_slot_edit(self) -> bool:
        return bool(self._undo_stack)

    def can_redo_slot_edit(self) -> bool:
        return bool(self._redo_stack)

    def _restore_slot_boxes(self, boxes: list[list[int]]) -> None:
        index = self._selected_slot
        self._rebuild_slots(boxes, fit=False)
        if self._slots:
            self.select_slot(min(max(index, 0), len(self._slots) - 1))
        else:
            self.select_slot(-1)
        self._emit_slots_changed()

    def _push_undo(self, before: list[list[int]]) -> None:
        self._undo_stack.append(before)
        if len(self._undo_stack) > MAX_UNDO_STEPS:
            self._undo_stack.pop(0)
        self._redo_stack.clear()

    def _emit_slots_changed(self) -> None:
        self.slots_changed.emit(self.slot_boxes())

    def _handle_at(self, scene_pos: QPointF) -> str | None:
        if not 0 <= self._selected_slot < len(self._slots):
            return None
        for name, rect in self._slots[self._selected_slot].handle_rects().items():
            if rect.contains(scene_pos):
                return name
        return None

    def _edited_rect(self, origin: QRectF, handle: str, delta: QPointF) -> QRectF:
        if handle == "move":
            x = max(0.0, min(origin.x() + delta.x(), SHEET_WIDTH_PX - origin.width()))
            y = max(0.0, min(origin.y() + delta.y(), SHEET_HEIGHT_PX - origin.height()))
            return QRectF(x, y, origin.width(), origin.height())

        left, top = origin.left(), origin.top()
        right, bottom = origin.right(), origin.bottom()
        if "l" in handle:
            left += delta.x()
        if "r" in handle:
            right += delta.x()
        if "t" in handle:
            top += delta.y()
        if "b" in handle:
            bottom += delta.y()

        left = max(0.0, min(left, SHEET_WIDTH_PX - MIN_EDIT_SLOT_PX))
        right = max(left + MIN_EDIT_SLOT_PX, min(right, float(SHEET_WIDTH_PX)))
        top = max(0.0, min(top, SHEET_HEIGHT_PX - MIN_EDIT_SLOT_PX))
        bottom = max(top + MIN_EDIT_SLOT_PX, min(bottom, float(SHEET_HEIGHT_PX)))
        return QRectF(left, top, right - left, bottom - top)

    # ---------- Photo placement ----------

    def set_photo_in_slot(self, slot_index: int, image_path: str, placement: dict | None = None) -> None:
        if not 0 <= slot_index < len(self._slots):
            return
        pixmap = _pixmap_from_photo(image_path)
        if pixmap.isNull():
            return
        placement_data = dict(placement or {})
        self._photo_sources[slot_index] = pixmap
        self._slot_placements[slot_index] = {
            "photo_path": str(image_path),
            "zoom": max(1.0, min(MAX_ZOOM, float(placement_data.get("zoom", 1.0) or 1.0))),
            "pan_x": float(placement_data.get("pan_x", 0.0) or 0.0),
            "pan_y": float(placement_data.get("pan_y", 0.0) or 0.0),
            "rotation": float(placement_data.get("rotation", 0.0) or 0.0) % 360.0,
        }
        self._render_slot_photo(slot_index)

    def _pan_limits(self, slot_index: int) -> tuple[float, float]:
        """Half-range of pan offsets for the current slot size and zoom."""
        rect = self._slots[slot_index].rect()
        placement = self._slot_placements.get(slot_index) or {}
        zoom = max(1.0, min(MAX_ZOOM, float(placement.get("zoom", 1.0) or 1.0)))
        return rect.width() * (zoom - 1.0) / 2.0, rect.height() * (zoom - 1.0) / 2.0

    def _render_slot_photo(self, slot_index: int) -> None:
        source = self._photo_sources.get(slot_index)
        placement = self._slot_placements.get(slot_index)
        if source is None or placement is None or not 0 <= slot_index < len(self._slots):
            return
        rect = self._slots[slot_index].rect()
        zoom = max(1.0, min(MAX_ZOOM, float(placement.get("zoom", 1.0) or 1.0)))
        pan_x = float(placement.get("pan_x", 0.0) or 0.0)
        pan_y = float(placement.get("pan_y", 0.0) or 0.0)
        rotation = float(placement.get("rotation", 0.0) or 0.0) % 360.0

        base = source
        if rotation:
            base = base.transformed(
                QTransform().rotate(rotation),
                Qt.TransformationMode.SmoothTransformation,
            )
        # Fit to zoomed size, center-crop to it, then offset by pan from the center.
        slot_w = max(1, int(round(rect.width())))
        slot_h = max(1, int(round(rect.height())))
        target_w = max(slot_w, int(round(slot_w * zoom)))
        target_h = max(slot_h, int(round(slot_h * zoom)))
        fitted = base.scaled(
            target_w,
            target_h,
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        crop_x = max(0, (fitted.width() - target_w) // 2)
        crop_y = max(0, (fitted.height() - target_h) // 2)
        fitted = fitted.copy(crop_x, crop_y, target_w, target_h)
        max_x = target_w - slot_w
        max_y = target_h - slot_h
        # Same semantics as the exporter: pan is an offset from the centered crop.
        left = int(round(max(0.0, min(float(max_x), max_x / 2.0 + pan_x))))
        top = int(round(max(0.0, min(float(max_y), max_y / 2.0 + pan_y))))
        cropped = fitted.copy(left, top, slot_w, slot_h)

        old = self._photo_items.get(slot_index)
        if old is not None:
            self._scene.removeItem(old)
        item = QGraphicsPixmapItem(cropped)
        item.setPos(rect.x(), rect.y())
        item.setZValue(Z_SLOT_PHOTO)
        self._scene.addItem(item)
        self._photo_items[slot_index] = item

    def clear_slot_photo(self, slot_index: int) -> None:
        old = self._photo_items.pop(slot_index, None)
        if old is not None:
            self._scene.removeItem(old)
        self._photo_sources.pop(slot_index, None)
        self._slot_placements.pop(slot_index, None)

    def placement_for_slot(self, slot_index: int) -> dict:
        return dict(self._slot_placements.get(slot_index, {}))

    def refresh_slot_from_placement(self, slot_index: int, placement: dict) -> None:
        photo = str((placement or {}).get("photo_path") or "")
        if not photo:
            self.clear_slot_photo(slot_index)
            return
        self.set_photo_in_slot(slot_index, photo, placement)

    # ---------- View controls ----------

    def zoom_in(self) -> None:
        self.scale(1.25, 1.25)

    def zoom_out(self) -> None:
        self.scale(0.8, 0.8)

    def fit_canvas(self) -> None:
        self.fitInView(self.scene_rect(), Qt.AspectRatioMode.KeepAspectRatio)

    # ---------- Interaction ----------

    def mousePressEvent(self, event):
        if self._slot_edit_mode and event.button() == Qt.MouseButton.LeftButton:
            scene_pos = self.mapToScene(event.position().toPoint())
            handle = self._handle_at(scene_pos)
            item = self.itemAt(event.position().toPoint())
            if handle is not None and self._selected_slot >= 0:
                self._drag_handle = handle
                self._drag_start = scene_pos
                self._drag_origin = QRectF(self._slots[self._selected_slot].rect())
                self._drag_snapshot = self.slot_boxes()
                event.accept()
                return
            if isinstance(item, SlotRectItem):
                self.select_slot(item.slot_index)
                self.slot_selected.emit(item.slot_index)
                self._drag_handle = "move"
                self._drag_start = scene_pos
                self._drag_origin = QRectF(item.rect())
                self._drag_snapshot = self.slot_boxes()
                event.accept()
                return
            self.select_slot(-1)
            self.slot_selected.emit(-1)
            event.accept()
            return

        view_pos = event.position().toPoint()
        if event.button() == Qt.MouseButton.LeftButton:
            # Staging photos may sit under the (transparent but mouse-accepting)
            # slot handles, so hit-test the whole stack instead of itemAt().
            for candidate in self.items(view_pos):
                if isinstance(candidate, StagingPhotoItem):
                    self._staging_drag_index = candidate.staging_index
                    self._staging_drag_origin = QPointF(candidate.pos())
                    self._staging_drag_start = self.mapToScene(view_pos)
                    candidate.setCursor(Qt.CursorShape.ClosedHandCursor)
                    event.accept()
                    return
        item = self.itemAt(view_pos)
        if isinstance(item, SlotRectItem):
            self.select_slot(item.slot_index)
            self.slot_selected.emit(item.slot_index)
            # Drag a placed photo to adjust its pan (undoable in MainWindow).
            if event.button() == Qt.MouseButton.LeftButton and item.slot_index in self._slot_placements:
                self._pan_drag_slot = item.slot_index
                self._pan_drag_start = self.mapToScene(event.position().toPoint())
                placement = self._slot_placements[item.slot_index]
                self._pan_drag_origin = (
                    float(placement.get("pan_x", 0.0) or 0.0),
                    float(placement.get("pan_y", 0.0) or 0.0),
                )
                self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._slot_edit_mode:
            scene_pos = self.mapToScene(event.position().toPoint())
            if self._drag_handle and 0 <= self._selected_slot < len(self._slots):
                delta = scene_pos - self._drag_start
                self._slots[self._selected_slot].setRect(
                    self._edited_rect(self._drag_origin, self._drag_handle, delta)
                )
                event.accept()
                return
            handle = self._handle_at(scene_pos)
            if handle is None and isinstance(self.itemAt(event.position().toPoint()), SlotRectItem):
                handle = "move"
            self.viewport().setCursor(_HANDLE_CURSORS.get(handle or "", Qt.CursorShape.ArrowCursor))
            event.accept()
            return

        if self._staging_drag_index >= 0:
            scene_pos = self.mapToScene(event.position().toPoint())
            delta = scene_pos - self._staging_drag_start
            item = next(
                (
                    candidate
                    for candidate in self._staging_items
                    if candidate.staging_index == self._staging_drag_index
                ),
                None,
            )
            if item is not None:
                item.setPos(self._staging_drag_origin + delta)
            event.accept()
            return

        if self._pan_drag_slot >= 0:
            scene_pos = self.mapToScene(event.position().toPoint())
            delta = scene_pos - self._pan_drag_start
            limit_x, limit_y = self._pan_limits(self._pan_drag_slot)
            placement = dict(self._slot_placements.get(self._pan_drag_slot) or {})
            placement["pan_x"] = max(-limit_x, min(limit_x, self._pan_drag_origin[0] + delta.x()))
            placement["pan_y"] = max(-limit_y, min(limit_y, self._pan_drag_origin[1] + delta.y()))
            self._slot_placements[self._pan_drag_slot] = placement
            self._render_slot_photo(self._pan_drag_slot)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._slot_edit_mode and self._drag_handle:
            if self.slot_boxes() != self._drag_snapshot:
                self._push_undo(self._drag_snapshot)
                self._emit_slots_changed()
            self._drag_handle = None
            event.accept()
            return

        if self._staging_drag_index >= 0:
            index = self._staging_drag_index
            self._staging_drag_index = -1
            item = next(
                (candidate for candidate in self._staging_items if candidate.staging_index == index),
                None,
            )
            if item is not None:
                item.setCursor(Qt.CursorShape.OpenHandCursor)
                x = max(0.0, min(float(SHEET_WIDTH_PX - item.pixmap().width()), float(item.pos().x())))
                y = max(0.0, min(float(SHEET_HEIGHT_PX - item.pixmap().height()), float(item.pos().y())))
                item.setPos(x, y)
                if x != self._staging_drag_origin.x() or y != self._staging_drag_origin.y():
                    self.staging_moved.emit(index, x, y)
            event.accept()
            return

        if self._pan_drag_slot >= 0:
            slot_index = self._pan_drag_slot
            self._pan_drag_slot = -1
            self.viewport().setCursor(Qt.CursorShape.ArrowCursor)
            placement = self._slot_placements.get(slot_index) or {}
            current = (
                float(placement.get("pan_x", 0.0) or 0.0),
                float(placement.get("pan_y", 0.0) or 0.0),
            )
            if current != self._pan_drag_origin:
                self.photo_panned.emit(slot_index, current[0], current[1])
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if self._slot_edit_mode:
            key = event.key()
            modifiers = event.modifiers()
            ctrl = bool(modifiers & Qt.KeyboardModifier.ControlModifier)
            if key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
                self.delete_slot()
                event.accept()
                return
            if ctrl and key == Qt.Key.Key_Z:
                if modifiers & Qt.KeyboardModifier.ShiftModifier:
                    self.redo_slot_edit()
                else:
                    self.undo_slot_edit()
                event.accept()
                return
            if ctrl and key == Qt.Key.Key_Y:
                self.redo_slot_edit()
                event.accept()
                return
        super().keyPressEvent(event)

    def contextMenuEvent(self, event):
        if self._slot_edit_mode:
            event.accept()
            return
        item = self.itemAt(event.pos())
        staging = next(
            (candidate for candidate in self.items(event.pos()) if isinstance(candidate, StagingPhotoItem)),
            None,
        )
        if staging is not None:
            menu = QMenu(self)
            remove_action = menu.addAction("Remove Staging Photo")
            chosen = menu.exec(event.globalPos())
            if chosen is remove_action:
                self.staging_removed.emit(staging.staging_index)
            return
        if isinstance(item, SlotRectItem):
            slot_index = item.slot_index
            self.select_slot(slot_index)
            self.slot_selected.emit(slot_index)
            menu = QMenu(self)
            for label, action_name in (
                ("Reset Fit", "reset"),
                ("Rotate 90°", "rotate"),
                ("Clear Slot", "clear"),
            ):
                act = QAction(label, self)
                act.triggered.connect(lambda _=False, s=slot_index, a=action_name: self.slot_context_action.emit(s, a))
                menu.addAction(act)
            menu.exec(event.globalPos())
            return
        super().contextMenuEvent(event)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event):
        if self._slot_edit_mode:
            event.ignore()
            return
        urls = event.mimeData().urls()
        if not urls:
            super().dropEvent(event)
            return
        if self._staging_mode:
            # Staging / Unplaced Only: park the photo instead of forcing slot fill.
            scene_pos = self.mapToScene(event.position().toPoint())
            self.staging_dropped.emit(
                urls[0].toLocalFile(), float(scene_pos.x()), float(scene_pos.y())
            )
            event.acceptProposedAction()
            return
        item = self.itemAt(event.position().toPoint())
        slot_index = item.slot_index if isinstance(item, SlotRectItem) else (self._selected_slot if self._selected_slot >= 0 else 0)
        if 0 <= slot_index < len(self._slots):
            self.photo_dropped.emit(slot_index, urls[0].toLocalFile())
        event.acceptProposedAction()


__all__ = [
    "CanvasView",
    "DecorationItem",
    "SAFE_MARGIN_PX",
    "SlotRectItem",
    "StagingPhotoItem",
    "Z_DECORATION",
    "Z_FOREGROUND",
    "Z_GUIDE",
    "Z_SHEET",
    "Z_SLOT",
    "Z_SLOT_PHOTO",
    "Z_STAGING",
]

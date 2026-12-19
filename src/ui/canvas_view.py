from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QAction, QBrush, QColor, QImage, QPen, QPixmap, QTransform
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
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, True)
        self.setAcceptHoverEvents(True)
        self.setZValue(10)
        self._apply_style()

    def set_selected_visual(self, selected: bool) -> None:
        self._selected = bool(selected)
        self._apply_style()

    def _apply_style(self) -> None:
        if self._selected:
            self.setPen(QPen(QColor("#d8b86f"), 10))
            self.setBrush(QBrush(QColor(216, 184, 111, 40)))
        else:
            self.setPen(QPen(QColor("#8a8f98"), 6))
            self.setBrush(QBrush(QColor(120, 130, 140, 18)))

    def hoverEnterEvent(self, event):
        if not self._selected:
            self.setBrush(QBrush(QColor(200, 164, 93, 35)))
        super().hoverEnterEvent(event)

    def hoverLeaveEvent(self, event):
        self._apply_style()
        super().hoverLeaveEvent(event)


class CanvasView(QGraphicsView):
    """12x36 canvas with photo slot rectangles, zoom/pan and drop support."""

    slot_selected = Signal(int)
    photo_dropped = Signal(int, str)
    slot_context_action = Signal(int, str)  # slot_index, action_name

    def __init__(self, parent=None):
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        from PySide6.QtGui import QPainter
        self.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self.setDragMode(type(self).DragMode.RubberBandDrag)
        self.setBackgroundBrush(QBrush(QColor("#151618")))

        self._sheet_item = QGraphicsPixmapItem()
        self._sheet_item.setPos(0, 0)
        self._sheet_item.setZValue(-10)
        self._scene.addItem(self._sheet_item)

        self._slots: list[SlotRectItem] = []
        self._photo_items: dict[int, QGraphicsPixmapItem] = {}
        self._slot_placements: dict[int, dict] = {}
        self._guide_items: list[QGraphicsItem] = []
        self._show_guides = False
        self._selected_slot = -1
        self.set_slots([])

    def scene_rect(self) -> QRectF:
        return QRectF(0, 0, SHEET_WIDTH_PX, SHEET_HEIGHT_PX)

    # ---------- Guides ----------

    def set_guides_visible(self, visible: bool) -> None:
        self._show_guides = bool(visible)
        self._rebuild_guides()

    def guides_visible(self) -> bool:
        return self._show_guides

    def _rebuild_guides(self) -> None:
        for item in self._guide_items:
            self._scene.removeItem(item)
        self._guide_items = []
        if not self._show_guides:
            return

        # Center crease line.
        crease_pen = QPen(QColor("#d8b86f"))
        crease_pen.setWidth(4)
        crease_pen.setStyle(Qt.PenStyle.DashLine)
        crease = QGraphicsLineItem(SHEET_WIDTH_PX / 2, 0, SHEET_WIDTH_PX / 2, SHEET_HEIGHT_PX)
        crease.setPen(crease_pen)
        crease.setZValue(20)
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
        margin.setZValue(20)
        margin.setOpacity(0.75)
        self._scene.addItem(margin)
        self._guide_items.append(margin)

    # ---------- Slots / template ----------

    def set_slots(self, boxes: list[list[int]]) -> None:
        for slot in self._slots:
            self._scene.removeItem(slot)
        self._slots = []
        for item in self._photo_items.values():
            self._scene.removeItem(item)
        self._photo_items.clear()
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
            self._scene.addItem(slot)
            self._slots.append(slot)

        self._scene.setSceneRect(self.scene_rect())
        self._rebuild_guides()
        self.fitInView(self.scene_rect(), Qt.AspectRatioMode.KeepAspectRatio)

    def set_template(self, image_path: str) -> None:
        preview_path = ""
        if image_path:
            try:
                preview_path = template_preview(image_path)
            except Exception:
                # Never leave a stale template on screen when rendering fails.
                preview_path = "" if Path(image_path).suffix.lower() == ".psd" else image_path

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

    def slot_count(self) -> int:
        return len(self._slots)

    def selected_slot(self) -> int:
        return self._selected_slot

    def select_slot(self, slot_index: int) -> None:
        self._selected_slot = slot_index if 0 <= slot_index < len(self._slots) else -1
        for slot in self._slots:
            slot.set_selected_visual(slot.slot_index == self._selected_slot)

    # ---------- Photo placement ----------

    def set_photo_in_slot(self, slot_index: int, image_path: str, placement: dict | None = None) -> None:
        if not 0 <= slot_index < len(self._slots):
            return
        pixmap = _pixmap_from_photo(image_path)
        if pixmap.isNull():
            return
        old = self._photo_items.get(slot_index)
        if old is not None:
            self._scene.removeItem(old)

        rect = self._slots[slot_index].rect()
        placement_data = dict(placement or {})
        zoom = max(1.0, min(MAX_ZOOM, float(placement_data.get("zoom", 1.0) or 1.0)))
        pan_x = float(placement_data.get("pan_x", 0.0) or 0.0)
        pan_y = float(placement_data.get("pan_y", 0.0) or 0.0)
        rotation = float(placement_data.get("rotation", 0.0) or 0.0) % 360.0

        # Render a slot-sized preview that reflects zoom/pan/rotation.
        base = pixmap
        if rotation:
            base = base.transformed(
                QTransform().rotate(rotation),
                Qt.TransformationMode.SmoothTransformation,
            )
        # Fit to zoomed size then crop by pan (centred, same as the exporter).
        target_w = max(1, int(rect.width() * zoom))
        target_h = max(1, int(rect.height() * zoom))
        fitted = base.scaled(
            target_w,
            target_h,
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        max_x = max(0, fitted.width() - int(rect.width()))
        max_y = max(0, fitted.height() - int(rect.height()))
        left = int(round(max(0.0, min(float(max_x), max_x / 2 + pan_x))))
        top = int(round(max(0.0, min(float(max_y), max_y / 2 + pan_y))))
        cropped = fitted.copy(left, top, int(rect.width()), int(rect.height()))

        item = QGraphicsPixmapItem(cropped)
        item.setPos(rect.x(), rect.y())
        item.setZValue(-1)
        self._scene.addItem(item)
        self._photo_items[slot_index] = item
        self._slot_placements[slot_index] = {
            "photo_path": str(image_path),
            "zoom": zoom,
            "pan_x": pan_x,
            "pan_y": pan_y,
            "rotation": rotation,
        }

    def clear_slot_photo(self, slot_index: int) -> None:
        old = self._photo_items.pop(slot_index, None)
        if old is not None:
            self._scene.removeItem(old)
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
        item = self.itemAt(event.position().toPoint())
        if isinstance(item, SlotRectItem):
            self.select_slot(item.slot_index)
            self.slot_selected.emit(item.slot_index)
        super().mousePressEvent(event)

    def contextMenuEvent(self, event):
        item = self.itemAt(event.pos())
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
        urls = event.mimeData().urls()
        if not urls:
            super().dropEvent(event)
            return
        item = self.itemAt(event.position().toPoint())
        slot_index = item.slot_index if isinstance(item, SlotRectItem) else (self._selected_slot if self._selected_slot >= 0 else 0)
        if 0 <= slot_index < len(self._slots):
            self.photo_dropped.emit(slot_index, urls[0].toLocalFile())
        event.acceptProposedAction()


__all__ = ["CanvasView", "SlotRectItem", "SAFE_MARGIN_PX"]

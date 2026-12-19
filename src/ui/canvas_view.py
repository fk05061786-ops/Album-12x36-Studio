from __future__ import annotations

from PySide6.QtCore import Qt, QRectF, Signal
from PySide6.QtGui import QBrush, QColor, QPen, QPixmap
from PySide6.QtWidgets import (
    QGraphicsItem,
    QGraphicsPixmapItem,
    QGraphicsRectItem,
    QGraphicsScene,
    QGraphicsView,
)

from src.core.exporter import SHEET_HEIGHT_PX, SHEET_WIDTH_PX


class SlotRectItem(QGraphicsRectItem):
    """Selectable drop-zone rectangle bound to one photo slot."""

    def __init__(self, rect: QRectF, index: int):
        super().__init__(rect)
        self.slot_index = index
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, True)
        self.setAcceptHoverEvents(True)
        self.setPen(QPen(QColor("#4cc2ff"), 8))
        self.setBrush(QBrush(QColor(76, 194, 255, 28)))

    def hoverEnterEvent(self, event):
        self.setBrush(QBrush(QColor(76, 194, 255, 58)))
        super().hoverEnterEvent(event)

    def hoverLeaveEvent(self, event):
        self.setBrush(QBrush(QColor(76, 194, 255, 28)))
        super().hoverLeaveEvent(event)


class CanvasView(QGraphicsView):
    """12x36 canvas with photo slot rectangles, zoom/pan and drop support."""

    slot_selected = Signal(int)
    photo_dropped = Signal(int, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self.setRenderHint(type(self).RenderHint.Antialiasing, True)
        self.setDragMode(type(self).DragMode.RubberBandDrag)
        self.setBackgroundBrush(QBrush(QColor("#202124")))

        self._sheet_item = QGraphicsPixmapItem()
        self._sheet_item.setPos(0, 0)
        self._scene.addItem(self._sheet_item)

        self._slots: list[SlotRectItem] = []
        self._photo_items: dict[int, QGraphicsPixmapItem] = {}
        self.set_slots([])

    def scene_rect(self) -> QRectF:
        return QRectF(0, 0, SHEET_WIDTH_PX, SHEET_HEIGHT_PX)

    def set_slots(self, boxes: list[list[int]]) -> None:
        for slot in self._slots:
            self._scene.removeItem(slot)
        self._slots = []
        for item in self._photo_items.values():
            self._scene.removeItem(item)
        self._photo_items.clear()

        for index, box in enumerate(boxes):
            if len(box) != 4:
                continue
            x, y, w, h = (int(v) for v in box)
            slot = SlotRectItem(QRectF(x, y, w, h), index)
            self._scene.addItem(slot)
            self._slots.append(slot)

        self._scene.setSceneRect(self.scene_rect())
        self.fitInView(self.scene_rect(), Qt.AspectRatioMode.KeepAspectRatio)

    def set_template(self, image_path: str) -> None:
        pixmap = QPixmap(image_path) if image_path else QPixmap()
        if pixmap.isNull():
            self._sheet_item.setPixmap(QPixmap())
            return
        self._sheet_item.setPixmap(
            pixmap.scaled(
                SHEET_WIDTH_PX,
                SHEET_HEIGHT_PX,
                Qt.AspectRatioMode.IgnoreAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )

    def set_photo_in_slot(self, slot_index: int, image_path: str) -> None:
        if not 0 <= slot_index < len(self._slots):
            return
        pixmap = QPixmap(image_path)
        if pixmap.isNull():
            return
        old = self._photo_items.get(slot_index)
        if old is not None:
            self._scene.removeItem(old)
        rect = self._slots[slot_index].rect()
        item = QGraphicsPixmapItem(
            pixmap.scaled(
                int(rect.width()),
                int(rect.height()),
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
        )
        item.setPos(rect.x(), rect.y())
        item.setZValue(-1)
        self._scene.addItem(item)
        self._photo_items[slot_index] = item

    def zoom_in(self) -> None:
        self.scale(1.25, 1.25)

    def zoom_out(self) -> None:
        self.scale(0.8, 0.8)

    def fit_canvas(self) -> None:
        self.fitInView(self.scene_rect(), Qt.AspectRatioMode.KeepAspectRatio)

    def mousePressEvent(self, event):
        item = self.itemAt(event.position().toPoint())
        if isinstance(item, SlotRectItem):
            self.slot_selected.emit(item.slot_index)
        super().mousePressEvent(event)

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
        slot_index = item.slot_index if isinstance(item, SlotRectItem) else 0
        if 0 <= slot_index < len(self._slots):
            self.photo_dropped.emit(slot_index, urls[0].toLocalFile())
        event.acceptProposedAction()


__all__ = ["CanvasView", "SlotRectItem"]

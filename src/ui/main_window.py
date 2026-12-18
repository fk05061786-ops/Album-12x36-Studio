from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QIcon, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSplitter,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from src.core.exporter import export_project_sheets, render_12x36_sheet
from src.core.photo_manager import scan_photos
from src.core.slot_detector import detect_slots
from src.core.template_loader import scan_templates
from src.ui.canvas_view import CanvasView
from src.utils.project_io import (
    create_new_project,
    load_project,
    save_project,
    validate_missing_paths,
)


class MainWindow(QMainWindow):
    """Three-pane dark studio workspace for assembling 12x36 album sheets."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Album 12x36 Studio")
        self.resize(1440, 820)
        self.setStyleSheet(
            """
            QWidget { background: #202124; color: #e8eaed; }
            QListWidget { background: #292a2d; border: 1px solid #3c4043; }
            QPushButton { background: #3c4043; padding: 6px; border-radius: 4px; }
            QToolBar { spacing: 6px; }
            """
        )

        self.project = create_new_project()
        self.templates: list[dict] = []
        self.photos: list[dict] = []
        self.current_spread = 0

        self._build_actions()
        self._build_ui()
        self._refresh_spread_strip()
        self._select_spread(0)

    # ---------- UI construction ----------

    def _build_actions(self) -> None:
        actions = [
            ("New Project", self.new_project),
            ("Open Project", self.open_project),
            ("Save Project", self.save_project),
            ("Export Current Sheet", self.export_current_sheet),
            ("Export All Sheets", self.export_all_sheets),
        ]
        toolbar = QToolBar("Main", self)
        self.addToolBar(toolbar)
        for text, callback in actions:
            action = QAction(text, self)
            action.triggered.connect(callback)
            toolbar.addAction(action)

        menu = self.menuBar().addMenu("File")
        for text, callback in actions:
            action = QAction(text, self)
            action.triggered.connect(callback)
            menu.addAction(action)

    def _build_ui(self) -> None:
        splitter = QSplitter(Qt.Orientation.Horizontal, self)

        left = QWidget()
        left_layout = QVBoxLayout(left)
        self.template_list = QListWidget()
        self.template_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.template_list.itemClicked.connect(self._on_template_selected)
        left_layout.addLayout(self._folder_row("Template Folder", self.choose_template_folder))
        left_layout.addWidget(QLabel("Templates (12x36)"))
        left_layout.addWidget(self.template_list)

        center = QWidget()
        center_layout = QVBoxLayout(center)
        self.canvas = CanvasView()
        self.canvas.slot_selected.connect(self._on_slot_selected)
        self.canvas.photo_dropped.connect(self._on_photo_dropped)
        zoom_row = QHBoxLayout()
        for text, callback in (
            ("Zoom In", self.canvas.zoom_in),
            ("Zoom Out", self.canvas.zoom_out),
            ("Fit", self.canvas.fit_canvas),
        ):
            button = QPushButton(text)
            button.clicked.connect(callback)
            zoom_row.addWidget(button)
        center_layout.addLayout(zoom_row)
        center_layout.addWidget(self.canvas, stretch=1)
        center_layout.addWidget(QLabel("Spreads"))
        self.spread_strip = QListWidget()
        self.spread_strip.setFlow(QListWidget.Flow.LeftToRight)
        self.spread_strip.setWrapping(True)
        self.spread_strip.setMaximumHeight(90)
        self.spread_strip.currentRowChanged.connect(self._select_spread)
        center_layout.addWidget(self.spread_strip)
        sheet_row = QHBoxLayout()
        for text, callback in (
            ("Add Sheet", self.add_sheet),
            ("Duplicate Sheet", self.duplicate_sheet),
            ("Delete Sheet", self.delete_sheet),
        ):
            button = QPushButton(text)
            button.clicked.connect(callback)
            sheet_row.addWidget(button)
        center_layout.addLayout(sheet_row)

        right = QWidget()
        right_layout = QVBoxLayout(right)
        self.photo_list = QListWidget()
        self.photo_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.photo_list.itemClicked.connect(self._on_photo_selected)
        right_layout.addLayout(self._folder_row("Client Photo Folder", self.choose_photo_folder))
        right_layout.addWidget(QLabel("Photos"))
        right_layout.addWidget(self.photo_list)

        for pane, stretch in ((left, 1), (center, 4), (right, 1)):
            splitter.addWidget(pane)
            splitter.setStretchFactor(splitter.indexOf(pane), stretch)
        self.setCentralWidget(splitter)

    @staticmethod
    def _folder_row(label: str, callback) -> QHBoxLayout:
        row = QHBoxLayout()
        row.addWidget(QLabel(label))
        button = QPushButton("Browse...")
        button.clicked.connect(callback)
        row.addWidget(button)
        return row

    # ---------- Project state ----------

    def new_project(self) -> None:
        self.project = create_new_project()
        self.current_spread = 0
        self._refresh_spread_strip()
        self._select_spread(0)

    def open_project(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Open Project", "", "Album Project (*.json)")
        if not path:
            return
        try:
            self.project = load_project(path)
        except Exception as exc:
            QMessageBox.warning(self, "Open Project", f"Could not open project:\n{exc}")
            return
        missing = validate_missing_paths(self.project)
        if missing:
            QMessageBox.information(
                self, "Missing Files", f"{len(missing)} referenced file(s) are missing."
            )
        self.current_spread = 0
        self._refresh_spread_strip()
        self._select_spread(0)

    def save_project(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Save Project", "album.json", "Album Project (*.json)")
        if not path:
            return
        try:
            save_project(self.project, path)
        except Exception as exc:
            QMessageBox.warning(self, "Save Project", f"Could not save project:\n{exc}")

    def _current_spread(self) -> dict:
        spreads = self.project.setdefault("spreads", [])
        if not spreads:
            spreads.append({"template_path": "", "placements": []})
        if not 0 <= self.current_spread < len(spreads):
            self.current_spread = 0
        return spreads[self.current_spread]

    def _refresh_spread_strip(self) -> None:
        self.spread_strip.blockSignals(True)
        self.spread_strip.clear()
        count = len(self.project.get("spreads", []))
        for index in range(1, count + 1):
            self.spread_strip.addItem(QListWidgetItem(f"Sheet {index:02d}"))
        self.spread_strip.blockSignals(False)

    def _select_spread(self, row: int) -> None:
        if row < 0:
            return
        self.current_spread = row
        spread = self._current_spread()
        boxes = detect_slots(spread.get("template_path", ""), expected_count=4)
        self.canvas.set_slots(boxes)
        template_path = spread.get("template_path", "")
        if template_path:
            self.canvas.set_template(template_path)
        for placement in spread.get("placements", []):
            slot = placement.get("slot_index", 0)
            if placement.get("photo_path"):
                self.canvas.set_photo_in_slot(int(slot), placement["photo_path"])

    def add_sheet(self) -> None:
        self.project.setdefault("spreads", []).append({"template_path": "", "placements": []})
        self._refresh_spread_strip()
        self._select_spread(len(self.project["spreads"]) - 1)

    def duplicate_sheet(self) -> None:
        import json

        spread = self._current_spread()
        self.project.setdefault("spreads", []).append(json.loads(json.dumps(spread)))
        self._refresh_spread_strip()
        self._select_spread(len(self.project["spreads"]) - 1)

    def delete_sheet(self) -> None:
        if len(self.project.get("spreads", [])) <= 1:
            QMessageBox.information(self, "Delete Sheet", "A project needs at least one sheet.")
            return
        del self.project["spreads"][self.current_spread]
        self.current_spread = max(0, self.current_spread - 1)
        self._refresh_spread_strip()
        self._select_spread(self.current_spread)

    # ---------- Templates and photos ----------

    def choose_template_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Template Folder")
        if not folder:
            return
        try:
            self.templates = scan_templates(folder)
        except Exception as exc:
            QMessageBox.warning(self, "Templates", f"Could not scan templates:\n{exc}")
            return
        self.template_list.clear()
        for template in self.templates:
            self.template_list.addItem(QListWidgetItem(template["name"]))

    def choose_photo_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Client Photo Folder")
        if not folder:
            return
        try:
            self.photos = scan_photos(folder, recursive=True)
        except Exception as exc:
            QMessageBox.warning(self, "Photos", f"Could not scan photos:\n{exc}")
            return
        self.photo_list.clear()
        for photo in self.photos:
            self.photo_list.addItem(QListWidgetItem(photo["name"]))

    def _on_template_selected(self, item: QListWidgetItem) -> None:
        index = self.template_list.row(item)
        if not 0 <= index < len(self.templates):
            return
        template = self.templates[index]
        self._current_spread()["template_path"] = template["path"]
        self.canvas.set_template(template["path"])
        self.canvas.set_slots(detect_slots(template["path"], expected_count=4))
        self.canvas.fit_canvas()

    def _on_slot_selected(self, slot_index: int) -> None:
        self.statusBar().showMessage(f"Slot {slot_index + 1} selected")

    def _on_photo_selected(self, item: QListWidgetItem) -> None:
        index = self.photo_list.row(item)
        if not 0 <= index < len(self.photos):
            self.statusBar().showMessage(self.photos[index]["path"])

    def _on_photo_dropped(self, slot_index: int, image_path: str) -> None:
        if not image_path:
            return
        self.canvas.set_photo_in_slot(slot_index, image_path)
        matching = next((p for p in self.photos if p["path"] == image_path), None)
        placement = {
            "photo_id": matching["id"] if matching else Path(image_path).stem,
            "photo_path": image_path,
            "box": self._slot_box(slot_index),
            "zoom": 1.0,
            "pan_x": 0.0,
            "pan_y": 0.0,
            "rotation": 0.0,
            "slot_index": slot_index,
        }
        placements = self._current_spread().setdefault("placements", [])
        for existing in placements:
            if int(existing.get("slot_index", -1)) == slot_index:
                existing.update(placement)
                return
        placements.append(placement)

    def _slot_box(self, slot_index: int) -> list[int]:
        slots = detect_slots(self._current_spread().get("template_path", ""), expected_count=4)
        if 0 <= slot_index < len(slots):
            return [int(v) for v in slots[slot_index]]
        return [0, 0, 10800, 3600]

    # ---------- Export ----------

    def export_current_sheet(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Export Sheet", "sheet_01.jpg", "JPEG (*.jpg *.jpeg)")
        if not path:
            return
        spread = self._current_spread()
        try:
            render_12x36_sheet(spread.get("template_path", ""), spread.get("placements", []), path)
        except Exception as exc:
            QMessageBox.warning(self, "Export", f"Could not export sheet:\n{exc}")

    def export_all_sheets(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Export Folder")
        if not folder:
            return
        try:
            files = export_project_sheets(self.project, folder)
        except Exception as exc:
            QMessageBox.warning(self, "Export", f"Could not export sheets:\n{exc}")
            return
        QMessageBox.information(self, "Export", f"Exported {len(files)} sheet(s) to:\n{folder}")


__all__ = ["MainWindow"]

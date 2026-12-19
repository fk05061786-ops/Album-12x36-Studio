from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSize, Qt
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
    QSizePolicy,
    QSplitter,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from src.core.auto_album import build_album_spreads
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
        toolbar.setMovable(False)
        if toolbar.layout() is not None:
            toolbar.layout().setSpacing(8)
        toolbar.setIconSize(QSize(16, 16))
        self.addToolBar(toolbar)

        auto_btn = QPushButton("Auto-Build Album")
        auto_btn.setObjectName("autoBuildButton")
        auto_btn.setStyleSheet(
            "QPushButton#autoBuildButton { background:#1a73e8; color:white; font-weight:bold;"
            " padding:7px 14px; border-radius:4px; }"
            "QPushButton#autoBuildButton:hover { background:#2b7de9; }"
        )
        auto_btn.clicked.connect(self.auto_build_album)
        toolbar.addWidget(auto_btn)
        toolbar.addSeparator()

        for text, callback in actions:
            action = QAction(text, self)
            action.triggered.connect(callback)
            toolbar.addAction(action)

        menu = self.menuBar().addMenu("File")
        auto_action = QAction("Auto-Build Album", self)
        auto_action.triggered.connect(self.auto_build_album)
        menu.addAction(auto_action)
        menu.addSeparator()
        for text, callback in actions:
            action = QAction(text, self)
            action.triggered.connect(callback)
            menu.addAction(action)

    def _build_ui(self) -> None:
        splitter = QSplitter(Qt.Orientation.Horizontal, self)

        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(6, 6, 6, 6)
        left_layout.setSpacing(6)
        self.template_list = QListWidget()
        self.template_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.template_list.setViewMode(QListWidget.ViewMode.IconMode)
        self.template_list.setIconSize(QSize(180, 60))
        self.template_list.setGridSize(QSize(200, 96))
        self.template_list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.template_list.setMovement(QListWidget.Movement.Static)
        self.template_list.setSpacing(8)
        self.template_list.setWordWrap(True)
        self.template_list.itemClicked.connect(self._on_template_selected)
        left_layout.addLayout(self._folder_row("Template Folder", self.choose_template_folder))
        left_layout.addWidget(QLabel("Templates (12x36)"))
        left_layout.addWidget(self.template_list)

        center = QWidget()
        center_layout = QVBoxLayout(center)
        center_layout.setContentsMargins(6, 6, 6, 6)
        center_layout.setSpacing(6)
        self.canvas = CanvasView()
        self.canvas.slot_selected.connect(self._on_slot_selected)
        self.canvas.photo_dropped.connect(self._on_photo_dropped)
        zoom_row = QHBoxLayout()
        zoom_row.setSpacing(6)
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
        self.spread_strip.setViewMode(QListWidget.ViewMode.IconMode)
        self.spread_strip.setFlow(QListWidget.Flow.LeftToRight)
        self.spread_strip.setWrapping(False)
        self.spread_strip.setMovement(QListWidget.Movement.Static)
        self.spread_strip.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.spread_strip.setIconSize(QSize(132, 44))
        self.spread_strip.setGridSize(QSize(150, 76))
        self.spread_strip.setSpacing(6)
        self.spread_strip.setMaximumHeight(96)
        self.spread_strip.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.spread_strip.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.spread_strip.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.spread_strip.currentRowChanged.connect(self._select_spread)
        center_layout.addWidget(self.spread_strip)
        sheet_row = QHBoxLayout()
        sheet_row.setSpacing(6)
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
        right_layout.setContentsMargins(6, 6, 6, 6)
        right_layout.setSpacing(6)
        self.photo_list = QListWidget()
        self.photo_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.photo_list.setViewMode(QListWidget.ViewMode.IconMode)
        self.photo_list.setIconSize(QSize(120, 120))
        self.photo_list.setGridSize(QSize(140, 150))
        self.photo_list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.photo_list.setMovement(QListWidget.Movement.Static)
        self.photo_list.setSpacing(8)
        self.photo_list.setWordWrap(True)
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
        spreads = self.project.get("spreads", []) or []
        for index, spread in enumerate(spreads, start=1):
            label = f"Sheet {index:02d}"
            item = QListWidgetItem(label)
            template_path = str((spread or {}).get("template_path", "") or "")
            if template_path:
                pix = QPixmap(template_path)
                if not pix.isNull():
                    item.setIcon(QIcon(pix.scaled(132, 44, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)))
            item.setToolTip(template_path or label)
            self.spread_strip.addItem(item)
        self.spread_strip.setCurrentRow(min(self.current_spread, max(0, len(spreads) - 1)))
        self.spread_strip.blockSignals(False)

    def _select_spread(self, row: int) -> None:
        spreads = self.project.get("spreads", []) or []
        if row < 0 or row >= len(spreads):
            return
        self.current_spread = row
        spread = self._current_spread()
        placements = spread.get("placements", []) or []
        template_path = str(spread.get("template_path", "") or "")
        expected = len(placements) if placements else 4
        boxes = detect_slots(template_path, expected_count=max(1, expected))
        self.canvas.set_slots(boxes)
        if template_path:
            self.canvas.set_template(template_path)
        for placement in placements:
            slot = placement.get("slot_index")
            if slot is None:
                continue
            photo_path = placement.get("photo_path")
            if photo_path:
                self.canvas.set_photo_in_slot(int(slot), str(photo_path))
        self.canvas.fit_canvas()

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
            label = template.get("name", "Template")
            item = QListWidgetItem(label)
            thumb = template.get("thumbnail")
            icon_source = thumb or template.get("path")
            if icon_source:
                pix = QPixmap(str(icon_source))
                if not pix.isNull():
                    item.setIcon(QIcon(pix.scaled(180, 60, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)))
            item.setToolTip(str(template.get("path", label)))
            self.template_list.addItem(item)
        load_errors = [t for t in self.templates if t.get("error")]
        if load_errors:
            self.statusBar().showMessage(f"Loaded {len(self.templates)} template(s); {len(load_errors)} had read warnings.")
        else:
            self.statusBar().showMessage(f"Loaded {len(self.templates)} template(s).")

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
            label = photo.get("name", "Photo")
            item = QListWidgetItem(label)
            thumb = photo.get("thumbnail") or photo.get("path")
            if thumb:
                pix = QPixmap(str(thumb))
                if not pix.isNull():
                    item.setIcon(QIcon(pix.scaled(120, 120, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)))
            item.setToolTip(str(photo.get("path", label)))
            self.photo_list.addItem(item)
        self.statusBar().showMessage(f"Loaded {len(self.photos)} photo(s).")

    def _on_template_selected(self, item: QListWidgetItem) -> None:
        index = self.template_list.row(item)
        if not 0 <= index < len(self.templates):
            return
        template = self.templates[index]
        spread = self._current_spread()
        spread["template_path"] = template["path"]
        # Preserve existing placements if possible but refresh boxes for the new template.
        existing = {int(p.get("slot_index", i)): p for i, p in enumerate(spread.get("placements", []) or []) if isinstance(p, dict)}
        boxes = detect_slots(template["path"], expected_count=max(1, len(existing) or 4))
        self.canvas.set_slots(boxes)
        self.canvas.set_template(template["path"])
        refreshed: list[dict] = []
        for i, box in enumerate(boxes):
            placement = dict(existing.get(i, {}))
            if not placement:
                continue
            placement["slot_index"] = i
            placement["box"] = [int(v) for v in box]
            refreshed.append(placement)
            if placement.get("photo_path"):
                self.canvas.set_photo_in_slot(i, str(placement["photo_path"]))
        spread["placements"] = refreshed
        self._refresh_spread_strip()
        self.canvas.fit_canvas()

    def _on_slot_selected(self, slot_index: int) -> None:
        self.statusBar().showMessage(f"Slot {slot_index + 1} selected")

    def _on_photo_selected(self, item: QListWidgetItem) -> None:
        index = self.photo_list.row(item)
        if 0 <= index < len(self.photos):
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
        spread = self._current_spread()
        slots = detect_slots(spread.get("template_path", ""), expected_count=max(1, len(spread.get("placements", []) or []) or 4))
        if 0 <= slot_index < len(slots):
            return [int(v) for v in slots[slot_index]]
        return [0, 0, 10800, 3600]

    def auto_build_album(self) -> None:
        if not self.templates:
            QMessageBox.information(self, "Auto-Build Album", "Load a template folder first.")
            return
        if not self.photos:
            QMessageBox.information(self, "Auto-Build Album", "Load a client photo folder first.")
            return
        try:
            spreads = build_album_spreads(
                templates=self.templates,
                photos=self.photos,
                slot_detector_fn=lambda template_path: detect_slots(template_path, expected_count=4),
                spread_count=len(self.templates),
            )
        except Exception as exc:
            QMessageBox.warning(self, "Auto-Build Album", f"Could not auto-build album:\n{exc}")
            return

        if not spreads:
            QMessageBox.information(self, "Auto-Build Album", "No spreads were built.")
            return

        self.project.setdefault("sheet_size", create_new_project().get("sheet_size", {}))
        self.project["spreads"] = spreads
        self.current_spread = 0
        self._refresh_spread_strip()
        self._select_spread(0)
        self.statusBar().showMessage(
            f"Auto-built {len(spreads)} spread(s) from {len(self.templates)} template(s) and {len(self.photos)} photo(s)."
        )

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

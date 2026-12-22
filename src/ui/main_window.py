from __future__ import annotations

import json
import logging
import sys
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QActionGroup, QDesktopServices, QIcon, QKeySequence, QPixmap, QUndoStack
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QProgressDialog,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from src.core.auto_album import (
    SMART_CROP_ZOOM,
    TEMPLATE_MODE_ALL,
    TEMPLATE_MODE_LABELS,
    TEMPLATE_MODE_PREFER_PSD,
    TEMPLATE_MODE_PSD_ONLY,
    build_album_spreads,
    plan_sheet_count,
)
from src.core.exporter import export_project_sheets, render_12x36_sheet
from src.core.photo_manager import copy_unplaced_photos, scan_photos
from src.core.project_validator import format_validation_summary, validate_project
from src.core.recovery import (
    clear_recovery_files,
    find_latest_recovery,
    save_recovery_snapshot,
)
from src.core.smart_crop import compute_smart_crop_pan, detect_faces, open_photo
from src.core.slot_detector import detect_slots
from src.core.slot_overrides import (
    has_slot_override,
    load_slot_override,
    validate_slots,
)
from src.core.template_loader import scan_templates, template_preview
from src.ui.canvas_view import CanvasView
from src.ui.theme import apply_theme
from src.ui.undo_commands import (
    InsertSheetCommand,
    MoveSheetCommand,
    PlacementCommand,
    RemoveSheetCommand,
    ReplaceSpreadsCommand,
    SlotLayoutCommand,
    SlotOverrideCommand,
)
from src.utils.preferences import load_preferences, save_preferences
from src.utils.project_io import (
    create_new_project,
    get_spread_slots,
    load_project,
    save_project,
    set_spread_slots,
    validate_missing_paths,
)

logger = logging.getLogger(__name__)

# Crash-recovery autosave cadence (2.5 minutes).
AUTOSAVE_INTERVAL_MS = 150_000


def _app_icon_path() -> Path | None:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))
    candidate = base / "assets" / "Album12x36Studio.ico"
    return candidate if candidate.is_file() else None


class MainWindow(QMainWindow):
    """Three-pane studio workspace for assembling 12x36 album sheets."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Album 12x36 Studio")
        self.resize(1560, 900)
        icon_path = _app_icon_path()
        if icon_path is not None:
            icon = QIcon(str(icon_path))
            if not icon.isNull():
                self.setWindowIcon(icon)

        self.prefs = load_preferences()
        self.project = create_new_project()
        self.templates: list[dict] = []
        self.photos: list[dict] = []
        self.current_spread = 0
        self.selected_slot = -1
        self._photo_folder = ""
        self._photo_icon_cache: dict[str, QIcon] = {}
        self._slot_baseline: list[list[int]] = []
        self._last_slot_boxes: list[list[int]] | None = None
        self._force_dirty = False
        self._autosave_interval_ms = AUTOSAVE_INTERVAL_MS
        self.undo_stack = QUndoStack(self)

        self._build_actions()
        self._build_ui()
        self._apply_theme(self.prefs.get("theme_mode", "dark"))
        self._refresh_spread_strip()
        self._select_spread(0)
        self._sync_inspector()

        self.undo_stack.cleanChanged.connect(self._on_clean_changed)
        self._update_title()
        self._autosave_timer = QTimer(self)
        self._autosave_timer.setInterval(self._autosave_interval_ms)
        self._autosave_timer.timeout.connect(self._autosave_recovery)
        self._autosave_timer.start()
        # Deferred so a recovery prompt never blocks window construction.
        QTimer.singleShot(0, self._check_startup_recovery)

    # ---------- UI construction ----------

    def _build_actions(self) -> None:
        self.toolbar = QToolBar("Main", self)
        self.toolbar.setMovable(False)
        self.toolbar.setIconSize(QSize(16, 16))
        self.toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, self.toolbar)

        self.undo_action = self.undo_stack.createUndoAction(self, "Undo")
        self.undo_action.setShortcut(QKeySequence.StandardKey.Undo)
        self.redo_action = self.undo_stack.createRedoAction(self, "Redo")
        self.redo_action.setShortcut(QKeySequence("Ctrl+Y"))
        for action in (self.undo_action, self.redo_action):
            self.toolbar.addAction(action)
        self.toolbar.addSeparator()

        self.undo_stack.indexChanged.connect(self._on_undo_index_changed)
        self._on_undo_index_changed(self.undo_stack.index())

        self.auto_build_btn = QPushButton("Auto-Build Album")
        self.auto_build_btn.setObjectName("primaryButton")
        self.auto_build_btn.clicked.connect(self.auto_build_album)
        self.toolbar.addWidget(self.auto_build_btn)
        self.template_mode_combo = QComboBox()
        for mode in (TEMPLATE_MODE_PSD_ONLY, TEMPLATE_MODE_PREFER_PSD, TEMPLATE_MODE_ALL):
            self.template_mode_combo.addItem(TEMPLATE_MODE_LABELS[mode], mode)
        saved_mode = str(self.prefs.get("template_selection_mode") or TEMPLATE_MODE_PSD_ONLY)
        saved_index = self.template_mode_combo.findData(saved_mode)
        self.template_mode_combo.setCurrentIndex(saved_index if saved_index >= 0 else 0)
        self.template_mode_combo.setToolTip("Which templates Auto-Build may use")
        self.template_mode_combo.currentIndexChanged.connect(self._on_template_mode_changed)
        self.toolbar.addWidget(self.template_mode_combo)
        self.toolbar.addSeparator()

        file_actions = [
            ("New Project", self.new_project, None),
            ("Open Project", self.open_project, QKeySequence.StandardKey.Open),
            ("Save Project", self.save_project, QKeySequence.StandardKey.Save),
            ("Export Current", self.export_current_sheet, None),
            ("Export All Sheets", self.export_all_sheets, QKeySequence("Ctrl+E")),
        ]
        self.menu_file = self.menuBar().addMenu("File")
        self._action_auto_build = QAction("Auto-Build Album", self)
        self._action_auto_build.setShortcut(QKeySequence("Ctrl+B"))
        self._action_auto_build.triggered.connect(self.auto_build_album)
        self.menu_file.addAction(self._action_auto_build)
        self.menu_file.addSeparator()
        for text, callback, shortcut in file_actions:
            action = QAction(text, self)
            action.triggered.connect(callback)
            if shortcut:
                action.setShortcut(shortcut)
            self.toolbar.addAction(action)
            self.menu_file.addAction(action)

        self.menu_file.addSeparator()
        self._action_validate = QAction("Validate Project", self)
        self._action_validate.triggered.connect(self.validate_project_action)
        self.menu_file.addAction(self._action_validate)
        self._action_export_unplaced = QAction("Export Unplaced Photos...", self)
        self._action_export_unplaced.triggered.connect(self.export_unplaced_photos)
        self.menu_file.addAction(self._action_export_unplaced)
        self.menu_recent = self.menu_file.addMenu("Open Recent")
        self._refresh_recent_menu()

        self.menu_edit = self.menuBar().addMenu("Edit")
        self.menu_edit.addAction(self.undo_action)
        self.menu_edit.addAction(self.redo_action)

        self.menu_view = self.menuBar().addMenu("View")
        theme_group = QActionGroup(self)
        theme_group.setExclusive(True)
        self.action_dark = QAction("Dark Studio Theme", self, checkable=True)
        self.action_light = QAction("Light Proofing Theme", self, checkable=True)
        self.action_dark.setChecked(self.prefs.get("theme_mode", "dark") == "dark")
        self.action_light.setChecked(self.prefs.get("theme_mode", "dark") == "light")
        self.action_dark.triggered.connect(lambda: self._apply_theme("dark"))
        self.action_light.triggered.connect(lambda: self._apply_theme("light"))
        for action in (self.action_dark, self.action_light):
            theme_group.addAction(action)
            self.menu_view.addAction(action)
        self.menu_view.addSeparator()
        self.action_guides = QAction("Show Center Crease + Safe Margins", self, checkable=True)
        self.action_guides.setChecked(False)
        self.action_guides.triggered.connect(self._toggle_guides)
        self.menu_view.addAction(self.action_guides)
        self.action_print_guides = QAction('Show Bleed (0.25") + Safe Zone (0.5")', self, checkable=True)
        self.action_print_guides.setChecked(False)
        self.action_print_guides.triggered.connect(self._toggle_print_guides)
        self.menu_view.addAction(self.action_print_guides)

        # Extra shortcuts.
        self._action_clear_slot = QAction("Clear Slot", self)
        self._action_clear_slot.setShortcut(QKeySequence(Qt.Key.Key_Delete))
        self._action_clear_slot.triggered.connect(self.clear_selected_slot)
        self.addAction(self._action_clear_slot)

    def _on_undo_index_changed(self, _index: int) -> None:
        undo_text = self.undo_stack.undoText()
        redo_text = self.undo_stack.redoText()
        self.undo_action.setToolTip(f"Undo {undo_text}" if undo_text else "Nothing to undo")
        self.redo_action.setToolTip(f"Redo {redo_text}" if redo_text else "Nothing to redo")

    def _build_ui(self) -> None:
        splitter = QSplitter(Qt.Orientation.Horizontal, self)

        # Left: templates
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(8, 8, 8, 8)
        left_layout.setSpacing(6)
        left_layout.addLayout(self._folder_row("Template Folder", self.choose_template_folder))
        left_layout.addWidget(QLabel("Templates"))

        filter_row = QHBoxLayout()
        filter_row.setSpacing(6)
        self.template_search = QLineEdit()
        self.template_search.setPlaceholderText("Search templates...")
        self.template_search.textChanged.connect(self._refresh_template_list)
        self.template_filter = QComboBox()
        self.template_filter.addItems(["All", "PSD", "PNG", "12x36"])
        self.template_filter.currentTextChanged.connect(self._refresh_template_list)
        filter_row.addWidget(self.template_search, 1)
        filter_row.addWidget(self.template_filter)
        left_layout.addLayout(filter_row)

        self.template_list = QListWidget()
        self.template_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.template_list.setViewMode(QListWidget.ViewMode.IconMode)
        self.template_list.setIconSize(QSize(180, 60))
        self.template_list.setGridSize(QSize(204, 102))
        self.template_list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.template_list.setMovement(QListWidget.Movement.Static)
        self.template_list.setSpacing(8)
        self.template_list.setWordWrap(True)
        self.template_list.itemClicked.connect(self._on_template_selected)
        left_layout.addWidget(self.template_list, 1)

        # Center: canvas + spreads
        center = QWidget()
        center_layout = QVBoxLayout(center)
        center_layout.setContentsMargins(8, 8, 8, 8)
        center_layout.setSpacing(6)
        self.canvas = CanvasView()
        self.canvas.slot_selected.connect(self._on_slot_selected)
        self.canvas.photo_dropped.connect(self._on_photo_dropped)
        self.canvas.slot_context_action.connect(self._on_slot_context_action)
        self.canvas.slots_changed.connect(self._on_canvas_slots_changed)
        self.canvas.photo_panned.connect(self._on_photo_panned)

        view_row = QHBoxLayout()
        view_row.setSpacing(6)
        for text, callback in (
            ("Zoom In", self.canvas.zoom_in),
            ("Zoom Out", self.canvas.zoom_out),
            ("Fit", self.canvas.fit_canvas),
        ):
            btn = QPushButton(text)
            btn.clicked.connect(callback)
            view_row.addWidget(btn)
        self.guides_check = QCheckBox("Guides")
        self.guides_check.toggled.connect(self._set_guides)
        view_row.addWidget(self.guides_check)
        self.print_guides_check = QCheckBox("Bleed/Safe")
        self.print_guides_check.setToolTip('0.25" bleed and 0.5" safe zone')
        self.print_guides_check.toggled.connect(self._set_print_guides)
        view_row.addWidget(self.print_guides_check)
        view_row.addStretch(1)
        view_row.addWidget(QLabel("JPG Quality"))
        self.quality_spin = QSpinBox()
        self.quality_spin.setRange(70, 100)
        self.quality_spin.setValue(int(self.prefs.get("jpg_quality", 95)))
        self.quality_spin.valueChanged.connect(self._on_quality_changed)
        view_row.addWidget(self.quality_spin)
        center_layout.addLayout(view_row)
        center_layout.addWidget(self.canvas, 1)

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
            ("Move ◀", self.move_sheet_left),
            ("Move ▶", self.move_sheet_right),
        ):
            btn = QPushButton(text)
            btn.clicked.connect(callback)
            sheet_row.addWidget(btn)
        center_layout.addLayout(sheet_row)

        # Right: photos + inspector
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(8, 8, 8, 8)
        right_layout.setSpacing(6)
        photo_folder_row = self._folder_row("Client Photo Folder", self.choose_photo_folder)
        self.include_subfolders_check = QCheckBox("Include Subfolders")
        self.include_subfolders_check.setToolTip(
            "Scan nested folders (Haldi, Sangeet, Wedding, ...) inside the client folder"
        )
        self.include_subfolders_check.setChecked(bool(self.prefs.get("include_subfolders", False)))
        self.include_subfolders_check.toggled.connect(self._on_include_subfolders_toggled)
        photo_folder_row.addWidget(self.include_subfolders_check)
        right_layout.addLayout(photo_folder_row)
        photo_head = QHBoxLayout()
        photo_head.addWidget(QLabel("Photos"))
        self.photo_count_label = QLabel("Photos: 0 total | Used: 0 | Remaining: 0")
        self.photo_count_label.setObjectName("mutedLabel")
        photo_head.addWidget(self.photo_count_label)
        photo_head.addStretch(1)
        self.hide_used_check = QCheckBox("Hide Used")
        self.hide_used_check.toggled.connect(self._on_photo_filter_toggled)
        photo_head.addWidget(self.hide_used_check)
        self.remaining_only_check = QCheckBox("Remaining Only")
        self.remaining_only_check.setToolTip("Show only photos that are not placed on any sheet yet")
        self.remaining_only_check.toggled.connect(self._on_photo_filter_toggled)
        photo_head.addWidget(self.remaining_only_check)
        right_layout.addLayout(photo_head)

        photo_filter_row = QHBoxLayout()
        photo_filter_row.setSpacing(6)
        self.photo_search = QLineEdit()
        self.photo_search.setPlaceholderText("Search photos...")
        self.photo_search.setClearButtonEnabled(True)
        self.photo_search.textChanged.connect(self._refresh_photo_list)
        self.photo_sort = QComboBox()
        self.photo_sort.addItems(
            ["Order: Folder", "Name (A–Z)", "Name (Z–A)", "Remaining First", "Used First"]
        )
        self.photo_sort.currentTextChanged.connect(self._refresh_photo_list)
        photo_filter_row.addWidget(self.photo_search, 1)
        photo_filter_row.addWidget(self.photo_sort)
        right_layout.addLayout(photo_filter_row)

        self.photo_list = QListWidget()
        self.photo_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.photo_list.setViewMode(QListWidget.ViewMode.IconMode)
        self.photo_list.setIconSize(QSize(120, 120))
        self.photo_list.setGridSize(QSize(148, 156))
        self.photo_list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.photo_list.setMovement(QListWidget.Movement.Static)
        self.photo_list.setSpacing(8)
        self.photo_list.setWordWrap(True)
        self.photo_list.itemClicked.connect(self._on_photo_selected)
        right_layout.addWidget(self.photo_list, 1)

        inspector = QGroupBox("Slot Inspector")
        insp = QGridLayout(inspector)
        insp.setHorizontalSpacing(6)
        insp.setVerticalSpacing(6)
        self.slot_label = QLabel("No slot selected")
        self.slot_label.setObjectName("mutedLabel")
        insp.addWidget(self.slot_label, 0, 0, 1, 4)

        insp.addWidget(QLabel("Zoom"), 1, 0)
        self.zoom_spin = QDoubleSpinBox()
        self.zoom_spin.setRange(1.0, 3.0)
        self.zoom_spin.setSingleStep(0.05)
        self.zoom_spin.setValue(1.0)
        self.zoom_spin.valueChanged.connect(self._apply_inspector_changes)
        insp.addWidget(self.zoom_spin, 1, 1)

        insp.addWidget(QLabel("Rotate"), 1, 2)
        self.rotate_spin = QSpinBox()
        self.rotate_spin.setRange(-180, 180)
        self.rotate_spin.setSingleStep(90)
        self.rotate_spin.setValue(0)
        self.rotate_spin.valueChanged.connect(self._apply_inspector_changes)
        insp.addWidget(self.rotate_spin, 1, 3)

        insp.addWidget(QLabel("Pan X"), 2, 0)
        self.pan_x_spin = QSpinBox()
        self.pan_x_spin.setRange(-10000, 10000)
        self.pan_x_spin.setSingleStep(10)
        self.pan_x_spin.valueChanged.connect(self._apply_inspector_changes)
        insp.addWidget(self.pan_x_spin, 2, 1)

        insp.addWidget(QLabel("Pan Y"), 2, 2)
        self.pan_y_spin = QSpinBox()
        self.pan_y_spin.setRange(-10000, 10000)
        self.pan_y_spin.setSingleStep(10)
        self.pan_y_spin.valueChanged.connect(self._apply_inspector_changes)
        insp.addWidget(self.pan_y_spin, 2, 3)

        self.slot_x_spin = QSpinBox()
        self.slot_x_spin.setRange(0, 10800)
        self.slot_y_spin = QSpinBox()
        self.slot_y_spin.setRange(0, 3600)
        self.slot_w_spin = QSpinBox()
        self.slot_w_spin.setRange(20, 10800)
        self.slot_h_spin = QSpinBox()
        self.slot_h_spin.setRange(20, 3600)
        for spin in (self.slot_x_spin, self.slot_y_spin, self.slot_w_spin, self.slot_h_spin):
            spin.setEnabled(False)
            spin.valueChanged.connect(self._apply_slot_geometry)
        insp.addWidget(QLabel("X"), 3, 0)
        insp.addWidget(self.slot_x_spin, 3, 1)
        insp.addWidget(QLabel("Y"), 3, 2)
        insp.addWidget(self.slot_y_spin, 3, 3)
        insp.addWidget(QLabel("W"), 4, 0)
        insp.addWidget(self.slot_w_spin, 4, 1)
        insp.addWidget(QLabel("H"), 4, 2)
        insp.addWidget(self.slot_h_spin, 4, 3)

        edit_row = QHBoxLayout()
        edit_row.setSpacing(6)
        self.edit_slots_btn = QPushButton("Edit Slots")
        self.edit_slots_btn.setCheckable(True)
        self.edit_slots_btn.toggled.connect(self._toggle_slot_edit_mode)
        self.add_slot_btn = QPushButton("Add Slot")
        self.add_slot_btn.setEnabled(False)
        self.add_slot_btn.clicked.connect(self._add_slot)
        self.delete_slot_btn = QPushButton("Delete Slot")
        self.delete_slot_btn.setEnabled(False)
        self.delete_slot_btn.clicked.connect(self._delete_slot)
        for w in (self.edit_slots_btn, self.add_slot_btn, self.delete_slot_btn):
            edit_row.addWidget(w)
        insp.addLayout(edit_row, 5, 0, 1, 4)

        save_row = QHBoxLayout()
        save_row.setSpacing(6)
        self.save_slots_btn = QPushButton("Save Slot Layout")
        self.save_slots_btn.setEnabled(False)
        self.save_slots_btn.clicked.connect(self._save_slot_layout)
        self.reset_slots_btn = QPushButton("Reset to Auto-Detect")
        self.reset_slots_btn.setEnabled(False)
        self.reset_slots_btn.clicked.connect(self._reset_slot_layout)
        save_row.addWidget(self.save_slots_btn)
        save_row.addWidget(self.reset_slots_btn)
        insp.addLayout(save_row, 6, 0, 1, 4)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(6)
        self.smart_crop_btn = QPushButton("Smart Crop")
        self.smart_crop_btn.clicked.connect(self.smart_crop_selected_slot)
        self.rotate90_btn = QPushButton("Rotate 90°")
        self.rotate90_btn.clicked.connect(self.rotate_selected_slot)
        self.reset_btn = QPushButton("Reset Fit")
        self.reset_btn.clicked.connect(self.reset_selected_slot)
        self.clear_btn = QPushButton("Clear Slot")
        self.clear_btn.clicked.connect(self.clear_selected_slot)
        for b in (self.smart_crop_btn, self.rotate90_btn, self.reset_btn, self.clear_btn):
            btn_row.addWidget(b)
        insp.addLayout(btn_row, 7, 0, 1, 4)
        right_layout.addWidget(inspector)

        for pane, stretch in ((left, 2), (center, 5), (right, 2)):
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

    # ---------- Theme / prefs ----------

    def _apply_theme(self, mode: str) -> None:
        app = QApplication.instance()
        if app is not None:
            mode = apply_theme(app, mode)
        self.prefs["theme_mode"] = mode
        self.action_dark.setChecked(mode == "dark")
        self.action_light.setChecked(mode == "light")
        save_preferences(self.prefs)

    def _toggle_guides(self, checked: bool) -> None:
        self.guides_check.setChecked(checked)

    def _set_guides(self, checked: bool) -> None:
        self.action_guides.blockSignals(True)
        self.action_guides.setChecked(checked)
        self.action_guides.blockSignals(False)
        self.canvas.set_guides_visible(checked)

    def _toggle_print_guides(self, checked: bool) -> None:
        self.print_guides_check.setChecked(checked)

    def _set_print_guides(self, checked: bool) -> None:
        self.action_print_guides.blockSignals(True)
        self.action_print_guides.setChecked(checked)
        self.action_print_guides.blockSignals(False)
        self.canvas.set_print_guides_visible(checked)

    def _on_quality_changed(self, value: int) -> None:
        self.prefs["jpg_quality"] = int(value)
        save_preferences(self.prefs)

    def _on_template_mode_changed(self, _index: int) -> None:
        mode = self.template_mode_combo.currentData()
        if mode:
            self.prefs["template_selection_mode"] = str(mode)
            save_preferences(self.prefs)

    # ---------- Project state ----------

    def _ensure_spread(self) -> dict:
        spreads = self.project.setdefault("spreads", [])
        if not spreads:
            spreads.append({"template_path": "", "placements": []})
            self.current_spread = 0
        if self.current_spread >= len(spreads):
            self.current_spread = max(0, len(spreads) - 1)
        return spreads[self.current_spread]

    def _sync_spread_template(self, template_path: str) -> None:
        spread = self._ensure_spread()
        spread["template_path"] = template_path or ""
        self.project["spreads"][self.current_spread] = spread

    def _sync_spread_placements(self, placements: list[dict]) -> None:
        spread = self._ensure_spread()
        spread["placements"] = list(placements)
        self.project["spreads"][self.current_spread] = spread

    # ---------- Template / photo loading ----------

    def choose_template_folder(self) -> None:
        start = self.prefs.get("last_template_dir") or ""
        path = QFileDialog.getExistingDirectory(self, "Select Template Folder", start)
        if path:
            self.prefs["last_template_dir"] = path
            save_preferences(self.prefs)
            self.load_templates(path)

    def load_templates(self, folder: str) -> None:
        try:
            # Show every supported file; non-12x36 templates are marked in the list
            # instead of being silently dropped by the loader's ratio filter.
            self.templates = scan_templates(folder, recursive=True, only_12x36=False)
        except Exception as exc:
            self.templates = []
            self._refresh_template_list()
            self.statusBar().showMessage(f"Template scan failed: {exc}", 8000)
            QMessageBox.critical(self, "Template Scan Failed", f"Could not read templates from:\n{folder}\n\n{exc}")
            return
        self._refresh_template_list()
        bad = [t for t in self.templates if t.get("error")]
        ready = sum(1 for t in self.templates if t.get("is_12x36"))
        msg = f"Loaded {len(self.templates)} templates ({ready} at 12x36)"
        if bad:
            msg += f" ({len(bad)} with warnings)"
        self.statusBar().showMessage(msg, 5000)

    def _filtered_templates(self) -> list[dict]:
        query = (self.template_search.text() or "").strip().lower()
        mode = (self.template_filter.currentText() or "All").upper()
        out = []
        for item in self.templates:
            path = str(item.get("path") or "")
            name = str(item.get("name") or Path(path).name)
            fmt = str(item.get("format") or Path(path).suffix.lstrip(".")).lower()
            if mode == "PSD" and fmt != "psd":
                continue
            if mode == "PNG" and fmt != "png":
                continue
            if mode == "12X36" and not item.get("is_12x36"):
                continue
            if query and query not in name.lower() and query not in Path(path).name.lower():
                continue
            out.append(item)
        return out

    def _refresh_template_list(self) -> None:
        self.template_list.clear()
        for item in self._filtered_templates():
            path = str(item.get("path") or "")
            name = str(item.get("name") or Path(path).name)
            thumb = str(item.get("thumbnail") or "")
            icon = QIcon(thumb) if thumb and Path(thumb).exists() else QIcon()
            width, height = item.get("width"), item.get("height")
            dims = f"{width}x{height}" if width and height else "unknown size"
            if not item.get("is_12x36"):
                name = f"{name}  (non-12x36)"
            list_item = QListWidgetItem(icon, name)
            list_item.setData(Qt.ItemDataRole.UserRole, item)
            err = str(item.get("error") or "").strip()
            tip = f"{name}\n{path}\n{str(item.get('format') or '').upper()} {dims}"
            if item.get("is_12x36"):
                tip += "\n12x36 ready"
            else:
                tip += "\nNot 12x36 - will be scaled to 10800x3600 on export"
            if err:
                list_item.setText(f"⚠ {name}")
                tip += f"\nWarning: {err}"
            list_item.setToolTip(tip)
            self.template_list.addItem(list_item)

    def _on_template_selected(self, item: QListWidgetItem) -> None:
        data = item.data(Qt.ItemDataRole.UserRole) or {}
        path = str(data.get("path") or "")
        if not path:
            return
        self._sync_spread_template(path)
        self.canvas.set_template(path)
        # Never invent a preset grid: when detection finds nothing, show the art only.
        slots = detect_slots(path, fallback=False)
        self.canvas.set_slots(slots)
        self._last_slot_boxes = self.canvas.slot_boxes()
        set_spread_slots(self._ensure_spread(), slots)
        # keep existing placements where possible (same slot count); trim extras
        spread = self._ensure_spread()
        placements = [p for p in (spread.get("placements") or []) if isinstance(p, dict) and int(p.get("slot_index", -1)) < len(slots)]
        self._sync_spread_placements(placements)
        self._refresh_spread_strip()
        self._restore_canvas_placements()
        self.selected_slot = -1
        self.canvas.select_slot(-1)
        self._sync_inspector()
        message = f"Template loaded: {Path(path).name} ({len(slots)} slots)"
        if has_slot_override(path):
            message += " [manual layout]"
        if not slots:
            message += " - no placeholder detected, template art shown without slots"
        if Path(path).suffix.lower() == ".psd":
            try:
                from src.core.psd_compositor import inspect_psd_layers

                psd_warnings = inspect_psd_layers(path).get("warnings") or []
            except Exception:
                psd_warnings = []
            if psd_warnings:
                message += f" - {len(psd_warnings)} PSD warning(s)"
                self.canvas.setToolTip("\n".join(psd_warnings))
            else:
                self.canvas.setToolTip("")
        else:
            self.canvas.setToolTip("")
        self.statusBar().showMessage(message, 6000)

    def choose_photo_folder(self) -> None:
        start = self.prefs.get("last_photo_dir") or ""
        path = QFileDialog.getExistingDirectory(self, "Select Photo Folder", start)
        if path:
            self.prefs["last_photo_dir"] = path
            save_preferences(self.prefs)
            self.load_photos(path)

    def _on_include_subfolders_toggled(self, checked: bool) -> None:
        self.prefs["include_subfolders"] = bool(checked)
        save_preferences(self.prefs)
        if self._photo_folder:
            # Immediate feedback: re-scan the folder that is already loaded.
            self.load_photos(self._photo_folder)

    def load_photos(self, folder: str) -> None:
        self._photo_folder = str(folder)
        recursive = self.include_subfolders_check.isChecked()
        progress = QProgressDialog("Scanning photos...", "Cancel", 0, 0, self)
        progress.setWindowTitle("Loading Photos")
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(400)
        progress.setAutoClose(False)

        def on_progress(current: int, total: int, path: str) -> None:
            progress.setMaximum(total)
            progress.setLabelText(f"Loading photo {current}/{total}\n{Path(path).name}")
            progress.setValue(current - 1)
            QApplication.processEvents()
            if progress.wasCanceled():
                raise RuntimeError("Photo scan cancelled")

        try:
            self.photos = scan_photos(
                folder, recursive=recursive, progress_callback=on_progress
            )
        except RuntimeError:
            progress.close()
            self.statusBar().showMessage("Photo scan cancelled", 4000)
            return
        except Exception as exc:
            progress.close()
            QMessageBox.critical(self, "Photo Scan Failed", str(exc))
            return
        progress.setValue(progress.maximum())
        progress.close()
        self._refresh_photo_list()
        planned = plan_sheet_count(len(self.photos))
        scope = "including subfolders" if recursive else "top folder only"
        self.statusBar().showMessage(
            f"Loaded {len(self.photos)} photos ({scope}) - {planned} sheets planned at 8/sheet",
            6000,
        )

    def _used_photo_paths(self) -> set[str]:
        used: set[str] = set()
        for spread in self.project.get("spreads", []) or []:
            if not isinstance(spread, dict):
                continue
            for p in spread.get("placements", []) or []:
                if isinstance(p, dict):
                    path = str(p.get("photo_path") or p.get("path") or "")
                    if path:
                        used.add(str(Path(path)))
        return used

    def _on_photo_filter_toggled(self, checked: bool) -> None:
        # "Hide Used" and "Remaining Only" express the same filter; keep one active.
        if checked:
            other = self.remaining_only_check if self.sender() is self.hide_used_check else self.hide_used_check
            other.blockSignals(True)
            other.setChecked(False)
            other.blockSignals(False)
        self._refresh_photo_list()

    def _refresh_photo_list(self) -> None:
        used = self._used_photo_paths()
        query = (self.photo_search.text() or "").strip().lower()
        hide_used = self.hide_used_check.isChecked()
        remaining_only = self.remaining_only_check.isChecked()
        total = len(self.photos)
        used_count = sum(1 for item in self.photos if str(Path(str(item.get("path") or ""))) in used)
        # Counter reflects the whole project, never the filtered view.
        self.photo_count_label.setText(
            f"Photos: {total} total | Used: {used_count} | Remaining: {total - used_count}"
        )

        entries: list[tuple[int, dict, str, str, bool, str]] = []
        for order_index, item in enumerate(self.photos):
            path = str(item.get("path") or "")
            filename = Path(path).name
            name = str(item.get("name") or Path(path).stem or filename)
            is_used = str(Path(path)) in used
            if is_used and (hide_used or remaining_only):
                continue
            relative_folder = str(item.get("relative_folder") or "")
            if query:
                haystack = f"{name} {filename} {relative_folder}".lower()
                if query not in haystack:
                    continue
            entries.append((order_index, item, name, path, is_used, relative_folder))

        sort_index = self.photo_sort.currentIndex()
        if sort_index == 1:  # Name A-Z
            entries.sort(key=lambda entry: (entry[2].lower(), entry[0]))
        elif sort_index == 2:  # Name Z-A
            entries.sort(key=lambda entry: (entry[2].lower(), entry[0]), reverse=True)
        elif sort_index == 3:  # Remaining first
            entries.sort(key=lambda entry: (entry[4], entry[0]))
        elif sort_index == 4:  # Used first
            entries.sort(key=lambda entry: (not entry[4], entry[0]))
        # sort_index == 0 keeps the deterministic scan/folder order.

        self.photo_list.setUpdatesEnabled(False)
        try:
            self.photo_list.clear()
            icon_cache = self._photo_icon_cache
            for _order, item, name, path, is_used, relative_folder in entries:
                thumb = str(item.get("thumbnail") or "")
                icon = icon_cache.get(thumb)
                if icon is None:
                    icon = QIcon(thumb) if thumb and Path(thumb).exists() else QIcon()
                    if len(icon_cache) < 5000:
                        icon_cache[thumb] = icon
                label = f"✓ {name}" if is_used else name
                list_item = QListWidgetItem(icon, label)
                list_item.setData(Qt.ItemDataRole.UserRole, item)
                tip = path
                if relative_folder:
                    tip += f"\nFolder: {relative_folder}"
                tip += "\nStatus: used in project" if is_used else "\nStatus: remaining"
                list_item.setToolTip(tip)
                if is_used:
                    list_item.setForeground(Qt.GlobalColor.gray)
                self.photo_list.addItem(list_item)
        finally:
            self.photo_list.setUpdatesEnabled(True)

    def export_unplaced_photos(self) -> None:
        """Copy photos that are not placed on any sheet into an 'Unplaced' folder."""
        used = self._used_photo_paths()
        unplaced = [
            item for item in self.photos if str(Path(str(item.get("path") or ""))) not in used
        ]
        if not unplaced:
            QMessageBox.information(
                self, "Export Unplaced Photos", "Every loaded photo is already placed."
            )
            return
        start = self.prefs.get("last_export_dir") or ""
        folder = QFileDialog.getExistingDirectory(self, "Export Unplaced Photos", start)
        if not folder:
            return
        destination = Path(folder) / "Unplaced"
        try:
            copied = copy_unplaced_photos(
                [str(item.get("path") or "") for item in unplaced], used, destination
            )
        except Exception as exc:
            QMessageBox.critical(self, "Export Unplaced Photos", str(exc))
            return
        self.prefs["last_export_dir"] = folder
        save_preferences(self.prefs)
        self.statusBar().showMessage(
            f"Copied {len(copied)} unplaced photo(s) to {destination}", 6000
        )
        self._offer_open_folder(destination)

    # ---------- Spreads ----------

    def _refresh_spread_strip(self) -> None:
        self.spread_strip.blockSignals(True)
        self.spread_strip.clear()
        spreads = self.project.get("spreads", []) or []
        for index, spread in enumerate(spreads, start=1):
            template_path = str((spread or {}).get("template_path") or "")
            name = Path(template_path).name if template_path else "Empty"
            icon = QIcon()
            if template_path and Path(template_path).exists():
                try:
                    # QIcon cannot load PSD; template_preview supplies a composited PNG.
                    icon = QIcon(template_preview(template_path))
                except Exception:
                    icon = QIcon()
            item = QListWidgetItem(icon, f"Sheet {index}\n{name}")
            item.setToolTip(template_path or "No template")
            self.spread_strip.addItem(item)
        self.spread_strip.setCurrentRow(min(self.current_spread, max(0, len(spreads) - 1)))
        self.spread_strip.blockSignals(False)

    def _select_spread(self, index: int) -> None:
        spreads = self.project.get("spreads", []) or []
        if index < 0 or index >= len(spreads):
            return
        self.current_spread = index
        spread = spreads[index] or {}
        template_path = str(spread.get("template_path") or "")
        if template_path:
            self.canvas.set_template(template_path)
            # A persisted hand-edited layout wins over fresh detection.
            stored_slots = get_spread_slots(spread)
            slots = stored_slots or detect_slots(template_path, fallback=False)
            self.canvas.set_slots(slots)
        else:
            self.canvas.set_template("")
            self.canvas.set_slots([])
        self._restore_canvas_placements()
        self.selected_slot = -1
        self.canvas.select_slot(-1)
        self._last_slot_boxes = self.canvas.slot_boxes()
        self._sync_inspector()

    def _restore_canvas_placements(self) -> None:
        spread = self._ensure_spread()
        changed = False
        for placement in spread.get("placements", []) or []:
            if not isinstance(placement, dict):
                continue
            slot_index = int(placement.get("slot_index", -1))
            photo_path = str(placement.get("photo_path") or placement.get("path") or "")
            if slot_index >= 0 and photo_path and Path(photo_path).exists():
                if 0 <= slot_index < self.canvas.slot_count():
                    current_box = self._slot_box(slot_index)
                    # Keep placement geometry in sync with the (possibly edited) slot.
                    if list(placement.get("box") or []) != current_box:
                        placement["box"] = current_box
                        changed = True
                self.canvas.set_photo_in_slot(slot_index, photo_path, placement)
        if changed:
            self._sync_spread_placements(list(spread.get("placements") or []))

    def add_sheet(self) -> None:
        index = len(self.project.get("spreads") or [])
        self.undo_stack.push(
            InsertSheetCommand(self, index, {"template_path": "", "placements": []}, "Add sheet")
        )
        self.statusBar().showMessage("Sheet added", 2000)

    def duplicate_sheet(self) -> None:
        source = json.loads(json.dumps(self._ensure_spread()))
        self.undo_stack.push(
            InsertSheetCommand(self, self.current_spread + 1, source, "Duplicate sheet")
        )
        self.statusBar().showMessage("Sheet duplicated", 2000)

    def delete_sheet(self) -> None:
        spreads = self.project.get("spreads") or []
        if len(spreads) <= 1:
            self.statusBar().showMessage("At least one sheet is required", 3000)
            return
        self.undo_stack.push(RemoveSheetCommand(self, self.current_spread, "Delete sheet"))
        self.statusBar().showMessage("Sheet deleted", 2000)

    def move_sheet_left(self) -> None:
        if self.current_spread > 0:
            self.undo_stack.push(MoveSheetCommand(self, self.current_spread, self.current_spread - 1))
            self.statusBar().showMessage("Sheet moved", 2000)

    def move_sheet_right(self) -> None:
        spreads = self.project.get("spreads") or []
        if self.current_spread < len(spreads) - 1:
            self.undo_stack.push(MoveSheetCommand(self, self.current_spread, self.current_spread + 1))
            self.statusBar().showMessage("Sheet moved", 2000)

    # ---------- Undo / redo helpers ----------

    def _refresh_after_command(self, spread_index: int, keep_slot: int | None = None) -> None:
        """Clamp the spread index and refresh every dependent widget."""
        spreads = self.project.get("spreads") or []
        if spreads:
            self.current_spread = max(0, min(int(spread_index), len(spreads) - 1))
        else:
            self.current_spread = 0
        self._refresh_spread_strip()
        self._select_spread(self.current_spread)
        if keep_slot is not None and 0 <= keep_slot < self.canvas.slot_count():
            self.selected_slot = keep_slot
            self.canvas.select_slot(keep_slot)
        self._refresh_photo_list()
        self._sync_inspector()

    def _apply_placement_state(
        self, spread_index: int, slot_index: int, placement: dict | None
    ) -> None:
        spreads = self.project.get("spreads") or []
        if not 0 <= spread_index < len(spreads):
            return
        spread = spreads[spread_index]
        placements = [
            dict(p)
            for p in (spread.get("placements") or [])
            if isinstance(p, dict) and int(p.get("slot_index", -1)) != slot_index
        ]
        if placement is not None:
            placements.append(dict(placement))
        placements.sort(key=lambda p: int(p.get("slot_index", 0)))
        spread["placements"] = placements
        if spread_index != self.current_spread:
            return
        if placement is None:
            self.canvas.clear_slot_photo(slot_index)
        else:
            self.canvas.refresh_slot_from_placement(slot_index, placement)
        self._refresh_photo_list()
        self._sync_inspector()

    def _apply_slot_layout_state(self, spread_index: int, boxes: list[list[int]]) -> None:
        if spread_index != self.current_spread:
            return
        boxes = [list(box) for box in boxes]
        self.canvas.restore_slots(boxes)
        self.canvas.clear_slot_edit_history()
        self._last_slot_boxes = boxes
        spread = self._ensure_spread()
        set_spread_slots(spread, boxes)
        spread["placements"] = [
            p
            for p in (spread.get("placements") or [])
            if isinstance(p, dict) and int(p.get("slot_index", -1)) < len(boxes)
        ]
        self._restore_canvas_placements()
        self._refresh_photo_list()
        self._sync_inspector()

    # ---------- Canvas interactions ----------

    def _on_slot_selected(self, slot_index: int) -> None:
        self.selected_slot = slot_index
        self._sync_inspector()
        self.statusBar().showMessage(f"Slot {slot_index + 1} selected", 1500)

    def _on_photo_dropped(self, slot_index: int, photo_path: str) -> None:
        if not photo_path:
            return
        self.selected_slot = slot_index
        self.canvas.select_slot(slot_index)
        self._assign_photo_to_slot(slot_index, photo_path, keep_existing_adjustments=False)

    def _on_photo_panned(self, slot_index: int, pan_x: float, pan_y: float) -> None:
        current = self._placement_for_slot(slot_index)
        if current is None:
            return
        updated = dict(current)
        updated["pan_x"] = float(pan_x)
        updated["pan_y"] = float(pan_y)
        if updated == current:
            return
        self._apply_placement_state(self.current_spread, slot_index, updated)
        self.undo_stack.push(
            PlacementCommand(self, self.current_spread, slot_index, current, updated, "Pan photo")
        )
        self.statusBar().showMessage(f"Pan adjusted for slot {slot_index + 1}", 1500)

    def _on_photo_selected(self, item: QListWidgetItem) -> None:
        data = item.data(Qt.ItemDataRole.UserRole) or {}
        photo_path = str(data.get("path") or "")
        if not photo_path:
            return
        slot = self.selected_slot if self.selected_slot >= 0 else 0
        if slot >= self.canvas.slot_count():
            self.statusBar().showMessage("No slot available for this sheet", 3000)
            return
        self.selected_slot = slot
        self.canvas.select_slot(slot)
        self._assign_photo_to_slot(slot, photo_path, keep_existing_adjustments=False)

    def _placement_for_slot(self, slot_index: int) -> dict | None:
        for placement in self._ensure_spread().get("placements", []) or []:
            if isinstance(placement, dict) and int(placement.get("slot_index", -1)) == slot_index:
                return dict(placement)
        return None

    def _assign_photo_to_slot(self, slot_index: int, photo_path: str, keep_existing_adjustments: bool) -> None:
        existing = self._placement_for_slot(slot_index)
        zoom = float(existing.get("zoom", 1.0)) if existing and keep_existing_adjustments else 1.0
        pan_x = float(existing.get("pan_x", 0.0)) if existing and keep_existing_adjustments else 0.0
        pan_y = float(existing.get("pan_y", 0.0)) if existing and keep_existing_adjustments else 0.0
        rotation = float(existing.get("rotation", 0.0)) if existing and keep_existing_adjustments else 0.0
        placement = {
            "slot_index": slot_index,
            "photo_id": Path(photo_path).stem,
            "photo_path": photo_path,
            "box": self._slot_box(slot_index),
            "zoom": zoom,
            "pan_x": pan_x,
            "pan_y": pan_y,
            "rotation": rotation,
        }
        self._apply_placement_state(self.current_spread, slot_index, placement)
        self.undo_stack.push(
            PlacementCommand(
                self, self.current_spread, slot_index, existing, placement, "Place photo"
            )
        )
        self.statusBar().showMessage(f"Placed {Path(photo_path).name} in slot {slot_index + 1}", 2500)

    def _slot_box(self, slot_index: int) -> list[int]:
        # Canvas slots are authoritative.
        slots = getattr(self.canvas, "_slots", [])
        if 0 <= slot_index < len(slots):
            r = slots[slot_index].rect()
            return [int(r.x()), int(r.y()), int(r.width()), int(r.height())]
        return [0, 0, 0, 0]

    # ---------- Manual slot editing ----------

    def _current_template_path(self) -> str:
        spreads = self.project.get("spreads", []) or []
        if 0 <= self.current_spread < len(spreads) and isinstance(spreads[self.current_spread], dict):
            return str(spreads[self.current_spread].get("template_path") or "")
        return ""

    def _toggle_slot_edit_mode(self, checked: bool) -> None:
        self.canvas.set_slot_edit_mode(checked)
        if checked:
            # Remember the layout placements were made against for save-time remapping.
            self._slot_baseline = self.canvas.slot_boxes()
        for widget in (self.add_slot_btn, self.delete_slot_btn, self.save_slots_btn, self.reset_slots_btn):
            widget.setEnabled(checked)
        self.edit_slots_btn.setText("Done Editing" if checked else "Edit Slots")
        # Delete is reserved for removing a slot while editing.
        self._action_clear_slot.setEnabled(not checked)
        if checked:
            self.statusBar().showMessage(
                "Slot edit mode: click a slot, drag to move, drag handles to resize, Delete to remove",
                6000,
            )
        else:
            self.statusBar().showMessage("Slot edit mode off", 2000)

    def _add_slot(self) -> None:
        index = self.canvas.add_slot()
        self.selected_slot = index
        self.canvas.select_slot(index)
        self._sync_inspector()

    def _delete_slot(self) -> None:
        if self.selected_slot < 0:
            self.statusBar().showMessage("Select a slot to delete", 2500)
            return
        self.canvas.delete_slot(self.selected_slot)
        self.selected_slot = self.canvas.selected_slot()
        self._sync_inspector()

    def _on_canvas_slots_changed(self, boxes: list) -> None:
        after = [list(box) for box in boxes]
        before = self._last_slot_boxes
        self._last_slot_boxes = after
        # Persist immediately so a crash/reopen keeps the edited layout.
        set_spread_slots(self._ensure_spread(), after)
        self.selected_slot = self.canvas.selected_slot()
        self._sync_inspector()
        if before is None or before == after:
            return
        self.undo_stack.push(SlotLayoutCommand(self, self.current_spread, before, after))
        # The global stack is authoritative; drop the canvas-local history.
        self.canvas.clear_slot_edit_history()
        # Photos follow the edited frames immediately instead of staying stale.
        self._restore_canvas_placements()
        self.statusBar().showMessage(
            f"Slot layout changed ({len(after)} slots) - click Save Slot Layout to keep it", 4000
        )

    def _sync_slot_spins(self) -> None:
        box = self.canvas.slot_box(self.selected_slot) if self.selected_slot >= 0 else None
        spins = (self.slot_x_spin, self.slot_y_spin, self.slot_w_spin, self.slot_h_spin)
        for spin in spins:
            spin.blockSignals(True)
        if box:
            self.slot_x_spin.setValue(box[0])
            self.slot_y_spin.setValue(box[1])
            self.slot_w_spin.setValue(box[2])
            self.slot_h_spin.setValue(box[3])
        for spin in spins:
            spin.setEnabled(bool(box))
            spin.blockSignals(False)

    def _apply_slot_geometry(self) -> None:
        if self.selected_slot < 0:
            return
        self.canvas.set_slot_box(
            self.selected_slot,
            [
                self.slot_x_spin.value(),
                self.slot_y_spin.value(),
                self.slot_w_spin.value(),
                self.slot_h_spin.value(),
            ],
        )

    def _save_slot_layout(self) -> None:
        template_path = self._current_template_path()
        if not template_path:
            self.statusBar().showMessage("No template on this sheet", 3000)
            return
        boxes = self.canvas.slot_boxes()
        if not validate_slots(boxes):
            QMessageBox.warning(self, "Save Slot Layout", "No valid slots to save.")
            return
        spread = self._ensure_spread()
        before_placements = [dict(p) for p in (spread.get("placements") or []) if isinstance(p, dict)]
        after_placements = self._remap_placements(
            before_placements, self._slot_baseline or boxes, boxes
        )
        self.undo_stack.push(
            SlotOverrideCommand(
                self,
                template_path,
                load_slot_override(template_path),
                boxes,
                before_placements,
                after_placements,
                "Save slot layout",
            )
        )
        self.statusBar().showMessage(f"Saved {len(boxes)} slots for {Path(template_path).name}", 6000)

    @staticmethod
    def _box_overlap(a: list[int], b: list[int]) -> float:
        """Intersection over the smaller area - tolerant to slots being resized."""
        ax, ay, aw, ah = (int(v) for v in a[:4])
        bx, by, bw, bh = (int(v) for v in b[:4])
        left, top = max(ax, bx), max(ay, by)
        right, bottom = min(ax + aw, bx + bw), min(ay + ah, by + bh)
        if right <= left or bottom <= top:
            return 0.0
        intersection = float((right - left) * (bottom - top))
        return intersection / float(max(1, min(aw * ah, bw * bh)))

    def _remap_placements(
        self,
        placements: list,
        old_boxes: list[list[int]],
        new_boxes: list[list[int]],
        min_overlap: float = 0.3,
    ) -> list[dict]:
        """Re-index placements after slot edits: best overlap wins, deleted slots drop."""
        best: dict[int, tuple[float, dict]] = {}
        for placement in placements:
            if not isinstance(placement, dict):
                continue
            old_index = int(placement.get("slot_index", -1))
            old_box = placement.get("box")
            if not old_box and 0 <= old_index < len(old_boxes):
                old_box = old_boxes[old_index]
            if not old_box:
                continue
            scored = [(self._box_overlap(old_box, box), index) for index, box in enumerate(new_boxes)]
            score, new_index = max(scored, default=(0.0, -1))
            if new_index < 0 or score < min_overlap:
                continue
            current = best.get(new_index)
            if current is None or score > current[0]:
                updated = dict(placement)
                updated["slot_index"] = new_index
                updated["box"] = list(new_boxes[new_index])
                best[new_index] = (score, updated)
        return [best[index][1] for index in sorted(best)]

    def _reset_slot_layout(self) -> None:
        template_path = self._current_template_path()
        if not template_path:
            self.statusBar().showMessage("No template on this sheet", 3000)
            return
        if not has_slot_override(template_path):
            self.statusBar().showMessage("No saved slot layout for this template", 3000)
            return
        answer = QMessageBox.question(
            self,
            "Reset to Auto-Detect",
            f"Delete the saved slot layout for {Path(template_path).name} and re-run detection?",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        raw = detect_slots(template_path, fallback=False, use_overrides=False)
        spread = self._ensure_spread()
        before_placements = [dict(p) for p in (spread.get("placements") or []) if isinstance(p, dict)]
        after_placements = self._remap_placements(
            before_placements, self._slot_baseline or raw, raw
        )
        self.undo_stack.push(
            SlotOverrideCommand(
                self,
                template_path,
                load_slot_override(template_path),
                None,
                before_placements,
                after_placements,
                "Reset slot layout",
                before_slots=self.canvas.slot_boxes(),
                after_slots=raw,
            )
        )
        self.statusBar().showMessage(
            f"Reset to auto-detect: {len(raw)} slots for {Path(template_path).name}", 5000
        )

    # ---------- Inspector ----------

    def _current_placement(self) -> dict | None:
        spread = self._ensure_spread()
        for p in spread.get("placements", []) or []:
            if isinstance(p, dict) and int(p.get("slot_index", -1)) == self.selected_slot:
                return dict(p)
        return None

    def _sync_inspector(self) -> None:
        p = self._current_placement()
        has_slot = 0 <= self.selected_slot < self.canvas.slot_count()
        has_photo = p is not None and bool(p.get("photo_path"))
        self.slot_label.setText(
            f"Slot {self.selected_slot + 1} selected" if has_slot else "No slot selected"
        )
        for w in (
            self.smart_crop_btn,
            self.zoom_spin,
            self.pan_x_spin,
            self.pan_y_spin,
            self.rotate_spin,
            self.rotate90_btn,
            self.reset_btn,
            self.clear_btn,
        ):
            w.setEnabled(has_photo)

        # block signals while populating
        widgets = (self.zoom_spin, self.pan_x_spin, self.pan_y_spin, self.rotate_spin)
        for w in widgets:
            w.blockSignals(True)
        self.zoom_spin.setValue(float((p or {}).get("zoom", 1.0) or 1.0))
        self.pan_x_spin.setValue(int(float((p or {}).get("pan_x", 0.0) or 0.0)))
        self.pan_y_spin.setValue(int(float((p or {}).get("pan_y", 0.0) or 0.0)))
        self.rotate_spin.setValue(int(float((p or {}).get("rotation", 0.0) or 0.0)))
        for w in widgets:
            w.blockSignals(False)
        self._sync_slot_spins()

    def _apply_inspector_changes(self) -> None:
        self._commit_inspector_changes(mergeable=True)

    def _commit_inspector_changes(self, mergeable: bool) -> None:
        if self.selected_slot < 0:
            return
        current = self._placement_for_slot(self.selected_slot)
        if current is None:
            return
        updated = dict(current)
        updated["zoom"] = float(self.zoom_spin.value())
        updated["pan_x"] = float(self.pan_x_spin.value())
        updated["pan_y"] = float(self.pan_y_spin.value())
        updated["rotation"] = float(self.rotate_spin.value())
        updated["box"] = self._slot_box(self.selected_slot)
        if updated == current:
            return
        self._apply_placement_state(self.current_spread, self.selected_slot, updated)
        self.undo_stack.push(
            PlacementCommand(
                self,
                self.current_spread,
                self.selected_slot,
                current,
                updated,
                "Adjust photo",
                mergeable=mergeable,
            )
        )

    def _on_slot_context_action(self, slot_index: int, action_name: str) -> None:
        self.selected_slot = slot_index
        self.canvas.select_slot(slot_index)
        if action_name == "reset":
            self.reset_selected_slot()
        elif action_name == "rotate":
            self.rotate_selected_slot()
        elif action_name == "clear":
            self.clear_selected_slot()

    def reset_selected_slot(self) -> None:
        if self.selected_slot < 0:
            return
        current = self._placement_for_slot(self.selected_slot)
        if current is None:
            return
        updated = dict(current)
        updated.update(
            {
                "zoom": 1.0,
                "pan_x": 0.0,
                "pan_y": 0.0,
                "rotation": 0.0,
                "box": self._slot_box(self.selected_slot),
            }
        )
        if updated == current:
            return
        self._apply_placement_state(self.current_spread, self.selected_slot, updated)
        self.undo_stack.push(
            PlacementCommand(
                self, self.current_spread, self.selected_slot, current, updated, "Reset photo fit"
            )
        )
        self._sync_inspector()
        self.statusBar().showMessage("Slot reset to fit", 2000)

    def rotate_selected_slot(self) -> None:
        if self.selected_slot < 0:
            return
        current = int(self.rotate_spin.value()) if self.rotate_spin.isEnabled() else 0
        self.rotate_spin.setEnabled(True)
        self.rotate_spin.blockSignals(True)
        self.rotate_spin.setValue((current + 90) % 360)
        if self.rotate_spin.value() > 180:
            self.rotate_spin.setValue(self.rotate_spin.value() - 360)
        self.rotate_spin.blockSignals(False)
        self._commit_inspector_changes(mergeable=False)
        self.statusBar().showMessage("Slot rotated 90°", 1500)

    def smart_crop_selected_slot(self) -> None:
        if self.selected_slot < 0:
            self.statusBar().showMessage("Select a slot first", 2000)
            return
        current = self._current_placement()
        photo_path = str((current or {}).get("photo_path") or "")
        if not current or not photo_path:
            self.statusBar().showMessage("Place a photo in the slot first", 2500)
            return
        box = self._slot_box(self.selected_slot)
        slot_w, slot_h = int(box[2]), int(box[3])
        if slot_w <= 0 or slot_h <= 0:
            self.statusBar().showMessage("Slot has no size yet", 2500)
            return
        try:
            faces = detect_faces(photo_path)
            if not faces:
                self.statusBar().showMessage("No faces found; crop unchanged", 2500)
                return
            photo = open_photo(photo_path)
            try:
                photo_size = (photo.width, photo.height)
            finally:
                photo.close()
        except Exception as exc:
            self.statusBar().showMessage(f"Smart Crop unavailable: {exc}", 3000)
            return

        zoom = max(float((current or {}).get("zoom", 1.0) or 1.0), SMART_CROP_ZOOM)
        rotation = float((current or {}).get("rotation", 0.0) or 0.0)
        pan_x, pan_y = compute_smart_crop_pan(
            photo_size,
            (slot_w, slot_h),
            faces,
            zoom=zoom,
            rotation=rotation,
        )
        updated = dict(current)
        updated.update(
            {
                "zoom": zoom,
                "pan_x": float(pan_x),
                "pan_y": float(pan_y),
                "box": box,
            }
        )
        if updated != current:
            self._apply_placement_state(self.current_spread, self.selected_slot, updated)
            self.undo_stack.push(
                PlacementCommand(
                    self, self.current_spread, self.selected_slot, current, updated, "Smart crop"
                )
            )
        self._sync_inspector()
        self.statusBar().showMessage("Smart Crop applied", 2500)

    def clear_selected_slot(self) -> None:
        if self.selected_slot < 0:
            return
        current = self._placement_for_slot(self.selected_slot)
        if current is None:
            self.canvas.clear_slot_photo(self.selected_slot)
            self._sync_inspector()
            return
        self._apply_placement_state(self.current_spread, self.selected_slot, None)
        self.undo_stack.push(
            PlacementCommand(
                self, self.current_spread, self.selected_slot, current, None, "Clear slot"
            )
        )
        self.statusBar().showMessage("Slot cleared", 2000)

    # ---------- Autosave / crash recovery ----------

    def _is_dirty(self) -> bool:
        return self._force_dirty or not self.undo_stack.isClean()

    def _on_clean_changed(self, _clean: bool) -> None:
        self._update_title()

    def _update_title(self) -> None:
        project_path = str(self.project.get("project_path") or "")
        name = Path(project_path).name if project_path else "Untitled Album"
        marker = " *" if self._is_dirty() else ""
        self.setWindowTitle(f"Album 12x36 Studio - {name}{marker}")

    def _mark_project_clean(self) -> None:
        self._force_dirty = False
        self.undo_stack.setClean()
        self._update_title()

    def _write_recovery_snapshot(self) -> Path | None:
        spreads = [s for s in (self.project.get("spreads") or []) if isinstance(s, dict)]
        if not spreads:
            return None
        # Nothing worth recovering in a blank project.
        if not any((s.get("placements") or s.get("template_path")) for s in spreads):
            return None
        return save_recovery_snapshot(
            self.project, original_path=str(self.project.get("project_path") or "")
        )

    def _autosave_recovery(self) -> None:
        if not self._is_dirty():
            return
        try:
            path = self._write_recovery_snapshot()
        except Exception as exc:
            self.statusBar().showMessage(f"Autosave failed: {exc}", 5000)
            return
        if path is not None:
            self.statusBar().showMessage(
                f"Autosaved recovery snapshot at {datetime.now():%H:%M}", 4000
            )

    def _check_startup_recovery(self) -> None:
        try:
            payload = find_latest_recovery()
        except Exception as exc:
            self.statusBar().showMessage(f"Recovery check failed: {exc}", 5000)
            return
        if not payload:
            return
        choice = self._prompt_recovery(payload)
        if choice == "recover":
            self._load_recovered_project(payload)
        elif choice == "discard":
            clear_recovery_files()
        # "cancel" keeps the recovery file for a later launch.

    def _prompt_recovery(self, payload: dict) -> str:
        saved_at = str(payload.get("saved_at") or "")
        try:
            saved_at = datetime.fromisoformat(saved_at).astimezone().strftime("%Y-%m-%d %H:%M")
        except ValueError:
            pass
        original = str(payload.get("original_project_path") or "")
        box = QMessageBox(self)
        box.setWindowTitle("Recover Unsaved Work")
        box.setIcon(QMessageBox.Icon.Question)
        box.setText("Unsaved album work was found from a previous session.")
        details = [
            f"Recovered at: {saved_at or 'unknown time'}",
            f"Sheets: {int(payload.get('sheet_count') or 0)} | "
            f"Photos placed: {int(payload.get('placement_count') or 0)}",
        ]
        if original:
            details.append(f"Original project: {original}")
        box.setInformativeText("\n".join(details))
        recover_btn = box.addButton("Recover", QMessageBox.ButtonRole.AcceptRole)
        discard_btn = box.addButton("Discard", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        if clicked is recover_btn:
            return "recover"
        if clicked is discard_btn:
            return "discard"
        return "cancel"

    def _load_recovered_project(self, payload: dict) -> None:
        project = payload.get("project")
        if not isinstance(project, dict):
            self.statusBar().showMessage("Recovery data is invalid", 5000)
            return
        original = str(payload.get("original_project_path") or "")
        self.project = project
        if original:
            # Remember where it came from, but never overwrite that file on recovery.
            self.project.setdefault("project_path", original)
        self.current_spread = 0
        self.selected_slot = -1
        self._last_slot_boxes = None
        self.undo_stack.clear()
        # Recovered work is unsaved: force the dirty marker until the user saves.
        self._force_dirty = True
        self._refresh_spread_strip()
        self._select_spread(0)
        self._refresh_photo_list()
        self._sync_inspector()
        self._update_title()
        self.statusBar().showMessage(
            f"Recovered unsaved work from {payload.get('saved_at') or 'a previous session'} "
            "- save the project to keep it",
            8000,
        )

    def closeEvent(self, event) -> None:
        self._autosave_timer.stop()
        if self._is_dirty():
            # Keep the latest work recoverable until it is saved.
            try:
                self._write_recovery_snapshot()
            except Exception as exc:
                logger.warning("Final recovery snapshot failed: %s", exc)
        else:
            clear_recovery_files()
        super().closeEvent(event)

    # ---------- Project actions ----------

    def new_project(self) -> None:
        self.project = create_new_project()
        self.current_spread = 0
        self.selected_slot = -1
        self._last_slot_boxes = None
        self.undo_stack.clear()
        self._refresh_spread_strip()
        self._select_spread(0)
        self._refresh_photo_list()
        self._sync_inspector()
        self._mark_project_clean()
        self.statusBar().showMessage("New project created", 3000)

    def open_project(self) -> None:
        start = self.prefs.get("last_export_dir") or ""
        path, _ = QFileDialog.getOpenFileName(self, "Open Project", start, "Album Project (*.json)")
        if path:
            self._open_project_path(path)

    def _open_project_path(self, path: str) -> None:
        if not Path(path).is_file():
            self.statusBar().showMessage(f"Project not found: {path}", 4000)
            self._refresh_recent_menu()
            return
        try:
            self.project = load_project(path)
        except Exception as exc:
            QMessageBox.critical(self, "Open Project Failed", str(exc))
            return
        self.current_spread = 0
        self.selected_slot = -1
        self._last_slot_boxes = None
        self.undo_stack.clear()
        missing = validate_missing_paths(self.project)
        self._refresh_spread_strip()
        self._select_spread(0)
        self._refresh_photo_list()
        self._sync_inspector()
        self._mark_project_clean()
        self._record_recent_project(path)
        if missing:
            QMessageBox.warning(
                self,
                "Missing Files",
                "Some referenced files are missing:\n" + "\n".join(missing[:15]),
            )
        self.statusBar().showMessage(f"Opened {Path(path).name}", 4000)

    # ---------- Recent projects ----------

    def _recent_projects(self) -> list[str]:
        recent = self.prefs.get("recent_projects")
        return [str(item) for item in recent if item] if isinstance(recent, list) else []

    def _refresh_recent_menu(self) -> None:
        self.menu_recent.clear()
        recent = self._recent_projects()
        existing = [path for path in recent if Path(path).is_file()]
        if existing != recent:
            # Drop entries that no longer exist, gracefully.
            self.prefs["recent_projects"] = existing
            save_preferences(self.prefs)
        if not existing:
            empty = self.menu_recent.addAction("(no recent projects)")
            empty.setEnabled(False)
        else:
            for path in existing:
                action = self.menu_recent.addAction(Path(path).name)
                action.setToolTip(path)
                action.triggered.connect(lambda _=False, p=path: self._open_project_path(p))
        self.menu_recent.addSeparator()
        clear_action = self.menu_recent.addAction("Clear Recent")
        clear_action.setEnabled(bool(existing))
        clear_action.triggered.connect(self._clear_recent_projects)

    def _record_recent_project(self, path: str) -> None:
        resolved = str(Path(path).resolve())
        recent = [p for p in self._recent_projects() if str(Path(p)) != str(Path(resolved))]
        recent.insert(0, resolved)
        self.prefs["recent_projects"] = recent[:10]
        save_preferences(self.prefs)
        self._refresh_recent_menu()

    def _clear_recent_projects(self) -> None:
        self.prefs["recent_projects"] = []
        save_preferences(self.prefs)
        self._refresh_recent_menu()

    def save_project(self) -> None:
        start = str(self.project.get("project_path") or self.prefs.get("last_export_dir") or "album_project.json")
        path, _ = QFileDialog.getSaveFileName(self, "Save Project", start, "Album Project (*.json)")
        if not path:
            return
        previous_path = self.project.get("project_path")
        self.project["project_path"] = path
        try:
            save_project(self.project, path)
        except Exception as exc:
            if previous_path:
                self.project["project_path"] = previous_path
            else:
                self.project.pop("project_path", None)
            QMessageBox.critical(self, "Save Project Failed", str(exc))
            return
        self._mark_project_clean()
        # A saved project no longer needs a recovery prompt.
        clear_recovery_files()
        self._record_recent_project(path)
        self.statusBar().showMessage(f"Saved {Path(path).name}", 4000)

    # ---------- Export / build ----------

    def _confirm_validation(self, report: dict) -> bool:
        """True when export should continue (clean project or operator chose Anyway)."""
        if not report or not report.get("issue_count"):
            return True
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Export Validation")
        box.setText("The project has issues that may affect the print:")
        box.setInformativeText(format_validation_summary(report))
        export_btn = box.addButton("Export Anyway", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        return box.clickedButton() is export_btn

    def validate_project_action(self) -> None:
        report = validate_project(self.project.get("spreads") or [])
        if report.get("issue_count"):
            QMessageBox.warning(self, "Project Validation", format_validation_summary(report))
        else:
            QMessageBox.information(
                self, "Project Validation", "No issues found - the project is ready to export."
            )
        self.statusBar().showMessage(
            f"Validation: {report.get('issue_count', 0)} issue(s) across "
            f"{report.get('sheet_count', 0)} sheet(s)",
            5000,
        )

    def export_current_sheet(self) -> None:
        spread = self._ensure_spread()
        template_path = str(spread.get("template_path") or "")
        if not template_path:
            QMessageBox.information(self, "Export", "Select a template before exporting.")
            return
        # Pad to the real sheet index so the validation summary names the right sheet.
        report = validate_project([{} for _ in range(self.current_spread)] + [spread])
        if not self._confirm_validation(report):
            self.statusBar().showMessage("Export cancelled - fix the validation issues first", 4000)
            return
        start = self.prefs.get("last_export_dir") or ""
        path, _ = QFileDialog.getSaveFileName(self, "Export Current Sheet", start or "sheet.jpg", "JPEG (*.jpg *.jpeg)")
        if not path:
            return
        try:
            result = render_12x36_sheet(
                template_path,
                spread.get("placements", []) or [],
                path,
                quality=int(self.prefs.get("jpg_quality", 95)),
            )
        except Exception as exc:
            QMessageBox.critical(self, "Export Failed", str(exc))
            return
        self.prefs["last_export_dir"] = str(Path(path).parent)
        save_preferences(self.prefs)
        self.statusBar().showMessage(f"Exported {result}", 5000)
        self._offer_open_folder(Path(path).parent)

    def _prompt_export_options(self) -> tuple[str, str] | None:
        """Compact dialog for export format and client name; None when cancelled."""
        dialog = QDialog(self)
        dialog.setWindowTitle("Export All Sheets")
        layout = QFormLayout(dialog)
        format_combo = QComboBox()
        format_combo.addItems(["JPEG", "PNG", "TIFF", "Multi-page PDF"])
        name_edit = QLineEdit(str(self.project.get("name") or "album"))
        name_edit.setPlaceholderText("Client / album name")
        layout.addRow("Format", format_combo)
        layout.addRow("Client name", name_edit)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addRow(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None
        formats = ["jpeg", "png", "tiff", "pdf"]
        return formats[format_combo.currentIndex()], name_edit.text().strip()

    def export_all_sheets(self) -> None:
        report = validate_project(self.project.get("spreads") or [])
        if not self._confirm_validation(report):
            self.statusBar().showMessage("Export cancelled - fix the validation issues first", 4000)
            return
        options = self._prompt_export_options()
        if options is None:
            return
        export_format, client_name = options
        start = self.prefs.get("last_export_dir") or ""
        folder = QFileDialog.getExistingDirectory(self, "Export All Sheets", start)
        if not folder:
            return
        spreads = [s for s in (self.project.get("spreads", []) or []) if isinstance(s, dict)]
        if not spreads:
            QMessageBox.information(self, "Export All Sheets", "No sheets to export.")
            return
        progress = QProgressDialog("Exporting sheets...", "Cancel", 0, len(spreads), self)
        progress.setWindowTitle("Export All Sheets")
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(0)
        progress.setValue(0)

        def on_progress(current: int, total: int, message: str) -> None:
            progress.setMaximum(total)
            # A path for sheet exports, a plain message while rendering PDF pages.
            label = Path(message).name if Path(message).suffix else message
            progress.setLabelText(f"Exporting {current}/{total}\n{label}")
            progress.setValue(current - 1)
            QApplication.processEvents()
            if progress.wasCanceled():
                raise RuntimeError("Export cancelled by user")

        try:
            outputs = export_project_sheets(
                self.project,
                folder,
                progress_callback=on_progress,
                quality=int(self.prefs.get("jpg_quality", 95)),
                fmt=export_format,
                client_name=client_name,
                all_photo_paths=[
                    str(photo.get("path")) for photo in self.photos if photo.get("path")
                ],
            )
            progress.setValue(len(spreads))
        except Exception as exc:
            progress.close()
            if str(exc) == "Export cancelled by user":
                self.statusBar().showMessage("Export cancelled", 4000)
                return
            QMessageBox.critical(self, "Export Failed", str(exc))
            return

        self.prefs["last_export_dir"] = folder
        save_preferences(self.prefs)
        self.statusBar().showMessage(
            f"Exported {len(outputs)} validated {export_format.upper()} file(s) to {folder}", 6000
        )
        self._offer_open_folder(Path(folder))

    def _offer_open_folder(self, folder: Path) -> None:
        box = QMessageBox(self)
        box.setWindowTitle("Export Complete")
        box.setText(f"Files saved to:\n{folder}")
        open_btn = box.addButton("Open Folder", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Close", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() == open_btn:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def auto_build_album(self) -> None:
        if not self.templates:
            QMessageBox.information(self, "Auto-Build Album", "Load a template folder first.")
            return
        if not self.photos:
            QMessageBox.information(self, "Auto-Build Album", "Load a client photo folder first.")
            return

        def _slot_detector(path: str) -> list[list[int]]:
            try:
                # Detect every slot the template exposes; never fall back to a grid.
                return detect_slots(path, fallback=False)
            except Exception:
                return []

        template_mode = str(self.template_mode_combo.currentData() or TEMPLATE_MODE_PSD_ONLY)
        # Prefer true 12x36 templates within the pool the mode allows.
        pool = self.templates
        if template_mode in (TEMPLATE_MODE_PSD_ONLY, TEMPLATE_MODE_PREFER_PSD):
            psd_templates = [
                t for t in self.templates if Path(str(t.get("path") or "")).suffix.lower() == ".psd"
            ]
            if psd_templates:
                pool = psd_templates
        usable = [t for t in pool if t.get("is_12x36")] or pool

        try:
            # spread_count=0: create exactly the sheets the photos need (no empty padding).
            spreads = build_album_spreads(
                usable,
                self.photos,
                slot_detector_fn=_slot_detector,
                spread_count=0,
                template_mode=template_mode,
            )
        except Exception as exc:
            QMessageBox.critical(self, "Auto-Build Failed", str(exc))
            return

        if not spreads:
            if template_mode == TEMPLATE_MODE_PSD_ONLY:
                QMessageBox.warning(
                    self,
                    "Auto-Build Album",
                    "No usable PSD templates were found, and PSD Only mode never falls "
                    "back to JPG/PNG. Switch Template Mode to 'Prefer PSD, Allow JPG/PNG' "
                    "or load PSD templates.",
                )
            else:
                QMessageBox.information(
                    self, "Auto-Build Album", "No templates with usable slots were found."
                )
            return

        self.undo_stack.push(
            ReplaceSpreadsCommand(
                self,
                self.project.get("spreads") or [],
                spreads,
                "Auto-Build album",
            )
        )

        slot_counts = [int((s.get("auto_build") or {}).get("slot_count", 0)) for s in spreads]
        short_sheets = sum(1 for s in spreads if (s.get("auto_build") or {}).get("slot_shortfall"))
        empty_sheets = [
            index for index, spread in enumerate(spreads, start=1) if not (spread.get("placements") or [])
        ]
        planned = plan_sheet_count(len(self.photos))
        message = (
            f"Auto-built {len(spreads)} sheets for {len(self.photos)} photos "
            f"({planned} planned at 8/sheet) - slots per sheet: {slot_counts}"
        )
        if short_sheets:
            message += f" - {short_sheets} sheet(s) had fewer slots than expected; extra sheets were added"
        if empty_sheets:
            message += f" - WARNING: {len(empty_sheets)} empty sheet(s): {empty_sheets[:10]}"
        warnings = sorted(
            {
                str((s.get("auto_build") or {}).get("unsupported_template_warning") or "")
                for s in spreads
            }
            - {""}
        )
        if warnings:
            message += " - " + warnings[0]
            self.auto_build_btn.setToolTip("\n".join(warnings))
        else:
            self.auto_build_btn.setToolTip("")
        self.statusBar().showMessage(message, 12000)


__all__ = ["MainWindow"]

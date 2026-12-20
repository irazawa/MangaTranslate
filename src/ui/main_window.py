# Manga OCR & Typeset Tool v14.9.9.12
# ==============================
# ?? Import modul bawaan Python
# ==============================
import os
import sys
import time
import json
import re
import hashlib
import configparser
import base64
from datetime import date, timedelta

# ==============================
# ?? Library pihak ketiga
# ==============================
import warnings
warnings.filterwarnings("ignore", category=FutureWarning, message=".*resume_download.*")
# Suppress a noisy transformers/torch FutureWarning about torch.load weights_only default change
warnings.filterwarnings("ignore", message=r".*You are using `torch.load` with `weights_only=False`.*")
import subprocess
import importlib
import numpy as np
import cv2
import pytesseract
import requests
import fitz  # from PyMuPDF
from PIL import Image
# from PIL.ImageQt import ImageQt (unused)
import io
from PIL import ImageFile
import math
import weakref
import traceback
import copy
import shutil
from functools import partial

ImageFile.LOAD_TRUNCATED_IMAGES = True

easyocr = None
_easyocr_import_error = None


def get_easyocr_module():
    """Import EasyOCR lazily so Torch DLL failures do not block app startup."""
    global easyocr, _easyocr_import_error
    if easyocr is not None:
        return easyocr
    try:
        easyocr = importlib.import_module("easyocr")
        _easyocr_import_error = None
        return easyocr
    except Exception as exc:
        _easyocr_import_error = exc
        return None


def easyocr_error_message():
    if _easyocr_import_error is None:
        return "EasyOCR is not available in this environment."
    return str(_easyocr_import_error)

# ==============================
# ?? PyQt5 (dibagi per kategori)
# ==============================
from PyQt5.QtWidgets import (
    QApplication, QMainWindow, QLabel, QPushButton, QVBoxLayout, QHBoxLayout,
    QWidget, QFileDialog, QTextEdit, QScrollArea, QComboBox, QMessageBox,
    QProgressBar, QShortcut, QListWidget, QListWidgetItem, QColorDialog, QFontDialog,
    QLineEdit, QAction, QDialog, QDialogButtonBox, QCheckBox, QStatusBar, QAbstractItemView, QSpinBox,
    QInputDialog,
    QTabWidget, QGroupBox, QGridLayout, QFrame, QSplitter, QRadioButton, QToolButton, QButtonGroup,
    QStackedWidget,
    QFormLayout,
    QFontComboBox, QDoubleSpinBox, QMenu, QTableWidget, QTableWidgetItem, QHeaderView, QSlider,
    QKeySequenceEdit, QSizePolicy, QAbstractScrollArea
)
from PyQt5.QtGui import (
    QPixmap, QPainter, QPen, QColor, QFont, QKeySequence, QPolygon,
    QPainterPath, QPolygonF, QImage, QIcon, QWheelEvent, QTextDocument,
    QTextCharFormat, QTextCursor, QBrush, QFontMetrics, QTransform, QTextBlockFormat,
    QFontDatabase, QPalette, QLinearGradient
)
from PyQt5.QtGui import QCursor
from PyQt5.QtCore import (
    Qt, QRect, QPoint, pyqtSignal, QTimer, QThread, QObject,
    QFileSystemWatcher, QRectF, QMutex, QPointF, QSignalBlocker, QSize, QEvent
)

from src.core.config import *
from src.core.workers import *
from src.core.fonts import *
from src.core.app_info import APP_VERSION, app_title
from src.ui.dialogs import *
from src.ui.canvas import *
from src.ui.icons import app_icon, clear_icon_cache, status_dot_icon
from src.ui.notifications import NotificationCenter, notify_banner, notify_toast
from src.ui import theme
from src.ui.theme import app_stylesheet, compact_primary_button_qss, set_active_appearance, toggle_button_qss
from src.ui.texts import ActionText, DialogText, NavText, StartupText, WorkspaceText, LayersText, about_html, welcome_subtitle_html
from src.ui.main_window_mixins import FontMixin, BatchMixin, LayerMixin, InpaintMixin, SettingsMixin, HistoryMixin, DetectMixin, TranslateMixin, OcrMixin, TypesetMixin, ProjectioMixin, UibuildMixin, WorkersMonitorMixin
from src.utils.helpers import *
from src.utils.geometry import *
from src.core.models import EnhancedResult
from src.core.project_archive import (
    CLEANED_STATE_KEYS,
    IMAGE_STATE_KEYS,
    PRE_INPAINT_STATE_KEYS,
    can_resolve_source_for_key,
    copy_image_state_fields,
    decode_cleaned_image,
    decode_pre_inpaint_image,
    encode_cleaned_state,
    encode_pre_inpaint_state,
    open_source_image_for_key,
    read_project_archive,
    record_has_cleaned_image,
    record_has_pre_inpaint_image,
    safe_open_pil,
    serialize_typeset_records,
    strip_cleaned_state,
    strip_pre_inpaint_state,
    write_project_archive,
)
from src.core.rfdetr_detector import detect_layout_regions
from src.core.chapter_terms import ChapterTerms
from src.ui.texts import FullPageBatchText
from src.core.prompts import (
    build_ocr_review_prompt,
    build_batch_page_translate_prompt,
    build_prompt_enhancements as core_build_prompt_enhancements,
    clean_ai_text_output,
    normalize_manga_ocr_text,
)


def OpenAI(*args, **kwargs):
    from openai import OpenAI as _OpenAICls
    return _OpenAICls(*args, **kwargs)


class FindReplaceWorker(QObject):
    finished = pyqtSignal(int, int, object)  # replaced_count, affected_pages, updates
    error = pyqtSignal(str)

    def __init__(self, search_rows, find_text, replace_text, match_case=False, whole_word=False):
        super().__init__()
        self.search_rows = list(search_rows or [])
        self.find_text = find_text or ""
        self.replace_text = replace_text or ""
        self.match_case = bool(match_case)
        self.whole_word = bool(whole_word)

    def run(self):
        try:
            if not self.find_text:
                self.finished.emit(0, 0, [])
                return

            flags = 0 if self.match_case else re.IGNORECASE
            escaped_find = re.escape(self.find_text)
            expression = rf"\b{escaped_find}\b" if self.whole_word else escaped_find
            pattern = re.compile(expression, flags)

            updates = []
            affected_keys = set()
            replaced_count = 0
            for key, area_index, text in self.search_rows:
                if not text:
                    continue
                new_text, count = pattern.subn(self.replace_text, text)
                if count > 0:
                    updates.append((key, area_index, new_text))
                    affected_keys.add(key)
                    replaced_count += count

            self.finished.emit(replaced_count, len(affected_keys), updates)
        except Exception as exc:
            self.error.emit(str(exc))


class MangaOCRApp(FontMixin, BatchMixin, LayerMixin, InpaintMixin, SettingsMixin, HistoryMixin, DetectMixin, TranslateMixin, OcrMixin, TypesetMixin, ProjectioMixin, UibuildMixin, WorkersMonitorMixin, QMainWindow):
    api_cost_signal = pyqtSignal(int, int, str, str)
    snippet_translated_signal = pyqtSignal()
    DARK_THEME_STYLESHEET = """
        QMainWindow, QDialog {
            background-color: #090a0f;
            color: #cbd5e1;
        }
        QWidget {
            background-color: #0e111a;
            color: #cbd5e1;
            font-size: 10pt;
            font-family: 'Outfit', 'Inter', 'Segoe UI', sans-serif;
        }
        QLabel {
            padding: 2px;
            background-color: transparent;
            color: #cbd5e1;
        }
        QLabel#h3 {
            color: #38bdf8;
            font-size: 12pt;
            font-weight: 700;
            margin-top: 10px;
            border-bottom: 2px solid #1e293b;
            padding-bottom: 6px;
            text-transform: uppercase;
            letter-spacing: 1px;
        }
        QMenuBar {
            background-color: #090a0f;
            color: #cbd5e1;
            border: none;
            border-bottom: 1px solid #1e293b;
        }
        QMenuBar::item {
            padding: 6px 12px;
            margin: 2px;
            border-radius: 6px;
            background-color: transparent;
        }
        QMenuBar::item:selected {
            background-color: #1e293b;
            color: #38bdf8;
        }
        QMenu {
            background-color: #0e111a;
            color: #cbd5e1;
            border: 1px solid #1e293b;
            border-radius: 8px;
            padding: 6px;
        }
        QMenu::item {
            border-radius: 6px;
            padding: 6px 12px;
            margin: 2px 0px;
        }
        QMenu::item:selected {
            background-color: #1e293b;
            color: #38bdf8;
        }
        QPushButton {
            background-color: #1e293b;
            color: #cbd5e1;
            padding: 8px 14px;
            border-radius: 8px;
            border: 1px solid #334155;
            margin: 2px;
            font-weight: 600;
        }
        QPushButton:hover {
            background-color: #38bdf8;
            color: #090a0f;
            border-color: #38bdf8;
        }
        QPushButton:pressed {
            background-color: #0284c7;
            color: #ffffff;
        }
        QPushButton:disabled {
            background-color: #0f131a;
            color: #64748b;
            border-color: #1e293b;
        }
        QTextEdit, QComboBox, QListWidget, QLineEdit, QSpinBox, QDoubleSpinBox, QCheckBox, QRadioButton {
            background-color: #0f131c;
            border: 1px solid #1e293b;
            border-radius: 8px;
            padding: 6px 8px;
            color: #cbd5e1;
            selection-background-color: #38bdf8;
            selection-color: #090a0f;
        }
        QTextEdit:focus, QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus {
            border: 1px solid #38bdf8;
        }
        QComboBox::drop-down {
            border: none;
            width: 26px;
        }
        QListWidget::item {
            padding: 8px;
            border-radius: 6px;
            margin: 2px 0px;
        }
        QListWidget::item:selected {
            background-color: #1e293b;
            color: #38bdf8;
            font-weight: 600;
        }
        QListWidget::item:hover:!selected {
            background-color: #0f131c;
            color: #f8fafc;
        }
        QScrollArea, QScrollArea QWidget {
            background: transparent;
            border: none;
        }
        QGroupBox {
            background-color: #0e111a;
            border: 1px solid #1e293b;
            border-radius: 12px;
            margin-top: 14px;
            padding: 14px;
        }
        QGroupBox::title {
            subcontrol-origin: margin;
            left: 16px;
            padding: 0 8px;
            color: #38bdf8;
            font-weight: 700;
            letter-spacing: 0.5px;
        }
        QTabWidget::pane {
            border: 1px solid #1e293b;
            border-radius: 12px;
            background-color: #0e111a;
            margin-top: 10px;
        }
        QTabBar::tab {
            background: #090a0f;
            color: #64748b;
            padding: 10px 20px;
            border: 1px solid transparent;
            border-top-left-radius: 8px;
            border-top-right-radius: 8px;
            margin-right: 4px;
        }
        QTabBar::tab:selected {
            background: #1e293b;
            color: #38bdf8;
            border-top: 2px solid #38bdf8;
        }
        QTabBar::tab:hover:!selected {
            background: #0f131c;
            color: #cbd5e1;
        }
        QProgressBar {
            background-color: #0f131c;
            border: 1px solid #1e293b;
            border-radius: 8px;
            height: 18px;
            text-align: center;
            font-weight: 600;
        }
        QProgressBar::chunk {
            background-color: #38bdf8;
            border-radius: 8px;
        }
        QStatusBar {
            background-color: #090a0f;
            color: #64748b;
            border-top: 1px solid #1e293b;
        }
        QSplitter::handle {
            background-color: #1e293b;
            margin: 0 6px;
        }
        QFrame[frameShape="5"] {
            color: #1e293b;
        }
        QToolTip {
            background-color: #0e111a;
            color: #f8fafc;
            border: 1px solid #38bdf8;
            border-radius: 6px;
            padding: 6px 8px;
        }
        
        /* Premium custom scrollbar styling */
        QScrollBar:vertical {
            border: none;
            background: #090a0f;
            width: 10px;
            margin: 0px 0 0px 0;
            border-radius: 5px;
        }
        QScrollBar::handle:vertical {
            background: #1e293b;
            min-height: 20px;
            border-radius: 5px;
        }
        QScrollBar::handle:vertical:hover {
            background: #38bdf8;
        }
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
            border: none;
            background: none;
            height: 0px;
        }
        QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
            background: none;
        }

        QScrollBar:horizontal {
            border: none;
            background: #090a0f;
            height: 10px;
            margin: 0px 0 0px 0;
            border-radius: 5px;
        }
        QScrollBar::handle:horizontal {
            background: #1e293b;
            min-width: 20px;
            border-radius: 5px;
        }
        QScrollBar::handle:horizontal:hover {
            background: #38bdf8;
        }
        QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
            border: none;
            background: none;
            width: 0px;
        }
        QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {
            background: none;
        }
    """
    LIGHT_THEME_STYLESHEET = """
        /* TODO: Implement a light theme if needed */
    """

    class ScrollableItemWidget(QScrollArea):
        def __init__(self, text, max_height=100, parent=None):
            super().__init__(parent)
            self.setWidgetResizable(True)
            self.setMaximumHeight(max_height)
            self.setFrameShape(QFrame.NoFrame)
            self.setStyleSheet(
                f"QScrollArea {{ background: transparent; border: none; color: {theme.COLORS['text']}; }}"
                f"QScrollBar:vertical {{ background: {theme.COLORS['panel']}; width: 6px; }}"
                f"QScrollBar::handle:vertical {{ background: {theme.COLORS['border']}; border-radius: 3px; }}"
            )
            # Content
            self.content = QLabel(text)
            self.content.setWordWrap(True)
            self.content.setAlignment(Qt.AlignTop | Qt.AlignLeft)
            self.content.setStyleSheet(f"background: transparent; color: {theme.COLORS['text']};")
            self.content.setTextInteractionFlags(Qt.TextSelectableByMouse)
            self.setWidget(self.content)
            
    def __init__(self, startup_status_callback=None):
        super().__init__()
        self._startup_status_callback = startup_status_callback
        self.usage_mutex = QMutex(QMutex.Recursive)
        self.api_cost_signal.connect(self.add_api_cost)
        self.snippet_translated_signal.connect(self.increment_translated_count)
        self._action_shortcut_map = {}
        self._shortcut_callbacks = {}
        self._active_shortcuts = {}
        self.shortcut_sequences = {}
        # Mouse-based shortcut registry: keys are tuples (event_type, Qt.MouseButton) -> callback
        # event_type: 'press' | 'release' | 'double'
        self._mouse_shortcuts = {}
        # Ensure required packages are present; offer to install missing ones.
        required_pkgs = [
            ("torch", "torch"),
            ("transformers", "transformers"),
            ("onnxruntime", "onnxruntime"),
            ("pytesseract", "pytesseract"),
            ("PIL", "Pillow"),
            ("google", "google-generative-ai"),
            ("PyQt5", "PyQt5"),
        ]
        try:
            self._set_startup_status(StartupText.STATUS_CHECKING_DEPENDENCIES)
            ensure_dependencies(self, required_pkgs)
        except Exception:
            pass
        self.setWindowTitle(app_title())
        self._set_startup_status(StartupText.STATUS_PREPARING_SESSION)
        self.image_files = []
        self.current_image_path = None
        self.current_image_pil = None
        self.original_pixmap = None
        self.unmodified_image_pil = None
        self.unmodified_original_pixmap = None
        self.active_curves_points = None
        self.typeset_pixmap = None
        self.zoom_factor = 1.0
        self._compare_mode_active = False
        self.layers_list_widget = None

        self.all_typeset_data = {}
        self.typeset_areas = []
        self.detected_panels = []
        self.selected_typeset_area = None
        self.backup_typeset_settings = None
        self.redo_stack = []
        # --- Feature #1: Snapshot-based Undo/Redo History ---
        self._undo_history = []       # list of {'label': str, 'snapshot': [payload_dict]}
        self._undo_history_idx = -1   # index state aktif (-1 = kosong)
        self._MAX_UNDO_HISTORY = 50
        self.history_entries = []
        self.proofreader_entries = []
        self.quality_entries = []
        self.history_lookup = {}
        self.history_counter = 0
        self.history_preview_limit = 5
        self.review_batch_limit = 20
        self.translation_styles = [
            "Santai (Default)",
            "Formal (Ke Atasan)",
            "Akrab (Ke Teman/Pacar)",
            "Vulgar/Dewasa (Adegan Seks)",
            "Sesuai Konteks Manga"
        ]

        # Initial font grouping mapping (group name -> list of font family names)
        # Populated with the example fonts the user requested. These are used
        # Font group mappings to organize available fonts by situation and allow user
        # to filter the font dropdown in Typeset and Advanced Text Edit.
        from src.core.fonts import (
            DEFAULT_FONT_GROUPS,
            FONT_GROUPS_VERSION,
            merge_default_font_groups,
            normalize_font_groups,
        )

        settings_font_groups = SETTINGS.get('font_groups')
        groups_ver = SETTINGS.get('font_groups_version', 0)
        if not isinstance(settings_font_groups, dict) or not isinstance(groups_ver, (int, float)) or groups_ver < FONT_GROUPS_VERSION:
            self.font_groups = merge_default_font_groups(settings_font_groups, DEFAULT_FONT_GROUPS)
            SETTINGS['font_groups'] = copy.deepcopy(self.font_groups)
            SETTINGS['font_groups_version'] = FONT_GROUPS_VERSION
        else:
            self.font_groups = normalize_font_groups(settings_font_groups)
            SETTINGS['font_groups'] = copy.deepcopy(self.font_groups)

        # Path for persisting user-defined translation styles
        try:
            self._styles_storage_path = os.path.join(self.project_dir or os.path.expanduser('~'), '.manga_translation_styles.json')
        except Exception:
            self._styles_storage_path = os.path.join(os.path.expanduser('~'), '.manga_translation_styles.json')
        self.history_table = None
        self.proofreader_table = None
        self.quality_table = None
        self.history_view_all_button = None
        # Buttons for running batch reviews (may be created later in UI setup)
        self.run_proofreader_button = None
        self.run_quality_button = None
        self.proofreader_view_all_button = None
        self.quality_view_all_button = None
        self.proofreader_empty_label = None
        self.quality_empty_label = None
        self.proofreader_tab_widget = None
        self.quality_tab_widget = None
        self.batch_pf_btn = None
        self.batch_qc_btn = None
        self.proofreader_confirm_all_button = None
        self.quality_confirm_all_button = None
        self.result_table_registry = {
            'history': weakref.WeakSet(),
            'proofreader': weakref.WeakSet(),
            'quality': weakref.WeakSet(),
            'scene': weakref.WeakSet(),
        }

        # --- Scene Management Data ---
        self.scenes = {}
        self.scene_order = []
        self.current_scene_name = None

        font_root = os.path.join(ROOT_DIR, 'src', 'fonts')
        self.font_manager = FontManager(font_root)
        set_global_font_manager(self.font_manager)

        # --- OCR Engine Instances ---
        self.manga_ocr_reader = None
        self.easyocr_reader = None
        self.easyocr_lang = None
        self.paddle_ocr_reader = None
        self.paddle_lang = None
        self.doctr_predictor = None
        self.rapid_ocr_reader = None
        self.rapid_lang = None

        # --- [BARU] Inpainting Engine Instances ---
        self.inpaint_model = None
        self.current_inpaint_model_key = None # Untuk melacak model mana yang sedang dimuat
        self._inpaint_brush_worker = None # Worker aktif untuk fitur Inpaint Brush di canvas

        self.current_project_path = None
        self.current_theme = 'dark'

        gen_cfg = SETTINGS.get('general', {}) if isinstance(SETTINGS.get('general'), dict) else {}
        default_font_family = gen_cfg.get('default_font_family', '')
        if default_font_family and self.font_manager:
            default_font = self.font_manager.create_qfont(default_font_family)
        else:
            default_display = self.font_manager.list_fonts()[0] if self.font_manager else 'Arial'
            default_font = self.font_manager.create_qfont(default_display) if self.font_manager else QFont('Arial')

        default_size = gen_cfg.get('default_font_size', 0)
        if default_size > 0:
            default_font.setPointSize(default_size)
        elif default_font.pointSizeF() <= 0:
            default_font.setPointSize(9)

        default_bold = gen_cfg.get('default_font_bold', False)
        default_font.setWeight(QFont.Bold if default_bold else QFont.Normal)
        
        self.typeset_font = default_font
        self.typeset_color = QColor(Qt.black)
        self.typeset_font.setLetterSpacing(QFont.PercentageSpacing, 100.0)

        typeset_cfg = SETTINGS.get('typeset', {}) if isinstance(SETTINGS.get('typeset'), dict) else {}
        outline_width_default = typeset_cfg.get('outline_width', typeset_cfg.get('outline_thickness', 2.0))
        try:
            outline_width_default = float(outline_width_default)
        except Exception:
            outline_width_default = 2.0
        outline_width_default = max(0.0, min(outline_width_default, 12.0))
        outline_color_value = typeset_cfg.get('outline_color', '#000000') or '#000000'
        outline_color = QColor(outline_color_value)
        if not outline_color.isValid():
            outline_color = QColor('#000000')

        self.typeset_line_spacing_value = 1.1
        self.typeset_char_spacing_value = 100.0
        self.typeset_alignment = 'center'
        self.typeset_orientation = 'horizontal'
        self.typeset_outline_enabled = bool(typeset_cfg.get('outline_enabled', False))
        self.typeset_outline_width = outline_width_default
        self.typeset_outline_color = outline_color
        style_val = (typeset_cfg.get('outline_style') or 'stroke')
        style_val = style_val.lower() if isinstance(style_val, str) else 'stroke'
        self.typeset_outline_style = style_val if style_val in ('stroke', 'glow') else 'stroke'
        self.preview_sample_text = "Aa Bb Cc"
        self.typeset_defaults = self._create_initial_typeset_defaults()

        self.processing_queue = []
        self.queue_mutex = QMutex()

        # Mutex to protect painting operations that use QPixmap/QImage paint devices
        self.paint_mutex = QMutex(QMutex.Recursive)

        self.batch_save_worker = None
        self.batch_save_thread = None
        self._batch_save_errors = []
        self._batch_save_saved_count = 0
        self.find_replace_worker = None
        self.find_replace_thread = None
        self._find_replace_context = None

        self.project_dir = None
        self.cache_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), '.cache')
        if not os.path.exists(self.cache_dir):
            try:
                os.makedirs(self.cache_dir)
            except Exception:
                pass
        self.file_watcher = QFileSystemWatcher(self)
        self.file_watcher.directoryChanged.connect(self.on_directory_changed)

        # Cached custom cursor for pen/manual pen modes
        self.pen_cursor = None

        self.pdf_document = None
        self.current_pdf_page = -1

        # Ensure root-level .cache directory exists
        root_cache_dir = os.path.join(ROOT_DIR, '.cache')
        if not os.path.exists(root_cache_dir):
            try:
                os.makedirs(root_cache_dir)
            except Exception:
                pass
        self.usage_file_path = os.path.join(root_cache_dir, "manga_ocr_usage_v16.json")
        self.usage_data = {}
        self.app_session_started_at = time.time()
        self.settings_workspace_widget = None
        self.api_limit_timer = QTimer(self)
        self.api_limit_timer.setInterval(1000)
        self.api_limit_timer.timeout.connect(self.periodic_limit_check)
        self.autosave_timer = QTimer(self)
        autosave_cfg = SETTINGS.get('autosave', {}) if isinstance(SETTINGS.get('autosave'), dict) else {}
        try:
            autosave_interval = int(autosave_cfg.get('interval_ms', 300000))
        except Exception:
            autosave_interval = 300000
        autosave_interval = max(5000, autosave_interval)
        self.autosave_timer.setInterval(autosave_interval)
        self.autosave_timer.timeout.connect(self.auto_save_project)
        # Whether autosave is allowed to run (user preference). Persisted in settings.json.
        self.autosave_enabled = bool(autosave_cfg.get('enabled', True))
        if self.autosave_enabled:
            try:
                self.autosave_timer.start()
            except Exception:
                pass
        if hasattr(self, '_purge_stale_temp_dirs'):
            try:
                self._purge_stale_temp_dirs()
            except Exception:
                pass

        # Watchdog tab Workers: registry aktivitas + deteksi macet + ETA
        self.setup_workers_monitor()

        self.dl_models = {
            'kitsumed_onnx': {'path': 'src/models/model_dynamic.onnx', 'instance': None, 'type': 'onnx'},
            'kitsumed_pt':   {'path': 'src/models/model.pt', 'instance': None, 'type': 'yolo'},
            'ogkalu_pt':     {'path': 'src/models/comic-speech-bubble-detector.pt', 'instance': None, 'type': 'yolo'},
            # [BARU] Inpainting Models
            'big_lama':      {'path': 'src/models/big-lama/models/best.ckpt', 'instance': None, 'type': 'inpaint'},
            'anime_inpaint': {'path': 'src/models/lama_large_512px.ckpt', 'instance': None, 'type': 'inpaint'},
        }
        
        # [DIUBAH] Status ketersediaan library dan hardware
        self.is_gpu_available = is_gpu_available
        self.is_yolo_available = YOLO is not None
        self.is_onnx_available = onnxruntime is not None
        self.is_paddle_available = paddleocr is not None
        self.is_doctr_available = doctr is not None
        self.is_rapidocr_available = RapidOCR is not None
        self.is_lama_available = lama_cleaner is not None
        self.is_openai_available = openai is not None and openai_client is not None
        self.is_easyocr_available = False

        self.total_cost = 0.0
        self.total_input_tokens = 0
        self.total_output_tokens = 0
        self.usd_to_idr_rate = 16200.0

        # Counter for how many snippets have been translated during this session
        # Initialized here to avoid AttributeError when translation routines increment it.
        self.translated_count = 0

        self.exchange_rate_thread = None
        self.exchange_rate_worker = None
        
        # [DIUBAH] Struktur data model AI untuk mendukung beberapa provider
        # Harga OpenAI per karakter diperkirakan dari harga per token (asumsi 1 token ~ 4 karakter)
        self.AI_PROVIDERS = {
            'Gemini': {
                'gemini-2.5-flash-lite': {
                    'display': 'Gemini 2.5 Flash Lite (Utama - Cepat & Murah)',
                    'pricing': {
                        'input': 0.0000001,   # USD per token
                        'output': 0.0000002
                    },
                    'limits': {'rpm': 4000, 'rpd': 10000000}
                },
                'gemini-2.5-flash': {
                    'display': 'Gemini 2.5 Flash (Akurasi Lebih Tinggi)',
                    'pricing': {
                        'input': 0.000000125,
                        'output': 0.00000025
                    },
                    'limits': {'rpm': 1000, 'rpd': 10000}
                },
                'gemini-2.5-pro': {
                    'display': 'Gemini 2.5 Pro (Teks Rumit & Penting)',
                    'pricing': {
                        'input': 0.0000025,
                        'output': 0.0000025
                    },
                    'limits': {'rpm': 150, 'rpd': 10000}
                }
            },
            'OpenAI': {
                'gpt-4o-mini': {
                    'display': 'GPT-4o Mini (Alternatif Cepat)',
                    'pricing': {
                        'input': 0.00000015,
                        'output': 0.00000060
                    },
                    'limits': {'rpm': 10000, 'rpd': 1000000}
                },
                'gpt-5-nano': {
                    'display': 'GPT-5 Nano (Super Hemat)',
                    'pricing': {
                        'input': 0.00000005,
                        'output': 0.00000040
                    },
                    'limits': {'rpm': 10000, 'rpd': 1000000}
                },
                'gpt-5-mini': {
                    'display': 'GPT-5 Mini (Seimbang)',
                    'pricing': {
                        'input': 0.00000015,
                        'output': 0.00000060
                    },
                    'limits': {'rpm': 10000, 'rpd': 1000000}
                }
            },
            'OpenRouter': {},
            '9Router': {},
            'Ollama': {}
        }
        self._apply_ai_model_overrides_from_settings()

        
        self.OCR_LANGS = {} # Akan diisi saat inisialisasi

        self.batch_processing_queue = []
        self.batch_processor_thread = None
        self.batch_processor_worker = None
        self.BATCH_SIZE_LIMIT = 20

        self.worker_pool = {}
        self.next_worker_id = 0
        self.MAX_WORKERS = 15
        self.WORKER_SPAWN_THRESHOLD = 1

        self.is_processing_selection = False
        self.is_transform_preview = False
        self._transform_preview_pixmap = None

        self.ui_update_queue = []
        self.ui_update_mutex = QMutex()
        self.ui_update_timer = QTimer(self)
        self.ui_update_timer.setSingleShot(True)
        self.ui_update_timer.timeout.connect(self.process_ui_updates)
        self.is_processing_ui_updates = False

        self.deferred_typeset_timer = QTimer(self)
        self.deferred_typeset_timer.setSingleShot(True)
        self.deferred_typeset_timer.timeout.connect(self.redraw_all_typeset_areas)
        self._last_redraw_request = 0.0

        self.is_in_confirmation_mode = False
        self.detection_thread = None
        self.detection_worker = None
        self.detected_items_map = {} # path -> list of dicts
        self.last_detection_mode = None
        self.preview_mode_active = False

        self._set_startup_status(StartupText.STATUS_BUILDING_UI)
        self.init_ui()
        self._set_startup_status(StartupText.STATUS_APPLYING_THEME)
        self.setup_styles()
        self.notification_center = NotificationCenter(self)
        self._set_startup_status(StartupText.STATUS_SETTING_SHORTCUTS)
        self.setup_shortcuts()
        self._set_startup_status(StartupText.STATUS_INITIALIZING_ENGINES)
        self.initialize_core_engines()
        self._set_startup_status(StartupText.STATUS_APPLYING_SETTINGS)
        try:
            self.apply_defaults_from_settings()
        except Exception as e:
            print(f"Error applying default settings: {e}")
        self._set_startup_status(StartupText.STATUS_LOADING_USAGE)
        self.load_usage_data()
        # load any saved custom translation styles
        try:
            self.load_translation_styles_from_disk()
        except Exception:
            pass
        self.check_limits_and_update_ui()
        self._set_startup_status(StartupText.STATUS_FETCHING_RATES)
        self.fetch_exchange_rate()

        # Keyboard Shortcuts for Copy/Paste Typeset
        self.shortcut_paste = QShortcut(QKeySequence("Ctrl+V"), self)
        self.shortcut_paste.activated.connect(self.paste_typeset_area)
        self.shortcut_copy = QShortcut(QKeySequence("Ctrl+C"), self)
        self.shortcut_copy.activated.connect(self.copy_selected_typeset_area)
        self.shortcut_f2 = QShortcut(QKeySequence("F2"), self)
        self.shortcut_f2.activated.connect(self.toggle_focus_mode)
        self.shortcut_f3 = QShortcut(QKeySequence("F3"), self)
        self.shortcut_f3.activated.connect(self.toggle_left_panel)
        self.shortcut_f4 = QShortcut(QKeySequence("F4"), self)
        self.shortcut_f4.activated.connect(self.toggle_right_panel)
        
        self.fetch_openrouter_pricing_async()

        # Tampilkan welcome screen di startup (hide nav bar & side panels)
        if not self.project_dir:
            self.show_welcome_screen()
        self._set_startup_status(StartupText.STATUS_READY)

    def _set_startup_status(self, message):
        callback = getattr(self, '_startup_status_callback', None)
        if callback is None:
            return
        try:
            callback(message)
        except Exception:
            pass

    def show_toast(self, title, message="", kind="info", timeout_ms=3500):
        return notify_toast(self, title, message, kind=kind, timeout_ms=timeout_ms)

    def show_banner(self, key, title, message="", kind="warning", action_text=None, action=None):
        return notify_banner(
            self,
            key,
            title,
            message,
            kind=kind,
            action_text=action_text,
            action=action,
        )

    def dismiss_banner(self, key):
        center = getattr(self, 'notification_center', None)
        if center is not None:
            center.dismiss_banner(key)

    def _normalized_workspace_splitter_sizes(self, saved_sizes):
        default_sizes = [260, 960, 430]
        if isinstance(saved_sizes, (list, tuple)) and len(saved_sizes) == 3:
            try:
                sizes = [max(0, int(size)) for size in saved_sizes]
            except (TypeError, ValueError):
                sizes = default_sizes[:]
        else:
            sizes = default_sizes[:]
        sizes[2] = max(380, min(600, sizes[2]))
        return sizes

    def _configure_workspace_scroll_area(self, scroll):
        if not isinstance(scroll, QScrollArea):
            return scroll
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setSizeAdjustPolicy(QAbstractScrollArea.AdjustIgnored)
        scroll.setMinimumSize(0, 0)
        scroll.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        widget = scroll.widget()
        if widget is not None:
            widget.setMinimumSize(0, 0)
            widget.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        return scroll

    def _fit_workspace_combo(self, combo, minimum_chars=14):
        if combo is None:
            return
        combo.setMinimumWidth(0)
        combo.setMinimumContentsLength(minimum_chars)
        combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        combo.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        try:
            combo.view().setTextElideMode(Qt.ElideRight)
        except Exception:
            pass

    def _available_window_geometry(self):
        screen = None
        try:
            screen = self.screen()
        except Exception:
            screen = None
        if screen is None:
            try:
                screen = QApplication.screenAt(self.frameGeometry().center())
            except Exception:
                screen = None
        if screen is None:
            screen = QApplication.primaryScreen()
        return screen.availableGeometry() if screen is not None else None

    def _update_center_panel_constraints(self, left_visible=None, right_visible=None):
        center = getattr(self, 'center_panel_widget', None)
        if center is None:
            return
        available = self._available_window_geometry()
        if available is not None:
            total_width = min(max(1, self.width()), available.width())
        else:
            total_width = max(1, self.width())

        if left_visible is None:
            left = getattr(self, 'left_panel_widget', None)
            left_visible = bool(left and left.isVisible())
        if right_visible is None:
            right = getattr(self, 'right_panel_scroll', None)
            right_visible = bool(right and right.isVisible())

        left_width = 260 if left_visible else 0
        right_width = 380 if right_visible else 0
        handle_width = getattr(getattr(self, 'splitter', None), 'handleWidth', lambda: 6)()
        reserved = left_width + right_width + handle_width * 2 + 48
        center.setMaximumWidth(max(120, total_width - reserved))

    def _rebalance_workspace_splitter(self):
        splitter = getattr(self, 'splitter', None)
        if splitter is None:
            return
        left = getattr(self, 'left_panel_widget', None)
        right = getattr(self, 'right_panel_scroll', None)
        left_visible = bool(left and left.isVisible())
        right_visible = bool(right and right.isVisible())
        left_width = 260 if left_visible else 0
        right_width = 380 if right_visible else 0
        center_width = getattr(self, 'center_panel_widget', None)
        center_width = center_width.maximumWidth() if center_width is not None else 480
        splitter.setSizes([left_width, max(120, center_width), right_width])

    def _clamp_main_window_to_screen(self):
        available = self._available_window_geometry()
        if available is None or self.isMaximized() or self.isFullScreen():
            return
        frame = self.frameGeometry()
        too_large = frame.width() > available.width() or frame.height() > available.height()
        offscreen = (
            frame.left() < available.left()
            or frame.top() < available.top()
            or frame.right() > available.right()
            or frame.bottom() > available.bottom()
        )
        if not too_large and not offscreen:
            return
        width = min(self.width(), max(640, available.width() - 24))
        height = min(self.height(), max(480, available.height() - 24))
        x = min(max(frame.left(), available.left()), available.right() - width + 1)
        y = min(max(frame.top(), available.top()), available.bottom() - height + 1)
        self.setGeometry(x, y, width, height)

    def _run_window_geometry_guard(self, rebalance=True):
        self._update_center_panel_constraints()
        if rebalance:
            self._rebalance_workspace_splitter()
        self._sync_image_canvas_geometry()
        self._clamp_main_window_to_screen()

    def _schedule_window_geometry_guard(self, rebalance=True):
        QTimer.singleShot(0, lambda: self._run_window_geometry_guard(rebalance=rebalance))
        QTimer.singleShot(60, lambda: self._run_window_geometry_guard(rebalance=rebalance))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_center_panel_constraints()
        self._sync_image_canvas_geometry()

    def _sync_image_canvas_geometry(self):
        canvas = getattr(self, 'image_canvas_widget', None)
        label = getattr(self, 'image_label', None)
        scroll = getattr(self, 'image_scroll', None)
        if canvas is None or label is None or scroll is None:
            return

        viewport = scroll.viewport()
        viewport_size = viewport.size() if viewport is not None else QSize(0, 0)
        pixmap = label.pixmap()
        image_size = label.size()

        if pixmap is None or pixmap.isNull() or image_size.isEmpty():
            if not viewport_size.isEmpty() and canvas.size() != viewport_size:
                canvas.resize(viewport_size)
            label.move(0, 0)
            return

        canvas_size = QSize(
            max(image_size.width(), viewport_size.width()),
            max(image_size.height(), viewport_size.height()),
        )
        if canvas.size() != canvas_size:
            canvas.resize(canvas_size)

        label.move(
            max(0, (canvas_size.width() - image_size.width()) // 2),
            max(0, (canvas_size.height() - image_size.height()) // 2),
        )

    def _on_sidebar_nav(self, page_idx):
        """Switch stacked widget page and update sidebar button states."""
        self.right_stack.setCurrentIndex(page_idx)
        for btn in self._sidebar_buttons:
            btn.setChecked(btn.property("page") == page_idx)

    def _preview_label_qss(self) -> str:
        return (
            f"background-color: {theme.COLORS['panel']};"
            f"border: 1px solid {theme.COLORS['border']};"
            "border-radius: 12px;"
            "padding: 10px;"
            f"color: {theme.COLORS['text']};"
        )

    def _refresh_workspace_surface_theme(self):
        for attr in ('undo_timeline_list',):
            widget = getattr(self, attr, None)
            if widget is not None:
                widget.setStyleSheet(self._undo_timeline_qss())
        if getattr(self, 'layers_list_widget', None) is not None:
            self.layers_list_widget.setStyleSheet(self._layers_list_qss())
            if hasattr(self, '_refresh_layers_list'):
                self._refresh_layers_list()
        for attr in ('font_preview_label', 'typeset_preview_label'):
            widget = getattr(self, attr, None)
            if widget is not None:
                widget.setStyleSheet(self._preview_label_qss())
        for attr in (
            'bold_toggle', 'italic_toggle', 'underline_toggle', 'outline_toggle',
            'align_left_button', 'align_center_button', 'align_right_button',
            'orientation_horizontal_button', 'orientation_vertical_button', 'orientation_vertical_upright_button',
        ):
            widget = getattr(self, attr, None)
            if widget is not None:
                widget.setStyleSheet(self._typeset_button_stylesheet())
        icon_map = (
            ('bold_toggle', self._make_style_icon, 'B'),
            ('italic_toggle', self._make_style_icon, 'I'),
            ('underline_toggle', self._make_style_icon, 'U'),
        )
        for attr, factory, value in icon_map:
            widget = getattr(self, attr, None)
            if widget is not None:
                widget.setIcon(factory(value))
        if getattr(self, 'outline_toggle', None) is not None:
            self.outline_toggle.setIcon(self._make_outline_icon())
        for table in list(getattr(self, 'result_table_registry', {}).get('history', [])):
            try:
                table.setStyleSheet(theme.table_qss())
                table.horizontalHeader().setStyleSheet(theme.table_header_qss())
            except Exception:
                pass
        for combo in self.findChildren(QComboBox):
            try:
                combo.view().setStyleSheet(theme.combo_popup_qss())
            except Exception:
                pass
        try:
            self._update_color_button()
            self._update_outline_color_button()
            self._update_font_preview_label()
            self._update_typeset_preview()
            self.refresh_history_views()
            self._refresh_undo_timeline()
            self._refresh_layers_list()
        except Exception:
            pass

    def _apply_manual_text_color_to_area(self, area, color):
        color_obj = QColor(color) if not isinstance(color, QColor) else QColor(color)
        if area is None or not color_obj.isValid():
            return
        color_name = color_obj.name()
        area.color_info = color_name
        try:
            for segment in area.get_segments() or []:
                if isinstance(segment, dict):
                    segment['color'] = color_name
        except Exception:
            pass
        try:
            area.set_override('use_auto_text_color', False)
        except Exception:
            pass

    def _segments_have_multiple_text_colors(self, segments) -> bool:
        colors = set()
        try:
            for segment in segments or []:
                if not isinstance(segment, dict):
                    continue
                if not (segment.get('text') or '').strip():
                    continue
                color = QColor(segment.get('color', ''))
                if color.isValid():
                    colors.add(color.name())
        except Exception:
            return False
        return len(colors) > 1

    def populate_ai_models_combo(self, combo: QComboBox):
        combo.clear()
        combo.addItem("Default (Main Setting)", "default")
        
        # Try to populate from self.models if available (custom/local models)
        if hasattr(self, 'models') and self.models:
            for model in self.models:
                if model.get('active', True):
                    name = model.get('name', '')
                    mid = model.get('id', '')
                    if name:
                        combo.addItem(f"Custom: {name}", mid)
        
        # Add Common Cloud Models (Standard) - hardcoded fallbacks or extras
        common_models = [
            ("Google: Gemini 1.5 Pro", "gemini-1.5-pro"),
            ("Google: Gemini 1.5 Flash", "gemini-1.5-flash"),
            ("OpenAI: GPT-4o", "gpt-4o"),
            ("OpenAI: GPT-4o Mini", "gpt-4o-mini"),
        ]
        for name, mid in common_models:
             combo.addItem(name, mid)


    def refresh_scene_ui_state(self):
        selector = getattr(self, 'scene_selector', None)
        if selector is None:
            return
        # Update selector
        current_idx = -1
        selector.blockSignals(True)
        selector.clear()
        for i, name in enumerate(self.scene_order):
            selector.addItem(name)
            if name == self.current_scene_name:
                current_idx = i
        selector.blockSignals(False)

        if current_idx >= 0:
            selector.setCurrentIndex(current_idx)

        has_scene = bool(self.current_scene_name)
        for attr in ('scene_table',):
            w = getattr(self, attr, None)
            if w is not None:
                w.setVisible(has_scene)
        for attr in ('scene_pf_btn', 'scene_qc_btn', 'scene_natural_btn', 'apply_scene_btn'):
            w = getattr(self, attr, None)
            if w is not None:
                w.setEnabled(has_scene)

        info_lbl = getattr(self, 'scene_info_label', None)
        if info_lbl is not None:
            if has_scene:
                count = len(self.scenes.get(self.current_scene_name, []))
                info_lbl.setText(f"Scene: {self.current_scene_name} ({count} items)")
            else:
                info_lbl.setText("No scene selected.")

    def on_scene_selection_changed(self, index):
        selector = getattr(self, 'scene_selector', None)
        if selector is None or index < 0:
            return
        name = selector.itemText(index)
        self.current_scene_name = name
        self.refresh_history_views()
        self.refresh_scene_ui_state()

    def prompt_create_scene(self):
        name, ok = QInputDialog.getText(self, "New Scene", "Scene Name:")
        if ok and name:
            if not self.create_scene(name):
                self.show_banner("scene-create-error", "Scene not created", "Could not create scene. Name might be empty or duplicate.", kind="warning")
            else:
                if getattr(self, 'scene_selector', None) is not None:
                    self.scene_selector.setCurrentText(name)
                self.refresh_scene_ui_state() # Force UI refresh

    def prompt_delete_scene(self):
        if not self.current_scene_name:
            return
        confirm = QMessageBox.question(self, "Confirm Delete", f"Delete scene '{self.current_scene_name}'?", QMessageBox.Yes | QMessageBox.No)
        if confirm == QMessageBox.Yes:
            self.delete_scene(self.current_scene_name)
            self.refresh_scene_ui_state() # Update state

    def process_scene_with_ai(self, mode):
        if not self.current_scene_name: return
        entries = self.scenes.get(self.current_scene_name, [])
        if not entries:
            self.show_toast("Empty scene", "Scene is empty.", kind="info")
            return

        # Determine Model
        if self.use_main_model_checkbox.isChecked():
            # Real-time retrieval from main ai_model_combo
            if hasattr(self, 'ai_model_combo'):
                 full_text = self.ai_model_combo.currentText()
                 if not full_text or not self.ai_model_combo.isEnabled(): 
                      self.show_banner("scene-model-missing", "Model error", "Please select an AI model in the Hardware/Settings tab first.", kind="warning")
                      return
                 # Parse "Provider: Model" or just "Model"
                 if ":" in full_text:
                     parts = full_text.split(":", 1)
                     provider = parts[0].strip().lower()
                     model_name = parts[1].strip()
                 else:
                     # Fallback assumption if just model name
                     provider = "google" 
                     model_name = full_text
            else:
                 self.show_banner("scene-model-config-missing", "Model error", "Main AI Model configuration not found.", kind="warning")
                 return
        else:
            # Use specific scene combo
            full_text = self.scene_model_combo.currentText()
            if ":" in full_text:
                parts = full_text.split(":", 1)
                provider = parts[0].strip().lower()
                model_name = parts[1].strip()
            else:
                p, m = self.get_selected_model_name()
                provider = p
                model_name = full_text

        if not model_name:
             self.show_banner("scene-no-model", "No model", "Select AI Model first.", kind="warning")
             return

        # Context-aware Prompting (Batch Bottom-Up)
        # entries is [Old, ..., New] if relying on insertion order.
        # User wants "Bottom Item" as #1.
        # In UI (as per populate_result_table reversal), Bottom Item is Oldest.
        # So "Text 1" = Oldest. 
        # We iterate entries in chronological order (0..N).
        # Payload construction:
        
        numbered_texts = []
        for i, e in enumerate(entries, 1):
             # Original Text or Translated Text? usually we refine translated text or original?
             # User said: "Hasil OCR + Terjemahan". "Prompt Utama: ... [Text 1]: (Hasil OCR + Terjemahan) ..."
             ocr = e.get('original_text', '')
             trans = e.get('translated_text', '')
             if not trans: trans = "[No Translation]"
             numbered_texts.append(f"[Text {i}]:\nOCR: {ocr}\nCurrent Translation: {trans}")
        
        full_text_block = "\n\n".join(numbered_texts)
        
        prompts = {
            "proofreading": "Fix grammar, typos, and punctuation. Keep the style consistent.",
            "quality": "Check for accuracy, consistency, and missed nuances.",
            "naturalization": "Make dialogues natural, fluent, and localized (e.g. Indonesian context if applicable). Maintain the meaning."
        }
        
        base_prompt = prompts.get(mode, prompts["proofreading"])
        full_prompt = (
            f"You are an expert manga typesetter/translator. Mode: {mode.upper()}.\n"
            f"{base_prompt}\n"
            f"Your task: Process the following batch of texts (Story Order: Text 1 is start).\n"
            f"Requirements:\n"
            f"1. Return the output for EACH text block using the tag [Text X].\n"
            f"2. Output Format:\n"
            f"[Text 1]\n(Your improved text here)\n\n"
            f"[Text 2]\n(Your improved text here)\n\n"
            f"... and so on.\n"
            f"3. Do NOT include explanations, just the tags and the final text.\n"
            f"4. Maintain the count of texts exactly.\n\n"
            f"Input Batch:\n{full_text_block}"
        )

        QApplication.setOverrideCursor(Qt.WaitCursor)
        self.statusBar().showMessage(f"Processing scene ({mode})...")
        response_text = ""
        try:
            response_text = self._invoke_ai_review(provider, model_name, full_prompt)
        finally:
            QApplication.restoreOverrideCursor()
            self.statusBar().clearMessage()

        if not response_text:
            self.show_banner("scene-ai-empty", "AI request failed", "AI request failed or empty response.", kind="error")
            return

        # Parse Output (Tag-based)
        import re
        results = []
        # Fallback to list parse if tags missing? But we instructed tags.
        # We try to extract content between [Text X]
        for i in range(1, len(entries) + 1):
            pattern = fr"\[Text {i}\](.*?)(\[Text {i+1}\]|$)"
            # Handle last item specifically or use generic split
            # Simpler: Split by \[Text \d+\]
            pass
        
        # Regex split
        # We expect [Text 1] ... [Text 2] ...
        # Let's clean headers
        
        # Robust parsing:
        parsed_map = {}
        tokens = re.split(r'\[Text (\d+)\]', response_text, flags=re.IGNORECASE | re.DOTALL)
        # tokens[0] is pre-text (empty), tokens[1] is number, tokens[2] is content, tokens[3] is number, ...
        
        for k in range(1, len(tokens), 2):
            try:
                idx = int(tokens[k])
                content = tokens[k+1].strip()
                parsed_map[idx] = content
            except Exception:
                pass
        
        # Construct result list in order
        final_results = []
        for i in range(1, len(entries) + 1):
            final_results.append(parsed_map.get(i, entries[i-1].get('translated_text', ''))) # Fallback to current if missing

        # Open Review Dialog
        # Current texts for comparison
        current_texts = [e.get('translated_text', '') for e in entries]
        
        dialog = SceneReviewDialog(self, current_texts, final_results)
        if dialog.exec_() == QDialog.Accepted:
            accepted = dialog.accepted_indices # list of (index, new_text) based on chronological 0..N
            count = 0
            for idx, new_txt in accepted:
                if 0 <= idx < len(entries):
                    entries[idx]['translated_text'] = new_txt
                    entries[idx]['ai_model'] = f"{model_name} ({mode})"
                    count += 1
            
            self.refresh_history_views()
            self.show_toast("Applied", f"Applied changes to {count} items.", kind="success")

    def apply_scene_to_canvas(self):
        if not self.current_scene_name: return
        entries = self.scenes.get(self.current_scene_name, [])
        count = 0
        for entry in entries:
            hist_id = entry.get('id') or entry.get('history_id')
            if not hist_id: continue
            
            # Check if we should update canvas
            # Use 'apply_history_update' which looks up by history_id
            if self.apply_history_update(hist_id, translated_text=entry.get('translated_text')):
                count += 1
        
        self.redraw_all_typeset_areas()
        self.show_toast("Applied", f"Applied {count} updates to canvas.", kind="success")

        self.refresh_history_views()
        self.show_toast("Batch PF selesai", "Hasil telah di-stage. Tekan 'Confirm' pada baris untuk menerapkan ke bubble.", kind="success", timeout_ms=5000)

    def _create_result_table(self):
        table = QTableWidget()
        # Columns: No, Original, Translated, Style, Actions
        table.setColumnCount(5)
        table.setHorizontalHeaderLabels(["No", "Original OCR", "Translated Text", "Style", "Actions"])

        # Resize mode untuk kolom
        header = table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeToContents)

        # Hilangkan header vertikal (angka baris)
        table.verticalHeader().setVisible(False)

        # Nonaktifkan edit & selection
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setSelectionMode(QAbstractItemView.NoSelection)
        table.setFocusPolicy(Qt.NoFocus)

        # Wrap teks + alternating row
        table.setWordWrap(True)
        table.setAlternatingRowColors(True)

        table.setStyleSheet(theme.table_qss())
        table.horizontalHeader().setStyleSheet(theme.table_header_qss())

        return table

    def _get_recent_entries(self, entries, limit=None):
        if not entries:
            return []
        sorted_entries = sorted(entries, key=lambda e: e.get('timestamp', 0), reverse=True)
        if limit:
            return sorted_entries[:limit]
        return sorted_entries

    def _parse_ai_list_response(self, text: str, expected_count: int | None = None) -> list:
        """Try to parse AI response as JSON array first. If that fails, fall back to line-splitting.

        Returns a list of strings (possibly empty). Does minimal cleanup of quotes and bullets.
        """
        if not text or not text.strip():
            return []
        t = text.strip()
        # Try find a JSON array anywhere in the response
        try:
            # Attempt direct JSON parse
            cand = t
            # Sometimes model wraps reply in ```json ... ``` blocks
            if cand.startswith('```') and '```' in cand[3:]:
                cand = '\n'.join(cand.split('\n')[1:-1])
            # Find first '[' and last ']' to extract potential array
            first = cand.find('[')
            last = cand.rfind(']')
            if first != -1 and last != -1 and last > first:
                maybe = cand[first:last+1]
                try:
                    parsed = json.loads(maybe)
                    if isinstance(parsed, list) and all(isinstance(x, str) for x in parsed):
                        return [s.strip() for s in parsed]
                except Exception:
                    pass
        except Exception:
            pass

        # Fallback: split into lines and clean bullets/numbering
        lines = []
        for raw in t.splitlines():
            s = raw.strip()
            if not s:
                continue
            # Remove common bullet prefixes
            s = re.sub(r'^[-*\u2022\d\.\)\s]+', '', s).strip()
            if s:
                lines.append(s)

        # If the model returned a single paragraph, try splitting by ' || ' or ' / ' as last resort
        if not lines:
            parts = re.split(r'\s*\|\|\s*|\s*/\s*', t)
            lines = [p.strip() for p in parts if p.strip()]

        return lines

    def populate_result_table(self, table, entries, source):
        if table is None:
            return

        registry = self.result_table_registry.get(source)
        if registry is not None:
            registry.add(table)

        table.setProperty('result_source', source)
        self._configure_result_table_behavior(table, source)

        table.blockSignals(True)
        table.setRowCount(len(entries))

        table.blockSignals(True)
        table.setRowCount(len(entries))

        # [MODIFIED] Reversed display for Scene (Newest Top, Oldest Bottom)
        display_iter = list(enumerate(entries))
        if source == 'scene':
            display_iter = list(reversed(list(enumerate(entries))))

        for row_idx, (original_idx, entry) in enumerate(display_iter):
            # Row in table is row_idx (0..N)
            # original_idx is index in the source list (0..N)
            
            history_id = entry.get('history_id') or entry.get('id')

            is_manual = bool(entry.get('manual'))

            original_text = entry.get('original_text', '')
            if is_manual:
                if original_text and original_text != 'Manual Input':
                    display_original = f"[Manual Input] {original_text}"
                else:
                    display_original = "[Manual Input]"
            else:
                display_original = original_text
            
            # Column 0: numbering
            # User Request: Bottom Item is #1. Top is #N.
            # If source is scene, we are iterating in reverse order (Top row is Newest item).
            # So Top Row (row_idx=0) should have Label = N.
            # Bottom Row (row_idx=N) should have Label = 1.
            # original_idx is the index in the chronological list (0=Oldest, N=Newest).
            # So Label = original_idx + 1. 
            # Example: 3 items. List=[Old, Mid, New] -> idx=[0, 1, 2].
            # Display Loop: (2, New), (1, Mid), (0, Old).
            # Row 0: New. idx=0. Total=3. Label -> 3.
            # Row 2: Old. idx=2. Total=3. Label -> 1.
            
            label_num = row_idx + 1
            if source == 'scene':
                # Force Bottom=1 logic (Stack Order: Top=N, Bottom=1)
                label_num = len(entries) - row_idx
                
            number_item = QTableWidgetItem(str(label_num))
            number_item.setTextAlignment(Qt.AlignTop | Qt.AlignCenter)
            table.setItem(row_idx, 0, number_item)

            # NOTE: Use 'row_idx' for table.setItem, not row!
            row = row_idx # remap for existing valid code below
            # Row 0: New. Label -> 3 (2+1). Correct.
            # Row 2: Old. Label -> 1 (0+1). Correct.
            
            label_num = row_idx + 1
            if source == 'scene':
                label_num = original_idx + 1
                
            number_item = QTableWidgetItem(str(label_num))
            number_item.setTextAlignment(Qt.AlignTop | Qt.AlignCenter)
            table.setItem(row_idx, 0, number_item)

            # NOTE: Use 'row_idx' for table.setItem, not row!
            row = row_idx # remap for existing valid code below

            # Column 1: Original (Scrollable)
            if display_original:
                 # We use setCellWidget for scrollable content
                 # But first set a dummy item for sorting if needed (optional)
                 table.setItem(row, 1, QTableWidgetItem("")) 
                 scroll_widget = self.ScrollableItemWidget(display_original, max_height=120)
                 table.setCellWidget(row, 1, scroll_widget)
            else:
                 table.setItem(row, 1, QTableWidgetItem(""))

            translated_text = entry.get('translated_text', '')
            model_label = entry.get('ai_model')
            if model_label:
                display_translated = f"{translated_text}\n(Model: {model_label})" if translated_text else f"(Model: {model_label})"
            else:
                display_translated = translated_text
            
            # Column 2: Translated (Scrollable)
            if display_translated:
                 table.setItem(row, 2, QTableWidgetItem(""))
                 scroll_widget = self.ScrollableItemWidget(display_translated, max_height=120)
                 # Apply staged style if needed
                 if entry.get('staged'):
                     scroll_widget.setStyleSheet(
                         f"QScrollArea {{ background: {theme.COLORS['card_alt']}; border: 1px solid {theme.COLORS['accent']}; color: {theme.COLORS['text']}; }}"
                         f"QScrollBar:vertical {{ background: {theme.COLORS['panel']}; width: 6px; }}"
                         f"QScrollBar::handle:vertical {{ background: {theme.COLORS['border']}; border-radius: 3px; }}"
                     )
                 table.setCellWidget(row, 2, scroll_widget)
            else:
                 table.setItem(row, 2, QTableWidgetItem(""))

            style_text = entry.get('translation_style', '') or ('Manual Input' if is_manual else '')
            style_item = QTableWidgetItem(style_text)
            style_item.setTextAlignment(Qt.AlignTop | Qt.AlignLeft)
            table.setItem(row, 3, style_item)

            # --- Kolom Actions ---
            action_widget = QWidget(table)
            action_widget.setStyleSheet("background: transparent;")
            action_layout = QGridLayout(action_widget)
            action_layout.setContentsMargins(2, 2, 2, 2)
            action_layout.setSpacing(4)

            # Tombol kecil biar muat
            def style_button(btn: QPushButton):
                btn.setFixedHeight(24)
                btn.setStyleSheet("""
                    QPushButton {
                        font-size: 11px;
                        padding: 2px 6px;
                    }
                """)
                return btn

            # Baris 1
            if source == 'history':
                to_scene_btn = style_button(QPushButton("To Scene", action_widget))
                to_scene_btn.clicked.connect(lambda _, hid=history_id: self.prompt_send_to_scene(hid))
                action_layout.addWidget(to_scene_btn, 0, 0)
                
                edit_button = style_button(QPushButton("Edit", action_widget))
                edit_button.clicked.connect(partial(self.open_result_editor, history_id, source))
                action_layout.addWidget(edit_button, 0, 1)
            else:
                edit_button = style_button(QPushButton("Edit", action_widget))
                edit_button.clicked.connect(partial(self.open_result_editor, history_id, source))
                action_layout.addWidget(edit_button, 0, 0)

            confirm_button = style_button(QPushButton("Confirm", action_widget))
            confirm_button.clicked.connect(partial(self.confirm_result_entry, history_id, source))
            action_layout.addWidget(confirm_button, 0, 1)

            # Delete
            delete_button = style_button(QPushButton("Delete", action_widget))
            delete_button.clicked.connect(partial(self.remove_result_entry, source, history_id))
            action_layout.addWidget(delete_button, 1, 0, 1, 2)

            table.setCellWidget(row, 4, action_widget)

        table.blockSignals(False)
        table.resizeRowsToContents()

    def _configure_result_table_behavior(self, table, source):
        reorderable = source in ('proofreader', 'quality')
        if reorderable:
            table.setSelectionMode(QAbstractItemView.SingleSelection)
            table.setSelectionBehavior(QAbstractItemView.SelectRows)
            table.setDragEnabled(True)
            table.setAcceptDrops(True)
            table.viewport().setAcceptDrops(True)
            table.setDropIndicatorShown(True)
            table.setDragDropMode(QAbstractItemView.InternalMove)
            table.setDefaultDropAction(Qt.MoveAction)
            table.setDragDropOverwriteMode(False)
            if not table.property('rows_moved_handler_connected'):
                model = table.model()
                if model is not None:
                    try:
                        model.rowsMoved.connect(partial(self._handle_table_rows_moved, source, table))
                        table.setProperty('rows_moved_handler_connected', True)
                    except Exception:
                        pass
        else:
            table.setSelectionMode(QAbstractItemView.NoSelection)
            table.setSelectionBehavior(QAbstractItemView.SelectItems)
            table.setDragEnabled(False)
            table.setAcceptDrops(False)
            table.viewport().setAcceptDrops(False)
            table.setDropIndicatorShown(False)
            table.setDragDropMode(QAbstractItemView.NoDragDrop)
            table.setDefaultDropAction(Qt.IgnoreAction)

    def _handle_table_rows_moved(self, source, table, parent, start, end, dest_parent, dest_row):
        if source not in ('proofreader', 'quality'):
            return
        dataset = self.proofreader_entries if source == 'proofreader' else self.quality_entries
        if not dataset:
            return

        start = max(0, start)
        end = min(len(dataset) - 1, end)
        if start > end:
            return

        segment = dataset[start:end + 1]
        del dataset[start:end + 1]

        if dest_row > start:
            dest_row -= len(segment)
        dest_row = max(0, min(dest_row, len(dataset)))

        for offset, item in enumerate(segment):
            dataset.insert(dest_row + offset, item)

        self.refresh_history_views()

    def open_result_editor(self, history_id, source):
        entry = self._get_entry_by_source(source, history_id)
        if not entry:
            self.show_banner("result-entry-missing", "Entry missing", "Unable to find this entry. It may have been removed.", kind="warning")
            return

        styles = self.get_translation_styles()
        allow_original = (source == 'history')
        allow_style = (source == 'history')
        dialog = HistoryEditDialog(entry, styles, allow_original=allow_original, allow_style=allow_style, parent=self)
        if dialog.exec_() == QDialog.Accepted:
            updated = dialog.get_result()
            entry['translated_text'] = updated.get('translated_text', entry.get('translated_text', ''))
            entry['timestamp'] = time.time()
            if source == 'history':
                entry['original_text'] = updated.get('original_text', entry.get('original_text', ''))
                entry['translation_style'] = updated.get('translation_style', entry.get('translation_style', ''))
            self.refresh_history_views()

    def confirm_result_entry(self, history_id, source, *, quiet=False):
        entry = self._get_entry_by_source(source, history_id)
        if not entry:
            if not quiet:
                self.show_banner("result-entry-missing", "Entry missing", "Unable to find this entry. It may have been removed.", kind="warning")
            return False

        ai_model_label = entry.get('ai_model')

        if source == 'history':
            success = self.apply_history_update(
                history_id,
                translated_text=entry.get('translated_text'),
                original_text=entry.get('original_text'),
                translation_style=entry.get('translation_style'),
                ai_model=ai_model_label
            )
        else:
            success = self.apply_history_update(
                history_id,
                translated_text=entry.get('translated_text'),
                ai_model=ai_model_label
            )

        if success:
            if source == 'proofreader':
                self.proofreader_entries = [e for e in self.proofreader_entries if (e.get('history_id') or e.get('id')) != history_id]
            elif source == 'quality':
                self.quality_entries = [e for e in self.quality_entries if (e.get('history_id') or e.get('id')) != history_id]
            self.refresh_history_views()
            if not quiet:
                self.statusBar().showMessage("Updated text applied.", 2500)
            return True
        else:
            if not quiet:
                self.show_banner("result-apply-failed", "Apply failed", "The original bubble could not be located.", kind="warning")
            return False

    def confirm_all_result_entries(self, source):
        source_key = (source or '').lower()
        if source_key not in ('proofreader', 'quality'):
            return

        dataset = self.proofreader_entries if source_key == 'proofreader' else self.quality_entries
        if not dataset:
            self.show_toast("No entries", "Tidak ada entry yang siap dikonfirmasi.", kind="info")
            return

        failures = []
        history_ids = [(entry.get('history_id') or entry.get('id')) for entry in list(dataset)]
        for history_id in history_ids:
            if not history_id:
                continue
            if not self.confirm_result_entry(history_id, source_key, quiet=True):
                failures.append(history_id)

        if failures:
            self.show_banner("confirm-all-failed", "Sebagian gagal", f"{len(failures)} entry gagal diterapkan. Periksa kembali data yang bermasalah.", kind="warning")
        else:
            self.show_toast("Confirmed", "Semua entry berhasil dikonfirmasi.", kind="success")

    def prompt_send_to_scene(self, history_id):
        if not self.scenes:
             # Offer to create one
             resp = QMessageBox.question(self, "No Scenes", "No scenes exist. Create a new scene?", QMessageBox.Yes | QMessageBox.No)
             if resp == QMessageBox.Yes:
                  self.prompt_create_scene()
                  if not self.scenes: return # Cancelled or failed
             else:
                  return

        entry = self.get_history_entry(history_id)
        if not entry: return

        # Dialog to choose scene
        scenes_list = self.scene_order
        item, ok = QInputDialog.getItem(self, "Add to Scene", "Select Scene:", scenes_list, 0, False)
        if ok and item:
             self.add_entry_to_scene(item, entry)
             self.statusBar().showMessage(f"Added to scene '{item}'.", 3000)

    def create_scene(self, name):
        if not name or not isinstance(name, str):
            return False
        name = name.strip()
        if not name:
            return False
        if name in self.scenes:
            return False
        self.scenes[name] = []
        self.scene_order.append(name)
        self.current_scene_name = name
        self.refresh_history_views()
        return True

    def delete_scene(self, name):
        if name not in self.scenes:
            return False
        if name == "Deleted History": # Protect this special scene
            self.show_banner("scene-delete-protected", "Cannot delete", "The 'Deleted History' scene cannot be deleted.", kind="warning")
            return False

        del self.scenes[name]
        if name in self.scene_order:
            self.scene_order.remove(name)
        
        if self.current_scene_name == name:
            self.current_scene_name = self.scene_order[0] if self.scene_order else None
        
        self.refresh_history_views()
        return True

    def add_entry_to_scene(self, scene_name, entry):
        if scene_name not in self.scenes:
            return False
        
        # Clone entry
        new_entry = copy.deepcopy(entry)
        # Ensure it has an ID
        if not new_entry.get('id'):
            new_entry['id'] = self.generate_history_id()
        
        # Avoid duplicates in the scene (based on ID)
        existing_ids = {e.get('id') for e in self.scenes[scene_name]}
        if new_entry.get('id') in existing_ids:
             # Logic choice: update existing or skip? Let's append duplicate if user wants, 
             # but to be safe maybe we should just allow it or warn?
             # For now, let's just append. User can reorder/delete.
             pass

        self.scenes[scene_name].insert(0, new_entry)
        self.refresh_history_views()
        return True

    def get_scene_entries(self, scene_name):
        return self.scenes.get(scene_name, [])

    def _process_single_review_request(self, history_id, mode):
        mode = (mode or '').lower()
        entry = self.get_history_entry(history_id)
        if not entry:
            self.show_banner("history-entry-missing", "Entry missing", "Unable to find this history entry. It may have been removed.", kind="warning")
            return

        provider, model_name = self.get_selected_model_name()
        if not model_name:
            self.show_banner("review-no-model", "AI model missing", "Select an AI model before sending entries for review.", kind="warning")
            return

        provider_lower = (provider or '').lower()
        if provider_lower == 'gemini' and (not GEMINI_API_KEY or "your_gemini_key_here" in GEMINI_API_KEY):
            self.show_banner("review-gemini-not-configured", "Gemini not configured", "Add a valid Gemini API key before using this feature.", kind="warning")
            return
        if provider_lower == 'openai' and not getattr(self, 'is_openai_available', False):
            self.show_banner("review-openai-not-configured", "OpenAI not configured", "Add a valid OpenAI API key before using this feature.", kind="warning")
            return

        prompt = self._build_review_prompt([entry], mode)
        if not prompt.strip():
            self.show_toast("No data", "There is no translation data to review for this entry.", kind="info")
            return

        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            if not self.check_and_increment_usage(provider, model_name):
                self.show_banner("api-usage-limit", "API limit reached", "Rate limit reached for the selected model. Please wait a moment and try again.", kind="warning")
                return

            temperature = 0.35 if mode == 'proofreader' else 0.3
            response_text = self._invoke_ai_review(provider, model_name, prompt, temperature=temperature)
        finally:
            QApplication.restoreOverrideCursor()

        if not response_text:
            self.show_banner("review-failed-empty", "Review failed", "No response from AI.", kind="error")
            return

        normalized = response_text.strip()
        if normalized.startswith('[') and any(token in normalized.upper() for token in ("ERROR", "NOT CONFIGURED", "FAILED")):
            self.show_banner("review-failed-response", "Review failed", normalized, kind="error")
            return

        # Prefer structured list responses (JSON array or one-per-line) so we don't rely on visible IDs.
        list_results = self._parse_ai_list_response(normalized, expected_count=1)
        if list_results:
            improved_text = list_results[0]
        else:
            suggestions = self._parse_review_response(normalized)
            improved_text = suggestions.get(history_id) or suggestions.get(entry.get('id')) or normalized
        improved_text = improved_text.strip()
        if not improved_text:
            self.show_toast("No suggestions", "The review did not return any updates.", kind="info")
            return

        record = {
            'history_id': history_id,
            'id': history_id,
            'original_text': entry.get('original_text', ''),
            'translated_text': improved_text,
            'translation_style': entry.get('translation_style', ''),
            'timestamp': time.time(),
        }

        if mode == 'proofreader':
            existing = self.get_proofreader_entry(history_id)
            if existing:
                existing.update(record)
            else:
                self.proofreader_entries.append(record)
            target_tab = getattr(self, 'proofreader_tab_widget', None)
            tab_label = "Proofreader"
        else:
            existing = self.get_quality_entry(history_id)
            if existing:
                existing.update(record)
            else:
                self.quality_entries.append(record)
            target_tab = getattr(self, 'quality_tab_widget', None)
            tab_label = "Quality Checker"

        self.refresh_history_views()
        if target_tab is not None and hasattr(self, 'tabs'):
            self.tabs.setCurrentWidget(target_tab)
        self.statusBar().showMessage(f"{tab_label} processed entry {history_id}.", 4000)

    def _get_entry_by_source(self, source, history_id):
        if source == 'history':
            return self.get_history_entry(history_id)
        if source == 'proofreader':
            return self.get_proofreader_entry(history_id)
        if source == 'quality':
            return self.get_quality_entry(history_id)
        return None

    def remove_result_entry(self, source, history_id):
        """Remove a staged/result entry from proofreader or quality list."""
        if source == 'proofreader':
            self.proofreader_entries = [e for e in self.proofreader_entries if (e.get('history_id') or e.get('id')) != history_id]
        elif source == 'quality':
            self.quality_entries = [e for e in self.quality_entries if (e.get('history_id') or e.get('id')) != history_id]
        elif source == 'history':
            # Remove from history list
            self.history_entries = [e for e in self.history_entries if (e.get('history_id') or e.get('id')) != history_id]
            # Also remove from global lookup if exists
            if history_id in self.history_lookup:
                del self.history_lookup[history_id]
            # Note: We do NOT remove from all_typeset_data here automatically, as history might be just a log.
            # But if the user wants it gone, we should probably remove it. 
            # However, safe approach is just removing from history view.
        elif source == 'scene':
            if self.current_scene_name:
                scene_list = self.scenes.get(self.current_scene_name, [])
                self.scenes[self.current_scene_name] = [e for e in scene_list if (e.get('history_id') or e.get('id')) != history_id]
        else:
            return
        self.refresh_history_views()

    def move_result_entry(self, source, history_id, delta):
        """Move an entry up or down within proofreader/quality lists by delta (-1 or +1)."""
        if source == 'proofreader':
            lst = self.proofreader_entries
        elif source == 'quality':
            lst = self.quality_entries
        else:
            return
        idx = next((i for i, e in enumerate(lst) if (e.get('history_id') or e.get('id')) == history_id), None)
        if idx is None:
            return
        new_idx = idx + delta
        if new_idx < 0 or new_idx >= len(lst):
            return
        lst[idx], lst[new_idx] = lst[new_idx], lst[idx]
        self.refresh_history_views()

    def _show_result_modal(self, source, title):
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        dialog.resize(720, 480)
        modal_layout = QVBoxLayout(dialog)
        table = self._create_result_table()
        table.setProperty('result_limit', None)
        modal_layout.addWidget(table)

        if source == 'history':
            # Filter history by current image
            source_entries = self.history_entries
            if self.current_image_path:
                source_entries = [e for e in source_entries if e.get('image_key') == self.current_image_path]
            entries = self._get_recent_entries(source_entries, limit=None)
        elif source == 'proofreader':
            entries = list(self.proofreader_entries)
        else:
            entries = list(self.quality_entries)

        self.populate_result_table(table, entries, source)

        close_box = QDialogButtonBox(QDialogButtonBox.Close)
        close_box.rejected.connect(dialog.reject)
        modal_layout.addWidget(close_box)
        dialog.exec_()

    def show_proofreader_modal(self):
        self._show_result_modal('proofreader', 'Proofreader Results (All Entries)')

    def show_quality_modal(self):
        self._show_result_modal('quality', 'Quality Checker Results (All Entries)')



    def _create_combo_box(self, parent_layout, label_text, items, row, col, row_span=1, col_span=2, default=None):
        label = QLabel(label_text); parent_layout.addWidget(label, row, col)
        combo = QComboBox(); combo.addItems(items)
        if default: combo.setCurrentText(default)
        parent_layout.addWidget(combo, row, col + 1, row_span, col_span -1)
        return combo

    def _create_spin_box(self, parent_layout, label_text, min_val, max_val, default_val, row, col):
        label = QLabel(label_text); parent_layout.addWidget(label, row, col)
        spin_box = QSpinBox(); spin_box.setRange(min_val, max_val); spin_box.setValue(default_val)
        parent_layout.addWidget(spin_box, row, col + 1)
        return spin_box

    def _system_prefers_dark_theme(self):
        try:
            app = QApplication.instance()
            palette = app.palette() if app is not None else QApplication.palette()
            return palette.color(QPalette.Window).lightness() < 128
        except Exception:
            return True

    def _refresh_theme_dependent_styles(self):
        clear_icon_cache()
        for attr_name, qss_factory in (
            ('toggle_left_btn', toggle_button_qss),
            ('toggle_right_btn', toggle_button_qss),
            ('compare_mode_btn', toggle_button_qss),
            ('focus_mode_btn', compact_primary_button_qss),
            ('auto_translate_page_btn', compact_primary_button_qss),
        ):
            widget = getattr(self, attr_name, None)
            if widget is None:
                continue
            try:
                widget.setStyleSheet(qss_factory())
            except Exception:
                pass
        if getattr(self, 'compare_mode_btn', None) is not None:
            self.compare_mode_btn.setIcon(app_icon("eye", theme.COLORS["text"], 14))
        if getattr(self, 'auto_translate_page_btn', None) is not None:
            self.auto_translate_page_btn.setIcon(app_icon("rocket", theme.COLORS["bg"], 15))
        for btn in getattr(self, '_sidebar_buttons', ()):
            icon_name = btn.property("icon_name")
            if icon_name:
                btn.setIcon(app_icon(icon_name, theme.COLORS["muted"], 20, active_color=theme.COLORS["accent"]))
        try:
            self._apply_right_panel_styles()
        except Exception:
            pass
        try:
            self._refresh_workspace_surface_theme()
        except Exception:
            pass
        settings_workspace = getattr(self, 'settings_workspace_widget', None)
        if settings_workspace is not None and hasattr(settings_workspace, 'refresh_theme'):
            try:
                settings_workspace.refresh_theme()
            except Exception:
                pass
        chat_widget = getattr(self, '_chat_widget', None)
        if chat_widget is not None and hasattr(chat_widget, 'refresh_theme'):
            try:
                chat_widget.refresh_theme()
            except Exception:
                pass
        self._refresh_welcome_theme()
        self._apply_pointer_cursor_preference()

    def _apply_pointer_cursor_preference(self):
        appearance_cfg = SETTINGS.get('appearance', {})
        if not isinstance(appearance_cfg, dict):
            appearance_cfg = {}
        enabled = bool(appearance_cfg.get('use_pointer_cursors', True))
        cursor_shape = Qt.PointingHandCursor if enabled else Qt.ArrowCursor
        interactive_types = (
            QPushButton,
            QToolButton,
            QComboBox,
            QCheckBox,
            QRadioButton,
            QListWidget,
        )
        try:
            for widget in self.findChildren(QWidget):
                if isinstance(widget, interactive_types):
                    widget.setCursor(cursor_shape)
        except Exception:
            pass

    def on_next_clicked(self):
        """Called when user clicks Next; navigate to the next image without forcing an auto-save."""
        self.load_next_image()

    def dispatch_mouse_shortcut(self, event_type: str, button: Qt.MouseButton):
        """Dispatch a mouse shortcut if configured. event_type in {'press','release','double'}.
        Returns True if a shortcut matched and was called."""
        try:
            key = ((event_type or '').lower(), button)
            cb = self._mouse_shortcuts.get(key)
            if cb:
                try:
                    result = cb()
                except TypeError:
                    try:
                        result = cb()
                    except Exception:
                        result = None
                return True if result is None else bool(result)
        except Exception:
            pass
        return False

    def _build_shortcut_map(self):
        merged = {}
        user_map = SETTINGS.get('shortcuts', {}) or {}
        for key, default in DEFAULT_SHORTCUTS.items():
            if key in user_map:
                merged[key] = user_map.get(key) or ''
            else:
                merged[key] = default
        for key, value in user_map.items():
            if key not in merged:
                merged[key] = value or ''
        return merged

    def _apply_action_shortcut(self, action: QAction, sequence: str):
        if action is None or not hasattr(action, 'setShortcut'):
            return
        try:
            action.setShortcut(QKeySequence(sequence) if sequence else QKeySequence())
        except Exception:
            try:
                action.setShortcut(QKeySequence())
            except Exception:
                pass

    # [BARU] Mengubah mode seleksi via shortcut keyboard
    def set_selection_mode_by_index(self, index):
        """Mengatur mode seleksi berdasarkan indeks dari shortcut."""
        if 0 <= index < self.selection_mode_combo.count():
            self.selection_mode_combo.setCurrentIndex(index)
            mode_text = self.selection_mode_combo.currentText()
            self.statusBar().showMessage(f"Mode Seleksi: {mode_text}", 2000)

    def on_max_workers_changed(self, value):
        self.MAX_WORKERS = value
        self.statusBar().showMessage(f"Max workers set to {value}", 2000)

    def on_spawn_threshold_changed(self, value):
        self.WORKER_SPAWN_THRESHOLD = value
        self.statusBar().showMessage(f"Worker spawn threshold set to {value}", 2000)

    def populate_ocr_languages(self):
        """Mengisi daftar bahasa dari semua engine yang tersedia."""
        self.OCR_LANGS.clear()

        plugins_cfg = SETTINGS.get('ocr_plugins', {})
        from src.core.config import is_manga_ocr_installed
        manga_ocr_present = is_manga_ocr_installed()

        # Manga-OCR (Selalu tawarkan Japanese (Manga-OCR) agar user bisa pakai/instal offline)
        self.OCR_LANGS['Japanese (Manga-OCR)'] = {'code': 'ja', 'engine': 'Manga-OCR'}

        # DocTR
        if self.is_doctr_available and plugins_cfg.get('DocTR', False):
            doctr_langs = {'English': 'en', 'French': 'fr', 'German': 'de', 'Dutch': 'nl', 'Spanish': 'es', 'Italian': 'it'}
            for name, code in doctr_langs.items():
                self.OCR_LANGS[f'{name} (DocTR)'] = {'code': code, 'engine': 'DocTR'}
        
        # RapidOCR
        if self.is_rapidocr_available and plugins_cfg.get('RapidOCR', False):
            rapid_langs = {'Chinese Simplified': 'ch_sim', 'Russian': 'ru'}
            for name, code in rapid_langs.items():
                self.OCR_LANGS[f'{name} (RapidOCR)'] = {'code': code, 'engine': 'RapidOCR'}

        # PaddleOCR
        if self.is_paddle_available and plugins_cfg.get('PaddleOCR', True):
            paddle_langs = {'English': 'en', 'Chinese Simplified': 'ch', 'German': 'german', 'French': 'french', 'Japanese': 'japan', 'Korean': 'korean', 'Russian': 'ru'}
            for name, code in paddle_langs.items():
                key = f'{name} (PaddleOCR)'
                # If Manga-OCR is available, prefer it for Japanese (it handles manga text far better)
                if name == 'Japanese' and manga_ocr_present:
                    # skip adding PaddleOCR's Japanese entry to avoid selecting a poorer OCR for manga
                    continue
                if key not in self.OCR_LANGS: # Hindari duplikat jika sudah ada dari engine lain
                    self.OCR_LANGS[key] = {'code': code, 'engine': 'PaddleOCR'}
        
        # EasyOCR
        easyocr_module = get_easyocr_module() if plugins_cfg.get('EasyOCR', True) else None
        self.is_easyocr_available = easyocr_module is not None
        if easyocr_module is not None:
            easyocr_langs = {'Afrikaans': 'af', 'Arabic': 'ar', 'Azerbaijani': 'az', 'Belarusian': 'be', 'Bulgarian': 'bg', 'Bengali': 'bn', 'Bosnian': 'bs', 'Czech': 'cs', 'Chinese (Simplified)': 'ch_sim', 'Chinese (Traditional)': 'ch_tra', 'German': 'de', 'English': 'en', 'Spanish': 'es', 'Estonian': 'et', 'French': 'fr', 'Hindi': 'hi', 'Croatian': 'hr', 'Hungarian': 'hu', 'Indonesian': 'id', 'Italian': 'it', 'Japanese': 'ja', 'Korean': 'ko', 'Lithuanian': 'lt', 'Latvian': 'lv', 'Malay': 'ms', 'Dutch': 'nl', 'Polish': 'pl', 'Portuguese': 'pt', 'Romanian': 'ro', 'Russian': 'ru', 'Slovak': 'sk', 'Slovenian': 'sl', 'Albanian': 'sq', 'Swedish': 'sv', 'Thai': 'th', 'Turkish': 'tr', 'Ukrainian': 'uk', 'Urdu': 'ur', 'Uzbek': 'uz', 'Vietnamese': 'vi'}
            for name, code in easyocr_langs.items():
                key = f'{name} (EasyOCR)'
                # Prefer Manga-OCR for Japanese manga text if available
                if name == 'Japanese' and manga_ocr_present:
                    continue
                if key not in self.OCR_LANGS:
                    self.OCR_LANGS[key] = {'code': code, 'engine': 'EasyOCR'}
        elif plugins_cfg.get('EasyOCR', True):
            pass

        # Tesseract
        if IS_TESSERACT_AVAILABLE:
            try:
                writable_path = get_writable_tessdata_path()
                config_str = '--oem 1'
                if writable_path and os.path.exists(writable_path):
                    config_str += f' --tessdata-dir "{writable_path}"'
                langs = [lang for lang in pytesseract.get_languages(config=config_str) if len(lang) == 3 and lang != 'osd']
                tess_langs = {lang.capitalize(): lang for lang in sorted(langs)}
                for name, code in tess_langs.items():
                    key = f'{name} (Tesseract)'
                    # If Manga-OCR exists, avoid offering Tesseract as the Japanese default
                    if name.lower().startswith('jap') and manga_ocr_present:
                        continue
                    if key not in self.OCR_LANGS:
                        self.OCR_LANGS[key] = {'code': code, 'engine': 'Tesseract'}
            except Exception as e:
                print(f"Could not get Tesseract languages: {e}")
                tess_fallback = {'English (Tesseract)': {'code': 'eng', 'engine': 'Tesseract'}, 'Japanese (Tesseract)': {'code': 'jpn', 'engine': 'Tesseract'}}
                for k,v in tess_fallback.items():
                    if k not in self.OCR_LANGS: self.OCR_LANGS[k] = v
        
        # AI OCR (GPT-based via AI Translate)
        self.OCR_LANGS['AI OCR (GPT-based via AI Translate)'] = {
            'code': 'auto',
            'engine': 'MOFRL-GPT'
        }

        ocr_combo = getattr(self, 'ocr_lang_combo', None)
        if ocr_combo is None:
            return

        previous_ocr_text = ocr_combo.currentText()
        default_ocr_text = SETTINGS.get('general', {}).get('default_ocr_lang', '')

        # Populate ComboBox (AI OCR models prioritized at top)
        ocr_combo.blockSignals(True)
        ocr_combo.clear()
        ai_entries = self._get_ai_ocr_entries()
        first_ai_display = ai_entries[0]['display'] if ai_entries else ''
        for ai_entry in ai_entries:
            self.OCR_LANGS[ai_entry['display']] = ai_entry['data']
            ocr_combo.addItem(ai_entry['display'], ai_entry['data'])

        ai_displays = {entry['display'] for entry in ai_entries}
        for display_name, data in sorted(self.OCR_LANGS.items()):
            if display_name not in ai_displays:
                ocr_combo.addItem(display_name, data)
        ocr_combo.blockSignals(False)

        target_texts = [previous_ocr_text, first_ai_display if SETTINGS.get('force_ai_ocr', True) else default_ocr_text, default_ocr_text, "Japanese (Manga-OCR)"]
        for target_text in target_texts:
            if not target_text:
                continue
            target_index = ocr_combo.findText(target_text)
            if target_index != -1:
                ocr_combo.setCurrentIndex(target_index)
                break

        self.on_ocr_lang_changed(ocr_combo.currentIndex())

    def initialize_core_engines(self):
        """Initializes engines that don't depend on user input, like Manga-OCR and language list."""
        self._is_initializing_core_engines = True
        QApplication.setOverrideCursor(Qt.WaitCursor)
        self.statusBar().showMessage("Initializing core engines...")

        try:
            self._set_startup_status(StartupText.STATUS_SYNCING_TESSDATA)
            from src.ui.dialogs import sync_tessdata_files
            sync_tessdata_files()
        except Exception as e:
            print(f"Error syncing tessdata at startup: {e}")

        self._set_startup_status(StartupText.STATUS_LOADING_MODELS)
        self.populate_ocr_languages()
        self.populate_ai_models() # [BARU]
        
        # Semua engine OCR (termasuk Manga-OCR) diinisialisasi on-demand oleh populate_ocr_languages -> on_ocr_lang_changed
        # hanya apabila benar-benar dipilih sebagai default OCR engine.
        
        QApplication.restoreOverrideCursor()
        self.statusBar().showMessage("Ready", 3000)
        self._is_initializing_core_engines = False

    def populate_ai_models(self):
        """Mengisi daftar model AI yang tersedia dari semua provider."""
        previous_text = self.ai_model_combo.currentText() if getattr(self, 'ai_model_combo', None) else ''
        previous_data = self.ai_model_combo.currentData(Qt.UserRole) if getattr(self, 'ai_model_combo', None) else None
        default_text = SETTINGS.get('general', {}).get('default_ai_model', '')
        self._load_openrouter_models()
        self.ai_model_combo.blockSignals(True)
        self.ai_model_combo.clear()
        for provider, models in self.AI_PROVIDERS.items():
            for model_key, model_info in models.items():
                if not model_info.get('active', True):
                    continue
                display_text = f"[{provider}] {model_info.get('display', model_key)}"
                index = self.ai_model_combo.count()
                self.ai_model_combo.addItem(display_text)
                self.ai_model_combo.setItemData(index, (provider, model_key), Qt.UserRole)
                self.ai_model_combo.setItemData(index, model_info, Qt.UserRole + 1)
                description = model_info.get('description')
                if description:
                    self.ai_model_combo.setItemData(index, description, Qt.ToolTipRole)
        self.ai_model_combo.blockSignals(False)
        target_index = -1
        if previous_data is not None:
            for idx in range(self.ai_model_combo.count()):
                if self.ai_model_combo.itemData(idx, Qt.UserRole) == previous_data:
                    target_index = idx
                    break
        if target_index < 0 and previous_text:
            target_index = self.ai_model_combo.findText(previous_text)
        if target_index < 0 and default_text:
            target_index = self.ai_model_combo.findText(default_text)
        if target_index < 0:
            # Jangan default ke provider yang API key-nya belum dikonfigurasi
            # (mis. Gemini di urutan pertama) — pilih model pertama dari provider
            # yang benar-benar punya API key.
            for idx in range(self.ai_model_combo.count()):
                data = self.ai_model_combo.itemData(idx, Qt.UserRole)
                if isinstance(data, tuple) and self._provider_has_api_key(data[0]):
                    target_index = idx
                    break
        if target_index < 0 and self.ai_model_combo.count() > 0:
            target_index = 0
        if target_index >= 0:
            self.ai_model_combo.setCurrentIndex(target_index)
        # Also refresh the chatbot model list so OpenRouter models appear there
        try:
            if getattr(self, '_chat_widget', None) is not None:
                self._chat_widget.refresh_models()
        except Exception:
            pass

    def fetch_openrouter_pricing_async(self):
        """Mengambil data harga model OpenRouter secara dinamis dari API models resmi OpenRouter."""
        import threading
        
        # Set default/fallback pricing untuk model populer (seperti deepseek-v4-flash atau deepseek-chat)
        # sebelum data API models termuat
        self.openrouter_pricing_db = {
            'deepseek/deepseek-chat': {
                'display': 'DeepSeek Chat (V3)',
                'pricing': {'input': 0.00000014, 'output': 0.00000028}
            },
            'deepseek/deepseek-v4-flash': {
                'display': 'DeepSeek V4 Flash',
                'pricing': {'input': 0.00000007, 'output': 0.00000021}
            },
            'deepseek/deepseek-r1': {
                'display': 'DeepSeek R1',
                'pricing': {'input': 0.00000055, 'output': 0.00000219}
            }
        }
        
        def worker():
            try:
                import requests
                # Panggil API list models OpenRouter (gratis, public endpoint)
                response = requests.get("https://openrouter.ai/api/v1/models", timeout=12)
                if response.status_code == 200:
                    data = response.json().get('data', [])
                    for model in data:
                        model_id = model.get('id')
                        name = model.get('name')
                        pricing = model.get('pricing', {})
                        try:
                            input_price = float(pricing.get('prompt', 0.0))
                            output_price = float(pricing.get('completion', 0.0))
                        except (ValueError, TypeError):
                            input_price = 0.0
                            output_price = 0.0
                        
                        self.openrouter_pricing_db[model_id] = {
                            'display': name,
                            'pricing': {
                                'input': input_price,
                                'output': output_price
                            }
                    }
                    # Pemicu reload list model agar harga langsung ter-apply
                    self._load_openrouter_models()
                    self._apply_ai_model_overrides_from_settings()
            except Exception as e:
                print(f"Gagal memuat harga OpenRouter dari API: {e}")
                
        thread = threading.Thread(target=worker, daemon=True)
        thread.start()

    def initialize_ocr_engine(self, lang_data):
        """Inisialisasi engine OCR yang dibutuhkan secara on-demand."""
        engine = lang_data['engine']
        lang_code = lang_data['code']
        
        # Gunakan setting dari checkbox jika tersedia
        gpu_cb = getattr(self, 'use_gpu_checkbox', None)
        use_gpu = (gpu_cb.isChecked() if gpu_cb else True) and self.is_gpu_available

        QApplication.setOverrideCursor(Qt.WaitCursor)
        self.statusBar().showMessage(f"Initializing {engine} for '{lang_code}'...")
        QApplication.processEvents()
        
        try:
            if engine == 'Manga-OCR':
                from src.core.config import check_manga_ocr, is_manga_ocr_installed
                if not check_manga_ocr():
                    if not getattr(self, '_is_initializing_core_engines', False):
                        if is_manga_ocr_installed():
                            # Package is on disk but PyTorch DLL failed to load.
                            # This usually means torch was installed with CUDA support
                            # but the required CUDA DLLs are missing on this machine.
                            # Offer to reinstall using the CPU-only wheel.
                            from src.core.config import get_manga_ocr_import_error
                            err_detail = get_manga_ocr_import_error() or "Unknown error"
                            msg = QMessageBox(self)
                            msg.setWindowTitle("Manga-OCR Load Failed")
                            msg.setIcon(QMessageBox.Warning)
                            msg.setText(
                                "Manga-OCR is installed but PyTorch failed to load its DLLs.\n"
                                "This usually means the installed PyTorch requires CUDA, "
                                "but CUDA is not available on this machine.\n\n"
                                f"Error: {err_detail[:200]}"
                            )
                            msg.setInformativeText(
                                "Would you like to reinstall Manga-OCR with CPU-only PyTorch? "
                                "(Recommended for most users)"
                            )
                            btn_reinstall = msg.addButton("Reinstall (CPU-only)", QMessageBox.AcceptRole)
                            msg.addButton("Cancel", QMessageBox.RejectRole)
                            msg.exec_()
                            if msg.clickedButton() == btn_reinstall:
                                self.run_manga_ocr_installer(cpu_only=True)
                        else:
                            reply = QMessageBox.question(
                                self,
                                "Manga-OCR Not Installed",
                                "Manga-OCR (offline/local engine) is not installed.\n"
                                "Would you like to auto-install it now in the background?",
                                QMessageBox.Yes | QMessageBox.No
                            )
                            if reply == QMessageBox.Yes:
                                self.run_manga_ocr_installer()
                    return
                else:
                    if self.manga_ocr_reader is None:
                        from manga_ocr import MangaOcr as MO
                        self.manga_ocr_reader = MO()

            elif engine == 'EasyOCR' and (self.easyocr_reader is None or self.easyocr_lang != lang_code):
                easyocr_module = get_easyocr_module()
                if easyocr_module is None:
                    raise RuntimeError(
                        "EasyOCR cannot be loaded. Torch may be installed but its DLLs failed to initialize.\n"
                        f"Details: {easyocr_error_message()}"
                    )
                # EasyOCR expects a list of languages; include English as fallback
                lang_list = sorted(list({l for l in ('en', lang_code) if l}))
                self.easyocr_reader = easyocr_module.Reader(lang_list, gpu=use_gpu)
                self.easyocr_lang = lang_code
            
            # Inisialisasi PaddleOCR: try multiple constructor signatures to support different versions
            elif engine == 'PaddleOCR' and (self.paddle_ocr_reader is None or self.paddle_lang != lang_code):
                try:
                    from paddleocr import PaddleOCR

                    use_gpu_flag = bool(use_gpu and self.is_gpu_available)
                    # Prefer use_textline_orientation (newer API). Try multiple signatures to be robust.
                    try:
                        # newest variants
                        self.paddle_ocr_reader = PaddleOCR(lang=lang_code, use_textline_orientation=True, use_gpu=use_gpu_flag)
                        self.paddle_lang = lang_code
                        print(f"PaddleOCR initialized for {lang_code} (use_textline_orientation) on {'GPU' if use_gpu_flag else 'CPU'}")
                    except TypeError as te1:
                        # try deprecated/alternate arg names
                        try:
                            self.paddle_ocr_reader = PaddleOCR(lang=lang_code, use_angle_cls=True)
                            self.paddle_lang = lang_code
                            print(f"PaddleOCR initialized for {lang_code} (use_angle_cls fallback)")
                        except TypeError as te2:
                            # try minimal constructor
                            self.paddle_ocr_reader = PaddleOCR(lang=lang_code)
                            self.paddle_lang = lang_code
                            print(f"PaddleOCR initialized for {lang_code} (minimal constructor)")

                except Exception as e:
                    print(f"Error initializing PaddleOCR: {e}")
                    self.paddle_ocr_reader = None

            elif engine == 'DocTR' and self.doctr_predictor is None:
                from doctr.models import ocr_predictor
                device = torch.device("cuda" if use_gpu else "cpu")
                self.doctr_predictor = ocr_predictor(pretrained=True).to(device)

            elif engine == 'RapidOCR' and (self.rapid_ocr_reader is None or self.rapid_lang != lang_code):
                self.rapid_ocr_reader = RapidOCR()
                self.rapid_lang = lang_code

            self.statusBar().showMessage(f"{engine} initialized.", 3000)
        except Exception as e:
            self.show_banner(f"{engine.lower()}-init-error", f"{engine} error", f"Could not initialize {engine}. Error: {e}", kind="error")
        finally:
            QApplication.restoreOverrideCursor()

    def add_api_cost(self, input_tokens, output_tokens, provider, model_name):
        """
        Hitung biaya API berdasarkan jumlah token input/output.
        Update juga info token real-time & akumulasi.
        """
        self.usage_mutex.lock()
        try:
            provider_models = self.AI_PROVIDERS.setdefault(provider, {})
            model_info = provider_models.get(model_name)
            
            # Jika model tidak ditemukan secara statis, coba cari di OpenRouter dynamic pricing db
            if not model_info and provider == 'OpenRouter':
                pricing_db = getattr(self, 'openrouter_pricing_db', {})
                if model_name in pricing_db:
                    model_info = pricing_db[model_name]
                    # Daftarkan secara dinamis ke provider_models agar bisa direferensikan berikutnya
                    provider_models[model_name] = model_info
            
            if not model_info:
                # Fallback pricing jika model tidak ada di database/statis
                if 'deepseek' in model_name.lower():
                    # default deepseek chat/V3 pricing
                    pricing = {'input': 0.00000014, 'output': 0.00000028}
                elif 'gemini' in model_name.lower():
                    pricing = {'input': 0.000000125, 'output': 0.00000025}
                else:
                    pricing = {'input': 0.0, 'output': 0.0}
            else:
                pricing = model_info.get('pricing', {'input': 0.0, 'output': 0.0})
                
            # Hitung biaya total (USD)
            cost = (input_tokens * pricing['input']) + (output_tokens * pricing['output'])
            self.total_cost += cost

            # ?? Update akumulasi token
            if not hasattr(self, "total_input_tokens"):
                self.total_input_tokens = 0
            if not hasattr(self, "total_output_tokens"):
                self.total_output_tokens = 0
            self.total_input_tokens += input_tokens
            self.total_output_tokens += output_tokens
            self._touch_profile_activity(
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cost_usd=cost,
                requests=1,
            )

            # ?? Update status detail
            self.provider_label.setText(str(provider))
            model_display = model_info.get('display') or model_info.get('name') or model_name
            self.model_label.setText(str(model_display))
            self.input_tokens_label.setText(f"In: {self.total_input_tokens:,} tok")
            self.output_tokens_label.setText(f"Out: {self.total_output_tokens:,} tok")
            self.rate_label_input.setText(f"${pricing['input']:.9f}/in")
            self.rate_label_output.setText(f"${pricing['output']:.9f}/out")

            # Update tampilan cost
            self.update_cost_display()
            # Simpan ke file/log
            self.save_usage_data()
        finally:
            self.usage_mutex.unlock()


    def update_cost_display(self):
        """
        Update tampilan biaya (USD & IDR).
        """
        self.cost_label.setText(f"${self.total_cost:.4f}")
        cost_idr = self.total_cost * self.usd_to_idr_rate
        self.cost_idr_label.setText(f"Rp {cost_idr:,.0f}")

    def fetch_exchange_rate(self):
        if self.exchange_rate_thread and self.exchange_rate_thread.isRunning():
            return

        def fetch_and_finish():
            try:
                url = "https://api.exchangerate-api.com/v4/latest/USD"
                response = requests.get(url, timeout=10)
                response.raise_for_status()
                data = response.json()
                rate = data.get('rates', {}).get('IDR')
                if rate:
                    self.usd_to_idr_rate = float(rate)
            except requests.exceptions.RequestException as e:
                print(f"Failed to fetch exchange rate: {e}. Using default.")
            finally:
                QTimer.singleShot(0, self.update_cost_display)
                if self.exchange_rate_thread: self.exchange_rate_thread.quit()

        self.exchange_rate_thread = QThread()
        self.exchange_rate_worker = QObject()
        self.exchange_rate_worker.moveToThread(self.exchange_rate_thread)
        self.exchange_rate_thread.started.connect(fetch_and_finish)
        self.exchange_rate_thread.finished.connect(self.exchange_rate_thread.deleteLater)
        self.exchange_rate_thread.finished.connect(self.exchange_rate_worker.deleteLater)
        self.exchange_rate_thread.start()

    def on_pipeline_mode_changed(self, state):
        is_enhanced = (state == Qt.Checked)
        ai_only_cb = getattr(self, 'ai_only_translate_checkbox', None)
        ocr_combo = getattr(self, 'ocr_lang_combo', None)
        if is_enhanced and ai_only_cb is not None and ai_only_cb.isChecked():
            ai_only_cb.setChecked(False)

        if ocr_combo is not None:
            ocr_combo.setEnabled(not is_enhanced)
            if is_enhanced:
                ocr_combo.setToolTip("Disabled in Enhanced Pipeline mode (uses Manga-OCR + Tesseract).")
            else:
                ocr_combo.setToolTip("")
        if not is_enhanced and hasattr(self, 'on_translation_mode_changed'):
            self.on_translation_mode_changed()

    def _on_lang_orientation_changed(self, lang_code, value):
        """Instance handler to persist per-language orientation overrides into SETTINGS."""
        try:
            lang_map = SETTINGS.setdefault('lang_orientation', {})
            lang_map[lang_code] = value
            save_settings(SETTINGS)
        except Exception as e:
            print(f"Failed to save lang orientation: {e}")

    def clean_and_join_text(self, raw_text):
        normalized = normalize_manga_ocr_text(raw_text or "")
        return ' '.join(normalized.split())

    def _build_prompt_enhancements(self, settings):
        """Membangun string tambahan untuk prompt AI berdasarkan pengaturan."""
        return core_build_prompt_enhancements(settings, SETTINGS.get('glossary', {}))
    
    def apply_safe_mode(self, text: str) -> str:
        """Applies the Safe Mode filter to the translated text."""
        if not text:
            return text
        # Use re.sub with IGNORECASE flag for case-insensitive replacement
        text = re.sub(r'vagina', 'meong', text, flags=re.IGNORECASE)
        text = re.sub(r'penis', 'burung', text, flags=re.IGNORECASE)
        # Add other words here if needed
        return text

    # Safe image opener with several fallbacks for truncated/corrupt JPEGs
    def safe_open_image(self, file_path):
        """
        Try to open an image robustly:
         1) normal Image.open().convert('RGB')
         2) read raw bytes and open via BytesIO (calls load())
         3) incremental parse via ImageFile.Parser
        Raises original exception if all fail.
        """
        try:
            return Image.open(file_path).convert('RGB')
        except Exception as e1:
            # Try BytesIO
            try:
                with open(file_path, 'rb') as f:
                    data = f.read()
                im = Image.open(io.BytesIO(data))
                im.load()  # force load (may raise)
                return im.convert('RGB')
            except Exception:
                pass

            # Try incremental parser (useful for truncated files)
            try:
                parser = ImageFile.Parser()
                with open(file_path, 'rb') as f:
                    while True:
                        chunk = f.read(16384)
                        if not chunk:
                            break
                        parser.feed(chunk)
                im = parser.close()
                return im.convert('RGB')
            except Exception:
                pass

            # If all fallbacks fail, re-raise first error
            raise e1

    def start_worker(self):
        worker_id = self.next_worker_id
        self.next_worker_id += 1

        thread = QThread()
        worker = QueueProcessorWorker(self, worker_id)

        worker.moveToThread(thread)

        worker.signals.job_complete.connect(self.on_queue_job_complete)
        worker.signals.queue_status.connect(self.update_queue_status)
        worker.signals.error.connect(self.on_worker_error)
        worker.signals.worker_finished.connect(self.on_worker_finished)
        worker.signals.status_update.connect(self.update_status_bar)
        worker.signals.stage.connect(self.on_worker_stage)

        thread.started.connect(worker.run)
        thread.start()

        self.worker_pool[worker_id] = (thread, worker)
        self.update_active_workers_label()

    def update_status_bar(self, message):
        self.statusBar().showMessage(message)

    def on_worker_finished(self, worker_id):
        if worker_id in self.worker_pool:
            thread, worker = self.worker_pool.pop(worker_id)
            thread.quit()
            thread.wait()
            self.update_active_workers_label()

    def get_queue_length(self):
        self.queue_mutex.lock()
        try:
            return len(self.processing_queue)
        finally:
            self.queue_mutex.unlock()

    def add_job_to_queue(self, job):
        self.queue_mutex.lock()
        try:
            self.processing_queue.append(job)
            count = len(self.processing_queue)
        finally:
            self.queue_mutex.unlock()
        self.update_queue_status(count)

    def manage_worker_pool(self):
        queue_size = self.get_queue_length()
        active_workers = len(self.worker_pool)

        if queue_size > 0 and active_workers == 0:
            self.start_worker()
        elif queue_size > (active_workers * self.WORKER_SPAWN_THRESHOLD) and active_workers < self.MAX_WORKERS:
            self.start_worker()

    def get_job_from_queue(self):
        self.queue_mutex.lock()
        try:
            if self.processing_queue:
                return self.processing_queue.pop(0)
            return None
        finally:
            self.queue_mutex.unlock()

    def on_queue_job_complete(self, image_path, new_area, original_text, translated_text):
        self.ui_update_mutex.lock()
        self.ui_update_queue.append((image_path, new_area, original_text, translated_text))
        self.ui_update_mutex.unlock()

        current_key = self.get_current_data_key()
        if image_path == current_key and not self.ui_update_timer.isActive():
            self.ui_update_timer.start(100)  # Coalesce updates within 100ms

    def process_ui_updates(self):
        if self.is_processing_ui_updates:
            return

        self.is_processing_ui_updates = True
        try:
            self.ui_update_mutex.lock()
            if not self.ui_update_queue:
                self.ui_update_mutex.unlock()
                return

            current_key = self.get_current_data_key()
            
            # Convert dictionary payloads to TypesetArea objects safely on GUI thread
            converted_queue = []
            for image_path, area_payload, original_text, translated_text in self.ui_update_queue:
                if isinstance(area_payload, dict):
                    # Use the CURRENT font/color from the panel instead of the one
                    # captured when the job was dispatched.  This ensures that font
                    # changes the user made while the translation was in progress are
                    # reflected in the resulting area.
                    live_settings = area_payload['settings'].copy()
                    
                    if 'auto_font' in live_settings:
                        # Auto-font has chosen a font for this specific area
                        live_settings['font'] = self.font_manager.create_qfont(live_settings['auto_font'], self.typeset_font)
                    else:
                        live_settings['font'] = self._build_current_font()
                    if hasattr(self, 'typeset_color') and isinstance(self.typeset_color, QColor):
                        live_settings['color'] = QColor(self.typeset_color)
                    area = self._create_typeset_area(
                        area_payload['rect'],
                        area_payload['text'],
                        live_settings,
                        polygon=area_payload.get('polygon'),
                        original_text=area_payload.get('original_text', ''),
                    )
                    if area_payload.get('ai_model_label'):
                        if not isinstance(area.review_notes, dict):
                            area.review_notes = {}
                        area.review_notes['ai_model'] = area_payload.get('ai_model_label')
                else:
                    area = area_payload
                converted_queue.append((image_path, area, original_text, translated_text))

            self.ui_update_queue.clear()
            self.ui_update_mutex.unlock()

            relevant_updates = [
                (path, area, original, translated)
                for path, area, original, translated in converted_queue
                if path == current_key
            ]

            updates_by_image = {}
            for image_path, area, original_text, translated_text in converted_queue:
                updates_by_image.setdefault(image_path, []).append((area, original_text, translated_text))

            for image_path, entries in updates_by_image.items():
                image_record = self.all_typeset_data.setdefault(image_path, {'areas': [], 'redo': []})
                if image_path == current_key and self.current_image_path:
                    image_record['areas'] = list(self.typeset_areas)
                new_areas = [area for area, _original, _translated in entries]
                image_record['areas'].extend(new_areas)
                image_record['redo'].clear()

                for area, original_text, translated_text in entries:
                    self.register_history_entry(image_path, area, original_text, translated_text)

            if relevant_updates:
                current_rec = self.all_typeset_data.get(current_key, {'areas': [], 'redo': []})
                self.typeset_areas = list(current_rec.get('areas', []))
                self.redo_stack = list(current_rec.get('redo', []))
                self.redraw_all_typeset_areas()
                newest_area = relevant_updates[-1][1]
                # Use notify=False so the typeset panel is NOT auto-synced to the new
                # area's font.  The user may have already adjusted font size / bold in
                # the panel while the translation was running; we must not overwrite
                # those changes.  The panel stays as-is; if the user clicks the new
                # area themselves the panel will sync then.
                self.set_selected_area(newest_area, notify=False)
                self.update_undo_redo_buttons_state()

            if updates_by_image:
                self.refresh_history_views()

        finally:
            self.is_processing_ui_updates = False
            self.ui_update_mutex.lock()
            needs_another_run = bool(self.ui_update_queue)
            self.ui_update_mutex.unlock()
            if needs_another_run:
                self.ui_update_timer.start(100)

    def get_proofreader_entry(self, history_id):
        for entry in self.proofreader_entries:
            if entry.get('history_id') == history_id:
                return entry
        return None

    def get_quality_entry(self, history_id):
        for entry in self.quality_entries:
            if entry.get('history_id') == history_id:
                return entry
        return None

    def add_custom_style(self, style_text: str):
        style_text = (style_text or '').strip()
        if not style_text:
            return False
        if style_text in self.translation_styles:
            return False
        self.translation_styles.append(style_text)
        # update combo if exists
        try:
            if getattr(self, 'style_combo', None):
                self.style_combo.addItem(style_text)
        except Exception:
            pass
        self.save_translation_styles_to_disk()
        return True

    def remove_selected_style(self):
        try:
            if not getattr(self, 'style_combo', None):
                return False
            sel = self.style_combo.currentText()
            if not sel:
                return False
            # protect the default core styles (first 5)
            if sel in ["Santai (Default)", "Formal (Ke Atasan)", "Akrab (Ke Teman/Pacar)", "Vulgar/Dewasa (Adegan Seks)", "Sesuai Konteks Manga"]:
                return False
            # remove
            if sel in self.translation_styles:
                self.translation_styles.remove(sel)
            index = self.style_combo.currentIndex()
            self.style_combo.removeItem(index)
            self.save_translation_styles_to_disk()
            return True
        except Exception:
            return False

    def update_result_buttons_state(self):
        has_history = bool(self.history_entries)
        if self.run_proofreader_button is not None:
            self.run_proofreader_button.setEnabled(has_history)
        if self.run_quality_button is not None:
            self.run_quality_button.setEnabled(has_history)
        if self.history_view_all_button is not None:
            self.history_view_all_button.setEnabled(has_history)

        has_proof = bool(self.proofreader_entries)
        if self.proofreader_view_all_button is not None:
            self.proofreader_view_all_button.setEnabled(has_proof)
        if getattr(self, 'batch_pf_btn', None) is not None:
            self.batch_pf_btn.setEnabled(has_proof)
        if getattr(self, 'proofreader_confirm_all_button', None) is not None:
            self.proofreader_confirm_all_button.setEnabled(has_proof)
        if self.proofreader_table is not None:
            self.proofreader_table.setVisible(has_proof)
        if self.proofreader_empty_label is not None:
            self.proofreader_empty_label.setVisible(not has_proof)

        has_quality = bool(self.quality_entries)
        if self.quality_view_all_button is not None:
            self.quality_view_all_button.setEnabled(has_quality)
        if getattr(self, 'batch_qc_btn', None) is not None:
            self.batch_qc_btn.setEnabled(has_quality)
        if getattr(self, 'quality_confirm_all_button', None) is not None:
            self.quality_confirm_all_button.setEnabled(has_quality)
        if self.quality_table is not None:
            self.quality_table.setVisible(has_quality)
        if self.quality_empty_label is not None:
            self.quality_empty_label.setVisible(not has_quality)

    def _build_review_prompt(self, entries, mode):
        if not entries:
            return ""

        mode = (mode or '').lower()
        if mode == 'proofreader':
            instruction = (
                "You are an expert bilingual proofreader. Improve grammar, flow, and clarity while keeping the meaning, tone, "
                "and requested style. Preserve honorifics and important nuances. If the current translation is already "
                "excellent, return it unchanged."
            )
        else:
            instruction = (
                "You are an expert quality reviewer. Ensure the translation reads naturally, stays faithful to the original, "
                "and keeps terminology consistent. Adjust wording to sound like native dialogue and respect the requested style. "
                "If no change is needed, return the original translation."
            )

        lines = [
            instruction,
            "IMPORTANT: Return ONLY a JSON array of strings in the same order as the entries. Example: [\"improved1\", \"improved2\"]",
            "Do not include IDs, explanations, numbering, or extra commentary. If JSON is not possible, return one improved translation per line in the same order.",
            "Entries:"
        ]

        for entry in entries:
            # keep history_id internal only; do NOT inject into prompt where the model will echo it back
            history_id = entry.get('history_id') or entry.get('id') or 'UNKNOWN'
            style = entry.get('translation_style') or 'Santai (Default)'
            original = (entry.get('original_text') or '').replace(chr(13), '').replace('\n', '').strip()
            translated = (entry.get('translated_text') or '').replace(chr(13), '').replace('\n', '').strip()
            lines.append(f"Style: {style}")
            lines.append("OCR:")
            lines.append(original)
            lines.append("Current Translation:")
            lines.append(translated)
            lines.append("---")

        return "\n".join(lines)
    def _strip_code_fences(self, text):
        if not text:
            return text
        stripped = text.strip()
        if stripped.startswith("`"):
            stripped = stripped.split("\n", 1)[-1]
        if stripped.endswith("`"):
            stripped = stripped.rsplit("\n", 1)[0]
        return stripped.strip()

    def _parse_review_response(self, response_text):
        cleaned = self._strip_code_fences(response_text)
        suggestions = {}
        for raw_line in cleaned.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            # Accept ID-prefixed lines like 'H00123|text' but also accept any prefix 'KEY|text'
            match = re.match(r"^(.+?)\s*\|\s*(.+)$", line)
            if match:
                key = match.group(1).strip()
                suggestions[key] = match.group(2).strip()
        return suggestions

    def _invoke_ai_review(self, provider, model_name, prompt, temperature=0.35):
        provider = (provider or '').lower()
        prompt = prompt.strip()
        if not prompt:
            return ''

        if provider == 'gemini':
            if not GEMINI_API_KEY or "your_gemini_key_here" in GEMINI_API_KEY:
                return "[GEMINI NOT CONFIGURED]"
            try:
                model = genai.GenerativeModel(model_name)
                response = model.generate_content(
                    prompt,
                    generation_config={
                        "max_output_tokens": 4096,
                        "temperature": temperature
                    },
                    safety_settings=[
                        {"category": "HARM_CATEGORY_SEXUALLY_EXPLICIT", "threshold": "BLOCK_NONE"},
                        {"category": "HARM_CATEGORY_DANGEROUS_CONTENT", "threshold": "BLOCK_NONE"},
                        {"category": "HARM_CATEGORY_HARASSMENT", "threshold": "BLOCK_NONE"},
                        {"category": "HARM_CATEGORY_HATE_SPEECH", "threshold": "BLOCK_NONE"},
                    ]
                )
                text = getattr(response, 'text', '') or ''
                text = text.strip()
                if text:
                    if hasattr(self, "api_cost_signal"):
                        self.api_cost_signal.emit(len(prompt), len(text), 'Gemini', model_name)
                return text or ""
            except Exception as exc:
                return f"[GEMINI ERROR: {exc}]"

        if provider == 'openai':
            if not getattr(self, 'is_openai_available', False):
                return "[OPENAI NOT CONFIGURED]"
            try:
                client = getattr(self, 'openai_client', None) or openai_client
                # Some OpenAI models (e.g. gpt-5-mini / gpt-5-nano) do not accept a custom temperature
                model_lower = (model_name or "").lower()
                supports_temperature = not (
                    model_lower.startswith("gpt-5-mini") or model_lower.startswith("gpt-5-nano")
                )

                req_kwargs = {
                    "model": model_name,
                    "messages": [
                        {
                            "role": "system",
                            "content": (
                                "You are an expert editor for manga translations. Improve the provided translations "
                                "without changing their intended meaning."
                            ),
                        },
                        {"role": "user", "content": prompt},
                    ],
                }
                if supports_temperature:
                    # Only include temperature when the model supports it
                    req_kwargs["temperature"] = float(temperature)

                response = client.chat.completions.create(**req_kwargs)
                output_text = (response.choices[0].message.content or '').strip()
                if hasattr(response, 'usage'):
                    in_tokens = getattr(response.usage, 'prompt_tokens', 0)
                    out_tokens = getattr(response.usage, 'completion_tokens', 0)
                    if hasattr(self, "api_cost_signal"):
                        self.api_cost_signal.emit(in_tokens, out_tokens, 'OpenAI', model_name)
                return output_text
            except Exception as exc:
                return f"[OPENAI ERROR: {exc}]"

        return "[REVIEW PROVIDER NOT SUPPORTED]"

    def update_queue_status(self, count):
        if count > 0:
            self.statusBar().showMessage(f"{count} tasks remaining in queue...")
        else:
            self.statusBar().showMessage("Processing queue is empty.", 3000)
        self.manage_worker_pool()

    def update_active_workers_label(self):
        self.active_workers_label.setText(str(len(self.worker_pool)))

    def on_worker_error(self, error_msg):
        QTimer.singleShot(0, lambda: self.handle_worker_error_ui(error_msg))

    def handle_worker_error_ui(self, error_msg):
        self.show_banner("worker-error", "Processing error", f"An error occurred in a worker thread: {error_msg}", kind="error")
        self.overall_progress_bar.setVisible(False)
        if getattr(self, 'batch_process_button', None) is not None:
            self.batch_process_button.setEnabled(True)

    def update_overall_progress(self, value, text):
        self.overall_progress_bar.setVisible(True)
        self.overall_progress_bar.setValue(value)
        self.overall_progress_bar.setFormat(text)

    def _default_cleanup_value(self, key: str):
        cleanup = SETTINGS.setdefault('cleanup', {})
        if key == 'use_background_box':
            return bool(cleanup.get('use_background_box', True))
        if key == 'use_inpaint':
            return bool(cleanup.get('use_inpaint', True))
        if key == 'constrain_text':
            return bool(cleanup.get('constrain_text', True))
        if key == 'apply_mode':
            return cleanup.get('apply_mode', 'selected')
        return cleanup.get(key)

    def _set_global_cleanup_default(self, key: str, value, *, persist=True):
        cleanup = SETTINGS.setdefault('cleanup', {})
        cleanup[key] = value if key == 'apply_mode' else bool(value)
        if persist:
            save_settings(SETTINGS)
        if key == 'use_background_box' and getattr(self, 'use_box_action', None):
            try:
                self.use_box_action.blockSignals(True)
                self.use_box_action.setChecked(bool(value))
            finally:
                try:
                    self.use_box_action.blockSignals(False)
                except Exception:
                    pass
        if key == 'constrain_text' and getattr(self, 'constrain_text_checkbox', None):
            try:
                self.constrain_text_checkbox.blockSignals(True)
                self.constrain_text_checkbox.setChecked(bool(value))
            finally:
                try:
                    self.constrain_text_checkbox.blockSignals(False)
                except Exception:
                    pass
        if key == 'apply_mode' and getattr(self, 'apply_mode_status_label', None):
            mode_text = 'Mode: Global' if cleanup.get('apply_mode') == 'global' else 'Mode: Selected Area'
            self.apply_mode_status_label.setText(mode_text)
        if key in ('use_background_box', 'use_inpaint', 'apply_mode', 'constrain_text'):
            self._sync_cleanup_controls_from_selection()
        if key == 'constrain_text':
            try:
                self.redraw_all_typeset_areas()
            except Exception:
                pass

    def set_selected_area(self, area, *, notify=True):
        if area is not None and area not in self.typeset_areas:
            area = None
        if self.selected_typeset_area is area:
            if notify:
                self._sync_cleanup_controls_from_selection()
                self._sync_typeset_controls_from_selection()
            if hasattr(self, '_sync_layer_inspector_from_selection'):
                self._sync_layer_inspector_from_selection()
            return

        # Backup settings if we are about to overwrite the panel with a selection
        if getattr(self, 'backup_typeset_settings', None) is None and area is not None and notify:
            self.backup_typeset_settings = self._collect_current_typeset_defaults()

        self.selected_typeset_area = area
        if notify:
            self._sync_cleanup_controls_from_selection()
            self._sync_typeset_controls_from_selection()
        
        # Sync the opacity slider
        if area is not None and hasattr(self, 'layer_opacity_slider'):
            opacity = int(getattr(area, 'opacity', 1.0) * 100)
            self.layer_opacity_slider.blockSignals(True)
            self.layer_opacity_slider.setValue(opacity)
            self.layer_opacity_slider.blockSignals(False)
            self.layer_opacity_label.setText(f"{opacity}%")

        if hasattr(self, '_refresh_layers_list'):
            self._refresh_layers_list()
        label = getattr(self, 'image_label', None)
        if label is not None:
            try:
                label.update()
                if getattr(label, 'transform_mode', False):
                    label._refresh_transform_handles()
            except Exception:
                pass

    def clear_selected_area(self):
        self.set_selected_area(None)

    def _active_cleanup_area(self):
        mode_radio = getattr(self, 'apply_mode_global_radio', None)
        if mode_radio is not None and mode_radio.isChecked():
            return None
        if self.selected_typeset_area and self.selected_typeset_area in self.typeset_areas:
            return self.selected_typeset_area
        return None

    def _apply_cleanup_change(self, key: str, value: bool):
        value = bool(value)
        mode_radio = getattr(self, 'apply_mode_global_radio', None)
        if mode_radio is not None and mode_radio.isChecked():
            self._set_global_cleanup_default(key, value)
            return 'global'

        area = self._active_cleanup_area()
        if area is None:
            self.statusBar().showMessage("Select a typeset area to update local settings.", 2500)
            self._sync_cleanup_controls_from_selection()
            return 'no-area'

        default_value = self._default_cleanup_value(key)
        if key == 'constrain_text':
            area.set_override(key, value)
        elif value == default_value:
            area.clear_override(key)
        else:
            area.set_override(key, value)

        try:
            self.redraw_all_typeset_areas()
        except Exception:
            pass
        label = getattr(self, 'image_label', None)
        if label is not None:
            try:
                label.update()
            except Exception:
                pass
        self._sync_cleanup_controls_from_selection()
        return 'area'

    def _sync_cleanup_controls_from_selection(self):
        checkbox = getattr(self, 'use_background_box_checkbox', None)
        constrain_box = getattr(self, 'constrain_text_checkbox', None)
        inpaint_box = getattr(self, 'inpaint_checkbox', None)
        area = self._active_cleanup_area()

        if area is not None:
            use_box_value = area.get_override('use_background_box', self._default_cleanup_value('use_background_box'))
            use_inpaint_value = area.get_override('use_inpaint', self._default_cleanup_value('use_inpaint'))
            constrain_text_value = area.get_override('constrain_text', self._default_cleanup_value('constrain_text'))
        else:
            use_box_value = self._default_cleanup_value('use_background_box')
            use_inpaint_value = self._default_cleanup_value('use_inpaint')
            constrain_text_value = self._default_cleanup_value('constrain_text')

        if checkbox is not None:
            with QSignalBlocker(checkbox):
                checkbox.setChecked(bool(use_box_value))
        if inpaint_box is not None:
            with QSignalBlocker(inpaint_box):
                inpaint_box.setChecked(bool(use_inpaint_value))
        if constrain_box is not None:
            with QSignalBlocker(constrain_box):
                constrain_box.setChecked(bool(constrain_text_value))


    def update_gpu_status_label(self):
        status_label = getattr(self, 'gpu_status_label', None)
        gpu_cb = getattr(self, 'use_gpu_checkbox', None)
        if not status_label:
            return

        if not self.is_gpu_available:
            status_label.setText("GPU Not Detected")
            status_label.setStyleSheet("color: #ff7b72;")
            return

        if gpu_cb and gpu_cb.isChecked():
            status_label.setText("GPU Acceleration Active")
            status_label.setStyleSheet("color: #5de6c1;")
        else:
            status_label.setText("GPU Detected (Disabled)")
            status_label.setStyleSheet("color: #ffc857;")

    def _ensure_profile_usage_state(self):
        if not isinstance(getattr(self, 'usage_data', None), dict):
            self.usage_data = {}
        profile = self.usage_data.setdefault('profile_usage', {})
        if not isinstance(profile, dict):
            profile = {}
            self.usage_data['profile_usage'] = profile

        today = str(date.today())
        profile.setdefault('first_seen', today)
        profile.setdefault('last_active_date', '')
        profile.setdefault('current_streak', 0)
        profile.setdefault('longest_streak', 0)
        profile.setdefault('lifetime_input_tokens', 0)
        profile.setdefault('lifetime_output_tokens', 0)
        profile.setdefault('lifetime_cost_usd', float(self.usage_data.get('total_cost', 0.0) or 0.0))
        profile.setdefault('translated_count', 0)
        profile.setdefault('longest_session_seconds', 0)
        profile.setdefault('activity_by_date', {})
        if not isinstance(profile.get('activity_by_date'), dict):
            profile['activity_by_date'] = {}
        return profile

    def _update_profile_streak(self, profile, today_obj=None):
        today_obj = today_obj or date.today()
        today = today_obj.isoformat()
        last_active = str(profile.get('last_active_date') or '')
        if last_active == today:
            if int(profile.get('current_streak', 0) or 0) <= 0:
                profile['current_streak'] = 1
            profile['longest_streak'] = max(
                int(profile.get('longest_streak', 0) or 0),
                int(profile.get('current_streak', 0) or 0),
            )
            return

        yesterday = (today_obj - timedelta(days=1)).isoformat()
        if last_active == yesterday:
            profile['current_streak'] = int(profile.get('current_streak', 0) or 0) + 1
        else:
            profile['current_streak'] = 1
        profile['last_active_date'] = today
        profile['longest_streak'] = max(
            int(profile.get('longest_streak', 0) or 0),
            int(profile.get('current_streak', 0) or 0),
        )

    def _touch_profile_activity(self, input_tokens=0, output_tokens=0, cost_usd=0.0, translated=0, requests=0):
        try:
            profile = self._ensure_profile_usage_state()
            today_obj = date.today()
            today = today_obj.isoformat()
            self._update_profile_streak(profile, today_obj=today_obj)

            input_tokens = int(input_tokens or 0)
            output_tokens = int(output_tokens or 0)
            translated = int(translated or 0)
            requests = int(requests or 0)
            cost_usd = float(cost_usd or 0.0)

            profile['lifetime_input_tokens'] = int(profile.get('lifetime_input_tokens', 0) or 0) + input_tokens
            profile['lifetime_output_tokens'] = int(profile.get('lifetime_output_tokens', 0) or 0) + output_tokens
            profile['lifetime_cost_usd'] = float(profile.get('lifetime_cost_usd', 0.0) or 0.0) + cost_usd
            profile['translated_count'] = int(profile.get('translated_count', 0) or 0) + translated

            activity = profile.setdefault('activity_by_date', {})
            day = activity.setdefault(today, {})
            day['input_tokens'] = int(day.get('input_tokens', 0) or 0) + input_tokens
            day['output_tokens'] = int(day.get('output_tokens', 0) or 0) + output_tokens
            day['cost_usd'] = float(day.get('cost_usd', 0.0) or 0.0) + cost_usd
            day['translated_count'] = int(day.get('translated_count', 0) or 0) + translated
            day['requests'] = int(day.get('requests', 0) or 0) + requests
        except Exception as exc:
            print(f"Could not update profile usage data: {exc}")

    def _record_profile_session_snapshot(self):
        try:
            profile = self._ensure_profile_usage_state()
            self._update_profile_streak(profile)
            started_at = float(getattr(self, 'app_session_started_at', time.time()) or time.time())
            elapsed = max(0, int(time.time() - started_at))
            profile['longest_session_seconds'] = max(
                int(profile.get('longest_session_seconds', 0) or 0),
                elapsed,
            )
            today = str(date.today())
            activity = profile.setdefault('activity_by_date', {})
            day = activity.setdefault(today, {})
            day['active_seconds'] = max(int(day.get('active_seconds', 0) or 0), elapsed)
        except Exception as exc:
            print(f"Could not record profile session data: {exc}")

    def get_profile_usage_snapshot(self):
        # NOTE: read-only by design. Do NOT call _record_profile_session_snapshot()
        # here — that mutates persisted state (advances last_active_date and can
        # inflate current_streak) merely from viewing the profile. Session
        # snapshots are recorded at genuine lifecycle points (startup, periodic
        # save, close) via save_usage_data().
        profile = copy.deepcopy(self._ensure_profile_usage_state())
        provider_usage = self.usage_data.get('provider_usage', {}) if isinstance(self.usage_data, dict) else {}

        top_provider = "None"
        top_model = "None"
        top_count = -1
        provider_counts = {}
        daily_requests = 0
        rpm_snapshot = 0
        for provider, models in provider_usage.items():
            provider_total = 0
            if not isinstance(models, dict):
                continue
            for model_name, model_data in models.items():
                if not isinstance(model_data, dict):
                    continue
                count = int(model_data.get('daily_count', 0) or 0)
                provider_total += count
                daily_requests += count
                rpm_snapshot += int(model_data.get('minute_count', 0) or 0)
                if count > top_count:
                    top_count = count
                    top_model = str(model_name)
            provider_counts[str(provider)] = provider_total

        if top_count <= 0:
            top_model = "None"
        if provider_counts:
            top_provider = max(provider_counts.items(), key=lambda item: item[1])[0]
            if provider_counts[top_provider] <= 0:
                top_provider = "None"

        activity = profile.get('activity_by_date', {}) or {}
        most_active_day = "None"
        most_active_tokens = -1
        for day_key, data in activity.items():
            if not isinstance(data, dict):
                continue
            tokens = int(data.get('input_tokens', 0) or 0) + int(data.get('output_tokens', 0) or 0)
            if tokens > most_active_tokens:
                most_active_tokens = tokens
                most_active_day = str(day_key)
        if most_active_tokens <= 0:
            most_active_day = "None"

        profile['display_name'] = os.environ.get('USERNAME') or os.environ.get('USER') or "MangaTranslate User"
        profile['lifetime_cost_usd'] = max(
            float(profile.get('lifetime_cost_usd', 0.0) or 0.0),
            float(getattr(self, 'total_cost', 0.0) or 0.0),
        )
        profile['translated_count'] = max(
            int(profile.get('translated_count', 0) or 0),
            int(getattr(self, 'translated_count', 0) or 0),
        )
        profile['project_pages'] = len([f for f in getattr(self, 'image_files', []) if "_typeset" not in str(f).lower()])
        profile['top_provider'] = top_provider
        profile['top_model'] = top_model
        profile['daily_requests'] = daily_requests
        profile['rpm_snapshot'] = rpm_snapshot
        profile['most_active_day'] = most_active_day
        return profile

    def check_and_increment_usage(self, provider, model_name):
        self.usage_mutex.lock()
        try:
            now = time.time()
            current_minute_str = time.strftime('%Y-%m-%d %H:%M', time.localtime(now))

            # Safely ensure provider and model_name dictionaries are initialized
            self.usage_data.setdefault('provider_usage', {}).setdefault(provider, {}).setdefault(model_name, {'daily_count': 0, 'minute_count': 0, 'current_minute': ''})
            model_usage = self.usage_data['provider_usage'][provider][model_name]
            
            model_info = self.AI_PROVIDERS.get(provider, {}).get(model_name, {})
            model_limits = model_info.get('limits', {'rpm': 300, 'rpd': 20000})

            if self.usage_data.get('date') != str(date.today()):
                self.usage_data['date'] = str(date.today())
                for p, models in self.usage_data['provider_usage'].items():
                    for m in models:
                        self.usage_data['provider_usage'][p][m]['daily_count'] = 0
                        self.usage_data['provider_usage'][p][m]['minute_count'] = 0

            if model_usage.get('current_minute') != current_minute_str:
                model_usage['current_minute'] = current_minute_str
                model_usage['minute_count'] = 0

            if model_usage.get('daily_count', 0) >= model_limits['rpd']:
                QTimer.singleShot(0, self.check_limits_and_update_ui)
                return False
            if model_usage.get('minute_count', 0) >= model_limits['rpm']:
                QTimer.singleShot(0, self.check_limits_and_update_ui)
                return False

            model_usage['daily_count'] += 1
            model_usage['minute_count'] += 1

            self.save_usage_data()
            QTimer.singleShot(0, self.update_usage_display)
            return True
        finally:
            self.usage_mutex.unlock()

    def update_usage_display(self):
        provider, model_name = self.get_selected_model_name()
        if not model_name: return

        # Safely ensure provider and model_name dictionaries are initialized
        self.usage_data.setdefault('provider_usage', {}).setdefault(provider, {}).setdefault(model_name, {'daily_count': 0, 'minute_count': 0, 'current_minute': ''})
        model_usage = self.usage_data['provider_usage'][provider][model_name]
        
        model_info = self.AI_PROVIDERS.get(provider, {}).get(model_name, {})
        model_limits = model_info.get('limits', {'rpm': 300, 'rpd': 20000})

        rpm = model_usage.get('minute_count', 0)
        rpd = model_usage.get('daily_count', 0)

        self.rpm_label.setText(f"{rpm}/{model_limits['rpm']}")
        self.rpd_label.setText(f"{rpd}/{model_limits['rpd']}")

    def check_limits_and_update_ui(self):
        self.load_usage_data()

        provider, model_name = self.get_selected_model_name()
        if not model_name: return

        # Safely ensure provider and model_name dictionaries are initialized
        self.usage_data.setdefault('provider_usage', {}).setdefault(provider, {}).setdefault(model_name, {'daily_count': 0, 'minute_count': 0, 'current_minute': ''})
        model_usage = self.usage_data['provider_usage'][provider][model_name]
        
        model_info = self.AI_PROVIDERS.get(provider, {}).get(model_name, {})
        model_limits = model_info.get('limits', {'rpm': 300, 'rpd': 20000})

        now = time.time()
        current_minute_str = time.strftime('%Y-%m-%d %H:%M', time.localtime(now))

        if model_usage.get('current_minute') != current_minute_str:
            model_usage['current_minute'] = current_minute_str
            model_usage['minute_count'] = 0
            self.save_usage_data()

        self.update_usage_display()
        rpd_limit = int(model_limits.get('rpd', 0) or 0)
        rpm_limit = int(model_limits.get('rpm', 0) or 0)
        daily_count = int(model_usage.get('daily_count', 0) or 0)
        minute_count = int(model_usage.get('minute_count', 0) or 0)
        daily_limit_reached = rpd_limit > 0 and daily_count >= rpd_limit
        minute_limit_reached = rpm_limit > 0 and minute_count >= rpm_limit

        ai_disabled = daily_limit_reached or minute_limit_reached
        tooltip_message = ""
        limit_banner_key = "api-usage-limit"
        banner_action = lambda: self.show_unified_help_dialog(start_tab=2)

        if daily_limit_reached:
            tooltip_message = f"AI features disabled: Daily API limit reached for {model_name}."
            self.countdown_label.setVisible(False)
            self.show_banner(
                limit_banner_key,
                "Daily API limit reached",
                f"{model_name} has used {daily_count}/{rpd_limit} requests today. AI features are paused for this model.",
                kind="error",
                action_text="View Usage",
                action=banner_action,
            )
        elif minute_limit_reached:
            seconds_until_next_minute = 60 - int(time.strftime('%S', time.localtime(now)))
            tooltip_message = f"AI features disabled: Per-minute limit reached for {model_name}."
            self.countdown_label.setText(f"Cooldown: {seconds_until_next_minute}s")
            self.countdown_label.setVisible(True)
            self.show_banner(
                limit_banner_key,
                "Per-minute API limit reached",
                f"{model_name} has used {minute_count}/{rpm_limit} requests this minute. Cooldown: {seconds_until_next_minute}s.",
                kind="error",
                action_text="View Usage",
                action=banner_action,
            )
        else:
            self.countdown_label.setVisible(False)
            daily_ratio = (daily_count / rpd_limit) if rpd_limit > 0 else 0
            minute_ratio = (minute_count / rpm_limit) if rpm_limit > 0 else 0
            if daily_ratio >= 0.85:
                self.show_banner(
                    limit_banner_key,
                    "Daily API usage almost full",
                    f"{model_name} has used {daily_count}/{rpd_limit} requests today.",
                    kind="warning",
                    action_text="View Usage",
                    action=banner_action,
                )
            elif minute_ratio >= 0.85:
                self.show_banner(
                    limit_banner_key,
                    "Per-minute API usage almost full",
                    f"{model_name} has used {minute_count}/{rpm_limit} requests this minute.",
                    kind="warning",
                    action_text="View Usage",
                    action=banner_action,
                )
            else:
                self.dismiss_banner(limit_banner_key)

        is_worker_running = (self.batch_save_thread and self.batch_save_thread.isRunning()) or \
                                 (self.detection_thread and self.detection_thread.isRunning()) or \
                                 (self.batch_processor_thread and self.batch_processor_thread.isRunning())

        enabled_state = not ai_disabled and not is_worker_running

        enh_cb = getattr(self, 'enhanced_pipeline_checkbox', None)
        ai_only_cb = getattr(self, 'ai_only_translate_checkbox', None)
        if enh_cb is not None:
            enh_cb.setEnabled(enabled_state)
        if ai_only_cb is not None:
            ai_only_cb.setEnabled(enabled_state)

        if ai_disabled:
            if enh_cb is not None:
                enh_cb.setChecked(False)
                enh_cb.setToolTip(tooltip_message)
            if ai_only_cb is not None:
                ai_only_cb.setChecked(False)
                ai_only_cb.setToolTip(tooltip_message)
            if not self.api_limit_timer.isActive(): self.api_limit_timer.start()
        else:
            if enh_cb is not None:
                self.on_pipeline_mode_changed(enh_cb.checkState())
            if self.api_limit_timer.isActive(): self.api_limit_timer.stop()

    def periodic_limit_check(self):
        self.check_limits_and_update_ui()

    def on_directory_changed(self, path):
        self.statusBar().showMessage(f"Folder changed, updating list...", 2000)
        self.update_file_list()

    def _list_project_image_files(self, directory=None):
        target_dir = directory or getattr(self, 'project_dir', None)
        if not target_dir:
            return []
        supported_formats = ('.png', '.jpg', '.jpeg', '.bmp', '.webp', '.pdf')
        def natural_sort_key(s):
            return [int(text) if text.isdigit() else text.lower() for text in re.split('([0-9]+)', s)]
        dir_files = sorted(
            [f for f in os.listdir(target_dir) if f.lower().endswith(supported_formats)],
            key=natural_sort_key,
        )
        return [os.path.join(target_dir, fname) for fname in dir_files]

    def update_file_list(self, preferred_path=None):
        if not self.project_dir:
            return

        if preferred_path is None and getattr(self, 'current_image_path', None):
            active_key = self.get_current_data_key()
            if active_key:
                self._update_typeset_record(
                    active_key,
                    areas=list(self.typeset_areas),
                    redo=list(self.redo_stack),
                )

        try:
            new_file_paths = self._list_project_image_files(self.project_dir)
        except FileNotFoundError:
            self.statusBar().showMessage(f"Folder not found: {self.project_dir}", 5000)
            return

        selection_target = preferred_path if preferred_path is not None else self.current_image_path
        self.image_files = new_file_paths

        matched_index = None
        if selection_target:
            if selection_target in self.image_files:
                matched_index = self.image_files.index(selection_target)
            else:
                target_norm = os.path.normcase(os.path.abspath(selection_target))
                for idx, candidate in enumerate(self.image_files):
                    if os.path.normcase(os.path.abspath(candidate)) == target_norm:
                        matched_index = idx
                        break

        with QSignalBlocker(self.file_list_widget):
            self.file_list_widget.clear()
            self.file_list_widget.addItems([os.path.basename(p) for p in self.image_files])
            if matched_index is not None:
                self.file_list_widget.setCurrentRow(matched_index)
            elif self.image_files:
                self.file_list_widget.setCurrentRow(0)

        if matched_index is not None:
            matched_path = self.image_files[matched_index]
            already_active = (
                preferred_path is None
                and self.original_pixmap is not None
                and self.current_image_path is not None
                and os.path.normcase(os.path.abspath(self.current_image_path)) == os.path.normcase(os.path.abspath(matched_path))
            )
            if already_active:
                self.update_nav_buttons()
            else:
                self.load_item(matched_path)
        elif self.image_files:
            self.load_item(self.image_files[0])
        else:
            self.clear_view()
        self._refresh_file_list_statuses()

    def _get_page_qc_status(self, file_path: str) -> dict:
        """Compute translation, typeset, and export save QC status for one chapter page."""
        from src.ui.proofread_dialog import auto_qc_message
        basename = os.path.basename(file_path) if file_path else ""
        key = self.get_current_data_key(path=file_path) if file_path else None
        all_data = getattr(self, "all_typeset_data", {}) or {}
        rec = all_data.get(key) if key else {}
        if not isinstance(rec, dict):
            rec = {}

        is_active = False
        cur_path = getattr(self, "current_image_path", None)
        if file_path and cur_path:
            try:
                is_active = os.path.normcase(os.path.abspath(file_path)) == os.path.normcase(os.path.abspath(cur_path))
            except Exception:
                is_active = (file_path == cur_path)

        areas = list(getattr(self, "typeset_areas", []) or []) if is_active else list(rec.get("areas", []) or [])
        total_areas = len(areas)
        translated_areas = 0
        qc_messages = []
        for index, area in enumerate(areas, 1):
            warning = auto_qc_message(area)
            if warning:
                qc_messages.append(f"#{index}  {warning}")
            txt = (area.get("text", "") if isinstance(area, dict) else getattr(area, "text", "")) or ""
            if txt.strip():
                translated_areas += 1

        has_inpaint = bool(record_has_cleaned_image(rec)) if rec else False
        explicit_saved = rec.get("exported_saved", None)
        is_saved = bool(explicit_saved) if explicit_saved is not None else False
        if explicit_saved is None and file_path:
            stem, _ = os.path.splitext(file_path)
            if not stem.lower().endswith("_typeset"):
                for ext in (".png", ".jpg", ".jpeg", ".webp"):
                    if os.path.isfile(f"{stem}_typeset{ext}"):
                        is_saved = True
                        break

        if is_saved and (translated_areas > 0 or has_inpaint):
            status = "saved"
            dot_color = theme.COLORS["success"]
            badge_text = f"[Saved · {translated_areas}]" if translated_areas else "[Saved]"
            label_desc = "Saved"
        elif translated_areas > 0 and translated_areas == total_areas:
            status = "typeset"
            dot_color = theme.COLORS["accent"]
            badge_text = f"[{translated_areas} OK]"
            label_desc = "Typeset (Unsaved)"
        elif translated_areas > 0 or total_areas > 0 or has_inpaint:
            status = "partial"
            dot_color = theme.COLORS["warning"]
            badge_text = f"[{translated_areas}/{total_areas}]" if total_areas > 0 else "[Cleaned]"
            label_desc = "Needs Review"
        else:
            status = "untranslated"
            dot_color = theme.COLORS["muted"]
            badge_text = ""
            label_desc = "Untranslated"

        tooltip = (
            f"{basename}\n"
            f"Status: {label_desc}\n"
            f"Bubbles: {translated_areas}/{total_areas} translated"
        )
        if qc_messages:
            dot_color = theme.COLORS["warning"]
            badge = WorkspaceText.AUTO_QC_BADGE.format(count=len(qc_messages))
            badge_text = badge if status == "typeset" else f"{badge_text} {badge}"
            tooltip += "\n" + "\n".join(qc_messages)
        return {
            "status": status,
            "dot_color": dot_color,
            "badge_text": badge_text,
            "total_areas": total_areas,
            "translated_areas": translated_areas,
            "tooltip": tooltip,
        }

    def _refresh_file_list_statuses(self):
        """Refresh status dots, badges, and chapter progress summary in the left panel."""
        lst = getattr(self, "file_list_widget", None)
        if lst is None:
            return
        files = list(getattr(self, "image_files", []) or [])
        saved_pages = 0
        typeset_pages = 0
        total_bubbles = 0

        with QSignalBlocker(lst):
            count = min(lst.count(), len(files))
            for row in range(count):
                fpath = files[row]
                st = self._get_page_qc_status(fpath)
                item = lst.item(row)
                if item is None:
                    continue
                base = os.path.basename(fpath)
                display_text = f"{base}  {st['badge_text']}" if st["badge_text"] else base
                item.setText(display_text)
                item.setIcon(status_dot_icon(st["dot_color"], size=9))
                item.setData(Qt.UserRole, fpath)
                item.setToolTip(st["tooltip"])

                total_bubbles += st["total_areas"]
                if st["status"] == "saved":
                    saved_pages += 1
                    typeset_pages += 1
                elif st["status"] == "typeset":
                    typeset_pages += 1

        lbl = getattr(self, "chapter_progress_label", None)
        if lbl is not None:
            if not files:
                lbl.setText("No folder loaded" if not getattr(self, "project_dir", None) else "0 image files in folder")
            else:
                lbl.setText(f"{typeset_pages}/{len(files)} Typeset · {saved_pages} Saved · {total_bubbles} Bubbles")

    def on_file_selected(self, current_item, previous_item):
        if not current_item:
            self.clear_view()
            return

        if previous_item and self.current_image_path:
            key = self.get_current_data_key(path=self.current_image_path, page=self.current_pdf_page if self.pdf_document else -1)
            self._update_typeset_record(key, areas=list(self.typeset_areas), redo=list(self.redo_stack))

        row = self.file_list_widget.row(current_item)
        if 0 <= row < len(self.image_files):
            new_path = self.image_files[row]
            if new_path != self.current_image_path:
                self.load_item(new_path)
            else: # If it's the same item, could be a PDF page change
                self.load_item(new_path)


    def apply_curves_lut(self, lut, points):
        """Applies contrast/brightness curves LUT non-destructively to the active page."""
        if self.unmodified_image_pil is None or self.unmodified_original_pixmap is None:
            return
            
        try:
            import cv2
            import numpy as np
            
            # 1. Update active curves points
            self.active_curves_points = points

            # 2. Process PIL image for OCR
            cv_img = cv2.cvtColor(np.array(self.unmodified_image_pil), cv2.COLOR_RGB2BGR)
            cv_applied = cv2.LUT(cv_img, lut)
            rgb_applied = cv2.cvtColor(cv_applied, cv2.COLOR_BGR2RGB)
            self.current_image_pil = Image.fromarray(rgb_applied)

            # 3. Process original_pixmap for rendering
            data = self.current_image_pil.tobytes('raw', 'RGB')
            qimage = QImage(data, self.current_image_pil.width, self.current_image_pil.height, self.current_image_pil.width * 3, QImage.Format_RGB888)
            
            self.paint_mutex.lock()
            try:
                self.original_pixmap = QPixmap.fromImage(qimage)
            finally:
                self.paint_mutex.unlock()

            # 4. Redraw canvas
            self.redraw_all_typeset_areas()
            self.statusBar().showMessage("Applied image Curves adjustment successfully.", 3000)
        except Exception as e:
            traceback.print_exc()
            self.show_banner("curves-error", "Curves error", f"Failed to apply Curves adjustment: {e}", kind="error")

    def open_image_curves_dialog(self):
        """Launches the Photoshop-style Curves adjustment dialog."""
        if self.current_image_pil is None:
            self.show_banner("curves-no-image", "No image", "Please load an image first before adjusting Curves.", kind="warning")
            return
            
        from src.ui.dialogs import ImageCurvesDialog
        dialog = ImageCurvesDialog(self)
        dialog.exec_()

    def get_current_data_key(self, path=None, page=-1):
        path_to_use = path if path is not None else self.current_image_path
        page_to_use = page if page != -1 else self.current_pdf_page

        if path_to_use and path_to_use.lower().endswith('.pdf') and page_to_use != -1:
            return f"{path_to_use}::page::{page_to_use}"
        return path_to_use

    def _encode_cleaned_image(self, pil_image):
        if pil_image is None:
            return None
        buf = io.BytesIO()
        pil_image.convert('RGB').save(buf, format='PNG')
        return base64.b64encode(buf.getvalue()).decode('ascii')

    def _encode_cleaned_state(self, pil_image, orig_pil=None):
        return encode_cleaned_state(pil_image, orig_pil=orig_pil)

    def _decode_cleaned_image(self, record, orig_pil=None, key=None):
        return decode_cleaned_image(
            record,
            orig_pil=orig_pil,
            orig_key=key or (self.get_current_data_key() if getattr(self, 'current_image_path', None) else None),
            pdf_document=getattr(self, 'pdf_document', None),
        )

    def _resolve_pre_inpaint_image(self, key=None, record=None, fallback_pil=None):
        target_key = key or (self.get_current_data_key() if getattr(self, 'current_image_path', None) else None)
        rec = record if isinstance(record, dict) else (self.all_typeset_data.get(target_key, {}) if target_key else {})
        explicit = decode_pre_inpaint_image(rec)
        if explicit is not None:
            return explicit
        disk_img = open_source_image_for_key(target_key, pdf_document=getattr(self, 'pdf_document', None)) if target_key else None
        if disk_img is not None:
            return disk_img
        return fallback_pil

    def _has_inpaint_state(self, key=None, record=None):
        target_key = key or (self.get_current_data_key() if getattr(self, 'current_image_path', None) else None)
        rec = record if isinstance(record, dict) else (self.all_typeset_data.get(target_key, {}) if target_key else {})
        if not record_has_cleaned_image(rec):
            return False
        return record_has_pre_inpaint_image(rec) or can_resolve_source_for_key(
            target_key,
            pdf_document=getattr(self, 'pdf_document', None),
        )

    def _decode_image_png(self, data):
        if not data:
            return None
        try:
            raw = data.get('bytes') if isinstance(data, dict) else base64.b64decode(data)
            if not raw:
                return None
            return Image.open(io.BytesIO(raw)).convert('RGB')
        except Exception as exc:
            print(f"Failed to decode image state: {exc}")
            return None

    def _apply_base_image(self, pil_image):
        self.current_image_pil = pil_image.convert('RGB')
        data = self.current_image_pil.tobytes('raw', 'RGB')
        qimage = QImage(data, self.current_image_pil.width, self.current_image_pil.height, self.current_image_pil.width * 3, QImage.Format_RGB888)
        self.paint_mutex.lock()
        try:
            self.original_pixmap = QPixmap.fromImage(qimage)
        finally:
            self.paint_mutex.unlock()
        self.unmodified_image_pil = self.current_image_pil.copy()
        self.unmodified_original_pixmap = self.original_pixmap.copy()
        self.active_curves_points = None

    def clear_view(self):
        # Clear pixmaps and data safely while preventing concurrent painting
        self.paint_mutex.lock()
        try:
            self.original_pixmap = None
            self.typeset_pixmap = None
            self.current_image_path = None
            self.current_image_pil = None
            self.typeset_areas = []
            self.redo_stack = []
        finally:
            self.paint_mutex.unlock()
        self.clear_selected_area()

        self.update_display()

    def update_nav_buttons(self):
        if self.pdf_document:
            self.prev_button.setEnabled(self.current_pdf_page > 0)
            self.next_button.setEnabled(self.current_pdf_page < self.pdf_document.page_count - 1)
            self.statusBar().showMessage(f"PDF Page {self.current_pdf_page + 1} / {self.pdf_document.page_count}")
        else:
            current_row = self.file_list_widget.currentRow()
            self.prev_button.setEnabled(current_row > 0)
            self.next_button.setEnabled(current_row < self.file_list_widget.count() - 1)
            if self.current_image_path:
                self.statusBar().showMessage(f"Image {current_row + 1} / {self.file_list_widget.count()}")

    def update_display(self):
        # Safely copy the typeset_pixmap under mutex to avoid races with saving/painting
        self.paint_mutex.lock()
        try:
            local_pixmap = self.typeset_pixmap
            if not local_pixmap:
                self.image_label.setPixmap(QPixmap())
                self.image_label.resize(0, 0)
                self._sync_image_canvas_geometry()
                return
            # Work on a copy to avoid holding the mutex during scaling
            pix_copy = local_pixmap.copy()
        finally:
            self.paint_mutex.unlock()

        self.zoom_label.setText(f" Zoom: {self.zoom_factor:.1f}x ")
        scaled_size = pix_copy.size() * self.zoom_factor
        transform_mode = Qt.FastTransformation if getattr(self, 'is_transform_preview', False) else Qt.SmoothTransformation
        scaled_pixmap = pix_copy.scaled(scaled_size, Qt.KeepAspectRatio, transform_mode)
        self.image_label.setPixmap(scaled_pixmap)
        if self.image_label.size() != scaled_pixmap.size():
            self.image_label.resize(scaled_pixmap.size())
        self._sync_image_canvas_geometry()

    def zoom_in(self):
        self.zoom_factor = min(self.zoom_factor + 0.2, 8.0); self.update_display()

    def zoom_out(self):
        self.zoom_factor = max(self.zoom_factor - 0.2, 0.1); self.update_display()

    def reset_view_to_original(self):
        if self.original_pixmap:
            self.typeset_areas = []
            self.redo_stack = []
            if self.current_image_path:
                key = self.get_current_data_key()
                if key:
                    self._update_typeset_record(key, areas=[], redo=[])
            self.redraw_all_typeset_areas()
            self.update_undo_redo_buttons_state()

    def _make_eye_icon(self, visible: bool) -> QIcon:
        pixmap = QPixmap(32, 32)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        
        color_hex = '#38bdf8' if visible else '#64748b'
        color = QColor(color_hex)
        
        # Draw eye contours
        pen = QPen(color, 2)
        painter.setPen(pen)
        
        # Path for the eye shape (Bezier curve arcs)
        path = QPainterPath()
        path.moveTo(4, 16)
        path.quadTo(16, 6, 28, 16)
        path.quadTo(16, 26, 4, 16)
        painter.drawPath(path)
        
        # Draw pupil
        painter.setBrush(QBrush(color))
        painter.drawEllipse(12, 12, 8, 8)
        
        # Draw diagonal slash for hidden eye
        if not visible:
            painter.setBrush(Qt.NoBrush)
            pen_slash = QPen(color, 2)
            painter.setPen(pen_slash)
            painter.drawLine(6, 6, 26, 26)
            
        painter.end()
        return QIcon(pixmap)

    def _make_lock_icon(self, locked: bool) -> QIcon:
        pixmap = QPixmap(32, 32)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        
        color_hex = theme.COLORS['danger'] if locked else theme.COLORS['muted']
        color = QColor(color_hex)
        
        # Draw lock body (rounded rect)
        painter.setPen(QPen(color, 2))
        fill_color = QColor(theme.COLORS['danger'] if locked else theme.COLORS['card_alt'])
        painter.setBrush(QBrush(fill_color))
        painter.drawRoundedRect(8, 14, 16, 12, 3, 3)
        
        # Draw shackle (U-shape line)
        painter.setBrush(Qt.NoBrush)
        shackle_path = QPainterPath()
        if locked:
            shackle_path.moveTo(11, 14)
            shackle_path.lineTo(11, 9)
            shackle_path.arcTo(11, 5, 10, 8, 180, -180)
            shackle_path.lineTo(21, 14)
        else:
            shackle_path.moveTo(11, 14)
            shackle_path.lineTo(11, 9)
            shackle_path.arcTo(11, 5, 10, 8, 180, -180)
            shackle_path.lineTo(21, 7) # Open offset shackle!
            
        painter.drawPath(shackle_path)
        painter.end()
        return QIcon(pixmap)

    def _make_trash_icon(self) -> QIcon:
        pixmap = QPixmap(32, 32)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        
        color = QColor(theme.COLORS['bg'])
        painter.setPen(QPen(color, 2))
        painter.setBrush(QBrush(QColor(theme.COLORS['danger'])))
        
        # Draw trash body
        painter.drawRoundedRect(9, 11, 14, 15, 2, 2)
        # Lid line
        painter.drawLine(6, 9, 26, 9)
        # Handle
        painter.drawRect(12, 6, 8, 3)
        # Vertical lines inside can body
        painter.drawLine(13, 14, 13, 22)
        painter.drawLine(16, 14, 16, 22)
        painter.drawLine(19, 14, 19, 22)
        
        painter.end()
        return QIcon(pixmap)

    def _create_tool_toggle(self, icon: QIcon, tooltip: str) -> QToolButton:
        button = QToolButton()
        button.setCheckable(True)
        button.setIcon(icon)
        button.setIconSize(QSize(24, 24))
        button.setCursor(Qt.PointingHandCursor)
        button.setToolTip(tooltip)
        button.setAutoRaise(True)
        button.setMinimumSize(36, 36)
        button.setStyleSheet(self._typeset_button_stylesheet())
        return button

    def _make_style_icon(self, letter: str) -> QIcon:
        pixmap = QPixmap(32, 32)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        font = QFont('Segoe UI', 18)
        if letter == 'B':
            font.setBold(True)
        elif letter == 'I':
            font.setItalic(True)
        elif letter == 'U':
            font.setUnderline(True)
        painter.setFont(font)
        painter.setPen(QPen(QColor(theme.COLORS['text'])))
        painter.drawText(pixmap.rect(), Qt.AlignCenter, letter)
        painter.end()
        return QIcon(pixmap)

    def _make_outline_icon(self) -> QIcon:
        pixmap = QPixmap(32, 32)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        outer_pen = QPen(QColor(theme.COLORS['text']))
        outer_pen.setWidth(2)
        painter.setPen(outer_pen)
        painter.drawEllipse(5, 5, 22, 22)
        painter.setBrush(QBrush(QColor(theme.COLORS['card_alt'])))
        painter.setPen(Qt.NoPen)
        painter.drawEllipse(10, 10, 12, 12)
        painter.end()
        return QIcon(pixmap)

    def _make_alignment_icon(self, mode: str) -> QIcon:
        pixmap = QPixmap(32, 32)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        pen = QPen(QColor('#f3f6fb'))
        outline_px = max(1, int(round(SETTINGS.get('typeset', {}).get('outline_width', SETTINGS.get('typeset', {}).get('outline_thickness', 2)))))
        pen.setWidth(outline_px)
        painter.setPen(pen)
        lines = [22, 26, 18]
        y = 8
        for length in lines:
            if mode == 'left':
                start = 6
            elif mode == 'right':
                start = 32 - length - 6
            else:  # center
                start = (32 - length) / 2.0
            painter.drawLine(QPointF(start, y), QPointF(start + length, y))
            y += 10
        painter.end()
        return QIcon(pixmap)

    def _make_orientation_icon(self, mode: str) -> QIcon:
        pixmap = QPixmap(32, 32)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        pen = QPen(QColor('#f3f6fb'))
        outline_px = max(1, int(round(SETTINGS.get('typeset', {}).get('outline_width', SETTINGS.get('typeset', {}).get('outline_thickness', 2)))))
        pen.setWidth(outline_px)

        painter.setPen(pen)
        if mode == 'horizontal':
            for offset in (8, 16, 24):
                painter.drawLine(QPointF(6, offset), QPointF(26, offset))
        elif mode == 'vertical_upright':
            glyph_font = QFont('Segoe UI', 8, QFont.Bold)
            painter.setFont(glyph_font)
            for idx, letter in enumerate(('A', 'B', 'C')):
                painter.drawText(QRectF(0, 2 + idx * 9, 32, 10), Qt.AlignCenter, letter)
        else:
            for offset in (8, 16, 24):
                painter.drawLine(QPointF(offset, 6), QPointF(offset, 26))
        painter.end()
        return QIcon(pixmap)

    def _set_line_spacing_value(self, spacing: float):
        spacing = max(0.6, min(3.0, float(spacing)))
        if getattr(self, 'line_spacing_input', None):
            with QSignalBlocker(self.line_spacing_input):
                self.line_spacing_input.setValue(spacing)
        self.typeset_line_spacing_value = spacing
        if getattr(self, 'line_spacing_value_label', None):
            self.line_spacing_value_label.setText(f"{spacing:.2f}x")

    def _set_char_spacing_value(self, spacing: float):
        spacing = max(10.0, min(400.0, float(spacing)))
        if getattr(self, 'char_spacing_input', None):
            with QSignalBlocker(self.char_spacing_input):
                self.char_spacing_input.setValue(spacing)
        self.typeset_char_spacing_value = float(spacing)
        if getattr(self, 'char_spacing_value_label', None):
            self.char_spacing_value_label.setText(f"{spacing:.0f}%")

    def _on_warp_style_changed(self, text):
        if hasattr(self, 'typeset_curve_editor'):
            self.typeset_curve_editor.setVisible(text.lower() == 'curved')
        self._apply_active_typeset_to_selected()
        self._update_typeset_preview()

    def _on_warp_intensity_changed(self, val):
        if hasattr(self, 'warp_intensity_value_label'):
            self.warp_intensity_value_label.setText(f"{float(val):.1f}")
        self._apply_active_typeset_to_selected()
        self._update_typeset_preview()

    def _on_warp_curve_changed(self, cp1x, cp1y, cp2x, cp2y):
        area = self.selected_typeset_area
        if area:
            area.bezier_points = [{'x': cp1x, 'y': cp1y}, {'x': cp2x, 'y': cp2y}]
            self.redraw_all_typeset_areas()
        self._update_typeset_preview()

    def _on_add_gradient_color(self):
        c = QColorDialog.getColor(Qt.white, self, "Add Gradient Color")
        if c.isValid():
            count = self.grad_color_list.count()
            current_colors = []
            for i in range(count):
                current_colors.append(self.grad_color_list.item(i).text())
            current_colors.append(c.name())
            self._update_gradient_list_ui(current_colors)
            self._on_typeset_gradient_changed()

    def _on_remove_gradient_color(self):
        row = self.grad_color_list.currentRow()
        if row >= 0:
            count = self.grad_color_list.count()
            if count <= 2:
                self.show_toast("Gradient limit", "Gradient must have at least 2 colors.", kind="warning")
                return
            self.grad_color_list.takeItem(row)
            self._on_typeset_gradient_changed()

    def _update_gradient_list_ui(self, colors):
        self.grad_color_list.clear()
        for hex_c in colors:
            item = QListWidgetItem(hex_c)
            bg = QColor(hex_c)
            fg = QColor(0,0,0) if bg.lightness() > 128 else QColor(255,255,255)
            item.setBackground(bg)
            item.setForeground(fg)
            self.grad_color_list.addItem(item)

    def _on_alignment_button_toggled(self, checked):
        if not checked:
            return
        button = self.sender()
        if not isinstance(button, QToolButton):
            return
        mode = button.property('align-mode') or 'center'
        self.typeset_alignment = mode
        self._update_alignment_buttons()
        self._apply_active_typeset_to_selected()
        self._update_typeset_defaults_from_panel()
        self._update_typeset_preview()

    def _on_orientation_button_toggled(self, checked):
        if not checked:
            return
        button = self.sender()
        if not isinstance(button, QToolButton):
            return
        mode = button.property('orientation-mode') or 'horizontal'
        self.typeset_orientation = mode
        self._update_orientation_buttons()
        self._apply_active_typeset_to_selected()
        self._update_typeset_defaults_from_panel()
        self._update_typeset_preview()

    def _update_alignment_buttons(self):
        if not all(getattr(self, name, None) for name in ('align_left_button', 'align_center_button', 'align_right_button')):
            return
        mapping = {
            'left': self.align_left_button,
            'center': self.align_center_button,
            'right': self.align_right_button,
        }
        for mode, button in mapping.items():
            with QSignalBlocker(button):
                button.setChecked(self.typeset_alignment == mode)

    def _update_orientation_buttons(self):
        if not all(getattr(self, name, None) for name in ('orientation_horizontal_button', 'orientation_vertical_button')):
            return
        mapping = {
            'horizontal': self.orientation_horizontal_button,
            'vertical': self.orientation_vertical_button,
        }
        if getattr(self, 'orientation_vertical_upright_button', None) is not None:
            mapping['vertical_upright'] = self.orientation_vertical_upright_button
        for mode, button in mapping.items():
            with QSignalBlocker(button):
                button.setChecked(self.typeset_orientation == mode)

    def _update_color_button(self):
        try:
            if not getattr(self, 'color_button', None):
                return
            color = self.typeset_color if isinstance(self.typeset_color, QColor) else QColor(self.typeset_color)
            if not color.isValid():
                self.color_button.setStyleSheet("")
                return
            luminance = 0.299 * color.red() + 0.587 * color.green() + 0.114 * color.blue()
            text_color = '#000000' if luminance > 160 else '#f3f6fb'
            self.color_button.setStyleSheet(
                f"QPushButton {{ background-color: {color.name()}; color: {text_color}; border: 1px solid {theme.COLORS['border']}; border-radius: 6px; padding: 6px 12px; }}"
                f" QPushButton:hover {{ border-color: {theme.COLORS['accent']}; }}"
            )
        except Exception:
            traceback.print_exc()

    def _update_outline_color_button(self):
        try:
            if not getattr(self, 'outline_color_button', None):
                return
            color = self.typeset_outline_color if isinstance(self.typeset_outline_color, QColor) else QColor(self.typeset_outline_color)
            if not color.isValid():
                self.outline_color_button.setStyleSheet("")
                return
            luminance = 0.299 * color.red() + 0.587 * color.green() + 0.114 * color.blue()
            text_color = '#000000' if luminance > 160 else '#f3f6fb'
            self.outline_color_button.setStyleSheet(
                f"QPushButton {{ background-color: {color.name()}; color: {text_color}; border: 1px solid {theme.COLORS['border']}; border-radius: 6px; padding: 6px 12px; }}"
                f" QPushButton:hover {{ border-color: {theme.COLORS['accent']}; }}"
            )
        except Exception:
            traceback.print_exc()

    def _refresh_outline_controls_enabled(self):
        enabled = bool(self.typeset_outline_enabled)
        if getattr(self, 'outline_color_button', None):
            self.outline_color_button.setEnabled(enabled)
        if getattr(self, 'outline_width_spin', None):
            self.outline_width_spin.setEnabled(enabled)

    def _on_outline_width_changed(self, value):
            try:
                width = float(value)
            except Exception:
                width = self.typeset_outline_width
            self.typeset_outline_width = max(0.0, min(width, 12.0))
            self._persist_typeset_preferences()
            self._apply_active_typeset_to_selected()
            self._update_typeset_defaults_from_panel()
            self._update_typeset_preview()

    def import_font(self):
        if not self.font_manager:
            return
        dialog_dir = self.font_manager.font_dir if hasattr(self.font_manager, 'font_dir') else os.getcwd()
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "Import Fonts",
            dialog_dir,
            "Font Files (*.ttf *.otf *.ttc *.otc)"
        )
        if not files:
            return

        added = []
        skipped = []
        for path in files:
            display = os.path.splitext(os.path.basename(path))[0]
            try:
                name = self.font_manager.import_font(path)
                added.append(name)
            except FileExistsError:
                skipped.append(f"Font '{display}' already exists.")
            except ValueError as exc:
                skipped.append(f"{display}: {exc}")
            except RuntimeError as exc:
                skipped.append(f"{display}: {exc}")
            except Exception as exc:
                skipped.append(f"{display}: {exc}")

        preferred = added[-1] if added else None
        self._populate_typeset_font_dropdown(preferred)
        if added:
            self.typeset_font = self._build_current_font()
            self._update_typeset_preview()
            self.show_toast("Fonts imported", f"Imported {len(added)} font(s): " + ", ".join(added), kind="success", timeout_ms=5000)
        if skipped:
            self.show_banner("fonts-skipped", "Fonts skipped", "\n".join(skipped), kind="warning")

    def choose_color(self):
        color = QColorDialog.getColor(self.typeset_color, self)
        if color.isValid():
            self.typeset_color = color
            self._update_color_button()
            if self.selected_typeset_area:
                self._apply_manual_text_color_to_area(self.selected_typeset_area, color)
            self._apply_active_typeset_to_selected()
            self._update_typeset_defaults_from_panel()
            self._update_typeset_preview()

    def choose_outline_color(self):
        current = self.typeset_outline_color if isinstance(self.typeset_outline_color, QColor) else QColor(self.typeset_outline_color)
        color = QColorDialog.getColor(current if current.isValid() else QColor('#000000'), self)
        if color.isValid():
            self.typeset_outline_color = color
            self._update_outline_color_button()
            self._persist_typeset_preferences()
            self._apply_active_typeset_to_selected()
            self._update_typeset_defaults_from_panel()
            self._update_typeset_preview()

    def unzoom_coords(self, selection_obj, as_point=False):
        pixmap = self.image_label.pixmap()
        if not pixmap or pixmap.isNull(): return None
        label_size = self.image_label.size(); pixmap_size = pixmap.size()
        offset_x = max(0, (label_size.width() - pixmap_size.width()) // 2)
        offset_y = max(0, (label_size.height() - pixmap_size.height()) // 2)
        if as_point and isinstance(selection_obj, QPoint):
            unzoomed_x = int((selection_obj.x() - offset_x) / self.zoom_factor)
            unzoomed_y = int((selection_obj.y() - offset_y) / self.zoom_factor)
            return QPoint(unzoomed_x, unzoomed_y)
        if isinstance(selection_obj, QRect):
            unzoomed_x = int((selection_obj.x() - offset_x) / self.zoom_factor); unzoomed_y = int((selection_obj.y() - offset_y) / self.zoom_factor)
            unzoomed_width = int(selection_obj.width() / self.zoom_factor); unzoomed_height = int(selection_obj.height() / self.zoom_factor)
            return QRect(unzoomed_x, unzoomed_y, unzoomed_width, unzoomed_height)
        elif isinstance(selection_obj, list):
            unzoomed_points = []
            for p in selection_obj:
                unzoomed_x = int((p.x() - offset_x) / self.zoom_factor); unzoomed_y = int((p.y() - offset_y) / self.zoom_factor)
                unzoomed_points.append(QPoint(unzoomed_x, unzoomed_y))
            polygon = QPolygon(unzoomed_points)
            return polygon, polygon.boundingRect()
        return None

    def process_rect_area(self, selection_rect):
        if self.is_in_confirmation_mode:
            unzoomed_rect = self.unzoom_coords(selection_rect)
            if not unzoomed_rect: return
            poly = QPolygon(unzoomed_rect)
            resolved_key = self._resolve_detection_key(self.get_current_data_key()) or self.get_current_data_key()
            if resolved_key:
                if resolved_key not in self.detected_items_map:
                    self.detected_items_map[resolved_key] = []
                # Menambahkan sebagai item baru yang terdeteksi secara manual
                new_item = {'polygon': poly, 'text': None} # Teks akan di-OCR nanti
                self.detected_items_map[resolved_key].append(new_item)
                self.image_label.set_detected_items(self.detected_items_map[resolved_key])
                self.update_confirmation_button_text()
            self.image_label.clear_selection()
            return

        if self.is_processing_selection: return

        mode = self.selection_mode_combo.currentText()
        self.is_processing_selection = True
        try:
            if not self.current_image_pil: return
            unzoomed_rect = self.unzoom_coords(selection_rect)
            if not unzoomed_rect or unzoomed_rect.width() <= 0 or unzoomed_rect.height() <= 0: return

            if "Manual Text" in mode:
                self.start_manual_input(rect=unzoomed_rect)
                return

            self._queue_ocr_translate_rect(unzoomed_rect)
        finally:
            self.is_processing_selection = False

    def process_polygon_area(self, scaled_points):
        if self.is_in_confirmation_mode:
            result = self.unzoom_coords(scaled_points)
            if not result: return
            unzoomed_polygon, _ = result
            resolved_key = self._resolve_detection_key(self.get_current_data_key()) or self.get_current_data_key()
            if resolved_key:
                if resolved_key not in self.detected_items_map:
                    self.detected_items_map[resolved_key] = []
                new_item = {'polygon': unzoomed_polygon, 'text': None}
                self.detected_items_map[resolved_key].append(new_item)
                self.image_label.set_detected_items(self.detected_items_map[resolved_key])
                self.update_confirmation_button_text()
            self.image_label.clear_selection()
            return

        if self.is_processing_selection: return
        
        mode = self.selection_mode_combo.currentText()
        result = self.unzoom_coords(scaled_points)
        if not result: return
        unzoomed_polygon, unzoomed_bbox = result

        if "Manual Text" in mode:
            if not unzoomed_bbox or unzoomed_bbox.width() <= 0 or unzoomed_bbox.height() <= 0:
                return
            self.start_manual_input(rect=unzoomed_bbox, polygon=unzoomed_polygon)
            return
        
        self.process_confirmed_polygon(unzoomed_polygon, unzoomed_bbox)


    def process_confirmed_polygon(self, unzoomed_polygon, unzoomed_bbox=None, pre_detected_text=None, settings_override=None):
        """
        Memproses poligon yang koordinatnya sudah dalam sistem gambar penuh (unzoomed).
        """
        if self.is_processing_selection: return
        self.is_processing_selection = True

        try:
            if not self.current_image_pil: return

            if not unzoomed_bbox:
                unzoomed_bbox = unzoomed_polygon.boundingRect()

            if not unzoomed_bbox or unzoomed_bbox.width() <= 0 or unzoomed_bbox.height() <= 0:
                return

            cropped_pil_img = self.current_image_pil.crop((unzoomed_bbox.x(), unzoomed_bbox.y(), unzoomed_bbox.right(), unzoomed_bbox.bottom()))
            cropped_cv_img = cv2.cvtColor(np.array(cropped_pil_img), cv2.COLOR_RGB2BGR)
            mask = np.zeros(cropped_cv_img.shape[:2], dtype=np.uint8)
            relative_poly_points = [QPoint(p.x() - unzoomed_bbox.x(), p.y() - unzoomed_bbox.y()) for p in unzoomed_polygon]
            cv_poly_points = np.array([[p.x(), p.y()] for p in relative_poly_points], dtype=np.int32)
            cv2.fillPoly(mask, [cv_poly_points], 255)
            white_bg = np.full(cropped_cv_img.shape, 255, dtype=np.uint8)
            fg = cv2.bitwise_and(cropped_cv_img, cropped_cv_img, mask=mask)
            bg = cv2.bitwise_and(white_bg, white_bg, mask=cv2.bitwise_not(mask))
            img_for_ocr = cv2.add(fg, bg)

            # Gunakan current data key yang benar (bisa berbeda dari yang sedang ditampilkan)
            current_data_key = self.get_current_data_key()

            job = {
                'image_path': current_data_key,  # Pastikan ini path yang benar
                'rect': unzoomed_bbox,
                'polygon': unzoomed_polygon,
                'cropped_cv_img': img_for_ocr,
                'settings': settings_override if settings_override is not None else self.get_current_settings(),
                'text': pre_detected_text # Tambahkan teks yang sudah di-OCR jika ada
            }

            batch_cb = getattr(self, 'batch_mode_checkbox', None)
            if batch_cb is not None and batch_cb.isChecked():
                self.add_to_batch_queue(job)
            else:
                self.add_job_to_queue(job)
        finally:
            self.is_processing_selection = False
        
    def start_manual_input(self, rect, polygon=None):
        if rect is None:
            return
        current_settings = self.get_current_settings()
        dialog = ManualTextDialog(default_inpaint=current_settings.get('use_inpaint', True), parent=self)
        if dialog.exec_() != QDialog.Accepted:
            self.statusBar().showMessage("Manual text cancelled.", 2500)
            self.image_label.clear_selection()
            return

        manual_text = dialog.get_text().strip()
        if not manual_text:
            self.statusBar().showMessage("Manual text cancelled (empty input).", 2500)
            self.image_label.clear_selection()
            return

        manual_inpaint = dialog.use_inpainting()
        manual_rect = QRect(rect)
        manual_area = self._create_typeset_area(
            manual_rect,
            manual_text,
            current_settings,
            polygon=polygon,
            original_text="Manual Input",
            manual_inpaint=manual_inpaint,
            is_manual=True
        )

        current_key = self.get_current_data_key()
        # Push snapshot SEBELUM tambah area (agar bisa di-undo)
        snippet = manual_text[:20] + ('…' if len(manual_text) > 20 else '') if manual_text else ''
        self._push_undo_snapshot(f"Add Manual: {snippet}" if snippet else "Add Manual Area")
        self.typeset_areas.append(manual_area)
        self.set_selected_area(manual_area, notify=True)
        self.redo_stack = []
        if current_key:
            self._update_typeset_record(
                current_key,
                areas=list(self.typeset_areas),
                redo=[],
            )

        record = self.register_history_entry(current_key, manual_area, "Manual Input", manual_text)
        if record is not None:
            record['manual'] = True

        self.redraw_all_typeset_areas()
        self.update_undo_redo_buttons_state()
        self.refresh_history_views()
        self.statusBar().showMessage("Manual text added.", 3000)
        self.image_label.clear_selection()
        self.update_pen_tool_buttons_visibility(False)

    def set_transform_preview_active(self, active: bool):
        """Toggle lightweight rendering mode while the user drags or rotates a text area."""
        active = bool(active)
        previous = self.is_transform_preview
        if previous == active:
            return
        self.is_transform_preview = active
        if active:
            if not self._prepare_transform_preview_base():
                self._transform_preview_pixmap = None
        else:
            self._transform_preview_pixmap = None
        try:
            if active or previous:
                self.schedule_typeset_redraw(0)
        except Exception:
            pass

    def _prepare_transform_preview_base(self):
        """Render all areas except the selected one into a cached pixmap for smoother previews."""
        selected = self.selected_typeset_area
        if not self.original_pixmap or not selected:
            self._transform_preview_pixmap = None
            return False
        if selected not in self.typeset_areas:
            self._transform_preview_pixmap = None
            return False

        self.paint_mutex.lock()
        try:
            base_pixmap = self.original_pixmap.copy()
            painter = QPainter(base_pixmap)
            painter.setRenderHint(QPainter.Antialiasing, True)
            painter.setRenderHint(QPainter.TextAntialiasing, True)
            painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
            settings = self.get_current_settings()
            try:
                for area in list(self.typeset_areas):
                    if area is selected:
                        continue
                    if not getattr(area, 'visible', True):
                        continue
                    self.draw_single_area(painter, area, self.current_image_pil, for_saving=False, settings=settings)
            finally:
                try:
                    painter.end()
                except Exception:
                    pass
            self._transform_preview_pixmap = base_pixmap
            return True
        except Exception as exc:
            self._transform_preview_pixmap = None
            print(f"Failed to prepare transform preview base: {exc}")
            return False
        finally:
            self.paint_mutex.unlock()

    def get_background_color(self, full_cv_image, rect):
        if rect.width() <= 0 or rect.height() <= 0:
            return QColor(Qt.white)

        bubble_content = full_cv_image[rect.top():rect.bottom(), rect.left():rect.right()]

        h, w, _ = bubble_content.shape
        if h == 0 or w == 0:
            return QColor(Qt.white)

        gray_content = cv2.cvtColor(bubble_content, cv2.COLOR_BGR2GRAY)
        gray_content = cv2.GaussianBlur(gray_content, (5, 5), 0)

        try:
            _, mask = cv2.threshold(gray_content, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        except cv2.error:
            mean_val = cv2.mean(bubble_content)
            return QColor(int(mean_val[2]), int(mean_val[1]), int(mean_val[0]))

        if cv2.countNonZero(mask) < mask.size / 2:
            mask = cv2.bitwise_not(mask)

        mean_color_bgr = cv2.mean(bubble_content, mask=mask)
        return QColor(int(mean_color_bgr[2]), int(mean_color_bgr[1]), int(mean_color_bgr[0]))

    def _auto_text_color_for_base(self, base_color: QColor) -> QColor:
        """Return white or black based on luminance threshold (128).

        Use formula: brightness = 0.299*R + 0.587*G + 0.114*B
        """
        try:
            if not isinstance(base_color, QColor) or not base_color.isValid():
                return QColor(0, 0, 0)
            r = base_color.red()
            g = base_color.green()
            b = base_color.blue()
            brightness = 0.299 * r + 0.587 * g + 0.114 * b
            threshold = 128
            try:
                threshold = int(SETTINGS.get('cleanup', {}).get('text_color_threshold', 128))
            except Exception:
                threshold = 128
            if brightness < threshold:
                return QColor(255, 255, 255)
            return QColor(0, 0, 0)
        except Exception:
            return QColor(0, 0, 0)

    def _area_uses_auto_text_color(self, area) -> bool:
        default_value = bool(SETTINGS.get('cleanup', {}).get('auto_text_color', True))
        try:
            if area is not None and hasattr(area, 'get_override'):
                return bool(area.get_override('use_auto_text_color', default_value))
        except Exception:
            pass
        return default_value

    def _run_onnx_inference(self, model_key, full_cv_image, settings=None):
        if not self.is_onnx_available: return None
        model_info = self.dl_models[model_key]
        if model_info['instance'] is None:
            if not os.path.exists(model_info['path']): return None
            try: 
                # [BARU] Pilih provider CPU/GPU
                providers = ['CPUExecutionProvider']
                use_gpu = False
                if settings is not None:
                    use_gpu = settings.get('use_gpu', self.is_gpu_available)
                elif getattr(self, 'use_gpu_checkbox', None) is not None:
                    use_gpu = self.use_gpu_checkbox.isChecked()
                else:
                    use_gpu = bool(self.is_gpu_available)
                if use_gpu and self.is_gpu_available:
                    providers.insert(0, 'CUDAExecutionProvider')
                model_info['instance'] = onnxruntime.InferenceSession(model_info['path'], providers=providers)
            except Exception as e: print(f"Error loading ONNX model: {e}"); return None

        session = model_info['instance']
        try:
            input_name = session.get_inputs()[0].name
            input_shape = session.get_inputs()[0].shape

            try: model_h, model_w = int(input_shape[2]), int(input_shape[3])
            except (TypeError, ValueError): model_h, model_w = 512, 512

            original_h, original_w, _ = full_cv_image.shape
            img_rgb = cv2.cvtColor(full_cv_image, cv2.COLOR_BGR2RGB)
            resized_img = cv2.resize(img_rgb, (model_w, model_h))

            input_tensor = (resized_img / 255.0).astype(np.float32).transpose(2, 0, 1)
            input_tensor = np.expand_dims(input_tensor, axis=0)

            ort_inputs = {input_name: input_tensor}
            ort_outs = session.run(None, ort_inputs)

            output_array = ort_outs[0]
            if output_array.ndim == 4: mask = output_array[0, 0, :, :]
            elif output_array.ndim == 3: mask = output_array[0, :, :]
            else: raise ValueError(f"Unexpected model output dimension: {output_array.ndim}")

            mask = cv2.resize(mask, (original_w, original_h), interpolation=cv2.INTER_LINEAR)
            binary_mask = (mask > 0.5).astype(np.uint8) * 255
            # Output YOLO-seg mentah (tensor deteksi, bukan mask) menghasilkan mask
            # yang hampir seluruhnya putih — anggap tidak valid.
            if binary_mask.mean() > 0.9 * 255:
                print("ONNX bubble mask covers nearly the whole page; output is not a raw segmentation mask. Ignoring.")
                return None
            return binary_mask
        except Exception as e:
            print(f"Error during ONNX inference: {e}"); return None

    def _run_yolov8_inference(self, model_key, full_cv_image, settings=None):
        if not self.is_yolo_available: return None
        model_info = self.dl_models[model_key]
        if model_info['instance'] is None:
            if not os.path.exists(model_info['path']): return None
            try: model_info['instance'] = YOLO(model_info['path'])
            except Exception as e: print(f"Error loading YOLO model: {e}"); return None

        model = model_info['instance']
        try:
            # [BARU] Pilih device CPU/GPU
            use_gpu = False
            if settings is not None:
                use_gpu = settings.get('use_gpu', self.is_gpu_available)
            elif getattr(self, 'use_gpu_checkbox', None) is not None:
                use_gpu = self.use_gpu_checkbox.isChecked()
            else:
                use_gpu = bool(self.is_gpu_available)
            device = "cuda" if use_gpu and self.is_gpu_available else "cpu"
            results = model(full_cv_image, verbose=False, device=device)
            if not results: return None

            result = results[0]
            final_mask = np.zeros((full_cv_image.shape[0], full_cv_image.shape[1]), dtype=np.uint8)
            if result.masks is not None:
                for mask_tensor in result.masks.data:
                    mask_np = mask_tensor.cpu().numpy().astype(np.uint8) * 255
                    if mask_np.shape != final_mask.shape:
                        mask_np = cv2.resize(mask_np, (final_mask.shape[1], final_mask.shape[0]), interpolation=cv2.INTER_NEAREST)
                    final_mask = cv2.bitwise_or(final_mask, mask_np)
            elif result.boxes is not None and len(result.boxes) > 0:
                # Model deteksi box (mis. Ogkalu) tidak punya mask segmentasi;
                # gunakan bounding box sebagai area bubble.
                for xyxy in result.boxes.xyxy:
                    coords = xyxy.cpu().numpy()
                    x1, y1, x2, y2 = (int(coords[0]), int(coords[1]), int(coords[2]), int(coords[3]))
                    cv2.rectangle(final_mask, (x1, y1), (x2, y2), 255, -1)
            else:
                return None

            if not final_mask.any(): return None
            return final_mask
        except Exception as e:
            print(f"Error during YOLO inference: {e}"); return None

    BUBBLE_MODEL_URLS = {
        'kitsumed_onnx': ("https://huggingface.co/kitsumed/yolov8m_seg-speech-bubble/resolve/main/model_dynamic.onnx", "~109MB"),
        'kitsumed_pt':   ("https://huggingface.co/kitsumed/yolov8m_seg-speech-bubble/resolve/main/model.pt", "~55MB"),
        'ogkalu_pt':     ("https://huggingface.co/ogkalu/comic-speech-bubble-detector-yolov8m/resolve/main/comic-speech-bubble-detector.pt", "~52MB"),
    }

    def _download_model_file(self, url, model_path, callback=None, title="Unduh Model"):
        progress_dlg = QProgressDialog(f"Mengunduh {os.path.basename(model_path)} dari Hugging Face...", "Batal", 0, 100, self)
        progress_dlg.setWindowModality(Qt.WindowModal)
        progress_dlg.setWindowTitle(title)
        progress_dlg.setStyleSheet(theme.progress_dialog_qss())
        progress_dlg.show()

        self._downloader_worker = FileDownloadWorker(url, model_path)

        def on_progress(percent, msg):
            progress_dlg.setValue(percent)
            progress_dlg.setLabelText(msg)

        def on_finished(success, msg):
            progress_dlg.close()
            if success:
                self.show_toast("Model downloaded", f"{os.path.basename(model_path)} berhasil diunduh.", kind="success")
                if callback:
                    callback()
            elif msg != "Cancelled":
                self.show_banner("model-download-error", "Model download failed", msg, kind="error")

        self._downloader_worker.progress.connect(on_progress)
        self._downloader_worker.finished.connect(on_finished)
        progress_dlg.canceled.connect(self._downloader_worker.cancel)
        self._downloader_worker.start()

    def draw_single_area(self, painter, area, source_pil_image, for_saving=False, settings=None):
        if not area or not getattr(area, 'visible', True):
            return
        try:
            painter.setRenderHint(QPainter.Antialiasing, True)
            painter.setRenderHint(QPainter.TextAntialiasing, True)
            painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
            old_opacity = painter.opacity()
            opacity = getattr(area, 'opacity', 1.0)
            painter.setOpacity(old_opacity * opacity)
            try:
                self._draw_single_area_impl(painter, area, source_pil_image, for_saving=for_saving, settings=settings)
            finally:
                painter.setOpacity(old_opacity)
        except Exception:
            traceback.print_exc()

    def _draw_single_area_impl(self, painter, area, source_pil_image, for_saving=False, settings=None):
        if settings is None:
            settings = self.get_current_settings()
        notes = area.review_notes if isinstance(getattr(area, "review_notes", {}), dict) else {}

        default_inpaint = self._default_cleanup_value('use_inpaint')
        default_background_box = self._default_cleanup_value('use_background_box')

        manual_inpaint_override = notes.get("manual_inpaint")
        if manual_inpaint_override is not None:
            use_inpaint = bool(manual_inpaint_override)
        else:
            use_inpaint = bool(area.get_override('use_inpaint', default_inpaint))
        use_box = bool(area.get_override('use_background_box', default_background_box))

        img_width, img_height = source_pil_image.size
        def _clamp_rect(raw_rect):
            if raw_rect is None:
                return QRect()
            safe_x = int(round(max(0, min(raw_rect.x(), img_width - 1))))
            safe_y = int(round(max(0, min(raw_rect.y(), img_height - 1))))
            safe_width = int(round(max(1, min(raw_rect.width(), img_width - safe_x))))
            safe_height = int(round(max(1, min(raw_rect.height(), img_height - safe_y))))
            return QRect(safe_x, safe_y, safe_width, safe_height)

        text_rect = _clamp_rect(area.get_text_rect())
        cleanup_rect = _clamp_rect(area.get_cleanup_rect())
        if text_rect.width() <= 0 or text_rect.height() <= 0:
            return
        area.rect = text_rect
        area.set_cleanup_rect(cleanup_rect)

        def _clamp_polygon(poly):
            if not poly:
                return None
            clamped_points = []
            for pt in poly:
                clamped_points.append(
                    QPoint(
                        int(round(max(0, min(pt.x(), img_width - 1)))),
                        int(round(max(0, min(pt.y(), img_height - 1))))
                    )
                )
            return QPolygon(clamped_points) if clamped_points else None

        text_polygon = _clamp_polygon(getattr(area, 'polygon', None))
        cleanup_polygon = _clamp_polygon(area.get_cleanup_polygon() or getattr(area, 'polygon', None))
        area.polygon = text_polygon
        area.set_cleanup_polygon(cleanup_polygon)

        skip_heavy_cleanup = bool(self.is_transform_preview and not for_saving)
        if skip_heavy_cleanup:
            use_inpaint = False
            self._draw_preview_area(painter, area, use_box, settings=settings)
            return

        cleanup_rect = area.get_cleanup_rect()
        cleanup_polygon = area.get_cleanup_polygon()
        text_rect = area.get_text_rect()

        cv_original = None
        if use_inpaint or use_box:
            cv_original = cv2.cvtColor(np.array(source_pil_image), cv2.COLOR_RGB2BGR)
            img_height, img_width = cv_original.shape[:2]

            # 1. Buat mask dari bentuk area (polygon atau rectangle)
            base_mask = np.zeros(cv_original.shape[:2], dtype=np.uint8)
            if cleanup_polygon:
                cv_poly_points = np.array([[p.x(), p.y()] for p in cleanup_polygon], dtype=np.int32)
                cv2.fillPoly(base_mask, [cv_poly_points], 255)
            else:
                cv2.rectangle(base_mask,
                            (cleanup_rect.x(), cleanup_rect.y()),
                            (cleanup_rect.right(), cleanup_rect.bottom()),
                            255, -1)

            # 2. Gunakan bubble detector (skip heavy DL model on interactive GUI redraws)
            bubble_mask = self.find_speech_bubble_mask(
                cv_original,
                cleanup_rect,
                settings,
                for_saving=for_saving,
                allow_dl=bool(for_saving),
            )

            # 3. Gabungkan mask area dengan mask bubble
            combined_mask = cv2.bitwise_and(base_mask, bubble_mask) if bubble_mask is not None else base_mask

            # 4. Tambahkan padding
            padding = settings['inpaint_padding']
            kernel = np.ones((max(1, padding), max(1, padding)), np.uint8)
            final_inpaint_mask = cv2.dilate(combined_mask, kernel, iterations=1)

            # 5. Proses Inpainting
            if use_inpaint:
                inpainted_patch = None  # (x1, y1, rgb_contiguous_array)
                # Never block interactive canvas redraws on heavy AI/network inpaint engines;
                # background export workers pass for_saving=True.
                if for_saving:
                    try:
                        from src.core.inpaint import (
                            get_inpaint_manager,
                            is_engine_ready,
                            resolve_inpaint_engine_id,
                        )

                        area_engine = resolve_inpaint_engine_id(settings)
                        if (
                            area_engine not in ('opencv_ns', 'opencv_telea', 'iopaint_server')
                            and is_engine_ready(area_engine)
                        ):
                            pil_original = Image.fromarray(cv2.cvtColor(cv_original, cv2.COLOR_BGR2RGB))
                            pil_mask = Image.fromarray((final_inpaint_mask > 0).astype(np.uint8) * 255).convert("L")
                            out_pil = get_inpaint_manager().inpaint(
                                pil_original,
                                pil_mask,
                                engine_id=area_engine,
                                device=str(settings.get('inpaint_device', 'auto') or 'auto'),
                                auto_download=False,
                            )
                            rgb_full = np.ascontiguousarray(np.array(out_pil.convert("RGB")))
                            inpainted_patch = (0, 0, rgb_full)
                    except Exception as e:
                        print(f"Integrated per-area inpainting failed: {e}")
                        inpainted_patch = None

                # Fallback / fast interactive OpenCV inpaint (cropped ROI for responsiveness)
                if inpainted_patch is None:
                    try:
                        algo_map = {"OpenCV-NS": cv2.INPAINT_NS, "OpenCV-Telea": cv2.INPAINT_TELEA}
                        algo = algo_map.get(settings.get('inpaint_model_name', 'OpenCV-NS'), cv2.INPAINT_NS)
                        ys, xs = np.nonzero(final_inpaint_mask)
                        if ys.size > 0:
                            roi_pad = 24
                            x1 = max(0, int(xs.min()) - roi_pad)
                            y1 = max(0, int(ys.min()) - roi_pad)
                            x2 = min(img_width, int(xs.max()) + 1 + roi_pad)
                            y2 = min(img_height, int(ys.max()) + 1 + roi_pad)
                            roi_mask = (final_inpaint_mask[y1:y2, x1:x2] > 0).astype(np.uint8) * 255
                            roi_cv = cv2.inpaint(cv_original[y1:y2, x1:x2], roi_mask, 3, algo)
                            if roi_cv.dtype != np.uint8:
                                roi_cv = np.clip(roi_cv, 0, 255).astype(np.uint8)
                            rgb_roi = np.ascontiguousarray(cv2.cvtColor(roi_cv, cv2.COLOR_BGR2RGB))
                            inpainted_patch = (x1, y1, rgb_roi)
                    except Exception as e:
                        print(f"OpenCV inpainting also failed: {e}")
                        background_color = self.get_background_color(cv_original, cleanup_rect)
                        use_box_global = bool(area.get_override('use_background_box', default_background_box))
                        if use_box_global:
                            painter.save()
                            path = QPainterPath()
                            contours, _ = cv2.findContours(final_inpaint_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
                            for cnt in contours:
                                polygon = QPolygonF([QPoint(p[0][0], p[0][1]) for p in cnt])
                                path.addPolygon(polygon)
                            painter.setClipPath(path)
                            painter.fillRect(painter.window(), background_color)
                            painter.restore()
                            return

                # Gambar hasil inpainting
                if inpainted_patch is not None:
                    patch_x, patch_y, rgb_patch = inpainted_patch
                    h, w, ch = rgb_patch.shape
                    bytes_per_line = ch * w
                    inpainted_qimage = QImage(rgb_patch.data, w, h, bytes_per_line, QImage.Format_RGB888)

                    painter.save()
                    clip_path = QPainterPath()
                    contours, _ = cv2.findContours(final_inpaint_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
                    for cnt in contours:
                        polygon = QPolygonF([QPoint(p[0][0], p[0][1]) for p in cnt])
                        clip_path.addPolygon(polygon)
                    painter.setClipPath(clip_path)
                    painter.drawImage(patch_x, patch_y, inpainted_qimage)
                    painter.restore()

            else:
                # CLEANUP MANUAL (tanpa inpainting)
                background_color = self.get_background_color(cv_original, cleanup_rect)
                painter.save()
                path = QPainterPath()
                contours, _ = cv2.findContours(final_inpaint_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
                for cnt in contours:
                    polygon = QPolygonF([QPoint(p[0][0], p[0][1]) for p in cnt])
                    path.addPolygon(polygon)
                painter.setClipPath(path)
                painter.fillRect(painter.window(), background_color)
                painter.restore()

        # 6. Render bubble (optional) dan text
        rotation = area.get_rotation() if hasattr(area, 'get_rotation') else float(getattr(area, 'rotation', 0.0))
        text_center = text_rect.center()
        cleanup_center = cleanup_rect.center()

        if getattr(area, 'bubble_enabled', False) and use_box:
            painter.save()
            if abs(rotation) > 0.01:
                painter.translate(cleanup_center.x(), cleanup_center.y())
                painter.rotate(rotation)
                painter.translate(-cleanup_center.x(), -cleanup_center.y())
            self.draw_area_bubble(painter, area)
            painter.restore()

        # Tentukan warna teks otomatis
        use_auto = self._area_uses_auto_text_color(area)

        # Tetapkan/bersihkan auto text color sesuai setting
        if use_auto:
            def _sample_bg_color():
                if cv_original is not None:
                    return self.get_background_color(cv_original, text_rect)
                crop_pil = source_pil_image.crop((
                    text_rect.left(),
                    text_rect.top(),
                    text_rect.left() + text_rect.width(),
                    text_rect.top() + text_rect.height(),
                ))
                crop_bgr = cv2.cvtColor(np.array(crop_pil), cv2.COLOR_RGB2BGR)
                return self.get_background_color(crop_bgr, QRect(0, 0, crop_bgr.shape[1], crop_bgr.shape[0]))

            if not use_box:
                bg_col = _sample_bg_color()
                area._auto_text_color = self._auto_text_color_for_base(bg_col)
            else:
                bubble_fill = area.get_bubble_fill_color() if getattr(area, 'bubble_enabled', False) else None
                if bubble_fill and bubble_fill.isValid():
                    area._auto_text_color = self._auto_text_color_for_base(bubble_fill)
                else:
                    bg_col = _sample_bg_color()
                    area._auto_text_color = self._auto_text_color_for_base(bg_col)
        else:
            if hasattr(area, '_auto_text_color'):
                delattr(area, '_auto_text_color')

        painter.save()
        if abs(rotation) > 0.01:
            painter.translate(text_center.x(), text_center.y())
            painter.rotate(rotation)
            painter.translate(-text_center.x(), -text_center.y())
        if not use_box:
            default_constrain = self._default_cleanup_value('constrain_text')
            constrain_text = bool(area.get_override('constrain_text', default_constrain))
            if constrain_text:
                self.draw_area_text(painter, area)
            else:
                self.draw_area_text_plain(painter, area)
        else:
            self.draw_area_text(painter, area)
        painter.restore()

    def _draw_preview_area(self, painter, area, use_box, settings=None):
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        rotation = area.get_rotation() if hasattr(area, 'get_rotation') else float(getattr(area, 'rotation', 0.0))
        text_rect = area.get_text_rect()
        cleanup_rect = area.get_cleanup_rect()
        text_center = text_rect.center()
        cleanup_center = cleanup_rect.center()
        if not self._area_uses_auto_text_color(area) and hasattr(area, '_auto_text_color'):
            try:
                delattr(area, '_auto_text_color')
            except Exception:
                pass

        painter.save()
        try:
            if getattr(area, 'bubble_enabled', False) and use_box:
                painter.save()
                try:
                    if abs(rotation) > 0.01:
                        painter.translate(cleanup_center.x(), cleanup_center.y())
                        painter.rotate(rotation)
                        painter.translate(-cleanup_center.x(), -cleanup_center.y())
                    self.draw_area_bubble(painter, area)
                finally:
                    painter.restore()

            painter.save()
            try:
                if abs(rotation) > 0.01:
                    painter.translate(text_center.x(), text_center.y())
                    painter.rotate(rotation)
                    painter.translate(-text_center.x(), -text_center.y())

                if use_box:
                    self.draw_area_text(painter, area)
                else:
                    default_constrain = self._default_cleanup_value('constrain_text')
                    constrain_text = bool(area.get_override('constrain_text', default_constrain))
                    if constrain_text:
                        self.draw_area_text(painter, area)
                    else:
                        self.draw_area_text_plain(painter, area)
            finally:
                painter.restore()
        finally:
            painter.restore()

    def _ideal_outline_color(self, base_color: QColor) -> QColor:
        if not isinstance(base_color, QColor) or not base_color.isValid():
            return QColor(0, 0, 0, 220)
        luminance = 0.299 * base_color.red() + 0.587 * base_color.green() + 0.114 * base_color.blue()
        if luminance > 160:
            return QColor(0, 0, 0, 220)
        return QColor(255, 255, 255, 220)

    def _outline_for_text_color(self, text_color: QColor) -> QColor:
        """Choose outline color based on the text color using luminance rules.

        - If text is pure white, outline black.
        - If text is pure black, outline white.
        - Otherwise compute luminance (0..1). If luminance > 0.5 -> dark outline; else light outline.
        """
        try:
            if not isinstance(text_color, QColor) or not text_color.isValid():
                return QColor(0, 0, 0, 220)
            r = text_color.red() / 255.0
            g = text_color.green() / 255.0
            b = text_color.blue() / 255.0
            # special cases
            if int(text_color.red()) == 255 and int(text_color.green()) == 255 and int(text_color.blue()) == 255:
                return QColor(0, 0, 0, 220)
            if int(text_color.red()) == 0 and int(text_color.green()) == 0 and int(text_color.blue()) == 0:
                return QColor(255, 255, 255, 220)
            # calculate luminance per Rec. 709
            luminance = 0.2126 * r + 0.7152 * g + 0.0722 * b
            if luminance > 0.5:
                # bright text => dark outline
                return QColor(0, 0, 0, 220)
            else:
                return QColor(255, 255, 255, 220)
        except Exception:
            return QColor(0, 0, 0, 220)

    def _expand_with_outline(self, image: QImage, outline_color: QColor | None = None, radius: float = 2.0, opacity: float = 1.0) -> QImage:
        try:
            radius = float(radius)
        except Exception:
            radius = 2.0
        if image.isNull() or radius <= 0.0:
            return image
        base = image
        if image.format() != QImage.Format_ARGB32_Premultiplied:
            base = image.convertToFormat(QImage.Format_ARGB32_Premultiplied)
        outline_color = outline_color or QColor(0, 0, 0, 220)
        if not outline_color.isValid():
            outline_color = QColor(0, 0, 0, 220)
        # Create an image filled with the outline color, then use composition
        # to apply the base image's alpha channel to that colored image.
        # Using CompositionMode_DestinationIn will keep destination pixels
        # only where the source (base) has alpha, effectively applying
        # the alpha mask without relying on alphaChannel()/setAlphaChannel().
        outline = QImage(base.size(), QImage.Format_ARGB32_Premultiplied)
        outline.fill(outline_color.rgba())
        comp = QPainter(outline)
        try:
            comp.setCompositionMode(QPainter.CompositionMode_DestinationIn)
            comp.drawImage(0, 0, base)
        finally:
            comp.end()
        radius_px = max(1, int(math.ceil(radius)))
        expanded = QImage(base.width() + radius_px * 2, base.height() + radius_px * 2, QImage.Format_ARGB32_Premultiplied)
        expanded.fill(Qt.transparent)
        painter = QPainter(expanded)
        painter.setOpacity(max(0.1, min(1.0, float(opacity))))
        offsets = [
            QPoint(dx, dy)
            for dx in range(-radius_px, radius_px + 1)
            for dy in range(-radius_px, radius_px + 1)
            if (dx != 0 or dy != 0) and math.hypot(dx, dy) <= radius + 0.25
        ]
        for offset in offsets:
            painter.drawImage(radius_px + offset.x(), radius_px + offset.y(), outline)
        painter.setOpacity(1.0)
        painter.drawImage(radius_px, radius_px, base)
        painter.end()
        return expanded

    def _render_text_glyph(self, painter: QPainter, char: str, font: QFont, color: QColor | str, position: QPointF, area=None, draw_mode='both', gradient_rect: QRectF | None = None):
        if not char:
            return
        if char.isspace():
            return
        qcolor = QColor(color) if not isinstance(color, QColor) else QColor(color)
        if not qcolor.isValid():
            qcolor = QColor('#000000')
        path = QPainterPath()
        path.addText(position, font, char)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)
        
        # --- 1. Vector Drop Shadow ---
        if draw_mode in ('both', 'outline'):
            if area is not None and getattr(area, 'shadow_enabled', False):
                s_color = QColor(getattr(area, 'shadow_color', '#000000'))
                s_blur = float(getattr(area, 'shadow_blur', 4.0))
                s_opacity = float(getattr(area, 'shadow_opacity', 0.7))
                s_dx = float(getattr(area, 'shadow_offset_x', 3.0))
                s_dy = float(getattr(area, 'shadow_offset_y', 3.0))
                s_color.setAlphaF(s_opacity)
                
                shadow_pos = position + QPointF(s_dx, s_dy)
                shadow_path = QPainterPath()
                shadow_path.addText(shadow_pos, font, char)
                
                if s_blur > 0.0:
                    steps = 5
                    for i in range(steps, 0, -1):
                        sw = s_blur * (i / steps) * 2.0
                        op = s_opacity * (1.0 - (i / steps)) * 0.5
                        c = QColor(s_color)
                        c.setAlphaF(op)
                        spen = QPen(c)
                        spen.setWidthF(sw)
                        spen.setJoinStyle(Qt.RoundJoin)
                        spen.setCapStyle(Qt.RoundCap)
                        painter.strokePath(shadow_path, spen)
                        
                painter.fillPath(shadow_path, QBrush(s_color))
                
            # --- 2. Outlines & Concentric Outlines ---
            if area is not None:
                layers = getattr(area, 'outline_layers', [])
                if layers:
                    sorted_layers = sorted(layers, key=lambda x: float(x.get('width', 2.0)), reverse=True)
                    for layer in sorted_layers:
                        w = max(0.1, float(layer.get('width', 2.0)))
                        c_str = layer.get('color', '#000000')
                        c = QColor(c_str)
                        if not c.isValid():
                            c = QColor('#000000')
                        pen = QPen(c)
                        pen.setWidthF(w)
                        pen.setJoinStyle(Qt.RoundJoin)
                        pen.setCapStyle(Qt.RoundCap)
                        painter.strokePath(path, pen)
                elif getattr(area, 'has_text_outline', None) and area.has_text_outline():
                    use_auto_color = self._area_uses_auto_text_color(area)
                    area_outline_color = area.get_text_outline_color()
                    if (
                        use_auto_color
                        and not getattr(area, 'gradient_enabled', False)
                        and (area_outline_color.name() == '#000000' or not area_outline_color.isValid())
                    ):
                        outline_color = self._outline_for_text_color(qcolor)
                    else:
                        outline_color = area_outline_color
                        if not outline_color.isValid():
                            outline_color = self._outline_for_text_color(qcolor)
                    width = max(0.2, float(area.get_text_outline_width()))
                    style = area.get_text_outline_style()
                    if style == 'glow':
                        for ring in (1.9, 1.45, 1.0):
                            glow_col = QColor(outline_color)
                            alpha_scale = 0.25 if ring > 1.6 else (0.45 if ring > 1.2 else 0.72)
                            glow_col.setAlpha(max(30, min(255, int(outline_color.alpha() * alpha_scale))))
                            glow_pen = QPen(glow_col)
                            glow_pen.setWidthF(width * ring)
                            glow_pen.setJoinStyle(Qt.RoundJoin)
                            glow_pen.setCapStyle(Qt.RoundCap)
                            painter.strokePath(path, glow_pen)
                    else:
                        outline_pen = QPen(outline_color)
                        outline_pen.setWidthF(width * 2.0)
                        outline_pen.setJoinStyle(Qt.RoundJoin)
                        outline_pen.setCapStyle(Qt.RoundCap)
                        painter.strokePath(path, outline_pen)
                    
        if draw_mode not in ('both', 'fill'):
            return
            
        # --- 3. Screentone & Pattern Fill ---
        brush = QBrush(qcolor)
        if area is not None and getattr(area, 'pattern_fill_enabled', False):
            p_type = getattr(area, 'pattern_type', 'dot').lower()
            p_scale = float(getattr(area, 'pattern_scale', 1.0))
            base_size = 8
            tile_size = max(4, int(base_size * p_scale))
            pixmap = QPixmap(tile_size, tile_size)
            pixmap.fill(Qt.transparent)
            p_painter = QPainter(pixmap)
            p_painter.setRenderHint(QPainter.Antialiasing)
            p_pen = QPen(qcolor, max(1.0, 1.0 * p_scale))
            p_painter.setPen(p_pen)
            
            if p_type == 'dot':
                p_painter.setBrush(QBrush(qcolor))
                dot_rad = max(1.0, tile_size / 3.0)
                p_painter.drawEllipse(QRectF(tile_size/2.0 - dot_rad, tile_size/2.0 - dot_rad, dot_rad*2, dot_rad*2))
            elif p_type == 'line':
                p_painter.drawLine(0, tile_size, tile_size, 0)
            elif p_type == 'hatch':
                p_painter.drawLine(0, tile_size, tile_size, 0)
                p_painter.drawLine(0, 0, tile_size, tile_size)
            elif p_type == 'wave':
                path_w = QPainterPath()
                path_w.moveTo(0, tile_size / 2.0)
                path_w.quadTo(tile_size / 4.0, 0, tile_size / 2.0, tile_size / 2.0)
                path_w.quadTo(3.0 * tile_size / 4.0, tile_size, tile_size, tile_size / 2.0)
                p_painter.drawPath(path_w)
            else:
                p_painter.drawLine(0, tile_size / 2.0, tile_size, tile_size / 2.0)
                
            p_painter.end()
            brush = QBrush(pixmap)
        elif area and getattr(area, 'gradient_enabled', False):
            grad_colors = getattr(area, 'gradient_colors', None)
            valid_colors = [QColor(c) for c in (grad_colors or []) if QColor(c).isValid()]
            if len(valid_colors) >= 2:
                grect = QRectF(gradient_rect) if gradient_rect is not None and gradient_rect.isValid() else None
                if grect is None or grect.width() <= 0 or grect.height() <= 0:
                    raw_rect = area.get_text_rect() if hasattr(area, 'get_text_rect') else getattr(area, 'rect', None)
                    grect = QRectF(raw_rect) if raw_rect is not None else QRectF()
                if grect.width() > 0 and grect.height() > 0:
                    angle = float(getattr(area, 'gradient_angle', 0.0) or 0.0)
                    if hasattr(area, 'get_orientation') and area.get_orientation() == 'vertical':
                        # Vertical text draws rotated +90 deg clockwise; compensate angle so screen directions stay exact.
                        angle -= 90.0
                    rad = math.radians(angle)
                    cx, cy = grect.center().x(), grect.center().y()
                    half_span = max(
                        1.0,
                        (abs(math.cos(rad)) * grect.width() + abs(math.sin(rad)) * grect.height()) / 2.0,
                    )
                    dx = math.cos(rad) * half_span
                    dy = math.sin(rad) * half_span
                    gradient = QLinearGradient(QPointF(cx - dx, cy - dy), QPointF(cx + dx, cy + dy))
                    step = 1.0 / (len(valid_colors) - 1)
                    for i, c in enumerate(valid_colors):
                        gradient.setColorAt(min(1.0, i * step), c)
                    brush = QBrush(gradient)

        painter.fillPath(path, brush)
        if font.underline():
            fm = QFontMetrics(font)
            adv = max(0.0, float(fm.horizontalAdvance(char)))
            if adv > 0.0:
                ul_y = position.y() + max(1.0, fm.underlinePos())
                ul_h = max(1.0, float(fm.lineWidth()))
                painter.fillRect(QRectF(position.x(), ul_y, adv, ul_h), brush)

    def _layout_glyph_lines(self, area, max_width=None):
        """Extract glyph lines from area segments, optionally wrapping to max_width."""
        if max_width is not None and max_width > 0:
            doc = self._create_document_from_segments(area)
            if not doc.isEmpty():
                doc.setTextWidth(max(1.0, float(max_width)))
                doc.documentLayout()
                use_auto = self._area_uses_auto_text_color(area)
                auto_color = (
                    area._auto_text_color
                    if use_auto and hasattr(area, '_auto_text_color') and isinstance(area._auto_text_color, QColor)
                    else None
                )
                char_spacing = area.get_char_spacing()
                wrapped_lines = []
                block = doc.begin()
                while block != doc.end():
                    block_glyphs = []
                    it = block.begin()
                    while not it.atEnd():
                        fragment = it.fragment()
                        if fragment.isValid():
                            frag_text = fragment.text() or ''
                            if frag_text:
                                fmt = fragment.charFormat()
                                gfont = QFont(fmt.font())
                                gfont.setLetterSpacing(QFont.PercentageSpacing, char_spacing)
                                gcolor = auto_color if auto_color is not None else fmt.foreground().color()
                                if not gcolor.isValid():
                                    gcolor = area.get_color()
                                for ch in frag_text:
                                    block_glyphs.append({'char': ch, 'font': gfont, 'color': QColor(gcolor)})
                        it += 1
                    layout = block.layout()
                    lcount = layout.lineCount() if layout else 0
                    if lcount > 0:
                        for li in range(lcount):
                            tline = layout.lineAt(li)
                            start = tline.textStart()
                            length = tline.textLength()
                            seg_glyphs = list(block_glyphs[start : start + length])
                            if li < lcount - 1:
                                while seg_glyphs and seg_glyphs[-1]['char'] in (' ', '\t'):
                                    seg_glyphs.pop()
                            wrapped_lines.append(seg_glyphs)
                    else:
                        wrapped_lines.append(block_glyphs)
                    block = block.next()
                return wrapped_lines

        lines = []
        current_line = []
        use_auto = self._area_uses_auto_text_color(area)
        auto_color = (
            area._auto_text_color
            if use_auto and hasattr(area, '_auto_text_color') and isinstance(area._auto_text_color, QColor)
            else None
        )
        is_upright = (getattr(area, 'orientation', 'horizontal') == 'vertical_upright')
        for segment in area.get_segments():
            text_value = segment.get('text', '') or ''
            if not is_upright:
                text_value = format_heart_emoticon_lines(text_value)
            seg_font = area.segment_to_qfont(segment)
            seg_color = auto_color if auto_color is not None else area.segment_to_color(segment)
            for ch in text_value:
                if ch == '\n':
                    lines.append(current_line)
                    current_line = []
                    continue
                glyph_font = (
                    scaled_emoticon_qfont(seg_font)
                    if ch in HEART_EMOTICON_CHARS
                    else QFont(seg_font)
                )
                glyph_font.setLetterSpacing(QFont.PercentageSpacing, area.get_char_spacing())
                current_line.append({'char': ch, 'font': glyph_font, 'color': QColor(seg_color)})
        if current_line:
            lines.append(current_line)
        return lines

    def _build_upright_segment_specs(self, area):
        use_auto = self._area_uses_auto_text_color(area)
        auto_color = (
            area._auto_text_color
            if use_auto and hasattr(area, '_auto_text_color') and isinstance(area._auto_text_color, QColor)
            else None
        )
        specs = []
        for segment in area.get_segments():
            text_value = segment.get('text', '') or ''
            if not text_value:
                continue
            seg_font = area.segment_to_qfont(segment)
            seg_color = auto_color if auto_color is not None else area.segment_to_color(segment)
            underline = bool(segment.get('underline', seg_font.underline()))
            specs.append((seg_font, QColor(seg_color), underline, text_value))
        return specs

    def draw_area_text_plain(self, painter: QPainter, area, wrap_to_rect=False):
        """Render vector glyphs with full gradient, screentone, outline layers, and drop shadow support."""
        rect = QRectF(area.get_text_rect() if hasattr(area, 'get_text_rect') else area.rect)
        margins = area.get_margins()
        rect = rect.adjusted(margins['left'], margins['top'], -margins['right'], -margins['bottom'])
        if rect.width() <= 0 or rect.height() <= 0:
            return

        has_special_fill = (
            getattr(area, 'gradient_enabled', False)
            or getattr(area, 'pattern_fill_enabled', False)
            or bool(getattr(area, 'outline_layers', None))
        )
        if not has_special_fill and area and getattr(area, 'has_text_outline', None) and area.has_text_outline():
            try:
                if area.get_text_outline_style() == 'glow':
                    self._draw_rich_text_document(painter, rect, area, area.get_orientation())
                    return
            except Exception:
                pass

        orientation = area.get_orientation() if hasattr(area, 'get_orientation') else 'horizontal'
        if orientation == 'vertical_upright':
            layout = layout_vertical_upright_columns(
                self._build_upright_segment_specs(area),
                rect,
                line_spacing=area.get_line_spacing(),
                char_spacing=area.get_char_spacing(),
                alignment=area.get_alignment(),
                wrap_to_height=bool(wrap_to_rect),
            )
            placed = layout['glyphs']
            if not placed:
                return
            gradient_rect = layout['content_rect']
            painter.save()
            try:
                for g in placed:
                    self._render_text_glyph(painter, g['char'], g['font'], g['color'], g['pos'], area, draw_mode='outline', gradient_rect=gradient_rect)
                for g in placed:
                    self._render_text_glyph(painter, g['char'], g['font'], g['color'], g['pos'], area, draw_mode='fill', gradient_rect=gradient_rect)
            finally:
                painter.restore()
            return

        is_vertical = (orientation == 'vertical')
        layout_rect = (
            QRectF(
                rect.center().x() - rect.height() / 2.0,
                rect.center().y() - rect.width() / 2.0,
                rect.height(),
                rect.width(),
            )
            if is_vertical
            else rect
        )
        lines = self._layout_glyph_lines(area, max_width=layout_rect.width() if wrap_to_rect else None)
        if not lines:
            return

        metrics = self._compute_line_metrics(lines, area)
        total_height = sum(m['height'] for m in metrics)
        y_offset = layout_rect.top() + max(0.0, (layout_rect.height() - total_height) / 2.0)
        baseline = y_offset + (metrics[0]['ascent'] if metrics else 0.0)
        alignment = area.get_alignment()

        positioned = []
        min_x = min_y = float('inf')
        max_x = max_y = float('-inf')
        for idx, glyphs in enumerate(lines):
            if not glyphs:
                baseline += metrics[idx]['height']
                continue
            advances = [QFontMetrics(g['font']).horizontalAdvance(g['char']) for g in glyphs]
            total_width = sum(advances)
            if alignment == 'left':
                x = layout_rect.left()
            elif alignment == 'right':
                x = layout_rect.right() - total_width
            else:
                x = layout_rect.left() + (layout_rect.width() - total_width) / 2.0
            line_top = baseline - metrics[idx]['ascent']
            line_bottom = baseline + metrics[idx]['descent']
            min_x = min(min_x, x)
            max_x = max(max_x, x + total_width)
            min_y = min(min_y, line_top)
            max_y = max(max_y, line_bottom)
            for g, adv in zip(glyphs, advances):
                positioned.append((g['char'], g['font'], g['color'], QPointF(x, baseline)))
                x += adv
            baseline += metrics[idx]['height']

        if not positioned:
            return
        gradient_rect = (
            QRectF(min_x, min_y, max(1.0, max_x - min_x), max(1.0, max_y - min_y))
            if max_x > min_x and max_y > min_y
            else layout_rect
        )

        painter.save()
        try:
            if is_vertical:
                painter.translate(rect.center())
                painter.rotate(90)
                painter.translate(-rect.center())
            # Pass 1: Shadows and outlines behind every glyph
            for ch, f, color, pos in positioned:
                self._render_text_glyph(painter, ch, f, color, pos, area, draw_mode='outline', gradient_rect=gradient_rect)
            # Pass 2: Fills (solid, gradient, screentone) on top of outlines
            for ch, f, color, pos in positioned:
                self._render_text_glyph(painter, ch, f, color, pos, area, draw_mode='fill', gradient_rect=gradient_rect)
        finally:
            painter.restore()

    def draw_area_text(self, painter, area):
        rect = QRectF(area.get_text_rect() if hasattr(area, 'get_text_rect') else area.rect)
        margins = area.get_margins()
        rect = rect.adjusted(margins['left'], margins['top'], -margins['right'], -margins['bottom'])
        if rect.width() <= 0 or rect.height() <= 0:
            return

        # --- Smart Auto-Fitting ---
        original_segments = None
        if getattr(area, 'smart_fit_enabled', False):
            best_scale = compute_auto_font_scale(
                rect, area, min_scale=0.15, max_scale=3.5, fill_ratio=0.92
            )
            original_segments = area.text_segments
            scaled_segments = []
            for seg in original_segments:
                sc_seg = copy.deepcopy(seg)
                if 'font' in sc_seg:
                    f_info = sc_seg['font']
                    if 'pointSize' in f_info:
                        f_info['pointSize'] = f_info['pointSize'] * best_scale
                scaled_segments.append(sc_seg)
            area.text_segments = scaled_segments

        try:
            effect = area.get_effect().lower()
            orientation = area.get_orientation()

            if orientation in ('vertical', 'vertical_upright') and effect != 'none':
                effect = 'none'

            rotation = area.get_rotation() if hasattr(area, 'get_rotation') else float(getattr(area, 'rotation', 0.0))
            norm_rot = rotation % 360.0
            is_rotated = (norm_rot > 0.01 and (360.0 - norm_rot) > 0.01)

            if effect == 'none':
                if (
                    is_rotated
                    or getattr(area, 'gradient_enabled', False)
                    or getattr(area, 'pattern_fill_enabled', False)
                    or bool(getattr(area, 'outline_layers', None))
                ):
                    self.draw_area_text_plain(painter, area, wrap_to_rect=True)
                else:
                    self._draw_rich_text_document(painter, rect, area, orientation)
            else:
                self._draw_effect_text(painter, rect, area, effect)
        finally:
            if original_segments is not None:
                area.text_segments = original_segments

    def _create_document_from_segments(self, area):
        doc = QTextDocument()
        doc.setDocumentMargin(0)
        option = doc.defaultTextOption()
        align_map = {
            'center': Qt.AlignHCenter,
            'left': Qt.AlignLeft,
            'right': Qt.AlignRight,
            'justify': Qt.AlignJustify,
        }
        option.setAlignment(align_map.get(area.get_alignment(), Qt.AlignHCenter))
        doc.setDefaultTextOption(option)

        cursor = QTextCursor(doc)
        cursor.movePosition(QTextCursor.Start)
        line_spacing = max(0.6, area.get_line_spacing())
        block_format = QTextBlockFormat()
        block_format.setLineHeight(int(line_spacing * 100), QTextBlockFormat.ProportionalHeight)
        block_format.setAlignment(option.alignment())
        cursor.setBlockFormat(block_format)

        char_spacing = area.get_char_spacing()
        is_upright = (getattr(area, 'orientation', 'horizontal') == 'vertical_upright')
        first_segment = True
        for segment in area.get_segments():
            text_value = segment.get('text', '')
            if not text_value:
                continue
            if not is_upright:
                text_value = format_heart_emoticon_lines(text_value)
            fmt = QTextCharFormat()
            seg_font = area.segment_to_qfont(segment)
            seg_font.setLetterSpacing(QFont.PercentageSpacing, char_spacing)
            fmt.setFont(seg_font)
            # Allow area to inject an override color (auto-detection) via attribute
            seg_color = area.segment_to_color(segment)
            use_auto = self._area_uses_auto_text_color(area)
            if use_auto and hasattr(area, '_auto_text_color') and isinstance(area._auto_text_color, QColor):
                seg_color = area._auto_text_color

            fmt.setForeground(QBrush(seg_color))
            if segment.get('underline', False):
                fmt.setFontUnderline(True)

            heart_fmt = QTextCharFormat(fmt)
            heart_fmt.setFont(scaled_emoticon_qfont(seg_font))

            parts = text_value.split('\n')
            for idx, part in enumerate(parts):
                if not first_segment:
                    cursor.mergeBlockFormat(block_format)
                if part:
                    for chunk in HEART_EMOTICON_SPLIT_RE.split(part):
                        if not chunk:
                            continue
                        use_fmt = heart_fmt if chunk[0] in HEART_EMOTICON_CHARS else fmt
                        cursor.insertText(chunk, use_fmt)
                else:
                    cursor.insertText('', fmt)
                first_segment = False
                if idx < len(parts) - 1:
                    cursor.insertBlock(block_format)
                    cursor.setBlockFormat(block_format)

        return doc

    def _draw_rich_text_document(self, painter, rect, area, orientation):
        target_center = rect.center()
        ss = 1.0
        if orientation == 'vertical_upright':
            layout = layout_vertical_upright_columns(
                self._build_upright_segment_specs(area),
                rect,
                line_spacing=area.get_line_spacing(),
                char_spacing=area.get_char_spacing(),
                alignment=area.get_alignment(),
                wrap_to_height=True,
            )
            placed = layout['glyphs']
            if not placed:
                return
            pad = 4.0
            bounds = layout['content_rect'].adjusted(-pad, -pad, pad, pad)
            image_width = max(1, int(math.ceil(bounds.width())))
            image_height = max(1, int(math.ceil(bounds.height())))
            image = QImage(image_width, image_height, QImage.Format_ARGB32_Premultiplied)
            image.fill(Qt.transparent)
            doc_painter = QPainter(image)
            doc_painter.setRenderHint(QPainter.Antialiasing)
            doc_painter.setRenderHint(QPainter.TextAntialiasing)
            origin = bounds.topLeft()
            for g in placed:
                gfont = g['font']
                gcolor = g['color']
                lpos = g['pos'] - origin
                doc_painter.setFont(gfont)
                doc_painter.setPen(gcolor)
                doc_painter.drawText(lpos, g['char'])
            doc_painter.end()
            target_center = bounds.center()
        else:
            doc = self._create_document_from_segments(area)
            if doc.isEmpty():
                return

            target_width = rect.height() if orientation == 'vertical' else rect.width()
            doc.setTextWidth(max(1.0, target_width))
            doc_size = doc.size()
            if doc_size.isEmpty():
                return

            ss = 2.0
            image_width = max(1, int(math.ceil(doc_size.width() * ss)))
            image_height = max(1, int(math.ceil(doc_size.height() * ss)))
            image = QImage(image_width, image_height, QImage.Format_ARGB32_Premultiplied)
            image.fill(Qt.transparent)
            doc_painter = QPainter(image)
            doc_painter.setRenderHint(QPainter.Antialiasing, True)
            doc_painter.setRenderHint(QPainter.TextAntialiasing, True)
            doc_painter.scale(ss, ss)
            doc.drawContents(doc_painter)
            doc_painter.end()

        if area and getattr(area, 'has_text_outline', None) and area.has_text_outline():
            doc_color = None
            try:
                segs = area.get_segments() or []
                for seg in segs:
                    c = seg.get('color')
                    if c:
                        doc_color = QColor(c) if not isinstance(c, QColor) else c
                        break
            except Exception:
                doc_color = None
                
            use_auto_color = self._area_uses_auto_text_color(area)
            if use_auto_color and hasattr(area, '_auto_text_color') and isinstance(area._auto_text_color, QColor):
                doc_color = area._auto_text_color
                
            if doc_color is None or not getattr(doc_color, 'isValid', lambda: False)():
                doc_color = area.get_color()
                
            area_outline_color = area.get_text_outline_color() if hasattr(area, 'get_text_outline_color') else QColor('#000000')
            if use_auto_color and (area_outline_color.name() in ('#000000', doc_color.name()) or not area_outline_color.isValid()):
                outline_color = self._outline_for_text_color(doc_color)
            else:
                outline_color = area_outline_color
                if not outline_color.isValid():
                    outline_color = self._outline_for_text_color(doc_color)
            base_radius = max(1, int(math.ceil(area.get_text_outline_width() if hasattr(area, 'get_text_outline_width') else 2.0)))
            radius = base_radius * ss
            try:
                style = area.get_text_outline_style()
            except Exception:
                style = 'stroke'
            if style == 'glow':
                image = self._expand_with_outline(image, outline_color, radius=radius * 1.4, opacity=0.6)
            else:
                image = self._expand_with_outline(image, outline_color, radius=radius)

        pixmap = QPixmap.fromImage(image)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        painter.translate(target_center)
        if orientation == 'vertical':
            transform = QTransform()
            transform.rotate(90)
            pixmap = pixmap.transformed(transform, Qt.SmoothTransformation)
            
        # Draw blurred drop shadow for QImage-based document
        if area and getattr(area, 'shadow_enabled', False):
            s_color = QColor(getattr(area, 'shadow_color', '#000000'))
            s_blur = float(getattr(area, 'shadow_blur', 4.0))
            s_opacity = float(getattr(area, 'shadow_opacity', 0.7))
            s_dx = float(getattr(area, 'shadow_offset_x', 3.0))
            s_dy = float(getattr(area, 'shadow_offset_y', 3.0))
            s_color.setAlphaF(s_opacity)
            
            sh_mask = QImage(image.size(), QImage.Format_ARGB32_Premultiplied)
            sh_mask.fill(s_color.rgba())
            
            comp = QPainter(sh_mask)
            comp.setCompositionMode(QPainter.CompositionMode_DestinationIn)
            comp.drawImage(0, 0, image)
            comp.end()
            
            if s_blur > 0.0:
                sh_mask = self._expand_with_outline(sh_mask, s_color, radius=s_blur * ss, opacity=s_opacity)
            
            sh_pixmap = QPixmap.fromImage(sh_mask)
            if orientation == 'vertical':
                sh_pixmap = sh_pixmap.transformed(transform, Qt.SmoothTransformation)
                
            sh_w = sh_pixmap.width() / ss
            sh_h = sh_pixmap.height() / ss
            painter.save()
            painter.translate(s_dx, s_dy)
            painter.drawPixmap(
                QRectF(-sh_w / 2.0, -sh_h / 2.0, sh_w, sh_h),
                sh_pixmap,
                QRectF(0.0, 0.0, sh_pixmap.width(), sh_pixmap.height()),
            )
            painter.restore()

        pw = pixmap.width() / ss
        ph = pixmap.height() / ss
        painter.drawPixmap(
            QRectF(-pw / 2.0, -ph / 2.0, pw, ph),
            pixmap,
            QRectF(0.0, 0.0, pixmap.width(), pixmap.height()),
        )
        painter.restore()


    def _flatten_segments_to_lines(self, area):
        lines = []
        current_line = []
        is_upright = (getattr(area, 'orientation', 'horizontal') == 'vertical_upright')
        for segment in area.get_segments():
            text = segment.get('text', '')
            if text is None:
                continue
            if not is_upright:
                text = format_heart_emoticon_lines(text)
            base_font = area.segment_to_qfont(segment)
            base_color = area.segment_to_color(segment)
            underline = segment.get('underline', base_font.underline())
            for char in text:
                if char == '\n':
                    lines.append(current_line)
                    current_line = []
                    continue
                glyph_font = (
                    scaled_emoticon_qfont(base_font)
                    if char in HEART_EMOTICON_CHARS
                    else QFont(base_font)
                )
                glyph_font.setUnderline(underline)
                glyph_font.setLetterSpacing(QFont.PercentageSpacing, area.get_char_spacing())
                current_line.append({'char': char, 'font': glyph_font, 'color': QColor(base_color)})
        lines.append(current_line)
        return [line for line in lines if line]

    def _compute_line_metrics(self, lines, area):
        metrics = []
        for glyphs in lines:
            if not glyphs:
                base_font = area.get_font()
                fm = QFontMetrics(base_font)
                metrics.append({'ascent': fm.ascent(), 'descent': fm.descent(), 'height': (fm.ascent() + fm.descent()) * area.get_line_spacing()})
                continue
            ascents = [QFontMetrics(g['font']).ascent() for g in glyphs]
            descents = [QFontMetrics(g['font']).descent() for g in glyphs]
            ascent = max(ascents) if ascents else 0.0
            descent = max(descents) if descents else 0.0
            metrics.append({'ascent': ascent, 'descent': descent, 'height': (ascent + descent) * area.get_line_spacing()})
        return metrics

    def _draw_effect_text(self, painter, rect, area, effect):
        lines = self._flatten_segments_to_lines(area)
        if not lines:
            return

        metrics = self._compute_line_metrics(lines, area)
        total_height = sum(m['height'] for m in metrics)
        y_offset = rect.top() + max(0.0, (rect.height() - total_height) / 2.0)
        alignment = area.get_alignment()
        baseline = y_offset + (metrics[0]['ascent'] if metrics else 0.0)
        intensity = area.get_effect_intensity()

        for index, glyphs in enumerate(lines):
            if not glyphs:
                baseline += metrics[index]['height']
                continue
            if effect == 'curved':
                self._draw_curved_line(painter, rect, glyphs, area, index, len(lines), intensity)
            elif effect == 'wavy':
                self._draw_wavy_line(painter, rect, glyphs, baseline, intensity, alignment, area)
            elif effect == 'jagged':
                self._draw_jagged_line(painter, rect, glyphs, baseline, intensity, alignment, area)
            elif effect == 'arc':
                self._draw_arc_line(painter, rect, glyphs, baseline, intensity, alignment, area)
            elif effect == 'arch':
                self._draw_arch_line(painter, rect, glyphs, baseline, intensity, alignment, area)
            elif effect == 'flag':
                self._draw_flag_line(painter, rect, glyphs, baseline, intensity, alignment, area)
            baseline += metrics[index]['height']

    def _draw_arc_line(self, painter, rect, glyphs, baseline, intensity, alignment, area):
        total_width = sum(QFontMetrics(g['font']).horizontalAdvance(g['char']) for g in glyphs)
        if total_width <= 0:
            return

        if alignment == 'left':
            start_x = rect.left()
        elif alignment == 'right':
            start_x = rect.right() - total_width
        else:
            start_x = rect.left() + (rect.width() - total_width) / 2.0

        bend = intensity
        
        # Pass 1: Draw shadows and outlines
        current_x = start_x
        for glyph in glyphs:
            fm = QFontMetrics(glyph['font'])
            advance = fm.horizontalAdvance(glyph['char'])
            if advance <= 0:
                continue
            mid_x = current_x + advance / 2.0
            
            t = (mid_x - start_x) / max(1.0, total_width)
            offset_y = -4.0 * bend * t * (1.0 - t)
            slope = -4.0 * bend * (1.0 - 2.0 * t) / max(1.0, total_width)
            angle = math.degrees(math.atan(slope))
            
            painter.save()
            painter.translate(mid_x, baseline + offset_y)
            painter.rotate(angle)
            self._render_text_glyph(
                painter,
                glyph.get('char', ''),
                glyph.get('font', QFont()),
                glyph.get('color', QColor('#000000')),
                QPointF(-advance / 2.0, 0),
                area,
                draw_mode='outline'
            )
            painter.restore()
            current_x += advance

        # Pass 2: Draw fills
        current_x = start_x
        for glyph in glyphs:
            fm = QFontMetrics(glyph['font'])
            advance = fm.horizontalAdvance(glyph['char'])
            if advance <= 0:
                continue
            mid_x = current_x + advance / 2.0
            
            t = (mid_x - start_x) / max(1.0, total_width)
            offset_y = -4.0 * bend * t * (1.0 - t)
            slope = -4.0 * bend * (1.0 - 2.0 * t) / max(1.0, total_width)
            angle = math.degrees(math.atan(slope))
            
            painter.save()
            painter.translate(mid_x, baseline + offset_y)
            painter.rotate(angle)
            self._render_text_glyph(
                painter,
                glyph.get('char', ''),
                glyph.get('font', QFont()),
                glyph.get('color', QColor('#000000')),
                QPointF(-advance / 2.0, 0),
                area,
                draw_mode='fill'
            )
            painter.restore()
            current_x += advance

    def _draw_arch_line(self, painter, rect, glyphs, baseline, intensity, alignment, area):
        total_width = sum(QFontMetrics(g['font']).horizontalAdvance(g['char']) for g in glyphs)
        if total_width <= 0:
            return

        if alignment == 'left':
            start_x = rect.left()
        elif alignment == 'right':
            start_x = rect.right() - total_width
        else:
            start_x = rect.left() + (rect.width() - total_width) / 2.0

        bend = intensity
        
        # Pass 1: Draw shadows and outlines
        current_x = start_x
        for glyph in glyphs:
            fm = QFontMetrics(glyph['font'])
            advance = fm.horizontalAdvance(glyph['char'])
            if advance <= 0:
                continue
            mid_x = current_x + advance / 2.0
            
            t = (mid_x - start_x) / max(1.0, total_width)
            offset_y = -4.0 * bend * t * (1.0 - t)
            
            painter.save()
            painter.translate(mid_x, baseline + offset_y)
            self._render_text_glyph(
                painter,
                glyph.get('char', ''),
                glyph.get('font', QFont()),
                glyph.get('color', QColor('#000000')),
                QPointF(-advance / 2.0, 0),
                area,
                draw_mode='outline'
            )
            painter.restore()
            current_x += advance

        # Pass 2: Draw fills
        current_x = start_x
        for glyph in glyphs:
            fm = QFontMetrics(glyph['font'])
            advance = fm.horizontalAdvance(glyph['char'])
            if advance <= 0:
                continue
            mid_x = current_x + advance / 2.0
            
            t = (mid_x - start_x) / max(1.0, total_width)
            offset_y = -4.0 * bend * t * (1.0 - t)
            
            painter.save()
            painter.translate(mid_x, baseline + offset_y)
            self._render_text_glyph(
                painter,
                glyph.get('char', ''),
                glyph.get('font', QFont()),
                glyph.get('color', QColor('#000000')),
                QPointF(-advance / 2.0, 0),
                area,
                draw_mode='fill'
            )
            painter.restore()
            current_x += advance

    def _draw_flag_line(self, painter, rect, glyphs, baseline, intensity, alignment, area):
        total_width = sum(QFontMetrics(g['font']).horizontalAdvance(g['char']) for g in glyphs)
        if total_width <= 0:
            return

        if alignment == 'left':
            start_x = rect.left()
        elif alignment == 'right':
            start_x = rect.right() - total_width
        else:
            start_x = rect.left() + (rect.width() - total_width) / 2.0

        amplitude = intensity
        
        # Pass 1: Draw shadows and outlines
        current_x = start_x
        for glyph in glyphs:
            fm = QFontMetrics(glyph['font'])
            advance = fm.horizontalAdvance(glyph['char'])
            if advance <= 0:
                continue
            mid_x = current_x + advance / 2.0
            
            t = (mid_x - start_x) / max(1.0, total_width)
            offset_y = amplitude * math.sin(3.0 * math.pi * t)
            slope = amplitude * (3.0 * math.pi / max(1.0, total_width)) * math.cos(3.0 * math.pi * t)
            angle = math.degrees(math.atan(slope))
            
            painter.save()
            painter.translate(mid_x, baseline + offset_y)
            painter.rotate(angle)
            self._render_text_glyph(
                painter,
                glyph.get('char', ''),
                glyph.get('font', QFont()),
                glyph.get('color', QColor('#000000')),
                QPointF(-advance / 2.0, 0),
                area,
                draw_mode='outline'
            )
            painter.restore()
            current_x += advance

        # Pass 2: Draw fills
        current_x = start_x
        for glyph in glyphs:
            fm = QFontMetrics(glyph['font'])
            advance = fm.horizontalAdvance(glyph['char'])
            if advance <= 0:
                continue
            mid_x = current_x + advance / 2.0
            
            t = (mid_x - start_x) / max(1.0, total_width)
            offset_y = amplitude * math.sin(3.0 * math.pi * t)
            slope = amplitude * (3.0 * math.pi / max(1.0, total_width)) * math.cos(3.0 * math.pi * t)
            angle = math.degrees(math.atan(slope))
            
            painter.save()
            painter.translate(mid_x, baseline + offset_y)
            painter.rotate(angle)
            self._render_text_glyph(
                painter,
                glyph.get('char', ''),
                glyph.get('font', QFont()),
                glyph.get('color', QColor('#000000')),
                QPointF(-advance / 2.0, 0),
                area,
                draw_mode='fill'
            )
            painter.restore()
            current_x += advance

    def _draw_curved_line(self, painter, rect, glyphs, area, line_index, total_lines, intensity):
        total_width = sum(QFontMetrics(g['font']).horizontalAdvance(g['char']) for g in glyphs)
        if total_width <= 0:
            return

        offset_ratio = 0.0
        if total_lines > 1:
            offset_ratio = (line_index - (total_lines - 1) / 2.0) / max(1, total_lines - 1)
        center_y = rect.center().y() + offset_ratio * rect.height() * 0.2
        intensity_factor = max(0.0, min(intensity / 50.0, 5.0))
        bezier_points = area.get_bezier_points()

        def scale_point(point):
            px = rect.left() + rect.width() * point.get('x', 0.5)
            base_y = rect.top() + rect.height() * point.get('y', 0.5)
            blended_y = center_y + (base_y - center_y) * intensity_factor
            return QPointF(px, blended_y)

        p0 = QPointF(rect.left(), center_y)
        p3 = QPointF(rect.right(), center_y)
        cp1 = scale_point(bezier_points[0]) if len(bezier_points) > 0 else QPointF(rect.left() + rect.width() * 0.3, center_y - rect.height() * 0.2)
        cp2 = scale_point(bezier_points[1]) if len(bezier_points) > 1 else QPointF(rect.left() + rect.width() * 0.7, center_y - rect.height() * 0.2)

        # Pass 1: Draw shadows and outlines
        progress = 0.0
        for glyph in glyphs:
            fm = QFontMetrics(glyph['font'])
            advance = fm.horizontalAdvance(glyph['char'])
            if advance <= 0:
                continue
            t_mid = min(1.0, max(0.0, (progress + advance / 2.0) / total_width))
            point = self._evaluate_cubic_bezier(t_mid, p0, cp1, cp2, p3)
            tangent = self._bezier_tangent(t_mid, p0, cp1, cp2, p3)
            angle = math.degrees(math.atan2(tangent.y(), tangent.x())) if (tangent.x() or tangent.y()) else 0.0

            painter.save()
            painter.translate(point)
            painter.rotate(angle)
            self._render_text_glyph(
                painter,
                glyph.get('char', ''),
                glyph.get('font', QFont()),
                glyph.get('color', QColor('#000000')),
                QPointF(-advance / 2.0, 0),
                area,
                draw_mode='outline'
            )
            painter.restore()
            progress += advance

        # Pass 2: Draw fills
        progress = 0.0
        for glyph in glyphs:
            fm = QFontMetrics(glyph['font'])
            advance = fm.horizontalAdvance(glyph['char'])
            if advance <= 0:
                continue
            t_mid = min(1.0, max(0.0, (progress + advance / 2.0) / total_width))
            point = self._evaluate_cubic_bezier(t_mid, p0, cp1, cp2, p3)
            tangent = self._bezier_tangent(t_mid, p0, cp1, cp2, p3)
            angle = math.degrees(math.atan2(tangent.y(), tangent.x())) if (tangent.x() or tangent.y()) else 0.0

            painter.save()
            painter.translate(point)
            painter.rotate(angle)
            self._render_text_glyph(
                painter,
                glyph.get('char', ''),
                glyph.get('font', QFont()),
                glyph.get('color', QColor('#000000')),
                QPointF(-advance / 2.0, 0),
                area,
                draw_mode='fill'
            )
            painter.restore()
            progress += advance

    def _draw_wavy_line(self, painter, rect, glyphs, baseline, intensity, alignment, area):
        total_width = sum(QFontMetrics(g['font']).horizontalAdvance(g['char']) for g in glyphs)
        if total_width <= 0:
            return

        if alignment == 'left':
            start_x = rect.left()
        elif alignment == 'right':
            start_x = rect.right() - total_width
        else:
            start_x = rect.left() + (rect.width() - total_width) / 2.0

        amplitude = min(rect.height() * 0.3, max(2.0, intensity))
        frequency = (2.0 * math.pi) / max(total_width, 1.0)

        # Pass 1: Draw shadows and outlines
        current_x = start_x
        for glyph in glyphs:
            fm = QFontMetrics(glyph['font'])
            advance = fm.horizontalAdvance(glyph['char'])
            if advance <= 0:
                continue
            mid_x = current_x + advance / 2.0
            wave_offset = math.sin(mid_x * frequency) * amplitude
            self._render_text_glyph(
                painter,
                glyph.get('char', ''),
                glyph.get('font', QFont()),
                glyph.get('color', QColor('#000000')),
                QPointF(current_x, baseline + wave_offset),
                area,
                draw_mode='outline'
            )
            current_x += advance

        # Pass 2: Draw fills
        current_x = start_x
        for glyph in glyphs:
            fm = QFontMetrics(glyph['font'])
            advance = fm.horizontalAdvance(glyph['char'])
            if advance <= 0:
                continue
            mid_x = current_x + advance / 2.0
            wave_offset = math.sin(mid_x * frequency) * amplitude
            self._render_text_glyph(
                painter,
                glyph.get('char', ''),
                glyph.get('font', QFont()),
                glyph.get('color', QColor('#000000')),
                QPointF(current_x, baseline + wave_offset),
                area,
                draw_mode='fill'
            )
            current_x += advance

    def _draw_jagged_line(self, painter, rect, glyphs, baseline, intensity, alignment, area):
        total_width = sum(QFontMetrics(g['font']).horizontalAdvance(g['char']) for g in glyphs)
        if total_width <= 0:
            return

        if alignment == 'left':
            start_x = rect.left()
        elif alignment == 'right':
            start_x = rect.right() - total_width
        else:
            start_x = rect.left() + (rect.width() - total_width) / 2.0

        amplitude = min(rect.height() * 0.4, max(4.0, intensity * 1.2))
        
        # Pass 1: Draw shadows and outlines
        current_x = start_x
        for idx, glyph in enumerate(glyphs):
            fm = QFontMetrics(glyph['font'])
            advance = fm.horizontalAdvance(glyph['char'])
            if advance <= 0:
                continue
            offset = amplitude if idx % 2 == 0 else -amplitude
            painter.save()
            painter.translate(current_x, baseline + offset)
            painter.rotate(10 if idx % 2 == 0 else -10)
            bold_font = QFont(glyph['font'])
            bold_font.setWeight(max(bold_font.weight(), QFont.Black))
            self._render_text_glyph(
                painter,
                glyph.get('char', ''),
                bold_font,
                glyph.get('color', QColor('#000000')),
                QPointF(0, 0),
                area,
                draw_mode='outline'
            )
            painter.restore()
            current_x += advance

        # Pass 2: Draw fills
        current_x = start_x
        for idx, glyph in enumerate(glyphs):
            fm = QFontMetrics(glyph['font'])
            advance = fm.horizontalAdvance(glyph['char'])
            if advance <= 0:
                continue
            offset = amplitude if idx % 2 == 0 else -amplitude
            painter.save()
            painter.translate(current_x, baseline + offset)
            painter.rotate(10 if idx % 2 == 0 else -10)
            bold_font = QFont(glyph['font'])
            bold_font.setWeight(max(bold_font.weight(), QFont.Black))
            self._render_text_glyph(
                painter,
                glyph.get('char', ''),
                bold_font,
                glyph.get('color', QColor('#000000')),
                QPointF(0, 0),
                area,
                draw_mode='fill'
            )
            painter.restore()
            current_x += advance

    def _evaluate_cubic_bezier(self, t, p0, p1, p2, p3):
        s = 1.0 - t
        x = (s ** 3) * p0.x() + 3 * (s ** 2) * t * p1.x() + 3 * s * (t ** 2) * p2.x() + (t ** 3) * p3.x()
        y = (s ** 3) * p0.y() + 3 * (s ** 2) * t * p1.y() + 3 * s * (t ** 2) * p2.y() + (t ** 3) * p3.y()
        return QPointF(x, y)

    def _bezier_tangent(self, t, p0, p1, p2, p3):
        s = 1.0 - t
        dx = 3 * (s ** 2) * (p1.x() - p0.x()) + 6 * s * t * (p2.x() - p1.x()) + 3 * (t ** 2) * (p3.x() - p2.x())
        dy = 3 * (s ** 2) * (p1.y() - p0.y()) + 6 * s * t * (p2.y() - p1.y()) + 3 * (t ** 2) * (p3.y() - p2.y())
        return QPointF(dx, dy)

    def selection_mode_changed(self, mode):
        self.image_label.clear_selection()
        # Batalkan item yang menunggu jika mode diubah
        self.image_label.cancel_pending_item()
        manual_polygon = "Manual Text (Pen)" in mode
        pen_mode = (mode == "Pen Tool") or manual_polygon
        inpaint_brush_mode = self._is_inpaint_brush_mode(mode)
        rect_mode = ("Rect" in mode or "Oval" in mode) and not manual_polygon
        transform_mode = (mode == "Transform (Hand)")
        self.image_label.set_transform_mode(transform_mode)
        # Use an explicit pen cursor for pen mode so it's visibly distinct
        if pen_mode:
            if not self.pen_cursor:
                self.pen_cursor = self.create_pen_cursor()
            self.image_label.setCursor(self.pen_cursor)
        elif transform_mode:
            self.image_label.setCursor(Qt.OpenHandCursor)
        elif inpaint_brush_mode:
            self.image_label.setCursor(Qt.CrossCursor)
        else:
            self.image_label.setCursor(Qt.CrossCursor if rect_mode else Qt.PointingHandCursor)
        self.update_pen_tool_buttons_visibility(pen_mode)
        if hasattr(self, 'brush_controls_widget'):
            self.brush_controls_widget.setVisible(inpaint_brush_mode)
            if hasattr(self, 'inpaint_confirm_button'):
                self.inpaint_confirm_button.setText("Confirm Clean + OCR" if self._is_inpaint_ocr_mode(mode) else "Confirm Clean")
            self._refresh_inpaint_result_controls()
        if not pen_mode:
            self.image_label.polygon_points.clear()
            self.image_label.update()

    def create_pen_cursor(self):
        """Create a small stylized pen/pencil QCursor to differentiate pen mode."""
        # Create a compact pencil cursor ~20x20 with the hotspot at the pencil tip
        size = 20
        pm = QPixmap(size, size)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)

        # pencil shaft
        shaft_color = QColor(80, 60, 40)
        lead_color = QColor(40, 40, 40)
        wood_color = QColor(220, 170, 110)
        metal_color = QColor(180, 180, 180)

        p.setPen(Qt.NoPen)
        # shaft rectangle (angled by drawing a polygon)
        shaft = QPolygon([
            QPoint(3, 5), QPoint(13, 3), QPoint(15, 6), QPoint(5, 8)
        ])
        p.setBrush(shaft_color)
        p.drawPolygon(shaft)

        # wood + lead tip
        tip = QPolygon([
            QPoint(13, 3), QPoint(17, 6), QPoint(15, 6)
        ])
        p.setBrush(wood_color)
        p.drawPolygon(QPolygon([QPoint(13,3), QPoint(16,5), QPoint(15,6)]))
        p.setBrush(lead_color)
        p.drawEllipse(QRect(15,5,2,2))

        # small metal band
        p.setBrush(metal_color)
        p.drawRect(11,4,3,3)

        # outline for clarity
        p.setPen(QPen(QColor(20, 20, 20), 1))
        p.setBrush(Qt.NoBrush)
        p.drawPolygon(shaft)
        p.end()

        # hotspot near the tip (right-most point)
        hotspot_x = 16
        hotspot_y = 6
        return QCursor(pm, hotspot_x, hotspot_y)

    def update_pen_tool_buttons_visibility(self, visible):
        self.confirm_button.setVisible(visible); self.cancel_button.setVisible(visible)

    def confirm_pen_selection(self, warn_if_invalid: bool = True):
        points = self.image_label.get_polygon_points()
        if len(points) < 3:
            if warn_if_invalid:
                self.show_toast("Invalid shape", "Please select at least 3 points.", kind="warning")
            else:
                self.statusBar().showMessage("No pen selection to confirm.", 2000)
            return False
        self.process_polygon_area(points)
        self.image_label.clear_selection()
        self.update_pen_tool_buttons_visibility(False)
        return True

    def confirm_pen_via_shortcut(self):
        """Shortcut-friendly wrapper that avoids modal warnings when nothing is drawn."""
        return self.confirm_pen_selection(warn_if_invalid=False)

    def cancel_pen_selection(self):
        self.image_label.clear_selection()
        self.update_pen_tool_buttons_visibility(False)

    def _current_clean_base_image(self, fallback_pil):
        _, record = self._current_inpaint_record()
        cleaned_image = self._decode_cleaned_image(record)
        if cleaned_image is not None:
            return cleaned_image
        return fallback_pil

    def _set_compare_controls_checked(self, checked):
        for button_name in ('compare_mode_btn', 'inpaint_compare_button'):
            button = getattr(self, button_name, None)
            if button is None:
                continue
            with QSignalBlocker(button):
                button.setChecked(bool(checked))
        compare_button = getattr(self, 'inpaint_compare_button', None)
        if compare_button is not None:
            compare_button.setText("Show Clean" if checked else "Compare")

    # ── Feature #1: Snapshot History Methods ────────────────────────────────────

    def _restore_snapshot(self, idx):
        """Restore typeset_areas dari snapshot ke-idx di _undo_history."""
        try:
            if idx < 0 or idx >= len(self._undo_history):
                return
            entry = self._undo_history[idx]
            self._undo_history_idx = idx
            self._restore_snapshot_payload(entry['snapshot'])
        except Exception as e:
            print(f"[UndoTimeline] Restore snapshot failed: {e}")

    def _on_timeline_item_clicked(self, item):
        """Handler saat user klik item di undo timeline — jump ke snapshot tersebut."""
        idx = item.data(Qt.UserRole)
        if idx is None:
            return
        self._restore_snapshot(int(idx))

    def _snapshot_current_image_state(self):
        if not self.current_image_path:
            return
        current_key = self.get_current_data_key()
        self._update_typeset_record(current_key, areas=list(self.typeset_areas), redo=list(self.redo_stack))
    
    def _sanitize_review_entries(self, review_data):
        sanitized = []
        for entry in review_data or []:
            if not isinstance(entry, dict):
                continue
            record = dict(entry)
            hist_id = record.get('history_id') or record.get('id')
            if hist_id is None:
                continue
            record['history_id'] = str(hist_id)
            record['id'] = record['history_id']
            record['timestamp'] = float(record.get('timestamp', time.time()))
            record['original_text'] = record.get('original_text', '')
            record['translated_text'] = record.get('translated_text', '')
            record['translation_style'] = record.get('translation_style', '')
            sanitized.append(record)
        return sanitized

    # ─────────────────────────────────────────────────────────────────────────
    # Welcome / Start Screen  (Fitur #14 & #19)
    # ─────────────────────────────────────────────────────────────────────────

    def show_welcome_screen(self):
        """Tampilkan welcome screen — sembunyikan nav bar, folder panel, dan tools panel."""
        stack = getattr(self, 'center_stack', None)
        if not stack:
            return
        self._refresh_welcome_screen()
        stack.setCurrentIndex(0)
        self._update_center_panel_constraints(left_visible=False, right_visible=False)

        # Sembunyikan nav bar bawah (zoom, prev/next, dsb.)
        nav = getattr(self, 'nav_zoom_widget', None)
        if nav:
            nav.setVisible(False)

        # Sembunyikan left panel (folder) — simpan state sebelumnya
        left = getattr(self, 'left_panel_widget', None)
        if left:
            self._welcome_left_was_visible = left.isVisible()
            left.setVisible(False)

        # Sembunyikan right panel (tools)
        right = getattr(self, 'right_panel_scroll', None)
        if right:
            self._welcome_right_was_visible = right.isVisible()
            right.setVisible(False)

    def hide_welcome_screen(self):
        """Sembunyikan welcome screen — tampilkan canvas dan kembalikan panel."""
        stack = getattr(self, 'center_stack', None)
        if not stack:
            return
        stack.setCurrentIndex(1)
        self._update_center_panel_constraints(left_visible=True, right_visible=True)

        # Tampilkan kembali nav bar
        nav = getattr(self, 'nav_zoom_widget', None)
        if nav:
            nav.setVisible(True)

        # Kembalikan left panel ke state sebelumnya (default True jika tidak tersimpan)
        left = getattr(self, 'left_panel_widget', None)
        if left:
            was_visible = True  # Selalu buka folder saat memuat project
            left.setVisible(was_visible)
            # Sync toggle button text
            toggle_btn = getattr(self, 'toggle_left_btn', None)
            if toggle_btn:
                toggle_btn.setChecked(was_visible)
                toggle_btn.setText(NavText.HIDE_FOLDER if was_visible else NavText.SHOW_FOLDER)

        # Kembalikan right panel ke state sebelumnya
        right = getattr(self, 'right_panel_scroll', None)
        if right:
            was_visible = True  # Selalu buka tools saat memuat project
            right.setVisible(was_visible)
            # Sync toggle button text
            toggle_btn = getattr(self, 'toggle_right_btn', None)
            if toggle_btn:
                toggle_btn.setChecked(was_visible)
                toggle_btn.setText(NavText.HIDE_TOOLS if was_visible else NavText.SHOW_TOOLS)
        self._schedule_window_geometry_guard()

    def _remove_single_recent(self, file_path: str):
        """Hapus satu entri dari recent projects list."""
        recent = list(SETTINGS.get('recent_projects', []))
        if file_path in recent:
            recent.remove(file_path)
        SETTINGS['recent_projects'] = recent
        save_settings(SETTINGS)
        self._rebuild_recent_projects_menu()

    def start_inline_edit(self, area):
        if not area:
            return
        try:
            dialog = AdvancedTextEditDialog(parent=self, area=area, font_manager=self.font_manager)
            if dialog.exec_() == QDialog.Accepted:
                result = dialog.get_result()
                if not result:
                    return

                result_segments = result.get('segments', [])
                area.set_segments(result_segments)
                area.text = result.get('plain_text', area.text)
                area.orientation = result.get('orientation', area.get_orientation())
                area.effect = result.get('effect', area.get_effect())
                area.effect_intensity = result.get('effect_intensity', area.get_effect_intensity())
                area.bezier_points = result.get('bezier_points', area.get_bezier_points())
                area.bubble_enabled = result.get('bubble_enabled', area.bubble_enabled)
                area.alignment = result.get('alignment', area.get_alignment())
                area.line_spacing = result.get('line_spacing', area.get_line_spacing())
                area.char_spacing = result.get('char_spacing', area.get_char_spacing())
                area.margins = result.get('margins', area.get_margins())
                area.text_outline = bool(result.get('text_outline', area.has_text_outline()))
                area.text_outline_width = float(result.get('text_outline_width', area.get_text_outline_width()))
                color_val = result.get('text_outline_color', area.get_text_outline_color())
                if isinstance(color_val, QColor):
                    color_val = color_val.name()
                area.text_outline_color = color_val
                area.text_outline_style = result.get('text_outline_style', area.get_text_outline_style())
                area.shadow_enabled = result.get('shadow_enabled', area.shadow_enabled)
                area.shadow_color = result.get('shadow_color', area.shadow_color)
                area.shadow_blur = result.get('shadow_blur', area.shadow_blur)
                area.shadow_offset_x = result.get('shadow_offset_x', area.shadow_offset_x)
                area.shadow_offset_y = result.get('shadow_offset_y', area.shadow_offset_y)
                area.shadow_opacity = result.get('shadow_opacity', area.shadow_opacity)
                area.outline_layers = result.get('outline_layers', area.outline_layers)
                area.pattern_fill_enabled = result.get('pattern_fill_enabled', area.pattern_fill_enabled)
                area.pattern_type = result.get('pattern_type', area.pattern_type)
                area.pattern_scale = result.get('pattern_scale', area.pattern_scale)
                area.smart_fit_enabled = result.get('smart_fit_enabled', area.smart_fit_enabled)
                area.gradient_enabled = result.get('gradient_enabled', area.gradient_enabled)
                area.gradient_colors = result.get('gradient_colors', area.gradient_colors)
                area.gradient_angle = result.get('gradient_angle', area.gradient_angle)
                area.gradient_direction = result.get('gradient_direction', area.gradient_direction)

                first_segment = next((seg for seg in area.get_segments() if seg.get('text', '').strip()), None)
                if first_segment:
                    area.font_info = first_segment.get('font', area.font_info)
                    area.color_info = first_segment.get('color', area.color_info)
                if result.get('manual_text_color_changed') or self._segments_have_multiple_text_colors(result_segments):
                    try:
                        area.set_override('use_auto_text_color', False)
                    except Exception:
                        pass

                area.ensure_defaults()

                # --- Fix: sync history entry so text edits survive save/load ---
                # Without this, _sanitize_history_entries on load would overwrite
                # the edited area.text with the old translated_text from history.
                hist_id = getattr(area, 'history_id', None)
                if hist_id:
                    for entry in getattr(self, 'history_entries', []):
                        if entry.get('history_id') == hist_id or entry.get('id') == hist_id:
                            entry['translated_text'] = area.text
                            break

                try:
                    self.redo_stack.clear()
                except Exception:
                    pass
                self.redraw_all_typeset_areas()
                self.update_undo_redo_buttons_state()
                # NOTE: Do NOT call _sync_typeset_controls_from_selection() here.
                # Advanced Text Edit modifies only the area's text/segments.
                # The typeset panel should keep whatever values the user set there.
                self.statusBar().showMessage("Text updated", 2000)
        except Exception:
            traceback.print_exc()


    def zoom_coords(self, unzoomed_rect):
        pixmap = self.image_label.pixmap()
        if not pixmap or pixmap.isNull(): return QRect()
        label_size = self.image_label.size(); pixmap_size = pixmap.size()
        offset_x = max(0, (label_size.width() - pixmap_size.width()) // 2); offset_y = max(0, (label_size.height() - pixmap_size.height()) // 2)
        zoomed_x = int(unzoomed_rect.x() * self.zoom_factor + offset_x); zoomed_y = int(unzoomed_rect.y() * self.zoom_factor + offset_y)
        zoomed_w = int(unzoomed_rect.width() * self.zoom_factor); zoomed_h = int(unzoomed_rect.height() * self.zoom_factor)
        return QRect(zoomed_x, zoomed_y, zoomed_w, zoomed_h)

    def toggle_theme(self):
        appearance_cfg = SETTINGS.setdefault('appearance', {})
        if not isinstance(appearance_cfg, dict):
            appearance_cfg = {}
            SETTINGS['appearance'] = appearance_cfg
        next_mode = 'light' if getattr(self, 'current_theme', 'dark') == 'dark' else 'dark'
        appearance_cfg['mode'] = next_mode
        save_settings(SETTINGS)
        resolved = self.apply_appearance_from_settings()
        label = resolved.get('preset_name', next_mode.title())
        message = f"{next_mode.title()} theme applied"
        if label:
            message = f"{message}: {label}"
        try:
            notify_toast(self, "Appearance updated", message, kind="success")
        except Exception:
            try:
                self.statusBar().showMessage(message, 3500)
            except Exception:
                pass

    def show_about_dialog(self):
        self.load_usage_data()
        provider, model_name = self.get_selected_model_name()
        if not model_name: return
        QMessageBox.about(self, DialogText.ABOUT_TITLE, about_html())

    def show_session_analytics_dialog(self):
        """Tampilkan dialog Session Analytics & Export (Feature #16) — legacy."""
        self.show_unified_help_dialog(start_tab=2)

    def show_unified_help_dialog(self, start_tab: int = 0):
        """
        Buka UnifiedHelpDialog — gabungan About, Project Stats,
        Pricing Editor, dan Session Analytics dalam satu dialog tabbed.
        """
        key = {0: 'help_overview', 1: 'pricing', 2: 'analytics'}.get(int(start_tab or 0), 'help_overview')
        self.show_settings_workspace(key)

    def _set_find_replace_busy(self, is_busy):
        ctx = getattr(self, '_find_replace_context', None)
        if not ctx:
            return
        ctx['busy'] = bool(is_busy)
        for widget in ctx.get('widgets', []):
            try:
                widget.setEnabled(not is_busy)
            except RuntimeError:
                pass
        replace_button = ctx.get('replace_button')
        if replace_button is not None:
            try:
                replace_button.setText("Replacing..." if is_busy else "Replace All")
            except RuntimeError:
                pass
        if is_busy and not ctx.get('cursor_set'):
            QApplication.setOverrideCursor(Qt.WaitCursor)
            ctx['cursor_set'] = True
        elif not is_busy and ctx.get('cursor_set'):
            QApplication.restoreOverrideCursor()
            ctx['cursor_set'] = False

    def _apply_find_replace_update(self, key, area_index, new_text):
        rec = self.all_typeset_data.get(key)
        if not isinstance(rec, dict):
            return False
        areas = rec.get('areas', [])
        if area_index < 0 or area_index >= len(areas):
            return False

        area = areas[area_index]
        if hasattr(area, 'update_plain_text') and callable(area.update_plain_text):
            area.update_plain_text(new_text)
        elif hasattr(area, 'text'):
            area.text = new_text
            if hasattr(area, 'text_segments'):
                area.text_segments = None
        elif isinstance(area, dict):
            area['text'] = new_text
            area['segments'] = None
        else:
            return False
        return True

    def _on_find_replace_finished(self, replaced_count, affected_pages, updates):
        self._set_find_replace_busy(False)
        ctx = getattr(self, '_find_replace_context', None) or {}
        dlg = ctx.get('dialog') or self
        find_txt = ctx.get('find_text', '')

        if replaced_count > 0:
            affected_keys = {key for key, _, _ in updates}
            current_key = self.get_current_data_key() if self.current_image_path else None
            if current_key in affected_keys and hasattr(self, '_push_undo_snapshot'):
                self._push_undo_snapshot(f"Replace All: {find_txt[:24]}")

            for key, area_index, new_text in updates:
                self._apply_find_replace_update(key, area_index, new_text)

            if current_key in affected_keys:
                self.typeset_areas = list(self.all_typeset_data[current_key]['areas'])
                self.redraw_all_typeset_areas()
                if hasattr(self, '_refresh_layers_list'):
                    self._refresh_layers_list()

            save_started = self.save_project(is_auto=True)
            save_note = "Project save started in background." if save_started else "Changes applied; project save is already in progress."

            self.show_toast(
                "Replace complete",
                f"Replaced {replaced_count} occurrences across {affected_pages} pages. {save_note}",
                kind="success",
                timeout_ms=5000,
            )
            try:
                dlg.accept()
            except RuntimeError:
                pass
        else:
            notify_toast(dlg, "No matches", f"No occurrences of '{find_txt}' were found.", kind="info")

        self._find_replace_context = None

    def _on_find_replace_error(self, message):
        self._set_find_replace_busy(False)
        self.show_banner("find-replace-error", "Replace failed", f"Find & Replace failed: {message}", kind="error")
        self._find_replace_context = None

    def _on_find_replace_thread_finished(self):
        self.find_replace_thread = None
        self.find_replace_worker = None

    def open_find_replace_dialog(self):
        """Membuka dialog Find and Replace teks terjemahan global."""
        from PyQt5.QtWidgets import QDialog, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QCheckBox, QPushButton, QMessageBox, QTableWidget, QTableWidgetItem, QHeaderView, QGroupBox
        from PyQt5.QtCore import Qt
        from PyQt5.QtGui import QColor
        import os
        import re
        
        # Commit area aktif agar tersinkronisasi ke all_typeset_data
        if self.current_image_path:
            key = self.get_current_data_key()
            self._update_typeset_record(key, areas=list(self.typeset_areas), redo=list(self.redo_stack))

        dlg = QDialog(self)
        dlg.setWindowTitle("Find & Replace")
        dlg.setWindowIcon(app_icon("search", theme.COLORS['accent'], size=16))
        dlg.setModal(True)
        dlg.resize(380, 200)
        
        # Setup dark theme styling untuk dialog agar selaras dengan main window (Catppuccin Mocha)
        dlg.setStyleSheet("""
            QDialog {
                background-color: #1e1e2e;
                color: #cdd6f4;
            }
            QLabel {
                color: #cdd6f4;
                font-size: 10pt;
            }
            QLineEdit {
                background-color: #313244;
                color: #cdd6f4;
                border: 1px solid #45475a;
                border-radius: 4px;
                padding: 4px 8px;
            }
            QLineEdit:focus {
                border-color: #89b4fa;
            }
            QCheckBox {
                color: #cdd6f4;
            }
            QPushButton {
                background-color: #45475a;
                color: #cdd6f4;
                border: none;
                border-radius: 4px;
                padding: 6px 12px;
                font-weight: bold;
            }
            QPushButton:hover {
                background-color: #585b70;
            }
            QPushButton:pressed {
                background-color: #313244;
            }
            QPushButton#action-btn {
                background-color: #89b4fa;
                color: #11111b;
            }
            QPushButton#action-btn:hover {
                background-color: #b4befe;
            }
            QTableWidget {
                background-color: #11111b;
                alternate-background-color: #181825;
                color: #cdd6f4;
                border: 1px solid #45475a;
                border-radius: 6px;
                gridline-color: #313244;
            }
            QTableWidget::item {
                padding: 6px;
            }
            QTableWidget::item:selected {
                background-color: #313244;
                color: #89b4fa;
                font-weight: bold;
            }
            QHeaderView::section {
                background-color: #181825;
                color: #cdd6f4;
                padding: 6px;
                border: 1px solid #313244;
                font-weight: bold;
            }
            QGroupBox {
                border: 1px solid #45475a;
                border-radius: 6px;
                margin-top: 6px;
                padding-top: 12px;
                color: #cdd6f4;
                font-weight: bold;
            }
        """)

        layout = QVBoxLayout(dlg)
        layout.setSpacing(12)
        layout.setContentsMargins(16, 16, 16, 16)

        # Baris Find
        find_lay = QHBoxLayout()
        find_lbl = QLabel("Find:")
        find_lbl.setFixedWidth(60)
        find_input = QLineEdit()
        find_lay.addWidget(find_lbl)
        find_lay.addWidget(find_input)
        layout.addLayout(find_lay)

        # Baris Replace
        rep_lay = QHBoxLayout()
        rep_lbl = QLabel("Replace:")
        rep_lbl.setFixedWidth(60)
        rep_input = QLineEdit()
        rep_lay.addWidget(rep_lbl)
        rep_lay.addWidget(rep_input)
        layout.addLayout(rep_lay)

        # Options
        case_cb = QCheckBox("Match Case")
        whole_cb = QCheckBox("Whole Word Only")
        opt_lay = QHBoxLayout()
        opt_lay.addWidget(case_cb)
        opt_lay.addWidget(whole_cb)
        layout.addLayout(opt_lay)

        # Buttons
        btn_lay = QHBoxLayout()
        find_btn = QPushButton("Find All")
        find_btn.setObjectName("action-btn")
        replace_all_btn = QPushButton("Replace All")
        replace_all_btn.setStyleSheet("background-color: #f38ba8; color: #11111b;") # Soft red for replace warning
        close_btn = QPushButton("Close")
        btn_lay.addWidget(find_btn)
        btn_lay.addWidget(replace_all_btn)
        btn_lay.addStretch(1)
        btn_lay.addWidget(close_btn)
        layout.addLayout(btn_lay)

        # Results Group (hidden initially)
        results_group = QGroupBox("Search Results")
        results_vbox = QVBoxLayout(results_group)
        results_table = QTableWidget(0, 2)
        results_table.setHorizontalHeaderLabels(["Page / File", "Text Content"])
        results_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        results_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        results_table.setSelectionBehavior(QTableWidget.SelectRows)
        results_table.setSelectionMode(QTableWidget.SingleSelection)
        results_table.setAlternatingRowColors(True)
        results_vbox.addWidget(results_table)
        
        layout.addWidget(results_group)
        results_group.setVisible(False)

        # Connect actions
        close_btn.clicked.connect(dlg.reject)

        def get_search_pattern():
            find_txt = find_input.text()
            if not find_txt:
                return None
            match_case = case_cb.isChecked()
            whole_word = whole_cb.isChecked()
            
            flags = 0 if match_case else re.IGNORECASE
            escaped_find = re.escape(find_txt)
            if whole_word:
                return re.compile(rf"\b{escaped_find}\b", flags)
            else:
                return re.compile(escaped_find, flags)

        def do_find():
            pattern = get_search_pattern()
            if not pattern:
                notify_toast(dlg, "Empty search", "Please enter text to find.", kind="warning")
                return
            
            # Disable selection changed trigger during table rebuild
            results_table.blockSignals(True)
            results_table.setRowCount(0)
            found_count = 0
            
            for key, rec in list(self.all_typeset_data.items()):
                areas = rec.get('areas', [])
                for area in areas:
                    if hasattr(area, 'text'):
                        text = area.text or ''
                    elif isinstance(area, dict):
                        text = area.get('text', '') or ''
                    else:
                        continue
                        
                    if not text:
                        continue
                        
                    if pattern.search(text):
                        found_count += 1
                        row_idx = results_table.rowCount()
                        results_table.insertRow(row_idx)
                        
                        # Column 0: Page / File name
                        page_name = os.path.basename(key.split('::page::')[0]) if '::page::' in key else os.path.basename(key)
                        if '::page::' in key:
                            page_name = f"{page_name} [Page {int(key.split('::page::')[1]) + 1}]"
                        
                        page_item = QTableWidgetItem(page_name)
                        page_item.setData(Qt.UserRole, key)  # Store image/pdf key
                        results_table.setItem(row_idx, 0, page_item)
                        
                        # Column 1: Text Content
                        content_item = QTableWidgetItem(text.strip())
                        hist_id = getattr(area, 'history_id', None) if not isinstance(area, dict) else area.get('history_id')
                        content_item.setData(Qt.UserRole, hist_id)  # Store history ID
                        results_table.setItem(row_idx, 1, content_item)
            
            results_table.blockSignals(False)
            
            if found_count > 0:
                results_group.setVisible(True)
                dlg.resize(600, 480)
                results_table.selectRow(0)
            else:
                results_group.setVisible(False)
                dlg.resize(380, 200)
                notify_toast(dlg, "No matches", f"No occurrences of '{find_input.text()}' were found.", kind="info")

        def do_replace_all():
            find_txt = find_input.text()
            rep_txt = rep_input.text()
            pattern = get_search_pattern()
            if not pattern:
                notify_toast(dlg, "Empty search", "Please enter text to find.", kind="warning")
                return

            try:
                replace_running = bool(getattr(self.find_replace_thread, 'isRunning', lambda: False)()) if getattr(self, 'find_replace_thread', None) else False
            except RuntimeError:
                self.find_replace_thread = None
                self.find_replace_worker = None
                replace_running = False

            if replace_running:
                notify_toast(dlg, "Replace in progress", "A find/replace operation is already running.", kind="info")
                return

            search_rows = []
            for key, rec in list(self.all_typeset_data.items()):
                areas = rec.get('areas', [])
                for area_index, area in enumerate(areas):
                    if hasattr(area, 'text'):
                        text = area.text or ''
                    elif isinstance(area, dict):
                        text = area.get('text', '') or ''
                    else:
                        continue

                    if not text:
                        continue

                    search_rows.append((key, area_index, text))

            if not search_rows:
                notify_toast(dlg, "No matches", f"No occurrences of '{find_txt}' were found.", kind="info")
                return

            worker = FindReplaceWorker(
                search_rows,
                find_txt,
                rep_txt,
                match_case=case_cb.isChecked(),
                whole_word=whole_cb.isChecked()
            )
            thread = QThread()
            worker.moveToThread(thread)

            self._find_replace_context = {
                'dialog': dlg,
                'find_text': find_txt,
                'replace_button': replace_all_btn,
                'widgets': (find_input, rep_input, case_cb, whole_cb, find_btn, replace_all_btn, close_btn, results_table),
                'cursor_set': False,
            }

            worker.finished.connect(self._on_find_replace_finished)
            worker.error.connect(self._on_find_replace_error)
            worker.finished.connect(thread.quit)
            worker.error.connect(thread.quit)
            worker.finished.connect(worker.deleteLater)
            worker.error.connect(worker.deleteLater)
            thread.finished.connect(thread.deleteLater)
            thread.finished.connect(self._on_find_replace_thread_finished)

            self.find_replace_worker = worker
            self.find_replace_thread = thread

            self._set_find_replace_busy(True)
            thread.started.connect(worker.run)
            thread.start()

        def on_selection_changed():
            row_idx = results_table.currentRow()
            if row_idx < 0:
                return
            page_item = results_table.item(row_idx, 0)
            content_item = results_table.item(row_idx, 1)
            if not page_item or not content_item:
                return
            
            img_key = page_item.data(Qt.UserRole)
            target_history_id = content_item.data(Qt.UserRole)
            
            # Switch page/image
            if '::page::' in img_key:
                parts = img_key.split('::page::')
                target_path = parts[0]
                target_page = int(parts[1])
            else:
                target_path = img_key
                target_page = -1

            if target_path in self.image_files:
                file_row = self.image_files.index(target_path)
                
                # Block signals temporarily to prevent loop/unwanted triggers
                self.file_list_widget.blockSignals(True)
                try:
                    self.file_list_widget.setCurrentRow(file_row)
                    if target_page != -1:
                        self.current_pdf_page = target_page
                    # Force load the page
                    self.load_item(target_path)
                finally:
                    self.file_list_widget.blockSignals(False)
                
                # Locate and select target area in typeset_areas
                target_area_obj = None
                if target_history_id:
                    for a in self.typeset_areas:
                        if getattr(a, 'history_id', None) == target_history_id:
                            target_area_obj = a
                            break
                
                if target_area_obj:
                    self.set_selected_area(target_area_obj)
                    self.redraw_all_typeset_areas()

        find_btn.clicked.connect(do_find)
        replace_all_btn.clicked.connect(do_replace_all)
        results_table.itemSelectionChanged.connect(on_selection_changed)

        dlg.exec_()

    def show_desktop_notification(self, title: str, message: str, icon_type="info"):
        """Mengirimkan desktop notification menggunakan QSystemTrayIcon secara lazy."""
        from PyQt5.QtWidgets import QSystemTrayIcon
        from PyQt5.QtGui import QIcon
        
        if not hasattr(self, '_tray_icon') or self._tray_icon is None:
            self._tray_icon = QSystemTrayIcon(self)
            app_icon = self.windowIcon()
            if not app_icon.isNull():
                self._tray_icon.setIcon(app_icon)
            else:
                from PyQt5.QtWidgets import QStyle
                style_icon = self.style().standardIcon(QStyle.SP_ComputerIcon)
                self._tray_icon.setIcon(style_icon)
            self._tray_icon.show()
            
        if icon_type == "error":
            q_icon_type = QSystemTrayIcon.Critical
        elif icon_type == "warning":
            q_icon_type = QSystemTrayIcon.Warning
        else:
            q_icon_type = QSystemTrayIcon.Information
            
        self._tray_icon.showMessage(title, message, q_icon_type, 5000)

    def _get_safe_path(self, path_str: str) -> str:
        """Mengonversi path ke path absolut Windows Long Path (\\\\?\\prefix) jika berjalan di Windows."""
        import platform
        if not path_str or platform.system() != 'Windows':
            return path_str
        abs_path = os.path.abspath(path_str)
        if abs_path.startswith('\\\\?\\'):
            return abs_path
        # Ganti forward slash ke backslash khas Windows
        norm_path = abs_path.replace('/', '\\')
        return '\\\\?\\' + norm_path

    def wheelEvent(self, event):
        brush_worker = getattr(self, '_inpaint_brush_worker', None)
        brush_busy = False
        if brush_worker is not None:
            try:
                brush_busy = bool(brush_worker.isRunning())
            except RuntimeError:
                brush_busy = False
        if (
            self.pdf_document
            and not (self.detection_thread and self.detection_thread.isRunning())
            and not brush_busy
        ):
            if event.angleDelta().y() < 0: self.load_next_image()
            elif event.angleDelta().y() > 0: self.load_prev_image()
        super().wheelEvent(event)

    def on_dl_provider_changed(self, provider):
        file_combo = getattr(self, 'dl_model_file_combo', None)
        dl_cb = getattr(self, 'dl_bubble_detector_checkbox', None)
        if not (file_combo and dl_cb):
            return
        file_combo.clear()
        if provider == "Kitsumed":
            file_combo.addItems(['model_dynamic.onnx', 'model.pt'])
        elif provider == "Ogkalu":
            file_combo.addItems(['comic-speech-bubble-detector.pt'])
        self.on_dl_detector_state_changed(dl_cb.checkState())

    def _provider_has_api_key(self, provider):
        prov = (provider or '').lower()
        provider_key = get_translate_provider_key(provider)
        if provider_key in LOCAL_TRANSLATE_PROVIDERS:
            provider_cfg = SETTINGS.get('translate', {}).get(provider_key, {}) or {}
            if LOCAL_TRANSLATE_PROVIDERS[provider_key].get('api_key_optional'):
                return True
            if provider_cfg.get('api_key'):
                return True
        keys = SETTINGS.get('apis', {}).get(prov, {}).get('keys', [])
        for key in keys:
            value = key.get('value') if isinstance(key, dict) else key
            if value:
                return True
        if prov == 'openrouter' and (SETTINGS.get('translate', {}).get('openrouter', {}) or {}).get('api_key'):
            return True
        if prov == 'gemini' and GEMINI_API_KEY and 'your_gemini_key_here' not in GEMINI_API_KEY:
            return True
        return False

    def on_ai_model_changed(self, text):
        self.update_usage_display(); self.check_limits_and_update_ui()
        # Ingat pilihan model agar tidak reset ke provider pertama (Gemini) di sesi berikutnya
        if text:
            general = SETTINGS.setdefault('general', {})
            if general.get('default_ai_model') != text:
                general['default_ai_model'] = text
                save_settings(SETTINGS)
        if hasattr(self, '_update_full_tab_hints'):
            self._update_full_tab_hints()

    # [DIUBAH] Mengambil nama model dan provider dari combo box
    def get_selected_model_name(self):
        data = self.ai_model_combo.currentData(Qt.UserRole)
        if isinstance(data, tuple) and len(data) == 2:
            return data
        selected_text = self.ai_model_combo.currentText()
        if not selected_text:
            return None, None
        match = re.match(r"\[(.*?)\]\s*(.*)", selected_text)
        if not match:
            return None, None
        provider_name, label = match.groups()
        provider_models = self.AI_PROVIDERS.get(provider_name, {})
        for model_id, info in provider_models.items():
            if info.get('display') == label:
                return provider_name, model_id
        return None, None

    def get_selected_model_info(self):
        index = self.ai_model_combo.currentIndex()
        if index < 0:
            return {}
        model_info = self.ai_model_combo.itemData(index, Qt.UserRole + 1)
        if isinstance(model_info, dict):
            return model_info
        provider, model_id = self.get_selected_model_name()
        return self.AI_PROVIDERS.get(provider, {}).get(model_id, {})

    def set_ui_for_confirmation(self, is_confirming):
        self.is_in_confirmation_mode = is_confirming
        if getattr(self, 'batch_process_button', None) is not None:
            self.batch_process_button.setEnabled(not is_confirming)
        self.confirm_items_button.setVisible(is_confirming)
        if is_confirming: self.update_confirmation_button_text()
        self._refresh_detection_overlay()

    def update_confirmation_button_text(self):
        total_items = sum(len(items) for items in self.detected_items_map.values())
        self.confirm_items_button.setText(f"Confirm ({total_items})")

    def confirm_pending_item(self, polygon):
        """Memproses item yang telah dikonfirmasi oleh pengguna."""
        self.statusBar().showMessage("Item confirmed. Processing for OCR...", 3000)
        self.process_confirmed_polygon(polygon)

    def closeEvent(self, event):
        # Stop interactive flows and cancel background save worker first
        self.cancel_interactive_batch()
        try:
            if getattr(self, 'worker_watchdog_timer', None):
                self.worker_watchdog_timer.stop()
        except Exception:
            pass
        try:
            if hasattr(self, 'deferred_typeset_timer'):
                self.deferred_typeset_timer.stop()
        except Exception:
            pass
        try:
            if getattr(self, 'batch_save_worker', None):
                try:
                    self.batch_save_worker.cancel()
                except Exception:
                    pass
        except Exception:
            pass
        # Quit/wait threads if they are present and appear to be running.
        try:
            if getattr(self, 'batch_save_thread', None):
                try:
                    if getattr(self.batch_save_thread, 'isRunning', lambda: False)():
                        self.batch_save_thread.quit(); self.batch_save_thread.wait()
                    else:
                        # still attempt to quit/wait once to be safe
                        self.batch_save_thread.quit(); self.batch_save_thread.wait()
                except RuntimeError:
                    # QThread wrapper was already deleted; ignore
                    pass
                except Exception:
                    pass
        except Exception:
            pass

        # Tunggu worker Inpaint Brush selesai agar tidak crash saat aplikasi ditutup
        try:
            if getattr(self, '_inpaint_brush_worker', None):
                try:
                    if getattr(self._inpaint_brush_worker, 'isRunning', lambda: False)():
                        self._inpaint_brush_worker.wait()
                except RuntimeError:
                    pass
                except Exception:
                    pass
        except Exception:
            pass

        # Stop other workers
        for worker_id, pair in list(self.worker_pool.items()):
            # pair may be (thread, worker) or other structure; be defensive
            try:
                thread, worker = pair
            except Exception:
                continue
            try:
                if worker is not None:
                    try:
                        worker.stop()
                    except Exception:
                        pass
            except Exception:
                pass
            try:
                if thread is not None:
                    try:
                        if getattr(thread, 'isRunning', lambda: False)():
                            thread.quit(); thread.wait()
                        else:
                            thread.quit(); thread.wait()
                    except RuntimeError:
                        # QThread wrapper already deleted
                        pass
                    except Exception:
                        pass
            except Exception:
                pass

        if getattr(self, 'batch_processor_thread', None):
            try:
                try:
                    if getattr(self.batch_processor_thread, 'isRunning', lambda: False)():
                        self.batch_processor_thread.quit(); self.batch_processor_thread.wait()
                    else:
                        self.batch_processor_thread.quit(); self.batch_processor_thread.wait()
                except RuntimeError:
                    pass
            except Exception:
                pass
        if getattr(self, 'exchange_rate_thread', None):
            try:
                try:
                    if getattr(self.exchange_rate_thread, 'isRunning', lambda: False)():
                        self.exchange_rate_thread.quit(); self.exchange_rate_thread.wait()
                    else:
                        self.exchange_rate_thread.quit(); self.exchange_rate_thread.wait()
                except RuntimeError:
                    pass
            except Exception:
                pass

        if getattr(self, 'find_replace_thread', None):
            try:
                try:
                    if getattr(self.find_replace_thread, 'isRunning', lambda: False)():
                        self.find_replace_thread.quit()
                        self.find_replace_thread.wait()
                except RuntimeError:
                    pass
            except Exception:
                pass

        # Quit/wait project save thread if running
        try:
            if getattr(self, 'project_save_thread', None):
                try:
                    if getattr(self.project_save_thread, 'isRunning', lambda: False)():
                        self.project_save_thread.quit()
                        self.project_save_thread.wait()
                except RuntimeError:
                    pass
                except Exception:
                    pass
        except Exception:
            pass

        # Acquire paint mutex to ensure no painting is currently active before destroying pixmaps
        try:
            self.paint_mutex.lock()
        except Exception:
            pass
        try:
            # safe to drop pixmaps now
            self.original_pixmap = None
            self.typeset_pixmap = None
        finally:
            try:
                self.paint_mutex.unlock()
            except Exception:
                pass

        self.save_usage_data()

        # Temp file cleanup (merged from second closeEvent)
        try:
            if hasattr(self, '_purge_stale_temp_dirs'):
                self._purge_stale_temp_dirs()
        except Exception as e:
            print(f"Error during temp cleanup: {e}")

        # Save splitter states
        try:
            SETTINGS['splitter_sizes'] = self.splitter.sizes()
            if hasattr(self, 'right_splitter'):
                SETTINGS['right_splitter_sizes'] = self.right_splitter.sizes()
            save_settings(SETTINGS)
        except Exception as e:
            print(f"Error saving splitter sizes: {e}")

        event.accept()
    
    # ===================================================================
    # ======================= OCR & DETECT METHODS ======================
    # ===================================================================

    def _collect_morphological_regions(self, cv_image, advanced=False):
        gray = cv2.cvtColor(cv_image, cv2.COLOR_BGR2GRAY)
        blur = cv2.GaussianBlur(gray, (3, 3), 0)
        thresh = cv2.adaptiveThreshold(blur, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 31, 9)
        kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3))
        dilated = cv2.dilate(thresh, kernel, iterations=1 if not advanced else 2)
        contours, _ = cv2.findContours(dilated, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

        h, w = gray.shape[:2]
        items = []
        min_area = 120 if advanced else 90
        for cnt in contours:
            x, y, cw, ch = cv2.boundingRect(cnt)
            area = cw * ch
            if area < max(min_area, 0.00004 * w * h):
                continue
            if ch < 10 or cw < 10:
                continue
            aspect = cw / max(1, ch)
            if advanced and (aspect > 10 or aspect < 0.12):
                continue
            if cw > w * 0.95 and ch > h * 0.5:
                continue
            polygon = QPolygon([
                QPoint(x, y),
                QPoint(x + cw, y),
                QPoint(x + cw, y + ch),
                QPoint(x, y + ch),
            ])
            items.append(('', polygon))
        return items

    def _recognize_polygon(self, cv_image, polygon, engine_name, base_settings):
        rect = polygon.boundingRect()
        h, w = cv_image.shape[:2]
        pad = int(max(rect.width(), rect.height()) * 0.08)
        x1 = max(rect.x() - pad, 0)
        y1 = max(rect.y() - pad, 0)
        x2 = min(rect.x() + rect.width() + pad, w)
        y2 = min(rect.y() + rect.height() + pad, h)
        if x2 - x1 <= 1 or y2 - y1 <= 1:
            return ''
        crop = cv_image[y1:y2, x1:x2].copy()
        local_settings = dict(base_settings)
        local_settings['ocr_engine'] = engine_name
        if engine_name == 'Manga-OCR':
            local_settings['ocr_lang'] = 'ja'
            local_settings['orientation'] = 'Auto-Detect'
        elif engine_name == 'Tesseract':
            local_settings['ocr_lang'] = base_settings.get('ocr_lang') or 'eng'
        text = self.perform_ocr(crop, local_settings)
        return text.strip()

    def _clamp_polygon(self, polygon, width, height):
        clamped_points = []
        for i in range(polygon.count()):
            pt = polygon.point(i)
            x = max(0, min(pt.x(), width - 1))
            y = max(0, min(pt.y(), height - 1))
            clamped_points.append(QPoint(x, y))
        return QPolygon(clamped_points)


    """Helper methods for advanced OCR detection pipeline"""
    def _merge_text_boxes_to_blocks(self, boxes, image_shape, strict=False):
        """Group nearby text boxes into cohesive reading blocks."""
        if not boxes:
            return []
        h, w = image_shape[:2]
        diag = math.hypot(w, h)
        max_gap = diag * (0.018 if strict else 0.04)
        sorted_boxes = [item for item in boxes if item and item[1] is not None]
        sorted_boxes.sort(key=lambda item: item[1].boundingRect().top())

        clusters = []
        for text, polygon in sorted_boxes:
            rect = self._clamp_rect(polygon.boundingRect(), w, h)
            merged = False
            for cluster in clusters:
                if self._rects_should_merge(rect, cluster['rect'], strict, max_gap):
                    cluster['rect'] = cluster['rect'].united(rect)
                    cluster['polygons'].append(polygon)
                    cluster['texts'].append(text)
                    merged = True
                    break
            if not merged:
                clusters.append({'rect': rect, 'polygons': [polygon], 'texts': [text]})

        merged_results = []
        for cluster in clusters:
            combined_text = self._combine_texts(cluster['texts'])
            polygon = self._polygon_from_rect(cluster['rect'])
            merged_results.append((combined_text, polygon))
        return merged_results

    def _rects_should_merge(self, rect_a, rect_b, strict, max_gap):
        if rect_a.intersects(rect_b):
            return True
        distance = self._rect_distance(rect_a, rect_b)
        if distance > max_gap:
            return False
        vertical_overlap = self._axis_overlap_ratio(
            rect_a.top(), rect_a.top() + rect_a.height(),
            rect_b.top(), rect_b.top() + rect_b.height()
        )
        horizontal_overlap = self._axis_overlap_ratio(
            rect_a.left(), rect_a.left() + rect_a.width(),
            rect_b.left(), rect_b.left() + rect_b.width()
        )
        if strict:
            if vertical_overlap >= 0.35 and distance <= max_gap * 0.75:
                return True
            if horizontal_overlap >= 0.55 and distance <= max_gap * 0.75:
                return True
            return False
        if vertical_overlap >= 0.2 or horizontal_overlap >= 0.65:
            return True
        return distance <= max_gap * 0.6

    def _rect_distance(self, rect_a, rect_b):
        ax1 = rect_a.left()
        ax2 = rect_a.right()
        ay1 = rect_a.top()
        ay2 = rect_a.bottom()
        bx1 = rect_b.left()
        bx2 = rect_b.right()
        by1 = rect_b.top()
        by2 = rect_b.bottom()
        dx = max(0, max(bx1 - ax2, ax1 - bx2))
        dy = max(0, max(by1 - ay2, ay1 - by2))
        return math.hypot(dx, dy)

    def _axis_overlap_ratio(self, a_start, a_end, b_start, b_end):
        overlap = max(0.0, min(a_end, b_end) - max(a_start, b_start))
        if overlap <= 0:
            return 0.0
        min_size = max(1.0, min(a_end - a_start, b_end - b_start))
        return overlap / min_size

    def _polygon_from_rect(self, rect):
        x1 = rect.left()
        y1 = rect.top()
        x2 = rect.right()
        y2 = rect.bottom()
        return QPolygon([
            QPoint(x1, y1),
            QPoint(x2, y1),
            QPoint(x2, y2),
            QPoint(x1, y2),
        ])

    def _clamp_rect(self, rect, width, height):
        x = max(0, rect.left())
        y = max(0, rect.top())
        right = min(rect.right(), width - 1)
        bottom = min(rect.bottom(), height - 1)
        if right < x:
            right = x
        if bottom < y:
            bottom = y
        return QRect(x, y, (right - x) + 1, (bottom - y) + 1)

    def _refine_polygon_with_image(self, cv_image, polygon):
        rect = polygon.boundingRect()
        h, w = cv_image.shape[:2]
        rect = self._clamp_rect(rect, w, h)
        if rect.width() <= 2 or rect.height() <= 2:
            return self._polygon_from_rect(rect)

        x, y, width, height = rect.left(), rect.top(), rect.width(), rect.height()
        crop = cv_image[y:y + height, x:x + width]
        if crop.size == 0:
            return self._polygon_from_rect(rect)

        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        blur = cv2.GaussianBlur(gray, (3, 3), 0)

        _, thresh_inv = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
        _, thresh = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        candidates = [thresh_inv, thresh]

        best_rect = None
        best_area = None
        for mask in candidates:
            coords = cv2.findNonZero(mask)
            if coords is None:
                continue
            bx, by, bw, bh = cv2.boundingRect(coords)
            area = bw * bh
            if best_rect is None or area < best_area:
                best_rect = (bx, by, bw, bh)
                best_area = area

        if best_rect is None:
            return self._polygon_from_rect(rect)

        bx, by, bw, bh = best_rect
        pad = max(1, int(min(bw, bh) * 0.05))
        bx = max(0, bx - pad)
        by = max(0, by - pad)
        bw = min(width - bx, bw + pad * 2)
        bh = min(height - by, bh + pad * 2)

        refined_rect = QRect(x + bx, y + by, max(1, bw), max(1, bh))
        refined_rect = self._clamp_rect(refined_rect, w, h)
        return self._polygon_from_rect(refined_rect)

    def _combine_texts(self, texts):
        parts = [t.strip() for t in texts if t and t.strip()]
        return ' '.join(parts)
    
    def _on_opacity_slider_pressed(self):
        area = self.selected_typeset_area
        if not area or area not in self.typeset_areas:
            return
        self.set_transform_preview_active(True)

    def _on_opacity_slider_changed(self, value):
        area = self.selected_typeset_area
        if not area or area not in self.typeset_areas:
            return
        opacity = value / 100.0
        area.opacity = opacity
        if hasattr(self, 'layer_opacity_label'):
            self.layer_opacity_label.setText(f"{value}%")
        # Defer heavy full-canvas rasterization so rapid slider ticks do not freeze the event loop
        slider = getattr(self, 'layer_opacity_slider', None)
        if slider is not None and slider.isSliderDown() and not self.is_transform_preview:
            self.set_transform_preview_active(True)
        self.schedule_typeset_redraw(30)

    def _on_opacity_slider_released(self):
        if getattr(self, 'is_transform_preview', False):
            self.set_transform_preview_active(False)
        else:
            self.schedule_typeset_redraw(0)

    def toggle_left_panel(self):
        if not hasattr(self, 'left_panel_widget') or self.left_panel_widget is None:
            return
        is_visible = self.left_panel_widget.isVisible()
        self._update_center_panel_constraints(left_visible=not is_visible)
        self.left_panel_widget.setVisible(not is_visible)
        if hasattr(self, 'toggle_left_btn') and self.toggle_left_btn is not None:
            blocker = QSignalBlocker(self.toggle_left_btn)
            self.toggle_left_btn.setChecked(not is_visible)
            self.toggle_left_btn.setText(NavText.SHOW_FOLDER if is_visible else NavText.HIDE_FOLDER)
        self._schedule_window_geometry_guard()
            
    def toggle_right_panel(self):
        if not hasattr(self, 'right_panel_scroll') or self.right_panel_scroll is None:
            return
        is_visible = self.right_panel_scroll.isVisible()
        self._update_center_panel_constraints(right_visible=not is_visible)
        self.right_panel_scroll.setVisible(not is_visible)
        if hasattr(self, 'toggle_right_btn') and self.toggle_right_btn is not None:
            blocker = QSignalBlocker(self.toggle_right_btn)
            self.toggle_right_btn.setChecked(not is_visible)
            self.toggle_right_btn.setText(NavText.SHOW_TOOLS if is_visible else NavText.HIDE_TOOLS)
        self._schedule_window_geometry_guard()

    def toggle_focus_mode(self):
        left_exists = hasattr(self, 'left_panel_widget') and self.left_panel_widget is not None
        right_exists = hasattr(self, 'right_panel_scroll') and self.right_panel_scroll is not None
        
        if not left_exists and not right_exists:
            return
            
        any_visible = (left_exists and self.left_panel_widget.isVisible()) or (right_exists and self.right_panel_scroll.isVisible())
        
        if any_visible:
            self._update_center_panel_constraints(left_visible=False, right_visible=False)
            if left_exists: self.left_panel_widget.setVisible(False)
            if right_exists: self.right_panel_scroll.setVisible(False)
            self.statusBar().showMessage(NavText.FOCUS_MODE_STATUS, 3000)
        else:
            self._update_center_panel_constraints(left_visible=True, right_visible=True)
            if left_exists: self.left_panel_widget.setVisible(True)
            if right_exists: self.right_panel_scroll.setVisible(True)
            self.statusBar().showMessage("Sidebar panels restored.", 2000)
            
        if left_exists and hasattr(self, 'toggle_left_btn') and self.toggle_left_btn is not None:
            blocker = QSignalBlocker(self.toggle_left_btn)
            self.toggle_left_btn.setChecked(self.left_panel_widget.isVisible())
            self.toggle_left_btn.setText(NavText.SHOW_FOLDER if not self.left_panel_widget.isVisible() else NavText.HIDE_FOLDER)
        if right_exists and hasattr(self, 'toggle_right_btn') and self.toggle_right_btn is not None:
            blocker = QSignalBlocker(self.toggle_right_btn)
            self.toggle_right_btn.setChecked(self.right_panel_scroll.isVisible())
            self.toggle_right_btn.setText(NavText.SHOW_TOOLS if not self.right_panel_scroll.isVisible() else NavText.HIDE_TOOLS)
        self._schedule_window_geometry_guard()

    def _on_compare_mode_toggled(self, checked: bool):
        """Aktifkan/nonaktifkan Quick Compare mode (tampilkan gambar asli tanpa typeset)."""
        self._compare_mode_active = checked
        self._set_compare_controls_checked(checked)
        key, record = self._current_inpaint_record()
        if checked:
            pre_inpaint_image = self._resolve_pre_inpaint_image(key, record) if self._has_inpaint_state(key, record) else None
            if pre_inpaint_image is not None:
                self._apply_base_image(pre_inpaint_image)
                if getattr(self, 'original_pixmap', None) is not None:
                    self.typeset_pixmap = self.original_pixmap.copy()
                self.update_display()
                if hasattr(self, 'statusBar'):
                    self.statusBar().showMessage("Compare Mode: Menampilkan gambar sebelum inpainting", 0)
            elif getattr(self, 'unmodified_original_pixmap', None) and not self.unmodified_original_pixmap.isNull():
                self.typeset_pixmap = self.unmodified_original_pixmap.copy()
                self.update_display()
                if hasattr(self, 'statusBar'):
                    self.statusBar().showMessage("Compare Mode: Menampilkan gambar asli tanpa typeset", 0)
            else:
                self._set_compare_controls_checked(False)
                self._compare_mode_active = False
                if hasattr(self, 'statusBar'):
                    self.statusBar().showMessage("Tidak ada gambar yang dimuat.", 2000)
        else:
            cleaned_image = self._decode_cleaned_image(record, key=key) if record else None
            if cleaned_image is not None:
                self._apply_base_image(cleaned_image)
            # Kembalikan ke tampilan typeset normal
            self.redraw_all_typeset_areas()
            if hasattr(self, 'statusBar'):
                self.statusBar().showMessage("Compare Mode: Nonaktif", 2000)

    def browse_panel_model(self):
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Select YOLO Model",
            os.path.join(ROOT_DIR, "src", "models"),
            "YOLO Models (*.pt);;All Files (*)"
        )
        if file_path:
            if getattr(self, 'panel_model_path_input', None) is not None:
                self.panel_model_path_input.setText(file_path)
            self.on_panel_model_path_changed(file_path)

    def on_panel_model_path_changed(self, text):
        SETTINGS.setdefault('cleanup', {})['panel_model_path'] = text
        save_settings(SETTINGS)

    def on_show_panels_changed(self, state):
        self.image_label.update()

    def download_panel_model(self, model_path, callback):
        # Premium dark style progress dialog
        progress_dlg = QProgressDialog("Mengunduh model panel YOLO26 dari Hugging Face... (~10MB)", "Batal", 0, 100, self)
        progress_dlg.setWindowModality(Qt.WindowModal)
        progress_dlg.setWindowTitle("Unduh Model Panel")
        progress_dlg.setStyleSheet(theme.progress_dialog_qss())
        progress_dlg.show()

        url = "https://huggingface.co/leoxs22/manga-panel-detector-yolo26n/resolve/main/manga_panel_detector_fp32.pt"
        self._downloader_worker = FileDownloadWorker(url, model_path)
        
        def on_progress(percent, msg):
            progress_dlg.setValue(percent)
            progress_dlg.setLabelText(msg)

        def on_finished(success, msg):
            progress_dlg.close()
            if success:
                self.show_toast("Panel model downloaded", "Model YOLO26 panel detector berhasil diunduh.", kind="success")
                if getattr(self, 'panel_model_path_input', None) is not None:
                    self.panel_model_path_input.setText(model_path)
                self.on_panel_model_path_changed(model_path)
                callback()
            else:
                if msg != "Cancelled":
                    self.show_banner("panel-model-download-error", "Model download failed", msg, kind="error")

        self._downloader_worker.progress.connect(on_progress)
        self._downloader_worker.finished.connect(on_finished)
        progress_dlg.canceled.connect(self._downloader_worker.cancel)
        self._downloader_worker.start()

    def _sort_panels_rtl(self, panels):
        if not panels:
            return []
        
        sorted_by_y = sorted(panels, key=lambda r: r.y())
        rows = []
        for panel in sorted_by_y:
            added = False
            for row in rows:
                ref = row[0]
                overlap_y1 = max(ref.y(), panel.y())
                overlap_y2 = min(ref.y() + ref.height(), panel.y() + panel.height())
                overlap_h = overlap_y2 - overlap_y1
                
                min_h = min(ref.height(), panel.height())
                if overlap_h > 0.3 * min_h:
                    row.append(panel)
                    added = True
                    break
            if not added:
                rows.append([panel])
        
        sorted_panels = []
        for row in rows:
            sorted_row = sorted(row, key=lambda r: r.x() + r.width(), reverse=True)
            sorted_panels.extend(sorted_row)
            
        return sorted_panels

    def _sort_areas_by_panels(self, areas, sorted_panels):
        panel_mapping = {i: [] for i in range(len(sorted_panels))}
        floating_areas = []
        
        for area in areas:
            rect = area.rect
            cx = rect.x() + rect.width() / 2
            cy = rect.y() + rect.height() / 2
            point = QPointF(cx, cy).toPoint()
            
            assigned = False
            for idx, panel in enumerate(sorted_panels):
                if panel.contains(point):
                    panel_mapping[idx].append(area)
                    assigned = True
                    break
            if not assigned:
                floating_areas.append(area)
        
        sorted_areas = []
        
        def sort_group_rtl(group):
            by_y = sorted(group, key=lambda a: a.rect.y())
            sub_rows = []
            for area in by_y:
                added = False
                for sub_row in sub_rows:
                    ref = sub_row[0]
                    if abs(ref.rect.y() - area.rect.y()) < 35:
                        sub_row.append(area)
                        added = True
                        break
                if not added:
                    sub_rows.append([area])
            
            sorted_group = []
            for sub_row in sub_rows:
                sorted_sub_row = sorted(sub_row, key=lambda a: a.rect.x() + a.rect.width(), reverse=True)
                sorted_group.extend(sorted_sub_row)
            return sorted_group
            
        for idx in range(len(sorted_panels)):
            sorted_areas.extend(sort_group_rtl(panel_mapping[idx]))
            
        sorted_areas.extend(sort_group_rtl(floating_areas))
        return sorted_areas

    def sort_areas_rtl(self):
        if not self.typeset_areas:
            self.show_toast("No areas", "Tidak ada balon teks untuk diurutkan.", kind="info")
            return

        panels = getattr(self, 'detected_panels', [])
        if not panels:
            panels = self.detect_panels_opencv_fallback()
            self.detected_panels = panels
            if getattr(self, 'show_panels_checkbox', None) is not None:
                self.show_panels_checkbox.setChecked(True)
            self.image_label.update()

        sorted_panels = self._sort_panels_rtl(panels)
        sorted_areas = self._sort_areas_by_panels(self.typeset_areas, sorted_panels)
        self.typeset_areas = sorted_areas
        
        current_key = self.get_current_data_key()
        if current_key:
            self._update_typeset_record(
                current_key,
                areas=list(self.typeset_areas),
                redo=list(self.redo_stack),
            )

        self.redraw_all_typeset_areas(refresh_layers=True)
        self.statusBar().showMessage("Urutan balon teks berhasil disortir berdasarkan RTL.", 3000)

    def start_full_page_translation(self):
        if not self.current_image_path:
            self.show_banner("full-page-no-image", "No image", "Buka gambar manga terlebih dahulu.", kind="warning")
            return

        # Re-entrancy guard: jangan spawn worker baru bila single/batch masih berjalan.
        worker = getattr(self, '_full_page_worker', None)
        if worker is not None and worker.isRunning():
            self.show_banner("full-page-busy", "Sedang berjalan",
                             "Penerjemahan halaman masih diproses. Tunggu hingga selesai.", kind="warning")
            return
        batch = getattr(self, '_full_batch_worker', None)
        if batch is not None and batch.isRunning():
            self.show_banner("full-batch-busy", "Sedang berjalan",
                             FullPageBatchText.BATCH_BUSY, kind="warning")
            return

        # Cakupan batch (tab Full): selain 'current' ditangani worker batch.
        scope_combo = getattr(self, 'full_scope_combo', None)
        if scope_combo is not None and scope_combo.currentData() != 'current':
            self._start_full_page_batch(scope_combo.currentData())
            return

        settings, use_ai_vision = self._collect_full_page_settings()
        target_pdf_page = self.current_pdf_page if self.pdf_document else -1
        target_key = self.get_current_data_key(path=self.current_image_path, page=target_pdf_page)
        page_pil = None
        if target_pdf_page != -1 and getattr(self, 'current_image_pil', None) is not None:
            page_pil = self.current_image_pil.copy()

        self.auto_translate_page_btn.setText("Memproses Halaman...")
        self.auto_translate_page_btn.setIcon(app_icon("clock", theme.COLORS['bg'], size=15))
        self.auto_translate_page_btn.setEnabled(False)

        page_label = os.path.basename(self.current_image_path)
        if target_pdf_page != -1:
            page_label = f"{page_label} (Hal. {target_pdf_page + 1})"

        dialog = FullPageProgressDialog(self, page_label)
        self._full_page_dialog = dialog

        self._full_page_worker = FullPageTranslateWorker(
            self,
            self.current_image_path,
            settings,
            use_ai_vision,
            target_key=target_key,
            pdf_page=target_pdf_page,
            page_pil=page_pil,
        )
        self._full_page_worker.seed_dialogue(self._qc_prior_dialogue(self.current_image_path))
        self._full_page_worker.progress.connect(
            lambda pct, msg: (
                self.statusBar().showMessage(f"{msg} ({pct}%)"),
                dialog.set_progress(pct, msg) if getattr(self, '_full_page_dialog', None) is dialog else None,
            )
        )
        self._full_page_worker.finished.connect(self.on_full_page_translation_finished)
        self._full_page_worker.error.connect(self.on_full_page_translation_error)
        self._full_page_worker.finished.connect(self._full_page_worker.deleteLater)
        self._full_page_worker.error.connect(self._full_page_worker.deleteLater)
        dialog.cancel_requested.connect(self.cancel_full_page_translation)

        dialog.show()
        self._full_page_worker.start()

class FileDownloadWorker(QThread):
    progress = pyqtSignal(int, str)
    finished = pyqtSignal(bool, str)

    def __init__(self, url, save_path):
        super().__init__()
        self.url = url
        self.save_path = save_path
        self._is_cancelled = False

    def run(self):
        try:
            os.makedirs(os.path.dirname(self.save_path), exist_ok=True)
            response = requests.get(self.url, stream=True, timeout=20)
            response.raise_for_status()
            total_size = int(response.headers.get('content-length', 0))
            
            bytes_written = 0
            with open(self.save_path, 'wb') as f:
                for chunk in response.iter_content(chunk_size=8192):
                    if self._is_cancelled:
                        break
                    if chunk:
                        f.write(chunk)
                        bytes_written += len(chunk)
                        if total_size > 0:
                            percent = int((bytes_written / total_size) * 100)
                            self.progress.emit(percent, f"Downloading: {percent}% ({bytes_written//1024} KB / {total_size//1024} KB)")
            
            if self._is_cancelled:
                if os.path.exists(self.save_path):
                    try: os.remove(self.save_path)
                    except Exception: pass
                self.finished.emit(False, "Cancelled")
            else:
                self.finished.emit(True, "Success")
        except Exception as e:
            if os.path.exists(self.save_path):
                try: os.remove(self.save_path)
                except Exception: pass
            self.finished.emit(False, str(e))

    def cancel(self):
        self._is_cancelled = True

class FullPageTranslateWorker(QThread):
    progress = pyqtSignal(int, str)
    finished = pyqtSignal(list, str)
    error = pyqtSignal(str)

    def __init__(self, main_app, image_path, settings, use_ai_vision, *, target_key=None, pdf_page=-1, page_pil=None):
        super().__init__()
        self.main_app = main_app
        self.image_path = image_path
        self.target_key = target_key if target_key is not None else image_path
        self.pdf_page = pdf_page
        self._page_pil = page_pil
        self._chapter = None
        self._chapter_index = 0
        self._short = {}
        self._prior = []
        self._terms = ChapterTerms(SETTINGS.get('glossary'))
        self.settings = settings
        self.use_ai_vision = use_ai_vision
        self._is_cancelled = False
        # Hasil inpaint full-page (PIL RGB) — dibaca handler untuk dipasang
        # sebagai base image canvas. None bila inpaint dilewati/gagal.
        self.cleaned_image_pil = None
        self.last_created_areas = []
        self.last_error = None

    def cancel(self):
        self._is_cancelled = True

    def run(self):
        self.last_created_areas = []
        self.last_error = None
        try:
            if self._page_pil is not None:
                pil_image = self._page_pil.convert('RGB')
            else:
                pil_image = Image.open(self.image_path).convert('RGB')
            cv_image = cv2.cvtColor(np.array(pil_image), cv2.COLOR_RGB2BGR)
            h, w = cv_image.shape[:2]
            
            created_areas = []

            if self.use_ai_vision:
                self.progress.emit(10, "Mengirim halaman ke AI Vision...")
                provider, model_name = (
                    self.settings.get('vision_model')
                    or self.settings.get('ai_model', ('Gemini', 'gemini-1.5-flash'))
                )
                target_lang = self.settings.get('target_lang', 'Indonesian')
                # 'ai_ocr' = VLM menerjemahkan sekaligus; selain itu VLM hanya OCR,
                # terjemahan dikerjakan model AI Translate via _translate_batch.
                direct_translate = self.settings.get('full_translator', 'ai_translate') == 'ai_ocr'

                translate_step = f"   - Translate the text into {target_lang}.\n" if direct_translate else ""
                translation_key_doc = (
                    f'- "translation": the translated text in {target_lang}.\n' if direct_translate else ''
                )
                prompt = f"""
You are an expert manga {'translator' if direct_translate else 'transcriber'}. Analyze this manga page image.
1. Identify all text regions: dialogue bubbles, thought bubbles, narration boxes, captions, and chapter titles — INCLUDE text even when it sits outside a speech bubble.
2. STRICTLY IGNORE sound effects (SFX / onomatopoeia): large stylized hand-drawn lettering integrated into the artwork, such as impact sounds or screams drawn as art. SFX is NOT dialogue — never include it, even when it is the only text in a panel.
3. For each region:
   - Perform OCR (detect the original language, e.g. Japanese, Chinese, or English).
{translate_step}4. Return the results ONLY as valid JSON: a single object with the key "regions" whose value is an array. No markdown code blocks, no commentary.
Each element of "regions" MUST have exactly these keys:
- "box": [x, y, width, height] — integer pixel coordinates of the bounding box on the original image.
- "original": the detected original text, transcribed exactly as written.
{translation_key_doc}
Image dimensions: Width = {w} pixels, Height = {h} pixels. Every box must fit within these dimensions.
Do NOT invent regions and do NOT return placeholder values. If the page has no translatable text, return {{"regions": []}}.
"""
                response_text = ""
                if provider == 'Gemini':
                    api_key = get_active_key('gemini')
                    if not api_key:
                        raise Exception("Gemini API Key belum dikonfigurasi.")
                    genai.configure(api_key=api_key)
                    model = genai.GenerativeModel(model_name)
                    response = model.generate_content(
                        [prompt, pil_image],
                        generation_config={
                            "max_output_tokens": 4096,
                            "temperature": 0.1,
                            "response_mime_type": "application/json"
                        }
                    )
                    response_text = response.text if response else ""
                    if response and hasattr(response, 'usage_metadata') and response.usage_metadata:
                        in_tok = response.usage_metadata.prompt_token_count
                        out_tok = response.usage_metadata.candidates_token_count
                        if hasattr(self.main_app, "api_cost_signal"):
                            self.main_app.api_cost_signal.emit(in_tok, out_tok, 'Gemini', model_name)
                elif provider in ('OpenAI', 'OpenRouter'):
                    if provider == 'OpenAI':
                        client = getattr(self.main_app, "openai_client", None)
                        if not client:
                            api_key = get_active_key('openai')
                            if not api_key:
                                raise Exception("OpenAI API Key belum dikonfigurasi.")
                            client = OpenAI(api_key=api_key)
                    else:  # OpenRouter
                        api_key = (
                            SETTINGS.get('ocr', {}).get('openrouter', {}).get('api_key', '').strip() or
                            get_openrouter_api_key()
                        )
                        if not api_key:
                            raise Exception("OpenRouter API Key belum dikonfigurasi.")
                        client = OpenAI(
                            api_key=api_key,
                            base_url="https://openrouter.ai/api/v1"
                        )
                    
                    buffered = io.BytesIO()
                    pil_image.save(buffered, format="JPEG")
                    base64_image = base64.b64encode(buffered.getvalue()).decode('utf-8')
                    
                    try:
                        resp = client.chat.completions.create(
                            model=model_name,
                            messages=[
                                {
                                    "role": "user",
                                    "content": [
                                        {"type": "text", "text": prompt},
                                        {
                                            "type": "image_url",
                                            "image_url": {
                                                "url": f"data:image/jpeg;base64,{base64_image}"
                                            }
                                        }
                                    ]
                                }
                            ],
                            response_format={"type": "json_object"},
                            max_tokens=4096,
                            temperature=0.1
                        )
                    except Exception as api_err:
                        # Fallback for models that do not support response_format/JSON mode
                        if "response_format" in str(api_err) or "json" in str(api_err).lower():
                            resp = client.chat.completions.create(
                                model=model_name,
                                messages=[
                                    {
                                        "role": "user",
                                        "content": [
                                            {"type": "text", "text": prompt},
                                            {
                                                "type": "image_url",
                                                "image_url": {
                                                    "url": f"data:image/jpeg;base64,{base64_image}"
                                                }
                                            }
                                        ]
                                    }
                                ],
                                max_tokens=4096,
                                temperature=0.1
                            )
                        else:
                            raise api_err
                    response_text = resp.choices[0].message.content
                    if resp and hasattr(resp, 'usage') and resp.usage:
                        in_tok = resp.usage.prompt_tokens
                        out_tok = resp.usage.completion_tokens
                        if hasattr(self.main_app, "api_cost_signal"):
                            self.main_app.api_cost_signal.emit(in_tok, out_tok, provider, model_name)
                else:
                    raise Exception(f"Provider AI Vision '{provider}' tidak didukung.")

                if not response_text:
                    raise Exception("AI Vision tidak mengembalikan respon.")

                # Save response for debugging under .cache/ai_temp
                try:
                    ai_temp_dir = os.path.join(ROOT_DIR, ".cache", "ai_temp")
                    os.makedirs(ai_temp_dir, exist_ok=True)
                    with open(os.path.join(ai_temp_dir, "full_page_response.txt"), "w", encoding="utf-8") as f:
                        f.write(response_text)
                except Exception:
                    pass

                self.progress.emit(50, "Mengekstrak hasil terjemahan AI Vision...")
                try:
                    # Robust extraction of JSON from markdown blocks
                    json_match = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", response_text)
                    cleaned_json = json_match.group(1).strip() if json_match else response_text.strip()
                    
                    data = json.loads(cleaned_json)
                    items = []
                    if isinstance(data, list):
                        items = data
                    elif isinstance(data, dict):
                        # Find the list of regions in the dict (checking common keys)
                        for k, v in data.items():
                            if isinstance(v, list) and len(v) > 0 and isinstance(v[0], dict):
                                if any(box_key in v[0] for box_key in ('box', 'rect', 'bounding_box', 'bbox', 'position', 'coordinates')):
                                    items = v
                                    break
                        else:
                            # Fallback: find any list of dicts that is not empty
                            for k, v in data.items():
                                if isinstance(v, list) and len(v) > 0 and isinstance(v[0], dict):
                                    items = v
                                    break
                        if not items and any(box_key in data for box_key in ('box', 'rect', 'bounding_box', 'bbox', 'position', 'coordinates')):
                            items = [data]
                    
                    total_items = len(items)
                    for idx, item in enumerate(items):
                        if self._is_cancelled:
                            break
                        box = (
                            item.get('box') or 
                            item.get('rect') or 
                            item.get('bounding_box') or 
                            item.get('bbox') or 
                            item.get('position') or 
                            item.get('coordinates')
                        )
                        if not box:
                            continue
                        
                        # Parse box in various formats (dict, list of 4, list of lists)
                        parsed_box = None
                        if isinstance(box, dict):
                            bx = box.get('x') or box.get('x_min') or box.get('left')
                            by = box.get('y') or box.get('y_min') or box.get('top')
                            bw = box.get('width') or box.get('w') or (box.get('x_max', 0) - bx if bx is not None else None)
                            bh = box.get('height') or box.get('h') or (box.get('y_max', 0) - by if by is not None else None)
                            if bx is not None and by is not None and bw is not None and bh is not None:
                                try:
                                    parsed_box = (int(float(bx)), int(float(by)), int(float(bw)), int(float(bh)))
                                except ValueError:
                                    pass
                        elif isinstance(box, (list, tuple)):
                            if len(box) == 4:
                                try:
                                    parsed_box = (int(float(box[0])), int(float(box[1])), int(float(box[2])), int(float(box[3])))
                                except ValueError:
                                    pass
                            elif len(box) == 2 and isinstance(box[0], (list, tuple)) and isinstance(box[1], (list, tuple)):
                                try:
                                    bx1, by1 = float(box[0][0]), float(box[0][1])
                                    bx2, by2 = float(box[1][0]), float(box[1][1])
                                    parsed_box = (int(min(bx1, bx2)), int(min(by1, by2)), int(abs(bx2 - bx1)), int(abs(by2 - by1)))
                                except (ValueError, IndexError):
                                    pass
                        
                        if not parsed_box:
                            continue
                            
                        x, y, bw, bh = parsed_box
                        x = max(0, min(x, w - 1))
                        y = max(0, min(y, h - 1))
                        bw = max(5, min(bw, w - x))
                        bh = max(5, min(bh, h - y))
                        
                        rect = QRect(x, y, bw, bh)
                        original_text = (
                            item.get('original') or 
                            item.get('original_text') or 
                            item.get('ocr') or 
                            item.get('text') or 
                            item.get('src') or 
                            ''
                        )
                        translated_text = (
                            item.get('translation') or
                            item.get('translated') or
                            item.get('translation_text') or
                            item.get('translated_text') or
                            item.get('dest') or
                            ''
                        )
                        # Skip item hampa: mode langsung butuh terjemahan; mode
                        # AI Translate butuh teks asli untuk diterjemahkan nanti.
                        if direct_translate and not str(translated_text).strip():
                            continue
                        if not direct_translate and not str(original_text).strip():
                            continue

                        area_payload = {
                            'rect': rect,
                            'text': translated_text,
                            'original_text': original_text,
                            'polygon': QPolygon([rect.topLeft(), rect.topRight(), rect.bottomRight(), rect.bottomLeft()]),
                            'settings': self.settings
                        }
                        created_areas.append(area_payload)

                except Exception as je:
                    raise Exception(f"Gagal mem-parsing JSON dari AI Vision: {je}\nResponse: {response_text[:200]}")

            else:
                # ── Pipeline instan lokal (tanpa AI Vision) ──
                # Deteksi region teks memakai model RF-DETR layout (koharu) yang
                # berjalan lokal; OCR tiap region tetap via engine terpilih (AI OCR
                # dsb.), lalu terjemahkan semua dalam satu batch. Bila model atau
                # dependency tidak tersedia, fallback ke metode deteksi lama.
                ocr_engine = self.settings.get('ocr_engine') or 'Tesseract'
                ocr_items = []  # list of (polygon, cleaned_text)
                detected_by_model = False
                if not self._is_cancelled:
                    try:
                        self.progress.emit(10, "Mendeteksi teks (RF-DETR layout)...")
                        self._ocr_blocks_rfdetr(cv_image, ocr_engine, ocr_items)
                        detected_by_model = True
                    except Exception as det_err:
                        print(f"Deteksi RF-DETR gagal, fallback ke metode lama: {det_err}")
                if not detected_by_model:
                    self.progress.emit(10, "Mendeteksi balon teks (morfologi)...")
                    if ocr_engine in ('AI_OCR', 'MOFRL-GPT'):
                        # Engine AI OCR: gabungkan kontur morfologi jadi blok bacaan dulu,
                        # baru OCR per blok — dari ratusan request menjadi belasan.
                        self._ocr_blocks_morphological(cv_image, ocr_engine, ocr_items)
                    else:
                        # Engine lokal (EasyOCR/Paddle/dll) punya deteksi native yang sudah
                        # mengembalikan teks sekaligus — pakai langsung, tanpa OCR ulang.
                        detected_regions = self.main_app.detect_text_with_ocr_engine(cv_image, self.settings)
                        for raw_text, polygon in detected_regions or []:
                            self._append_ocr_item(ocr_items, polygon, raw_text)
                        # Fallback: bila deteksi native kosong (mis. plugin belum aktif),
                        # pakai deteksi morfologi + OCR per blok memakai engine terpilih.
                        if not ocr_items and not self._is_cancelled:
                            self._ocr_blocks_morphological(cv_image, ocr_engine, ocr_items)

                if self._is_cancelled:
                    self.finished.emit([], "Dibatalkan.")
                    return
                if not ocr_items:
                    self.finished.emit([], "Tidak ditemukan teks yang bisa diterjemahkan di halaman ini.")
                    return

                from concurrent.futures import ThreadPoolExecutor
                polygons_only = [polygon for polygon, _text in ocr_items]
                texts_only = [text for _polygon, text in ocr_items]
                rfdetr_bubbles = getattr(self, '_rfdetr_bubbles', [])
                rfdetr_panels = getattr(self, '_rfdetr_panels', [])
                do_inpaint = bool(self.settings.get('use_inpaint', True))

                def _worker_translate():
                    self.progress.emit(58, f"Menerjemahkan {len(texts_only)} balon (worker paralel)...")
                    return self._translate_batch(texts_only)

                def _worker_layout_and_inpaint():
                    rects = self._expand_rects_into_bubbles(
                        polygons_only,
                        rfdetr_bubbles,
                        w, h,
                        cv_image=cv_image,
                        panel_rects=rfdetr_panels,
                    )
                    if do_inpaint and not self._is_cancelled:
                        self.progress.emit(75, "Membersihkan teks (worker inpaint paralel)...")
                        self._run_page_inpaint(cv_image, polygons_only, ai_mask=None, expanded_rects=rects)
                    return rects

                # Jalankan worker penerjemahan (API/jaringan) dan worker layout+inpaint
                # secara bersamaan agar tidak saling menunggu.
                with ThreadPoolExecutor(max_workers=2) as stage_pool:
                    fut_tr = stage_pool.submit(_worker_translate)
                    fut_li = stage_pool.submit(_worker_layout_and_inpaint)
                    translations = fut_tr.result()
                    expanded_rects = fut_li.result()

                expanded_rects = self._adapt_rects_to_text_density(
                    cv_image,
                    expanded_rects,
                    polygons_only,
                    translations,
                    panel_rects=rfdetr_panels,
                )

                for idx, ((polygon, processed_text), translated_text) in enumerate(zip(ocr_items, translations)):
                    if self._is_cancelled:
                        break
                    rect = expanded_rects[idx]
                    area_payload = {
                        'rect': rect,
                        'text': translated_text,
                        'original_text': processed_text,
                        'polygon': polygon,
                        'settings': self.settings
                    }
                    created_areas.append(area_payload)

            # ── Refinement region AI Vision + Paralel Translate & Inpaint ──
            if self.use_ai_vision and created_areas and not self._is_cancelled:
                self.progress.emit(80, "Menyesuaikan region ke balon teks...")
                try:
                    ai_mask = self._refine_and_mask_ai_regions(cv_image, created_areas)
                except Exception as re_err:
                    print(f"Refinement region AI Vision gagal: {re_err}")
                    ai_mask = np.zeros(cv_image.shape[:2], dtype=np.uint8)

                need_translate = self.settings.get('full_translator', 'ai_translate') != 'ai_ocr'
                do_inpaint = bool(self.settings.get('use_inpaint', True))
                from concurrent.futures import ThreadPoolExecutor
                with ThreadPoolExecutor(max_workers=2) as vision_pool:
                    fut_tr = None
                    fut_inp = None
                    if need_translate and not self._is_cancelled:
                        self.progress.emit(85, f"Menerjemahkan {len(created_areas)} teks & inpaint paralel...")
                        fut_tr = vision_pool.submit(
                            self._translate_batch,
                            [p['original_text'] for p in created_areas]
                        )
                    if do_inpaint and not self._is_cancelled:
                        if not need_translate:
                            self.progress.emit(88, "Membersihkan teks (inpaint halaman)...")
                        fut_inp = vision_pool.submit(
                            self._run_page_inpaint,
                            cv_image,
                            [p['polygon'] for p in created_areas],
                            ai_mask
                        )
                    if fut_tr is not None:
                        translations = fut_tr.result()
                        for area_payload, translated in zip(created_areas, translations):
                            area_payload['text'] = translated
                    if fut_inp is not None:
                        fut_inp.result()

                if not self._is_cancelled:
                    adapted_rects = self._adapt_rects_to_text_density(
                        cv_image,
                        [p['rect'] for p in created_areas],
                        [p['polygon'] for p in created_areas],
                        [p.get('text', '') for p in created_areas],
                        panel_rects=getattr(self, '_rfdetr_panels', []),
                    )
                    for area_payload, adapted_rect in zip(created_areas, adapted_rects):
                        area_payload['rect'] = adapted_rect

            if self._is_cancelled:
                self.last_created_areas = []
                self.finished.emit([], "Dibatalkan.")
                return

            if created_areas:
                if self._chapter is not None:
                    self._chapter._wait_turn(self._chapter_index)
                if self._is_cancelled:
                    return
                self._qc_page(created_areas, cv_image)
                for payload in created_areas:
                    payload['page_width'] = pil_image.width
                self.last_created_areas = list(created_areas)
                self.finished.emit(created_areas, "Success")
            else:
                self.last_created_areas = []
                self.finished.emit([], "Tidak ditemukan balon teks/koordinat yang valid. Silakan cek file .cache/ai_temp/full_page_response.txt untuk melihat respon AI.")
        except Exception as e:
            import traceback
            error_detail = traceback.format_exc()
            print(error_detail)
            try:
                ai_temp_dir = os.path.join(ROOT_DIR, ".cache", "ai_temp")
                os.makedirs(ai_temp_dir, exist_ok=True)
                with open(os.path.join(ai_temp_dir, "full_page_error.txt"), "w", encoding="utf-8") as f:
                    f.write(error_detail)
            except Exception:
                pass
            self.last_error = str(e)
            self.error.emit(str(e))

    def seed_dialogue(self, pairs):
        self._prior = pairs
        for source, text in pairs:
            self._terms.check(source, text)

    @staticmethod
    def _qc_crop(image, area):
        rect = area['polygon'].boundingRect()
        return image[max(0, rect.top()-4):rect.bottom()+5, max(0, rect.left()-4):rect.right()+5]

    def _verify_ocr_conflict(self, image, area, conflict, reference):
        term, previous, example = conflict
        source = area['original_text']
        crop = self._qc_crop(image, area)
        if not crop.size or source.count(term) != 1:
            return
        target = self.settings.get('target_lang', 'Indonesian')
        if reference is not None:
            h = max(reference.shape[0], crop.shape[0])
            left = reference.shape[1]
            pair = np.full((h, left + 16 + crop.shape[1], 3), 255, np.uint8)
            pair[:reference.shape[0], :left] = reference
            pair[:, left+7:left+9] = 100
            pair[:crop.shape[0], left+16:] = crop
            crop = pair
        prompt = build_ocr_review_prompt(source, [term, previous], example, target, reference is not None)
        try:
            response = self.main_app._call_ai_ocr(
                cv2.resize(crop, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC),
                self.settings['ocr_ai_provider'], self.settings['ocr_ai_model_id'], review_prompt=prompt)
            result = json.loads(clean_ai_text_output(response))
        except Exception:
            return  # Keep the original and let the local check mark it for review.
        if not isinstance(result, dict) or result.get('spelling') != previous:
            return
        text = result.get('translation')
        if (not isinstance(text, str) or not text.strip() or len(text) > max(80, 2 * len(area['text']))
                or (target == 'Indonesian' and re.search(r'[ぁ-ヺ一-鿿]', text))):
            return
        area.update(qc_source=source, qc_draft=area['text'], original_text=source.replace(term, previous),
                    text=self._clean_translated_punctuation(text.strip()))

    def _qc_page(self, areas, image=None):
        """Check every route, including direct vision and per-balloon fallback."""
        terms = self._chapter._terms if self._chapter is not None else self._terms
        can_verify = (image is not None and self.settings.get('ocr_engine') == 'AI_OCR'
                      and not self.use_ai_vision)
        for i, area in enumerate(areas):
            if can_verify and not self._is_cancelled:
                conflicts = list(terms.ocr_conflicts(area.get('original_text') or ''))
                if len(conflicts) == 1:
                    self._verify_ocr_conflict(image, area, conflicts[0], terms.reference_crop(conflicts[0][1]))
                    can_verify = False
            source = area.get('original_text') or ''
            draft = (area.get('text') or '').strip()
            warnings = []
            if not draft or draft.startswith('[TRANSLATION ERROR'):
                area['text'] = source
                warnings.append(FullPageBatchText.QC_UNTRANSLATED)
            else:
                text, warnings = terms.check(source, draft)
                if image is not None and not warnings and area.get('polygon') and self.settings.get('ocr_engine') == 'AI_OCR':
                    terms.remember_crop(source, self._qc_crop(image, area))
                area['text'] = text
                if text != draft:
                    area['qc_draft'] = draft
                if self.settings.get('target_lang', 'Indonesian') == 'Indonesian' and re.search(r'[ぁ-ヺ一-鿿]', text):
                    warnings.append(FullPageBatchText.QC_UNTRANSLATED)
                short = self._short.get(i + 1)
                if short and text == draft and not area.get('qc_source') and not warnings and len(short) < len(text):
                    # Do not shorten away names or numbers, or introduce source script.
                    required = re.findall(r'\b[A-Z][a-z]+\b|\d+', text)
                    if (not re.search(r'[ぁ-ヺ一-鿿]', short)
                            and all(word in short for word in required if not text.startswith(word) or word.isdigit())):
                        area['short'] = short
            if warnings:
                area['auto_qc'] = warnings
        if self._chapter is not None:
            good = [a for a in areas if not a.get('auto_qc')]
            self._chapter._finish_dialogue(self._chapter_index,
                [a.get('original_text') for a in good], [a['text'] for a in good])

    def _append_ocr_item(self, ocr_items, polygon, raw_text):
        """Bersihkan hasil OCR dan tambahkan ke daftar bila layak diterjemahkan."""
        processed = self.main_app.clean_and_join_text(raw_text or '')
        if not processed:
            return
        # Marker error dari engine, mis. "[ERROR: ...]" / "[PADDLEOCR RUNTIME ERROR]"
        if processed.startswith('[') and processed.endswith(']'):
            return
        if len(processed) <= 1 and not processed.isalnum():
            return
        ocr_items.append((polygon, processed))

    def _ocr_polygons_parallel(self, cv_image, block_polys, ocr_engine, ocr_items, base_pct=12, span_pct=40):
        """OCR banyak blok teks secara paralel menggunakan worker pool, tetap menjaga urutan baca."""
        total_regions = len(block_polys)
        if total_regions == 0:
            return
        from concurrent.futures import ThreadPoolExecutor, as_completed
        import threading

        # Engine berbasis proses/API/ONNX ringan aman dijalankan paralel penuh;
        # engine PyTorch single-instance disinkronkan lewat lock agar bebas race.
        parallel_engines = {'Tesseract', 'AI_OCR', 'MOFRL-GPT', 'RapidOCR'}
        if ocr_engine in parallel_engines:
            max_workers = min(total_regions, max(2, min(6, os.cpu_count() or 4)))
            engine_lock = None
        else:
            max_workers = min(total_regions, 2)
            if not hasattr(self.main_app, '_local_ocr_engine_lock'):
                self.main_app._local_ocr_engine_lock = threading.Lock()
            engine_lock = self.main_app._local_ocr_engine_lock

        raw_results = [None] * total_regions
        done_count = 0
        progress_lock = threading.Lock()

        def _ocr_one(idx, poly):
            nonlocal done_count
            if self._is_cancelled:
                return idx, ''
            if engine_lock is not None:
                with engine_lock:
                    text = self.main_app._recognize_polygon(cv_image, poly, ocr_engine, self.settings)
            else:
                text = self.main_app._recognize_polygon(cv_image, poly, ocr_engine, self.settings)
            with progress_lock:
                done_count += 1
                cur_done = done_count
            self.progress.emit(
                base_pct + int((cur_done / max(1, total_regions)) * span_pct),
                f"OCR paralel {cur_done}/{total_regions} blok..."
            )
            return idx, text

        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = [pool.submit(_ocr_one, idx, poly) for idx, poly in enumerate(block_polys)]
            for fut in as_completed(futures):
                if self._is_cancelled:
                    break
                try:
                    idx, raw_text = fut.result()
                    raw_results[idx] = raw_text
                except Exception as ocr_err:
                    print(f"Worker OCR paralel gagal pada blok: {ocr_err}")

        for idx, polygon in enumerate(block_polys):
            if self._is_cancelled:
                break
            self._append_ocr_item(ocr_items, polygon, raw_results[idx] or '')

    def _ocr_blocks_morphological(self, cv_image, ocr_engine, ocr_items):
        """Deteksi blok teks via morfologi (pengganti YOLO) lalu OCR paralel per blok."""
        h, w = cv_image.shape[:2]
        raw_regions = self.main_app._collect_morphological_regions(cv_image, advanced=True)
        merged = self.main_app._merge_text_boxes_to_blocks(raw_regions, cv_image.shape, strict=False)
        block_polys = []
        for _text, polygon in merged:
            rect = polygon.boundingRect()
            if rect.width() < 14 or rect.height() < 14:
                continue
            if rect.width() * rect.height() > w * h * 0.9:
                continue
            block_polys.append(polygon)
        block_polys = self._dedupe_regions(block_polys)
        self._sort_regions_reading_order(block_polys)
        self._ocr_polygons_parallel(cv_image, block_polys, ocr_engine, ocr_items, base_pct=15, span_pct=40)

    def _ocr_blocks_rfdetr(self, cv_image, ocr_engine, ocr_items):
        """Deteksi teks via model RF-DETR layout (koharu) lalu OCR paralel per blok."""
        h, w = cv_image.shape[:2]
        regions = detect_layout_regions(cv_image)
        self._rfdetr_bubbles = [
            QRect(r['xyxy'][0], r['xyxy'][1], r['xyxy'][2] - r['xyxy'][0], r['xyxy'][3] - r['xyxy'][1])
            for r in regions if r['class'] == 'bubble'
        ]
        self._rfdetr_panels = [
            QRect(r['xyxy'][0], r['xyxy'][1], r['xyxy'][2] - r['xyxy'][0], r['xyxy'][3] - r['xyxy'][1])
            for r in regions if r['class'] == 'panel'
        ]
        candidates = []
        for region in regions:
            if region['class'] != 'text':
                continue
            x1, y1, x2, y2 = region['xyxy']
            x1 = max(0, min(x1, w - 1))
            y1 = max(0, min(y1, h - 1))
            x2 = max(x1 + 1, min(x2, w))
            y2 = max(y1 + 1, min(y2, h))
            rect = QRect(x1, y1, x2 - x1, y2 - y1)
            if rect.width() < 14 or rect.height() < 14:
                continue
            if rect.width() * rect.height() > w * h * 0.9:
                continue
            candidates.append((QPolygon(rect), region['score']))
        if not candidates:
            return
        block_polys = self._dedupe_by_confidence(candidates)
        block_polys = self._snap_text_polys_to_bubble_strokes(cv_image, block_polys)
        self._sort_regions_reading_order(block_polys)
        self._ocr_polygons_parallel(cv_image, block_polys, ocr_engine, ocr_items, base_pct=12, span_pct=40)

    def _snap_text_polys_to_bubble_strokes(self, cv_image, polygons):
        """Perluas polygon teks RF-DETR yang terpotong tipis di tepi balon.

        Model terkadang memotong baris/huruf pendek di ujung atas/kiri balon
        (mis. kata 'Is' di atas 'that so?'). Di dalam komponen interior balon
        polos yang sama, huruf-huruf yang berdekatan dengan box asli ditarik
        masuk tanpa melewati box instance teks lain di balon yang sama.
        """
        if not polygons:
            return polygons
        h, w = cv_image.shape[:2]
        gray = cv2.cvtColor(cv_image, cv2.COLOR_BGR2GRAY)
        rects = [p.boundingRect() for p in polygons]
        snapped = []
        close_k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (17, 17))
        erode_k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
        link_k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (23, 23))

        for idx, poly in enumerate(polygons):
            r = rects[idx]
            bx1, by1, bx2, by2 = r.x(), r.y(), r.x() + r.width(), r.y() + r.height()
            pad = 36
            x1, y1 = max(0, bx1 - pad), max(0, by1 - pad)
            x2, y2 = min(w, bx2 + pad), min(h, by2 + pad)
            crop = gray[y1:y2, x1:x2]
            inner_area = max(1, (by2 - by1) * (bx2 - bx1))

            zone = None
            is_bright = True
            for thresh_val, bright_flag in ((200, True), (55, False)):
                binary = ((crop >= thresh_val) if bright_flag else (crop <= thresh_val)).astype(np.uint8)
                _n, lbl, st_lbl, _ = cv2.connectedComponentsWithStats(binary, connectivity=8)
                inner = lbl[by1 - y1:by2 - y1, bx1 - x1:bx2 - x1]
                vals, counts = np.unique(inner[inner > 0], return_counts=True)
                if len(vals):
                    best_i = int(counts.argmax())
                    best_lbl = int(vals[best_i])
                    best_cnt = int(counts[best_i])
                    comp_area = int(st_lbl[best_lbl, cv2.CC_STAT_AREA])
                    if best_cnt >= 0.30 * inner_area or (
                        best_cnt >= 0.12 * inner_area and comp_area >= 1.6 * inner_area
                    ):
                        zone = (lbl == best_lbl).astype(np.uint8)
                        is_bright = bright_flag
                        break
            if zone is None:
                snapped.append(poly)
                continue

            border_touches = (
                int(np.count_nonzero(zone[0, :])) + int(np.count_nonzero(zone[-1, :]))
                + int(np.count_nonzero(zone[:, 0])) + int(np.count_nonzero(zone[:, -1]))
            )
            zint = self._safe_bubble_interior(zone, close_k=close_k, erode_k=erode_k)
            dark = (((crop < 185) if is_bright else (crop > 70)) & (zint > 0)).astype(np.uint8)
            for j, ob in enumerate(rects):
                if j == idx:
                    continue
                ox1 = max(0, ob.x() - x1)
                oy1 = max(0, ob.y() - y1)
                ox2 = min(x2 - x1, ob.x() + ob.width() - x1)
                oy2 = min(y2 - y1, ob.y() + ob.height() - y1)
                if ox2 > ox1 and oy2 > oy1:
                    dark[oy1:oy2, ox1:ox2] = 0

            nc, lc, sc, _ = cv2.connectedComponentsWithStats(dark, connectivity=8)
            keep = np.zeros_like(dark)
            cw_lim = min(0.65 * (x2 - x1), max(24, int((bx2 - bx1) * 1.15)))
            ch_lim = min(0.65 * (y2 - y1), max(24, int((by2 - by1) * 1.15)))
            for ci in range(1, nc):
                cbw, cbh, carea = int(sc[ci, 2]), int(sc[ci, 3]), int(sc[ci, 4])
                if carea < 6 or cbw > cw_lim or cbh > ch_lim:
                    continue
                keep[lc == ci] = 255
            if not keep.any():
                snapped.append(poly)
                continue

            seed = np.zeros_like(keep)
            seed[max(0, by1 - y1):by2 - y1, max(0, bx1 - x1):bx2 - x1] = 255
            if border_touches <= 8:
                linked = cv2.dilate(keep, link_k)
                _nb, lb, _sb, _ = cv2.connectedComponentsWithStats((linked > 0).astype(np.uint8), connectivity=8)
                hit_ids = np.unique(lb[(seed > 0) & (lb > 0)])
                if len(hit_ids) == 0:
                    snapped.append(poly)
                    continue
                keep[~np.isin(lb, hit_ids)] = 0
                ys, xs = np.nonzero(keep)
                if xs.size == 0:
                    snapped.append(poly)
                    continue
                nx1 = max(0, min(bx1, int(xs.min() + x1) - 2))
                ny1 = max(0, min(by1, int(ys.min() + y1) - 2))
                nx2 = min(w, max(bx2, int(xs.max() + x1) + 3))
                ny2 = min(h, max(by2, int(ys.max() + y1) + 3))
            else:
                # Open/borderless background: avoid snapping onto nearby artwork; cap to <= 4px edge clamp.
                hit_ids = np.unique(lc[(seed > 0) & (lc > 0)])
                if len(hit_ids) == 0:
                    snapped.append(poly)
                    continue
                keep[~np.isin(lc, hit_ids)] = 0
                ys, xs = np.nonzero(keep)
                if xs.size == 0:
                    snapped.append(poly)
                    continue
                nx1 = max(0, max(bx1 - 4, min(bx1, int(xs.min() + x1) - 2)))
                ny1 = max(0, max(by1 - 4, min(by1, int(ys.min() + y1) - 2)))
                nx2 = min(w, min(bx2 + 4, max(bx2, int(xs.max() + x1) + 3)))
                ny2 = min(h, min(by2 + 4, max(by2, int(ys.max() + y1) + 3)))
            snapped.append(QPolygon(QRect(nx1, ny1, nx2 - nx1, ny2 - ny1)))
        return snapped

    def _dedupe_regions(self, regions):
        """Buang area duplikat/tumpang-tindih (sisakan yang terbesar)."""
        kept = []
        for polygon in sorted(
            regions,
            key=lambda p: -(p.boundingRect().width() * p.boundingRect().height())
        ):
            rect = polygon.boundingRect()
            rect_area = rect.width() * rect.height()
            is_duplicate = False
            for kept_poly in kept:
                kept_rect = kept_poly.boundingRect()
                inter = rect.intersected(kept_rect)
                if inter.isEmpty():
                    continue
                inter_area = inter.width() * inter.height()
                smaller = min(rect_area, kept_rect.width() * kept_rect.height())
                if smaller > 0 and inter_area >= 0.6 * smaller:
                    is_duplicate = True
                    break
            if not is_duplicate:
                kept.append(polygon)
        return kept

    def _dedupe_by_confidence(self, candidates):
        """Buang deteksi ganda, utamakan confidence tertinggi.

        `candidates`: list of (QPolygon, score). Kandidat diproses dari score
        tertinggi; yang tumpang-tindih ≥60% dengan yang sudah dipertahankan
        dibuang. Berbeda dari _dedupe_regions (utamakan terbesar): model kerap
        mengeluarkan SATU box ceroboh low-confidence yang melintasi dua teks
        bersebelahan — box pelintas itu harus kalah dari box presisi per-teks,
        bukan menang karena ukurannya.
        """
        kept = []
        for polygon, score in sorted(candidates, key=lambda c: -c[1]):
            rect = polygon.boundingRect()
            is_duplicate = False
            for kept_poly in kept:
                kept_rect = kept_poly.boundingRect()
                inter = rect.intersected(kept_rect)
                if inter.isEmpty():
                    continue
                inter_area = inter.width() * inter.height()
                smaller = min(rect.width() * rect.height(), kept_rect.width() * kept_rect.height())
                if smaller > 0 and inter_area >= 0.6 * smaller:
                    is_duplicate = True
                    break
            if not is_duplicate:
                kept.append(polygon)
        return kept

    def _sort_regions_reading_order(self, regions):
        """Urutkan balon per baris (band vertikal), kanan-ke-kiri khas manga."""
        regions.sort(key=lambda p: (p.boundingRect().top() // 80, -p.boundingRect().right()))

    def _expand_rects_into_bubbles(self, polygons, bubble_rects, img_w, img_h, cv_image=None, panel_rects=None):
        """Perluas rect tiap blok teks ke interior balon yang menaunginya.

        Smart fit membatasi ukuran font pada rect area; rect instance teks
        yang sempit (kolom vertikal) memaksa font mengecil padahal balon
        masih lega. Rect diperluas ke kotak balon — bila beberapa instance
        berbagi satu balon, kotaknya dipartisi di titik tengah antar pusat
        instance (sumbu separasi terbesar) dan di-clamp ke rentang interior
        balon lokal pada band teks tersebut agar tidak meluber keluar lekukan
        balon ganda atau menembus batas panel.
        """
        instance_rects = [p.boundingRect() for p in polygons]
        if not instance_rects or not bubble_rects:
            return instance_rects

        panel_rects = panel_rects or []
        gray = cv2.cvtColor(cv_image, cv2.COLOR_BGR2GRAY) if cv_image is not None else None

        # Balon terkecil yang memuat pusat blok, dipasangkan dengan panelnya
        # agar satu box bubble RF-DETR yang melintasi batas panel tidak
        # menggabungkan balon dari dua panel berbeda.
        owner = {}
        for i, rect in enumerate(instance_rects):
            center = rect.center()
            best_idx, best_area = -1, None
            for b_idx, bubble in enumerate(bubble_rects):
                if bubble.contains(center):
                    area = bubble.width() * bubble.height()
                    if best_area is None or area < best_area:
                        best_idx, best_area = b_idx, area
            best_panel, best_parea = -1, None
            for p_idx, panel in enumerate(panel_rects):
                if panel.contains(center):
                    parea = panel.width() * panel.height()
                    if best_parea is None or parea < best_parea:
                        best_panel, best_parea = p_idx, parea
            owner[i] = (best_idx, best_panel)

        groups = {}
        for i, (b_idx, p_idx) in owner.items():
            if b_idx >= 0:
                groups.setdefault((b_idx, p_idx), []).append(i)

        expanded = dict(enumerate(instance_rects))
        expanded_idx = set()
        for (b_idx, p_idx), members in groups.items():
            bubble = QRect(bubble_rects[b_idx])
            if p_idx >= 0:
                clipped_bubble = bubble.intersected(panel_rects[p_idx])
                if not clipped_bubble.isEmpty():
                    bubble = clipped_bubble
            if len(members) == 1:
                expanded[members[0]] = QRect(bubble)
                expanded_idx.add(members[0])
                continue
            centers = [instance_rects[i].center() for i in members]
            xs = [c.x() for c in centers]
            ys = [c.y() for c in centers]
            split_x = (max(xs) - min(xs)) >= (max(ys) - min(ys))
            keys = xs if split_x else ys
            order = sorted(range(len(members)), key=lambda k: keys[k])
            for pos, k in enumerate(order):
                lo = bubble.left() if split_x else bubble.top()
                hi = bubble.right() if split_x else bubble.bottom()
                if pos > 0:
                    lo = (keys[order[pos - 1]] + keys[k]) // 2
                if pos < len(order) - 1:
                    hi = (keys[k] + keys[order[pos + 1]]) // 2
                if split_x:
                    expanded[members[k]] = QRect(lo, bubble.top(), hi - lo, bubble.height())
                else:
                    expanded[members[k]] = QRect(bubble.left(), lo, bubble.width(), hi - lo)
            expanded_idx.update(members)

        result = []
        for i, instance in enumerate(instance_rects):
            rect = expanded[i]
            if i in expanded_idx:
                if gray is not None:
                    rect = self._clamp_expanded_rect_to_bubble_lobe(gray, instance, rect, img_w, img_h)
                # Padding agar teks tidak menempel outline balon.
                pad_x = max(3, min(9, rect.width() // 20))
                pad_y = max(3, min(9, rect.height() // 20))
                rect = rect.adjusted(pad_x, pad_y, -pad_x, -pad_y)
                rect = rect.intersected(QRect(0, 0, img_w, img_h))
                # Jangan mengecilkan ruang di bawah rect teks aslinya.
                if rect.width() < instance.width() or rect.height() < instance.height():
                    rect = rect.united(instance)
            result.append(rect)
        return result

    def _adapt_rects_to_text_density(self, cv_image, rects, polygons, translations, panel_rects=None):
        """Expand cramped layout rects into obstacle-free space based on translation length."""
        if not rects or cv_image is None:
            return list(rects or [])
        gray = cv2.cvtColor(cv_image, cv2.COLOR_BGR2GRAY)
        settings = self.settings if isinstance(getattr(self, 'settings', None), dict) else {}
        base_font = settings.get('font')
        orientation = settings.get('orientation_mode', 'horizontal')
        line_spacing = settings.get('line_spacing', 1.1)
        char_spacing = settings.get('char_spacing', 100.0)
        margins = settings.get('margins', {'top': 0, 'right': 0, 'bottom': 0, 'left': 0})
        alignment = settings.get('alignment', 'center')
        panels = list(panel_rects or [])

        adapted = [QRect(r) for r in rects]
        for idx, cur_rect in enumerate(adapted):
            if idx >= len(translations):
                break
            text = translations[idx]
            if not text or not str(text).strip():
                continue
            cleanup_rect = (
                polygons[idx].boundingRect()
                if idx < len(polygons) and polygons[idx] is not None and not polygons[idx].isEmpty()
                else cur_rect
            )
            panel_rect = None
            center = cur_rect.center()
            best_parea = None
            for p in panels:
                if p.contains(center):
                    pa = p.width() * p.height()
                    if best_parea is None or pa < best_parea:
                        panel_rect = p
                        best_parea = pa
            others = [adapted[j] for j in range(len(adapted)) if j != idx]
            adapted[idx] = adapt_rect_for_text_density(
                cur_rect,
                cleanup_rect,
                text,
                base_font,
                gray,
                other_rects=others,
                panel_rect=panel_rect,
                orientation=orientation,
                line_spacing=line_spacing,
                char_spacing=char_spacing,
                margins=margins,
                alignment=alignment,
            )
            if orientation == 'horizontal' and alignment == 'center':
                adapted[idx] = self._anchor_bubble_rect(adapted[idx], cleanup_rect)
        return adapted

    @staticmethod
    def _anchor_bubble_rect(rect, cleanup_rect):
        """Trim one-sided expansion into a joined lobe without moving the OCR mask."""
        if cleanup_rect.isEmpty():
            return rect
        if not rect.contains(cleanup_rect):
            # A split through a faded bubble may clip a few pixels of the OCR
            # box. Trim only the opposite edges, never cross the split.
            overlap = rect.intersected(cleanup_rect)
            if overlap.width() * overlap.height() < 0.9 * cleanup_rect.width() * cleanup_rect.height():
                return rect
            delta = overlap.center() - rect.center()
            if abs(delta.x()) > rect.width() * 0.1 and abs(delta.y()) > rect.height() * 0.1:
                return rect.intersected(rect.translated(delta * 1.5)).united(overlap)
            return rect

        def trim(before, after, size):
            # Keep the normal padding on the close side. A narrow source near
            # one end of the layout usually indicates a connected second lobe.
            span = size + before + after
            if min(before, after) * 10 < span or abs(before - after) <= max(size, span // 3):
                return 0, 0
            slack = min(before, after) // 4
            return max(0, before - after - slack), max(0, after - before - slack)

        left, right = trim(cleanup_rect.left() - rect.left(), rect.right() - cleanup_rect.right(), cleanup_rect.width())
        top, bottom = trim(cleanup_rect.top() - rect.top(), rect.bottom() - cleanup_rect.bottom(), cleanup_rect.height())
        return rect.adjusted(left, top, -right, -bottom)

    def _clamp_expanded_rect_to_bubble_lobe(self, gray, instance, expanded_rect, img_w, img_h):
        """Batasi rect ekspansi ke lebar/tinggi aktual lobus balon pada posisi teks."""
        x1 = max(0, min(instance.x(), expanded_rect.x()))
        y1 = max(0, min(instance.y(), expanded_rect.y()))
        x2 = min(img_w, max(instance.x() + instance.width(), expanded_rect.x() + expanded_rect.width()))
        y2 = min(img_h, max(instance.y() + instance.height(), expanded_rect.y() + expanded_rect.height()))
        if x2 - x1 < 12 or y2 - y1 < 12:
            return expanded_rect
        crop = gray[y1:y2, x1:x2]
        ix1, iy1 = max(0, instance.x() - x1), max(0, instance.y() - y1)
        ix2, iy2 = min(x2 - x1, instance.x() + instance.width() - x1), min(y2 - y1, instance.y() + instance.height() - y1)
        if ix2 <= ix1 or iy2 <= iy1:
            return expanded_rect
        inner_area = max(1, (iy2 - iy1) * (ix2 - ix1))
        zone = None
        for thresh_val, is_bright in ((200, True), (55, False)):
            binary = ((crop >= thresh_val) if is_bright else (crop <= thresh_val)).astype(np.uint8)
            _n, lbl, _st, _ = cv2.connectedComponentsWithStats(binary, connectivity=8)
            inner = lbl[iy1:iy2, ix1:ix2]
            vals, counts = np.unique(inner[inner > 0], return_counts=True)
            if len(vals):
                best_i = int(counts.argmax())
                if int(counts[best_i]) >= 0.30 * inner_area:
                    zone = (lbl == int(vals[best_i])).astype(np.uint8)
                    break
        if zone is None:
            return expanded_rect
        band_y = zone[iy1:iy2, :]
        xs = np.where(band_y.mean(axis=0) >= 0.5)[0]
        band_x = zone[:, ix1:ix2]
        ys = np.where(band_x.mean(axis=1) >= 0.5)[0]
        if xs.size == 0 or ys.size == 0:
            return expanded_rect
        lobe_rect = QRect(
            int(xs.min() + x1),
            int(ys.min() + y1),
            int(xs.max() - xs.min() + 1),
            int(ys.max() - ys.min() + 1),
        )
        clamped = expanded_rect.intersected(lobe_rect)
        return clamped.united(instance) if not clamped.isEmpty() else expanded_rect

    def _translate_batch(self, texts):
        """Terjemahkan daftar teks; satu panggilan batch API bila provider mendukung,
        dan paralel penuh (ThreadPoolExecutor) untuk fallback / non-AI provider.

        Selalu mengembalikan list dengan panjang sama seperti `texts`.
        """
        if not texts:
            return []
        if self._chapter is not None:
            self._chapter._wait_turn(self._chapter_index)
            if self._is_cancelled:
                return []
        ai_model_cfg = self.settings.get('ai_model') or (None, None)
        provider, model_name = ai_model_cfg
        target_lang = self.settings.get('target_lang', 'Indonesian')
        provider_key = get_translate_provider_key(provider) if provider else ''

        supports_batch = provider in ('Gemini', 'OpenAI', 'OpenRouter') or provider_key in LOCAL_TRANSLATE_PROVIDERS
        if supports_batch and (len(texts) > 1 or self._chapter is not None or self._prior):
            try:
                translations = self._translate_batch_api(texts, provider, model_name, target_lang)
            except Exception as e:
                print(f"Batch translate gagal, fallback paralel per balon: {e}")
            else:
                if self._chapter is not None:
                    self._chapter._finish_dialogue(self._chapter_index, texts, translations)
                return translations

        return self._translate_parallel(texts, target_lang, provider, model_name)

    def _translate_parallel(self, texts, target_lang, provider, model_name):
        """Terjemahkan banyak teks secara bersamaan lewat worker pool agar tidak menunggu satu-satu."""
        if not texts:
            return []
        if len(texts) == 1:
            return [self._translate_single(texts[0], target_lang, provider, model_name)]
        from concurrent.futures import ThreadPoolExecutor
        max_workers = min(len(texts), 6)
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = [
                pool.submit(self._translate_single, text, target_lang, provider, model_name)
                for text in texts
            ]
            return [fut.result() for fut in futures]

    def _translate_single(self, text, target_lang, provider, model_name):
        try:
            if provider:
                return self.main_app.translate_with_ai(text, target_lang, provider, model_name, self.settings)
            return self.main_app.translate_text(text, target_lang)
        except Exception as e:
            return f"[TRANSLATION ERROR: {e}]"

    @staticmethod
    def _clean_translated_punctuation(text: str) -> str:
        if not isinstance(text, str) or not text:
            return ""
        lines = []
        for line in text.splitlines():
            s = line.rstrip()
            if s.endswith('。'):
                s = s[:-1].rstrip()
            elif s.endswith('.') and not s.endswith('..'):
                s = s[:-1].rstrip()
            lines.append(s)
        return '\n'.join(lines)

    def _translate_batch_api(self, texts, provider, model_name, target_lang):
        """Kirim semua teks balon sebagai satu permintaan JSON ke provider AI."""
        prompt = build_batch_page_translate_prompt(
            texts,
            target_lang,
            self.settings,
            SETTINGS.get('glossary', {}),
            previous_dialogue=self._chapter._previous_dialogue(self._chapter_index) if self._chapter is not None else self._prior,
        )

        response_text = ""
        provider_key = get_translate_provider_key(provider) if provider else ''
        if provider == 'Gemini' or provider_key == 'gemini':
            api_key = get_active_key('gemini')
            if not api_key:
                raise Exception("Gemini API Key belum dikonfigurasi.")
            genai.configure(api_key=api_key)
            model = genai.GenerativeModel(model_name)
            response = model.generate_content(
                prompt,
                generation_config={
                    "max_output_tokens": 8192,
                    "temperature": 0.3,
                    "response_mime_type": "application/json"
                }
            )
            response_text = response.text if response else ""
            if response and hasattr(response, 'usage_metadata') and response.usage_metadata:
                if hasattr(self.main_app, "api_cost_signal"):
                    self.main_app.api_cost_signal.emit(
                        response.usage_metadata.prompt_token_count,
                        response.usage_metadata.candidates_token_count,
                        'Gemini', model_name
                    )
        else:  # OpenAI / OpenRouter / 9Router / Ollama
            if provider == 'OpenAI' or provider_key == 'openai':
                client = getattr(self.main_app, "openai_client", None)
                if not client:
                    api_key = get_active_key('openai')
                    if not api_key:
                        raise Exception("OpenAI API Key belum dikonfigurasi.")
                    client = OpenAI(api_key=api_key)
            else:
                p_key = provider_key if provider_key in LOCAL_TRANSLATE_PROVIDERS else 'openrouter'
                p_meta = LOCAL_TRANSLATE_PROVIDERS.get(p_key, {})
                p_cfg = get_translate_provider_settings(p_key)
                api_key = (
                    p_cfg.get('api_key', '').strip()
                    or SETTINGS.get('ocr', {}).get('openrouter', {}).get('api_key', '').strip()
                    or get_openrouter_api_key()
                )
                if not api_key and not p_meta.get('api_key_optional'):
                    raise Exception(f"{provider} API Key belum dikonfigurasi.")
                raw_url = p_cfg.get('url', '').strip() or p_meta.get('url', 'https://openrouter.ai/api/v1/chat/completions')
                base_url = re.sub(r'/chat/completions/?$', '', raw_url)
                client = OpenAI(api_key=api_key or 'local', base_url=base_url)

            messages = [{"role": "user", "content": prompt}]
            # Some routes return an empty message or truncated JSON even
            # with HTTP 200. Retry once with page context before splitting.
            for attempt in range(2):
                if self._is_cancelled:
                    return []
                options = {} if attempt else {'response_format': {'type': 'json_object'}}
                try:
                    resp = client.chat.completions.create(
                        model=model_name, messages=messages, max_tokens=8192 if attempt else 4096,
                        temperature=0.2, **options)
                except Exception:
                    if attempt:
                        raise
                    continue
                choices = getattr(resp, 'choices', None) or []
                msg = getattr(choices[0], 'message', None) if choices else None
                response_text = (getattr(msg, 'content', None) or '') if msg is not None else ''
                if getattr(resp, 'usage', None) and hasattr(self.main_app, "api_cost_signal"):
                    self.main_app.api_cost_signal.emit(
                        resp.usage.prompt_tokens, resp.usage.completion_tokens,
                        provider, model_name
                    )
                if response_text and getattr(choices[0], 'finish_reason', None) != 'length':
                    break

        if not response_text:
            raise Exception("Provider tidak mengembalikan respon batch.")

        # Bersihkan tag <think>...</think> (DeepSeek/Qwen reasoning) & blok kode markdown
        cleaned_json = clean_ai_text_output(response_text)
        fenced_inner = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", cleaned_json)
        if fenced_inner:
            cleaned_json = fenced_inner.group(1).strip()

        try:
            data = json.loads(cleaned_json)
        except Exception:
            # Ekstrak kurung kurawal atau siku terluar bila ada teks pengantar
            obj_match = re.search(r"(\{[\s\S]*\}|\[[\s\S]*\])", cleaned_json)
            if not obj_match:
                raise
            data = json.loads(obj_match.group(1))

        items = []
        mapping = {}
        if isinstance(data, list):
            items = data
        elif isinstance(data, dict):
            for value in data.values():
                if isinstance(value, list):
                    items = value
                    break
            if not items:
                # Model mengembalikan dict {"1": "terjemahan", "2": "terjemahan"}
                # atau satu objek {"id": 1, "translation": "..."}
                if 'translation' in data or 'text' in data:
                    items = [data]
                else:
                    for k, v in data.items():
                        try:
                            item_id = int(str(k).strip())
                        except ValueError:
                            continue
                        if isinstance(v, str):
                            mapping[item_id] = self._clean_translated_punctuation(v.strip())
                        elif isinstance(v, dict):
                            tr = v.get('translation') or v.get('text') or ''
                            mapping[item_id] = self._clean_translated_punctuation(str(tr).strip())

        for idx, item in enumerate(items):
            if isinstance(item, dict):
                translation = item.get('translation') or item.get('text') or ''
                try:
                    item_id = int(item.get('id', idx + 1))
                except (TypeError, ValueError):
                    item_id = idx + 1
                mapping[item_id] = self._clean_translated_punctuation(str(translation).strip())
                short = item.get('short')
                if isinstance(short, str) and short.strip():
                    self._short[item_id] = self._clean_translated_punctuation(short.strip())
            elif isinstance(item, str):
                mapping[idx + 1] = self._clean_translated_punctuation(item.strip())

        results = [None] * len(texts)
        missing_indices = []
        for i, _original in enumerate(texts):
            translated = (mapping.get(i + 1) or '').strip()
            if translated:
                results[i] = translated
            else:
                missing_indices.append(i)

        # Bila ada sebagian kecil item yang terlewat dari respon JSON, terjemahkan paralel
        if missing_indices:
            missing_texts = [texts[i] for i in missing_indices]
            fallback_translations = self._translate_parallel(missing_texts, target_lang, provider, model_name)
            for i, tr in zip(missing_indices, fallback_translations):
                results[i] = tr
        return results

    def _run_page_inpaint(self, cv_image, polygons, ai_mask=None, expanded_rects=None):
        """Jalankan inpainting halaman secara cepat: direct bubble fill (<15ms)
        ditambah ROI-cropped IOPaint hanya pada area mask yang bertekstur."""
        try:
            self._direct_bubble_cleaned_bgr = None
            if ai_mask is not None:
                mask = ai_mask
            else:
                mask = self._build_text_pixel_mask(cv_image, polygons, expanded_rects=expanded_rects)
            direct_bgr = getattr(self, '_direct_bubble_cleaned_bgr', None)
            work_bgr = direct_bgr.copy() if direct_bgr is not None else cv_image.copy()
            cleaned = None
            nz_count = int(cv2.countNonZero(mask)) if mask is not None else 0
            if nz_count >= 16:
                from src.core.inpaint import (
                    engine_display_label,
                    get_inpaint_manager,
                    resolve_inpaint_engine_id,
                )

                engine_id = resolve_inpaint_engine_id(self.settings)
                engine_label = engine_display_label(engine_id, short=True)
                timeout = max(int(self.settings.get('inpaint_server_timeout') or 0), 600)
                server_url = str(self.settings.get('inpaint_server_url') or 'http://127.0.0.1:8080')
                device = str(self.settings.get('inpaint_device', 'auto') or 'auto')
                auto_dl = bool(self.settings.get('auto_download_inpaint', True))
                mgr = get_inpaint_manager()

                def _emit_inpaint_progress(pct: int, msg: str) -> None:
                    try:
                        self.progress.emit(min(92, max(65, 65 + int(pct * 0.25))), msg)
                    except Exception:
                        pass

                _emit_inpaint_progress(5, f"Menjalankan inpaint full-page ({engine_label})...")

                h, w = work_bgr.shape[:2]
                # Kelompokkan piksel mask berdekatan secara ringkas agar model AI hanya
                # memproses area bubble yang relevan dan tidak melebar menjadi 1 halaman penuh.
                grp_k = cv2.getStructuringElement(cv2.MORPH_RECT, (33, 33))
                grouped = cv2.dilate(mask, grp_k)
                num_c, _lbl, stats, _ = cv2.connectedComponentsWithStats(grouped, connectivity=8)
                rois = []
                pad_roi = 64 if engine_id == 'migan' else 48
                total_roi_area = 0
                for ci in range(1, num_c):
                    rx, ry, rw, rh, _area = (int(v) for v in stats[ci])
                    x1 = max(0, rx - pad_roi)
                    y1 = max(0, ry - pad_roi)
                    x2 = min(w, rx + rw + pad_roi)
                    y2 = min(h, ry + rh + pad_roi)
                    if cv2.countNonZero(mask[y1:y2, x1:x2]) < 12:
                        continue
                    rois.append((x1, y1, x2, y2))
                    total_roi_area += (x2 - x1) * (y2 - y1)

                try:
                    if rois and total_roi_area < 0.72 * (w * h):
                        roi_ok = True
                        for x1, y1, x2, y2 in rois:
                            if self._is_cancelled:
                                roi_ok = False
                                break
                            crop_rgb = cv2.cvtColor(work_bgr[y1:y2, x1:x2], cv2.COLOR_BGR2RGB)
                            crop_mask = mask[y1:y2, x1:x2]
                            res_pil = mgr.inpaint(
                                Image.fromarray(crop_rgb),
                                Image.fromarray(crop_mask).convert("L"),
                                engine_id=engine_id,
                                device=device,
                                server_url=server_url,
                                server_timeout=timeout,
                                auto_download=auto_dl,
                                progress_cb=_emit_inpaint_progress,
                                check_cancel=lambda: bool(self._is_cancelled),
                            )
                            res_bgr = cv2.cvtColor(np.array(res_pil.convert("RGB")), cv2.COLOR_RGB2BGR)
                            if res_bgr.shape[:2] != (y2 - y1, x2 - x1):
                                res_bgr = cv2.resize(res_bgr, (x2 - x1, y2 - y1), interpolation=cv2.INTER_LINEAR)
                            # Salin hanya di sekitar area mask yang di-feather halus
                            blend_m = cv2.dilate(crop_mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))) > 0
                            work_bgr[y1:y2, x1:x2][blend_m] = res_bgr[blend_m]
                        if roi_ok:
                            cleaned = Image.fromarray(cv2.cvtColor(work_bgr, cv2.COLOR_BGR2RGB))
                    else:
                        cleaned = mgr.inpaint(
                            Image.fromarray(cv2.cvtColor(work_bgr, cv2.COLOR_BGR2RGB)),
                            Image.fromarray(mask).convert("L"),
                            engine_id=engine_id,
                            device=device,
                            server_url=server_url,
                            server_timeout=timeout,
                            auto_download=auto_dl,
                            progress_cb=_emit_inpaint_progress,
                            check_cancel=lambda: bool(self._is_cancelled),
                        )
                except Exception as eng_err:
                    print(f"Inpaint full-page ({engine_label}) gagal — memakai fallback aman: {eng_err}")
                    cleaned = None
                    if not self._is_cancelled and direct_bgr is not None and engine_id not in ('opencv_ns', 'opencv_telea'):
                        try:
                            from src.core.inpaint import run_opencv_inpaint
                            cleaned = run_opencv_inpaint(
                                Image.fromarray(cv2.cvtColor(work_bgr, cv2.COLOR_BGR2RGB)),
                                Image.fromarray(mask).convert("L"),
                                method="opencv_ns",
                            )
                        except Exception:
                            cleaned = None
            if cleaned is None and direct_bgr is not None:
                cleaned = Image.fromarray(cv2.cvtColor(direct_bgr, cv2.COLOR_BGR2RGB))
            self.cleaned_image_pil = cleaned
        except Exception as ie:
            print(f"Inpaint full-page gagal (lanjut tanpa pembersihan): {ie}")
            self.cleaned_image_pil = None

    @staticmethod
    def _safe_bubble_interior(zone, close_k=None, erode_k=None):
        """Fill enclosed interior holes inside bubble zone (e.g. bold kanji) without bridging across exterior line art."""
        if erode_k is None:
            erode_k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9))
        zpad = np.pad((zone > 0).astype(np.uint8) * 255, 16, mode='constant', constant_values=0)
        inv0 = np.where(zpad > 0, 0, 255).astype(np.uint8)
        ff0 = np.zeros((inv0.shape[0] + 2, inv0.shape[1] + 2), dtype=np.uint8)
        cv2.floodFill(inv0, ff0, (0, 0), 128)
        # Only dark pixels NOT connected to the exterior (inv0 != 128) are interior text holes
        z_solid = np.where(inv0 == 128, 0, 255).astype(np.uint8)
        return cv2.erode(z_solid, erode_k)[16:-16, 16:-16]

    def _build_text_pixel_mask(self, cv_image, polygons, expanded_rects=None):
        """Bangun mask inpaint berisi HANYA piksel teks di dalam tiap region.

        - Bila region berada di dalam interior balon polos (`zone`), goresan
          teks dibatasi ketat ke interior yang sudah diisi lubangnya lalu di-erode
          (`zint`) agar kanji tebal tidak berlubang sekaligus outline balon dan
          artwork luar tidak pernah tersentuh mask.
        - Seed pencarian piksel dibatasi ketat pada kotak teks asli (`bx1..bx2, by1..by2`)
          agar perluasan rect layout tidak pernah menarik artwork/wajah ke dalam mask.
        """
        h, w = cv_image.shape[:2]
        mask = np.zeros((h, w), dtype=np.uint8)
        gray = cv2.cvtColor(cv_image, cv2.COLOR_BGR2GRAY)
        pad = max(3, int(self.settings.get('inpaint_padding', 5)))
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (pad, pad))
        close_k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (17, 17))
        erode_k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9))
        link_k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15, 15))

        direct_bgr = cv_image.copy()
        direct_any = False

        for idx, polygon in enumerate(polygons):
            rect = polygon.boundingRect()
            bx1 = max(0, rect.x())
            by1 = max(0, rect.y())
            bx2 = min(w, rect.x() + rect.width())
            by2 = min(h, rect.y() + rect.height())
            if bx2 - bx1 < 4 or by2 - by1 < 4:
                continue

            ex1, ey1, ex2, ey2 = bx1, by1, bx2, by2
            if expanded_rects and idx < len(expanded_rects) and expanded_rects[idx] is not None:
                erect = expanded_rects[idx]
                ex1 = max(0, min(bx1, erect.x()))
                ey1 = max(0, min(by1, erect.y()))
                ex2 = min(w, max(bx2, erect.x() + erect.width()))
                ey2 = min(h, max(by2, erect.y() + erect.height()))

            # Include the outline even when the detector only returned a narrow
            # text column. Open regions still use the original strict clamp.
            pad_ctx = max(40, min(112, max(bx2 - bx1, by2 - by1)))
            x1, y1 = max(0, ex1 - pad_ctx), max(0, ey1 - pad_ctx)
            x2, y2 = min(w, ex2 + pad_ctx), min(h, ey2 + pad_ctx)
            crop = gray[y1:y2, x1:x2]
            inner_area = max(1, (by2 - by1) * (bx2 - bx1))

            zone = None
            is_bright = True
            for thresh_val, bright_flag in ((200, True), (55, False)):
                binary = ((crop >= thresh_val) if bright_flag else (crop <= thresh_val)).astype(np.uint8)
                _n, lbl, st_lbl, _ = cv2.connectedComponentsWithStats(binary, connectivity=8)
                inner = lbl[by1 - y1:by2 - y1, bx1 - x1:bx2 - x1]
                vals, counts = np.unique(inner[inner > 0], return_counts=True)
                if len(vals):
                    best_i = int(counts.argmax())
                    best_lbl = int(vals[best_i])
                    best_cnt = int(counts[best_i])
                    comp_area = int(st_lbl[best_lbl, cv2.CC_STAT_AREA])
                    if best_cnt >= 0.30 * inner_area or (
                        best_cnt >= 0.12 * inner_area and comp_area >= 1.6 * inner_area
                    ):
                        zone = (lbl == best_lbl).astype(np.uint8)
                        is_bright = bright_flag
                        break

            if zone is not None:
                zint_raw = self._safe_bubble_interior(zone, close_k=close_k, erode_k=erode_k)
                _nz, lbl_z, _stz, _ = cv2.connectedComponentsWithStats((zint_raw > 0).astype(np.uint8), connectivity=8)
                z_inner = lbl_z[by1 - y1:by2 - y1, bx1 - x1:bx2 - x1]
                z_vals = z_inner[z_inner > 0]
                if len(z_vals):
                    zv, zc = np.unique(z_vals, return_counts=True)
                    main_zid = int(zv[int(zc.argmax())])
                    zint = np.where(lbl_z == main_zid, 255, 0).astype(np.uint8)
                else:
                    zint = np.where(zint_raw > 0, 255, 0).astype(np.uint8)

                zone_vals = crop[zone > 0]
                is_flat_bubble = False
                zone_med = 255.0 if is_bright else 0.0
                q25, q75 = (zone_med, zone_med)
                if zone_vals.size > 0:
                    q25, zone_med, q75 = np.percentile(zone_vals, [25, 50, 75])
                    is_flat_bubble = ((q75 - q25) <= 12.0)

                if is_bright:
                    stroke_thresh = 220 if (is_flat_bubble and zone_med >= 242.0) else 195
                    all_dark = ((crop < stroke_thresh) & (zint > 0)).astype(np.uint8)
                else:
                    stroke_thresh = 45 if (is_flat_bubble and zone_med <= 15.0) else 60
                    all_dark = ((crop > stroke_thresh) & (zint > 0)).astype(np.uint8)

                n_s, lbl_s, st_s, _ = cv2.connectedComponentsWithStats(all_dark, connectivity=8)
                if n_s <= 1:
                    continue

                poly_win = np.zeros_like(zint)
                px1 = max(0, bx1 - x1 - 4)
                py1 = max(0, by1 - y1 - 4)
                px2 = min(x2 - x1, bx2 - x1 + 4)
                py2 = min(y2 - y1, by2 - y1 + 4)
                poly_win[py1:py2, px1:px2] = 1

                seed_ids = {int(c) for c in np.unique(lbl_s[(poly_win > 0) & (lbl_s > 0)]) if c > 0}
                selected_ids = set(seed_ids)

                ch, cw = zone.shape[:2]
                zint_area = int(np.count_nonzero(zint))
                border_touches = (
                    int(np.count_nonzero(zone[0, :])) + int(np.count_nonzero(zone[-1, :]))
                    + int(np.count_nonzero(zone[:, 0])) + int(np.count_nonzero(zone[:, -1]))
                )

                # Perluas ke komponen sejenis yang berdekatan hanya bila berada di dalam balon tertutup
                if selected_ids and border_touches <= 8:
                    seed_mask = np.isin(lbl_s, list(selected_ids)).astype(np.uint8) * 255
                    for _hop in range(1):
                        frontier = cv2.dilate(seed_mask, link_k)
                        frontier[zint == 0] = 0
                        new_ids = {int(c) for c in np.unique(lbl_s[(frontier > 0) & (lbl_s > 0)]) if c > 0} - selected_ids
                        if not new_ids:
                            break
                        selected_ids |= new_ids
                        seed_mask = np.isin(lbl_s, list(selected_ids)).astype(np.uint8) * 255

                # Bila balon benar-benar tertutup rapat di dalam crop, sapu semua karakter/furigana tersisa di interiornya
                win_area = max(1, (px2 - px1) * (py2 - py1))
                sealed = (
                    border_touches <= 2
                    and 0 < zint_area < 0.85 * ch * cw
                    and win_area >= 0.12 * zint_area
                )
                if sealed:
                    for ci in range(1, n_s):
                        if int(st_s[ci, cv2.CC_STAT_AREA]) < 0.45 * zint_area:
                            selected_ids.add(ci)

                allowed_margin = max(8, pad * 2)
                if sealed and is_flat_bubble and seed_ids:
                    # Retain nearby furigana and protruding strokes selected
                    # above, bounded by both the text scale and eroded interior.
                    allowed_margin = max(allowed_margin, min(32, min(bx2 - bx1, by2 - by1) * 2 // 3))
                ax1 = max(0, bx1 - x1 - allowed_margin)
                ay1 = max(0, by1 - y1 - allowed_margin)
                ax2 = min(x2 - x1, bx2 - x1 + allowed_margin)
                ay2 = min(y2 - y1, by2 - y1 + allowed_margin)
                filtered_ids = set()
                for ci in selected_ids:
                    cx, cy, cbw, cbh, _carea = (int(v) for v in st_s[ci])
                    ix1, iy1 = max(cx, ax1), max(cy, ay1)
                    ix2, iy2 = min(cx + cbw, ax2), min(cy + cbh, ay2)
                    if ix2 <= ix1 or iy2 <= iy1:
                        continue
                    if (ix2 - ix1) * (iy2 - iy1) >= 0.50 * max(1, cbw * cbh):
                        filtered_ids.add(ci)
                selected_ids = filtered_ids

                if not selected_ids:
                    continue
                strokes = np.isin(lbl_s, list(selected_ids)).astype(np.uint8) * 255
                dil = cv2.dilate(strokes, kernel, iterations=2)
                dil[zint == 0] = 0
                clamp_mask = np.zeros_like(dil)
                cx1_c = max(0, ax1 - pad)
                cy1_c = max(0, ay1 - pad)
                cx2_c = min(x2 - x1, ax2 + pad)
                cy2_c = min(y2 - y1, ay2 + pad)
                clamp_mask[cy1_c:cy2_c, cx1_c:cx2_c] = 255
                dil[clamp_mask == 0] = 0
                if not dil.any():
                    continue

                if is_flat_bubble:
                    bgr_crop = direct_bgr[y1:y2, x1:x2]
                    fill_bgr = np.median(bgr_crop[zone > 0], axis=0).astype(np.uint8)
                    bgr_crop[dil > 0] = fill_bgr
                    direct_any = True
                    continue

                mask[y1:y2, x1:x2] = cv2.bitwise_or(mask[y1:y2, x1:x2], dil)
                continue

            crop_tight = gray[by1:by2, bx1:bx2]
            block_size = min(31, (min(crop_tight.shape) // 2) * 2 + 1)
            if block_size < 3:
                continue
            thresh_type = cv2.THRESH_BINARY_INV if crop_tight.mean() >= 128 else cv2.THRESH_BINARY
            local = cv2.adaptiveThreshold(
                crop_tight, 255, cv2.ADAPTIVE_THRESH_MEAN_C, thresh_type, block_size, 9
            )
            poly_mask = np.zeros_like(local)
            pts = np.array([[p.x() - bx1, p.y() - by1] for p in polygon], dtype=np.int32)
            cv2.fillPoly(poly_mask, [pts], 255)
            local = cv2.bitwise_and(local, poly_mask)
            dil_local = cv2.dilate(local, kernel, iterations=2)
            mask[by1:by2, bx1:bx2] = cv2.bitwise_or(mask[by1:by2, bx1:bx2], dil_local)

        self._direct_bubble_cleaned_bgr = direct_bgr if direct_any else None
        return mask

    def _find_bubble_interior(self, gray_crop):
        """Cari zona latar polos (interior balon / background rata) dalam crop.

        Balon dialog berlatar rata: terang (putih) atau — untuk balon teriakan —
        gelap (hitam). Zona dicari sebagai connected component besar yang
        menutupi bagian tengah crop. TANPA morphological close: close berukuran
        besar menjembatani outline balon yang tipis sehingga interior "bocor"
        menyatu dengan background putih halaman (huruf yang berlubang di zona
        justru dipakai `_collect_letter_strokes` sebagai kandidat mask).
        Return (mask_zona_u8, is_bright) atau None bila tak ada latar polos
        (teks mengambang di atas artwork).
        """
        ch, cw = gray_crop.shape[:2]
        win_x1, win_x2 = cw // 4, cw - cw // 4
        win_y1, win_y2 = ch // 4, ch - ch // 4
        win_area = max(1, (win_x2 - win_x1) * (win_y2 - win_y1))
        for thresh_val, is_bright in ((200, True), (60, False)):
            raw = ((gray_crop >= thresh_val) if is_bright else (gray_crop <= thresh_val)).astype(np.uint8)
            num, labels, stats, _cent = cv2.connectedComponentsWithStats(raw, connectivity=8)
            best_label, best_hits = None, 0
            for i in range(1, num):
                area = int(stats[i, cv2.CC_STAT_AREA])
                if area < 0.08 * ch * cw:
                    continue
                # Pilih component dengan cakupan TENGAH box terbesar (teks ada di
                # tengah) — bukan area terbesar: background halaman di pinggiran
                # box bisa lebih luas daripada interior balon yang sebenarnya.
                window_hits = int((labels[win_y1:win_y2, win_x1:win_x2] == i).sum())
                if window_hits < 0.15 * win_area or window_hits <= best_hits:
                    continue
                best_label, best_hits = i, window_hits
            if best_label is not None:
                return (labels == best_label).astype(np.uint8), is_bright
        return None

    def _collect_letter_strokes(self, gray_crop, zone, is_bright):
        """Pilih komponen goresan yang berbentuk HURUF di sekitar zona latar.

        Huruf = komponen kecil-kompak yang menempel pada zona latar polos.
        Outline balon / garis panel / line art = komponen panjang atau kurva
        tipis besar → dikecualikan, sehingga tidak ikut terhapus inpaint bahkan
        ketika zona latar "bocor" menyatu dengan background putih halaman.
        Return (mask_huruf_u8, bbox_teks (x, y, w, h)) atau (None, None).
        """
        ch, cw = gray_crop.shape[:2]
        strokes = ((gray_crop <= 128) if is_bright else (gray_crop >= 128)).astype(np.uint8)
        # Hanya goresan yang menempel/berada dekat zona latar (huruf dikelilingi
        # latar polos); goresan di tengah artwork tidak dekat zona → terbuang.
        near_zone = cv2.dilate(zone, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9)))
        strokes[near_zone == 0] = 0
        num, labels, stats, _cent = cv2.connectedComponentsWithStats(strokes, connectivity=8)
        keep = np.zeros_like(strokes)
        kept_heights = []
        for i in range(1, num):
            x, y, bw, bh, area = (int(v) for v in stats[i])
            if area < 12:
                continue  # noise/titik screentone
            if bw > 0.6 * cw or bh > 0.6 * ch:
                continue  # outline balon / garis panel yang membentang
            if area < 0.08 * bw * bh and max(bw, bh) > 40:
                continue  # kurva tipis besar = potongan outline, bukan huruf
            keep[labels == i] = 255
            kept_heights.append(bh)
        if not kept_heights:
            return None, None

        # Kelompokkan huruf menjadi blok teks — box VLM sering mencaplok teks
        # balon tetangga. Ambil HANYA blok terdekat ke pusat crop, supaya tiap
        # box menunjuk satu teks; teks tetangga diproses oleh box-nya sendiri
        # (mencegah dua balon "tergabung" lalu salah satunya terbuang dedupe).
        med_h = int(np.median(kept_heights))
        link = max(9, int(med_h * 1.8))
        blob = cv2.dilate(keep, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (link, link)))
        bnum, blabels, _bstats, bcent = cv2.connectedComponentsWithStats(
            (blob > 0).astype(np.uint8), connectivity=8
        )
        if bnum > 2:
            center_x, center_y = cw / 2.0, ch / 2.0
            best_block, best_dist = None, None
            for bi in range(1, bnum):
                bx_c, by_c = bcent[bi]
                dist = (bx_c - center_x) ** 2 + (by_c - center_y) ** 2
                if best_dist is None or dist < best_dist:
                    best_block, best_dist = bi, dist
            keep[blabels != best_block] = 0

        ys, xs = np.nonzero(keep)
        if xs.size == 0:
            return None, None
        min_x, max_x = int(xs.min()), int(xs.max()) + 1
        min_y, max_y = int(ys.min()), int(ys.max()) + 1
        return keep, (min_x, min_y, max_x - min_x, max_y - min_y)

    def _block_text_score(self, gray, block):
        """Nilai 'kemiripan teks' isi sebuah blok morfologis (0 = bukan teks).

        Pembeda dipakai BENTUK goresan, bukan ukuran/latar, supaya bekerja pada
        crop rapat maupun burst putih di atas panel hitam:
        - Huruf: goresan kompak — bbox terisi padat, tidak terlalu memanjang.
        - Speed line / garis panel: tipis memanjang (bbox nyaris kosong) atau
          rasio panjang:tebal ekstrem.
        Return porsi piksel goresan yang berbentuk huruf (0..1).
        """
        gh, gw = gray.shape[:2]
        x1 = max(0, block.x())
        y1 = max(0, block.y())
        x2 = min(gw, block.x() + block.width())
        y2 = min(gh, block.y() + block.height())
        if x2 - x1 < 8 or y2 - y1 < 8:
            return 0.0
        crop = gray[y1:y2, x1:x2]
        background = float(np.median(crop))
        strokes = (np.abs(crop.astype(np.int16) - background) > 60).astype(np.uint8)
        total_px = int(strokes.sum())
        if total_px < 20:
            return 0.0
        num, _labels, stats, _cent = cv2.connectedComponentsWithStats(strokes, connectivity=8)
        letter_px = 0
        letters = 0
        for i in range(1, num):
            bw, bh, area = int(stats[i, 2]), int(stats[i, 3]), int(stats[i, 4])
            if area < 10:
                continue  # noise/titik screentone
            fill = area / max(1, bw * bh)
            elongation = max(bw, bh) / max(1, min(bw, bh))
            if fill < 0.28 or elongation > 8:
                continue  # garis tipis/memanjang — bukan huruf
            letters += 1
            letter_px += area
        if letters < 2:
            return 0.0
        coverage = letter_px / max(1, (y2 - y1) * (x2 - x1))
        if coverage < 0.02 or coverage > 0.75:
            return 0.0
        purity = letter_px / total_px
        # Blok teks didominasi goresan huruf; area speed line hanya menyisakan
        # sedikit potongan kompak di antara garis-garis panjang.
        return purity if purity >= 0.45 else 0.0

    def _assign_regions_to_text_blocks(self, cv_image, created_areas):
        """Koreksi box VLM dengan blok teks morfologis, digerbang latar polos.

        Box VLM sering meleset/mencaplok balon tetangga; snap independen per-box
        bisa membuat dua box menunjuk blok yang sama sementara blok lain tak
        kebagian (terjemahan nyasar ke balon salah). Solusi: penugasan GLOBAL,
        tiap blok dimiliki maksimal SATU item, satu item boleh mengumpulkan
        banyak blok (union) sehingga teks satu balon utuh.

        Blok wajib lolos `_block_text_score` (bentuk goresan mirip huruf). Tanpa
        gerbang itu, halaman ber-noise (speed line, screentone, panel gelap)
        memasok banyak blok sampah dan terjemahan mendarat di artwork dalam rect
        sempit. Item tanpa blok memakai box VLM apa adanya (jalur letter-cluster);
        blok tanpa pemilik (mis. SFX yang tak dikembalikan VLM) tak disentuh.
        """
        h, w = cv_image.shape[:2]
        try:
            raw_regions = self.main_app._collect_morphological_regions(cv_image, advanced=True)
            merged = self.main_app._merge_text_boxes_to_blocks(raw_regions, cv_image.shape, strict=True)
        except Exception as e:
            print(f"Deteksi blok morfologis gagal (pakai box VLM apa adanya): {e}")
            return
        blocks = []
        for _text, polygon in merged or []:
            rect = polygon.boundingRect()
            if rect.width() < 14 or rect.height() < 14:
                continue
            if rect.width() * rect.height() > w * h * 0.9:
                continue
            blocks.append(rect)
        if not blocks:
            return

        gray = cv2.cvtColor(cv_image, cv2.COLOR_BGR2GRAY)

        # Buang blok sampah lebih dulu: halaman ber-noise (speed line, screentone,
        # panel gelap) memasok banyak blok yang bukan teks. Gerbangnya bentuk
        # goresan, bukan latar — burst putih di atas panel hitam membuat gerbang
        # "latar polos" salah sasaran (panel hitamnya sendiri latar polos).
        text_blocks = []
        for block in blocks:
            score = self._block_text_score(gray, block)
            if score > 0:
                text_blocks.append((block, score))
        if not text_blocks:
            return

        pairs = []
        for ai, payload in enumerate(created_areas):
            rect = payload['rect']
            if rect.width() < 12 or rect.height() < 12:
                continue
            center = rect.center()
            span = max(1.0, math.hypot(rect.width(), rect.height()))
            for bi, (block, score) in enumerate(text_blocks):
                inter = rect.intersected(block)
                if inter.isEmpty():
                    continue
                block_area = max(1, block.width() * block.height())
                containment = (inter.width() * inter.height()) / block_area
                if containment < 0.5:
                    continue  # blok sebagian besar di luar box
                bc = block.center()
                dist = math.hypot(bc.x() - center.x(), bc.y() - center.y())
                proximity = 1.0 / (1.0 + dist / span)
                pairs.append((containment * score * proximity, ai, bi))

        if not pairs:
            return

        def _gap(rect_a, rect_b):
            dx = max(0, max(rect_a.left() - rect_b.right(), rect_b.left() - rect_a.right()))
            dy = max(0, max(rect_a.top() - rect_b.bottom(), rect_b.top() - rect_a.bottom()))
            return math.hypot(dx, dy)

        # Ambang ~1.5x dimensi TERKECIL blok (tinggi baris untuk teks horizontal,
        # lebar kolom untuk teks vertikal Jepang). Memakai tinggi saja membuat
        # kolom vertikal yang menjulang menghasilkan ambang ratusan piksel →
        # union meledak lintas balon → mask raksasa → halaman jadi blob.
        def _near(union, block):
            span = min(block.width(), block.height())
            return _gap(union, block) <= max(20.0, 1.5 * span)

        # Pagar pertumbuhan: union tidak boleh merambat jauh dari box VLM-nya.
        # Di halaman padat, tanpa pagar ini satu item bisa merangkai blok
        # bersambung melewati beberapa balon sekaligus.
        limits = {}
        for ai, payload in enumerate(created_areas):
            r = payload['rect']
            gx = max(10, r.width() // 5)
            gy = max(10, r.height() // 5)
            limits[ai] = QRect(r.x() - gx, r.y() - gy, r.width() + 2 * gx, r.height() + 2 * gy)

        def _may_join(ai, union, block):
            return _near(union, block) and limits[ai].contains(block.center())

        # Greedy: tiap blok dimiliki maksimal SATU item, tapi satu item boleh
        # mengumpulkan BANYAK blok (union) — teks satu balon sering terpecah
        # beberapa blok, dan union mencegah rect sempit + sisa teks tak terhapus.
        # Blok tambahan wajib berdekatan dengan anchor (blok skor tertinggi)
        # supaya box yang menutupi dua balon tidak menggabungkan keduanya.
        pairs.sort(key=lambda t: t[0], reverse=True)
        item_union = {}
        used_blocks = set()
        for _score, ai, bi in pairs:
            if bi in used_blocks:
                continue
            block = text_blocks[bi][0]
            current = item_union.get(ai)
            if current is None:
                item_union[ai] = QRect(block)
            elif _may_join(ai, current, block):
                item_union[ai] = current.united(block)
            else:
                continue  # blok balon lain — jangan digabung
            used_blocks.add(bi)

        # Penyelamatan: item yang box-nya meleset (tak menutupi blok mana pun)
        # ditarik ke blok teks terdekat yang belum dimiliki — inilah yang
        # memulangkan terjemahan ke balonnya sendiri saat box VLM bergeser.
        max_rescue = 0.25 * max(w, h)
        for ai, payload in enumerate(created_areas):
            if ai in item_union:
                continue
            center = payload['rect'].center()
            best = None
            for bi, (block, _score) in enumerate(text_blocks):
                if bi in used_blocks:
                    continue
                bc = block.center()
                dist = math.hypot(bc.x() - center.x(), bc.y() - center.y())
                if dist <= max_rescue and (best is None or dist < best[0]):
                    best = (dist, bi, block)
            if best is not None:
                used_blocks.add(best[1])
                item_union[ai] = QRect(best[2])
                # Box aslinya meleset — pagar ikut pindah ke sekitar blok baru
                limits[ai] = limits[ai].united(best[2].adjusted(-40, -40, 40, 40))

        # Sapu blok sisa yang berdekatan dengan union: baris yang menjorok
        # keluar box VLM tetap ikut, supaya tidak ada potongan teks tertinggal.
        changed = True
        while changed:
            changed = False
            for ai in list(item_union.keys()):
                union = item_union[ai]
                for bi, (block, _score) in enumerate(text_blocks):
                    if bi in used_blocks:
                        continue
                    if _may_join(ai, union, block):
                        item_union[ai] = union.united(block)
                        union = item_union[ai]
                        used_blocks.add(bi)
                        changed = True

        for ai, union in item_union.items():
            # Margin agar zona latar di sekitar teks ikut dalam crop analisis
            mx = max(6, union.width() // 8)
            my = max(6, union.height() // 8)
            gx1 = max(0, union.x() - mx)
            gy1 = max(0, union.y() - my)
            gx2 = min(w, union.x() + union.width() + mx)
            gy2 = min(h, union.y() + union.height() + my)
            grown = QRect(gx1, gy1, gx2 - gx1, gy2 - gy1)
            payload = created_areas[ai]
            payload['rect'] = grown
            payload['polygon'] = QPolygon([
                grown.topLeft(), grown.topRight(), grown.bottomRight(), grown.bottomLeft()
            ])
            # Tandai: bbox teks sudah pasti (= union blok morfologis), deteksi
            # huruf di loop mask tidak diperlukan lagi untuk payload ini.
            payload['_assigned_block'] = union

    def _refine_and_mask_ai_regions(self, cv_image, created_areas):
        """Rapikan region AI Vision dan bangun mask inpaint yang aman untuk artwork.

        Per region VLM: cari zona latar polos, lalu pilih komponen goresan
        berbentuk huruf di dalamnya (`_collect_letter_strokes`).
        - Ketemu huruf → rect area di-snap ke BBOX TEKS ASLI (bukan bbox zona —
          zona bisa bocor menyatu dengan background putih halaman sehingga
          bbox-nya melebar); mask = SEMUA piksel non-latar di dalam bbox teks
          (component yang menembus jauh keluar bbox dikecualikan).
        - Tidak ketemu (teks di atas artwork ramai) → region dilewati dari
          inpaint; teks terjemahan digambar di atas gambar asli apa adanya.
        Box duplikat yang menunjuk teks sama di-dedupe (created_areas dimutasi
        in-place). Return mask gabungan uint8 seukuran halaman.
        """
        h, w = cv_image.shape[:2]
        # Koreksi dulu box VLM ke blok teks morfologis (penugasan global) —
        # setelah ini tiap payload menunjuk blok teksnya sendiri, rapat.
        self._assign_regions_to_text_blocks(cv_image, created_areas)
        gray = cv2.cvtColor(cv_image, cv2.COLOR_BGR2GRAY)
        mask = np.zeros((h, w), dtype=np.uint8)
        pad = max(3, int(self.settings.get('inpaint_padding', 5)))
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (pad, pad))

        for payload in created_areas:
            assigned_block = payload.pop('_assigned_block', None)
            rect = payload['rect']
            x1 = max(0, rect.x())
            y1 = max(0, rect.y())
            x2 = min(w, rect.x() + rect.width())
            y2 = min(h, rect.y() + rect.height())
            if x2 - x1 < 12 or y2 - y1 < 12:
                continue
            crop = gray[y1:y2, x1:x2]
            found = self._find_bubble_interior(crop)
            if found is None:
                continue
            zone, is_bright = found
            if assigned_block is not None:
                # Blok morfologis sudah = bbox teks — filter bentuk huruf tidak
                # berlaku di crop rapat (huruf ≈ seukuran crop, akan salah buang).
                text_bbox = (
                    assigned_block.x() - x1, assigned_block.y() - y1,
                    assigned_block.width(), assigned_block.height(),
                )
            else:
                letters, text_bbox = self._collect_letter_strokes(crop, zone, is_bright)
                if letters is None:
                    continue

            # Mask menyeluruh: SEMUA piksel non-latar dalam bbox teks — huruf
            # tebal, tepi anti-alias, hingga inti putih huruf ber-outline —
            # supaya tidak ada "hantu" teks tersisa. Component yang menembus
            # jauh keluar bbox (outline balon / line art) dikecualikan.
            bx, by, bw2, bh2 = text_bbox
            margin = pad + 4
            rx1 = max(0, bx - margin)
            ry1 = max(0, by - margin)
            rx2 = min(x2 - x1, bx + bw2 + margin)
            ry2 = min(y2 - y1, by + bh2 + margin)
            non_bg = (zone == 0).astype(np.uint8)
            numc, labelsc, statsc, _cc = cv2.connectedComponentsWithStats(non_bg, connectivity=8)
            keep = np.zeros_like(non_bg)
            # Huruf selalu dikelilingi latar balon; badan kotak narasi/artwork
            # hanya bersinggungan di tepinya. Rasio sentuhan dengan latar
            # (didilasi) memisahkan keduanya.
            near_zone = cv2.dilate(zone, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15, 15)))
            touch = np.bincount(labelsc[near_zone > 0].ravel(), minlength=numc)
            bbox_area = max(1, (rx2 - rx1) * (ry2 - ry1))
            for ci in range(1, numc):
                cx, cy, cbw, cbh, carea = (int(v) for v in statsc[ci])
                if carea > 0.6 * bbox_area:
                    continue  # sebesar itu bukan huruf — badan kotak/artwork
                if touch[ci] < 0.35 * carea:
                    continue  # tidak menempel latar balon → bukan teks di dalamnya
                ix1 = max(cx, rx1)
                iy1 = max(cy, ry1)
                ix2 = min(cx + cbw, rx2)
                iy2 = min(cy + cbh, ry2)
                if ix2 <= ix1 or iy2 <= iy1:
                    continue
                if (ix2 - ix1) * (iy2 - iy1) < 0.7 * cbw * cbh:
                    continue  # sebagian besar di luar bbox teks → outline/art
                keep[labelsc == ci] = 255
            strokes = cv2.dilate(keep, kernel, iterations=2)
            allowed = cv2.bitwise_or(zone, (keep > 0).astype(np.uint8))
            strokes[allowed == 0] = 0
            mask[y1:y2, x1:x2] = cv2.bitwise_or(mask[y1:y2, x1:x2], strokes)

            # Snap rect ke bbox teks asli + margin — teks terjemahan menempati
            # posisi yang sama dengan teks aslinya.
            tx1 = max(0, x1 + bx - margin)
            ty1 = max(0, y1 + by - margin)
            tx2 = min(w, x1 + bx + bw2 + margin)
            ty2 = min(h, y1 + by + bh2 + margin)
            tight = QRect(tx1, ty1, tx2 - tx1, ty2 - ty1)
            payload['rect'] = tight
            payload['polygon'] = QPolygon([
                tight.topLeft(), tight.topRight(), tight.bottomRight(), tight.bottomLeft()
            ])

        # Dedupe — dua box VLM sering menunjuk teks yang sama
        kept = []
        for payload in created_areas:
            rect = payload['rect']
            rect_area = rect.width() * rect.height()
            is_duplicate = False
            for other in kept:
                inter = rect.intersected(other['rect'])
                if inter.isEmpty():
                    continue
                smaller = min(rect_area, other['rect'].width() * other['rect'].height())
                if smaller > 0 and inter.width() * inter.height() >= 0.6 * smaller:
                    is_duplicate = True
                    break
            if not is_duplicate:
                kept.append(payload)
        created_areas[:] = kept
        return mask

class BatchFullPageWorker(QThread):
    """Proses full-page translation untuk banyak halaman dengan pipeline multi-worker.

    Pembagian tugas antar worker halaman: saat Halaman A sedang menjalankan OCR
    paralel + Translate API + Inpainting, worker Halaman B sudah mulai mendeteksi
    layout (RF-DETR) pada halaman berikutnya sehingga CPU/GPU dan jaringan tidak
    saling menunggu. Hasil tiap halaman langsung dikirim ke GUI thread via
    page_finished untuk ditulis ke all_typeset_data.
    """

    page_started = pyqtSignal(int, int, str)               # idx (1-based), total, nama file
    page_step = pyqtSignal(int, str)                       # pct, langkah (relay inner.progress)
    page_finished = pyqtSignal(str, list, object, object)  # path, payloads, cleaned_b64, pre_b64
    stats_updated = pyqtSignal(int, int, int)              # done, skipped, failed
    batch_finished = pyqtSignal(int, int, int)             # done, skipped, failed

    def __init__(self, main_app, image_paths, settings, use_ai_vision):
        super().__init__()
        import threading
        self.main_app = main_app
        self.image_paths = list(image_paths)
        self.settings = settings
        self.use_ai_vision = use_ai_vision
        self._is_cancelled = False
        self._active_workers = []
        self._workers_lock = threading.Lock()
        self._stats_lock = threading.Lock()
        self._dialogue = {}
        self._terms = ChapterTerms(SETTINGS.get('glossary'))
        self._turn = threading.Condition()
        self._pending = set()
        self.inner = FullPageTranslateWorker(
            main_app,
            self.image_paths[0] if self.image_paths else '',
            settings,
            use_ai_vision,
        )

    def cancel(self):
        self._is_cancelled = True
        self.inner._is_cancelled = True
        with self._turn:
            self._turn.notify_all()
        with self._workers_lock:
            for w in list(self._active_workers):
                w._is_cancelled = True

    @staticmethod
    def _png_to_b64(pil_image):
        buf = io.BytesIO()
        pil_image.convert('RGB').save(buf, format='PNG')
        return base64.b64encode(buf.getvalue()).decode('ascii')

    def seed_dialogue(self, pairs):
        self._dialogue[-1] = pairs
        for source, text in pairs:
            self._terms.check(source, text)

    def _previous_dialogue(self, idx):
        remaining_chars = 2500
        pairs = []
        with self._stats_lock:
            for i in reversed(range(max(-1, idx - 6), idx)):
                for src, tr in reversed(self._dialogue.get(i, ())):
                    remaining_chars -= len(src) + len(tr) + 10
                    if remaining_chars < 0 or len(pairs) >= 40:
                        return pairs[::-1]
                    pairs.append((src, tr))
        return pairs[::-1]

    def _finish_dialogue(self, idx, texts, translations):
        pairs = [(src, tr) for src, tr in zip(texts, translations)
                 if src and tr and not tr.startswith("[TRANSLATION ERROR")
                 and len(src) <= 160 and len(tr) <= 240]
        with self._stats_lock:
            self._dialogue[idx] = pairs[-40:]
            for old in list(self._dialogue):
                if old < idx - 6:
                    del self._dialogue[old]

    def _wait_turn(self, idx):
        with self._turn:
            self._turn.wait_for(lambda: self._is_cancelled or not self._pending or min(self._pending) >= idx)

    def _ordered_page(self, idx, total, path):
        try:
            return self._process_one_page(idx, total, path)
        finally:
            # A skipped or failed page must never block its successor.
            with self._turn:
                self._pending.discard(idx)
                self._turn.notify_all()

    def _process_one_page(self, idx, total, path):
        """Jalankan pipeline satu halaman di dalam worker pool batch."""
        if self._is_cancelled:
            return ('cancelled', path, [], None, None)
        if hasattr(self.main_app, '_is_page_already_typeset') and self.main_app._is_page_already_typeset(path):
            return ('skipped', path, [], None, None)

        page_name = os.path.basename(path)
        self.page_started.emit(idx + 1, total, page_name)
        worker = FullPageTranslateWorker(
            self.main_app,
            path,
            self.settings,
            self.use_ai_vision,
        )
        worker._chapter = self
        worker._chapter_index = idx
        worker.progress.connect(
            lambda pct, msg, name=page_name: self.page_step.emit(pct, f"[{name}] {msg}"),
            Qt.DirectConnection,
        )
        with self._workers_lock:
            if self._is_cancelled:
                return ('cancelled', path, [], None, None)
            self._active_workers.append(worker)

        try:
            worker.run()
        except Exception as exc:
            worker.last_error = str(exc)
        finally:
            with self._workers_lock:
                if worker in self._active_workers:
                    self._active_workers.remove(worker)

        if worker.last_error is not None:
            return ('failed', path, [], None, None)

        created_areas = list(worker.last_created_areas or [])
        cleaned_state = None
        if worker.cleaned_image_pil is not None:
            try:
                orig_pil = safe_open_pil(path)
            except Exception:
                orig_pil = None
            cleaned_state = encode_cleaned_state(worker.cleaned_image_pil, orig_pil=orig_pil)

        if not created_areas:
            return ('skipped', path, [], None, None)

        return ('done', path, created_areas, cleaned_state, None)

    def run(self):
        from concurrent.futures import ThreadPoolExecutor, as_completed
        done = skipped = failed = 0
        total = len(self.image_paths)
        if total == 0:
            self.batch_finished.emit(0, 0, 0)
            return

        # 2 worker halaman paralel memungkinkan overlap: saat halaman 1 sedang
        # OCR paralel + Translate API + Inpaint, halaman 2 sudah jalan deteksi RF-DETR.
        max_page_workers = min(2, total)
        self._pending = set(range(total))
        with ThreadPoolExecutor(max_workers=max_page_workers) as pool:
            futures = [
                pool.submit(self._ordered_page, idx, total, path)
                for idx, path in enumerate(self.image_paths)
            ]
            for fut in as_completed(futures):
                try:
                    outcome, path, created_areas, cleaned_b64, pre_b64 = fut.result()
                except Exception as exc:
                    print(f"Batch page worker error: {exc}")
                    outcome, path, created_areas, cleaned_b64, pre_b64 = ('failed', '', [], None, None)
                if outcome == 'cancelled':
                    continue
                with self._stats_lock:
                    if outcome == 'done':
                        self.page_finished.emit(path, created_areas, cleaned_b64, pre_b64)
                        done += 1
                    elif outcome == 'skipped':
                        skipped += 1
                    else:
                        failed += 1
                    self.stats_updated.emit(done, skipped, failed)

        self.batch_finished.emit(done, skipped, failed)

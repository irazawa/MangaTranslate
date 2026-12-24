"""Method domain translate, dipindahkan utuh dari main_window.py.

Fase 1 pemecahan monolit: isi method tidak diubah sama sekali.
Mixin ini hanya berguna sebagai bagian dari MangaOCRApp -- ia mengandalkan
atribut yang dibuat di MangaOCRApp.__init__.
"""

import logging
from PyQt5.QtGui import QGuiApplication, QRawFont, QTextOption

from src.ui.main_window_mixins._imports import *  # noqa: F401,F403
from src.core.project_archive import is_typeset_output_file
from src.core.prompts import (
    build_openrouter_translate_messages,
    indonesian_slang_rule,
    clean_ai_text_output,
    extract_chat_completion_text,
)

logger = logging.getLogger(__name__)


class TranslateMixin:
    def _create_translate_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(12, 14, 12, 12)
        layout.setSpacing(12)

        # ── Header summary card ───────────────────────────────────────────────
        hero = QFrame()
        self.ocr_hero = hero
        hero.setStyleSheet(
            f"QFrame {{ background: {theme.COLORS['card']}; border: 1px solid {theme.COLORS['border']}; "
            f"border-left: 3px solid {theme.COLORS['accent']}; border-radius: 8px; }}"
        )
        hero_v = QVBoxLayout(hero)
        hero_v.setContentsMargins(12, 10, 12, 10)
        hero_v.setSpacing(6)
        title_lbl = QLabel("AI OCR & Translation")
        title_lbl.setMinimumWidth(0)
        title_lbl.setStyleSheet(f"color: {theme.COLORS['text']}; font-weight: 800; font-size: 10pt; border: none;")
        hero_v.addWidget(title_lbl)

        badge_lbl = QLabel("AUTO LANG · AUTO ORIENTATION")
        badge_lbl.setMinimumWidth(0)
        badge_lbl.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        badge_lbl.setStyleSheet(
            f"color: {theme.COLORS['accent']}; background: rgba(56, 189, 248, 0.12); "
            f"border: 1px solid rgba(56, 189, 248, 0.35); border-radius: 999px; "
            f"padding: 2px 8px; font-size: 7.5pt; font-weight: 700;"
        )
        hero_v.addWidget(badge_lbl)

        sub_lbl = QLabel("AI Vision automatically recognizes script language and reading direction.")
        sub_lbl.setWordWrap(True)
        sub_lbl.setMinimumWidth(0)
        sub_lbl.setStyleSheet(f"color: {theme.COLORS['muted']}; font-size: 8.5pt; border: none;")
        hero_v.addWidget(sub_lbl)
        layout.addWidget(hero)

        # ── AI OCR Card ───────────────────────────────────────────────────────
        ocr_group = QGroupBox("AI OCR Engine")
        ocr_v = QVBoxLayout(ocr_group)
        ocr_v.setContentsMargins(12, 14, 12, 12)
        ocr_v.setSpacing(8)

        engine_lbl = QLabel("Active Engine:")
        engine_lbl.setMinimumWidth(0)
        engine_lbl.setStyleSheet(f"color: {theme.COLORS['muted']}; font-size: 8.5pt; font-weight: 600;")
        ocr_v.addWidget(engine_lbl)

        self.ocr_lang_combo = QComboBox()
        self._fit_workspace_combo(self.ocr_lang_combo, 12)
        self.ocr_lang_combo.currentIndexChanged.connect(self.on_ocr_lang_changed)
        ocr_v.addWidget(self.ocr_lang_combo)

        self.ocr_engine_info_label = QLabel("AI OCR ready (auto multi-language).")
        self.ocr_engine_info_label.setWordWrap(True)
        self.ocr_engine_info_label.setMinimumWidth(0)
        self.ocr_engine_info_label.setStyleSheet(
            f"background: {theme.COLORS['card_alt']}; color: {theme.COLORS['accent_hover']}; "
            f"border: 1px solid {theme.COLORS['border']}; border-radius: 6px; "
            f"padding: 6px 10px; font-size: 8.5pt;"
        )
        ocr_v.addWidget(self.ocr_engine_info_label)

        self.force_ai_ocr_checkbox = QCheckBox("Always use AI OCR (auto)")
        force_ai_default = SETTINGS.get('force_ai_ocr', True)
        if 'force_ai_ocr' not in SETTINGS:
            SETTINGS['force_ai_ocr'] = True
        self.force_ai_ocr_checkbox.setChecked(bool(force_ai_default))
        self.force_ai_ocr_checkbox.setMinimumWidth(0)
        self.force_ai_ocr_checkbox.setToolTip(
            "Always use AI OCR (recommended): uses your configured AI provider/model with automatic language & orientation detection."
        )
        self.force_ai_ocr_checkbox.stateChanged.connect(self._on_force_ai_ocr_toggled)
        ocr_v.addWidget(self.force_ai_ocr_checkbox)

        cfg_ocr_btn = QPushButton("OCR Providers (Settings)")
        self.ocr_providers_button = cfg_ocr_btn
        cfg_ocr_btn.setMinimumWidth(0)
        cfg_ocr_btn.setToolTip("Configure AI OCR Providers in Settings")
        cfg_ocr_btn.setIcon(app_icon("settings", theme.COLORS['text'], size=14))
        cfg_ocr_btn.setIconSize(QSize(14, 14))
        cfg_ocr_btn.clicked.connect(lambda: self.open_settings_dialog('api'))
        ocr_v.addWidget(cfg_ocr_btn)
        layout.addWidget(ocr_group)

        # ── Translation Target Card ───────────────────────────────────────────
        target_group = QGroupBox("Translation Output")
        target_v = QVBoxLayout(target_group)
        target_v.setContentsMargins(12, 14, 12, 12)
        target_v.setSpacing(8)

        target_row = QHBoxLayout()
        target_row.setSpacing(8)
        target_lbl = QLabel("Translate to:")
        target_row.addWidget(target_lbl)

        self.translate_combo = QComboBox()
        self.translate_combo.addItems(["Indonesian", "English"])
        self._fit_workspace_combo(self.translate_combo, 10)
        saved_target = SETTINGS.get('general', {}).get('default_target_lang', 'Indonesian')
        if saved_target in ("Indonesian", "English"):
            self.translate_combo.setCurrentText(saved_target)
        else:
            self.translate_combo.setCurrentText("Indonesian")
        self.translate_combo.currentTextChanged.connect(
            lambda val: (
                SETTINGS.setdefault('general', {}).update({'default_target_lang': val}),
                save_settings(SETTINGS),
                self._update_full_tab_hints() if hasattr(self, '_update_full_tab_hints') else None,
            )
        )
        target_row.addWidget(self.translate_combo, 1)
        target_v.addLayout(target_row)

        target_hint = QLabel("Target output language used by bubble OCR and Full-Page Translate.")
        target_hint.setWordWrap(True)
        target_hint.setMinimumWidth(0)
        target_hint.setStyleSheet(f"color: {theme.COLORS['muted']}; font-size: 8.5pt;")
        target_v.addWidget(target_hint)
        layout.addWidget(target_group)

        # ── Shortcut to Full-Page Tab ─────────────────────────────────────────
        open_full_btn = QPushButton("Open Full-Page Translate")
        self.open_full_button = open_full_btn
        open_full_btn.setMinimumWidth(0)
        open_full_btn.setMinimumHeight(36)
        open_full_btn.setToolTip("Open the Full tab to auto-translate current or multiple pages")
        open_full_btn.setIcon(app_icon("rocket", theme.COLORS["bg"], 14))
        open_full_btn.setIconSize(QSize(14, 14))
        open_full_btn.setStyleSheet(compact_primary_button_qss())
        layout.addWidget(open_full_btn)

        layout.addStretch()
        return tab

    def _on_force_ai_ocr_toggled(self, _state=None):
        enabled = bool(self.force_ai_ocr_checkbox.isChecked())
        SETTINGS['force_ai_ocr'] = enabled
        save_settings(SETTINGS)
        info = getattr(self, 'ocr_engine_info_label', None)
        if info is not None:
            if enabled:
                info.setText("Active: AI OCR (auto language & orientation)")
            elif getattr(self, 'ocr_lang_combo', None) is not None:
                self.on_ocr_lang_changed(self.ocr_lang_combo.currentIndex())
        if hasattr(self, '_update_full_tab_hints'):
            self._update_full_tab_hints()

    def _update_full_tab_hints(self):
        if getattr(self, 'modern_ocr', None) is not None:
            self.modern_ocr.refresh()
        hint_lbl = getattr(self, 'full_mode_hint_label', None)
        summary_lbl = getattr(self, 'full_pipeline_summary_label', None)
        cleanup_cfg = SETTINGS.get('cleanup', {}) if isinstance(SETTINGS.get('cleanup'), dict) else {}
        inpaint_eid = resolve_inpaint_engine_id(cleanup_cfg)
        inpaint_short = engine_display_label(inpaint_eid, short=True)

        def _combo_text(combo):
            fn = getattr(combo, 'currentText', None)
            return str(fn()).strip() if callable(fn) else ""

        ocr_raw = _combo_text(getattr(self, 'ocr_lang_combo', None))
        if ocr_raw.startswith("AI OCR (") and ocr_raw.endswith(")"):
            ocr_short = ocr_raw[8:-1]
        else:
            ocr_short = ocr_raw or "AI OCR"

        tr_short = _combo_text(getattr(self, 'ai_model_combo', None)) or "AI Translate"

        if hint_lbl is not None and getattr(self, 'full_mode_combo', None) is not None:
            use_vision = bool(self.full_mode_combo.currentData())
            trans_mode = self.full_translator_combo.currentData() if getattr(self, 'full_translator_combo', None) else 'ai_translate'
            if use_vision and trans_mode == 'ai_ocr':
                hint_lbl.setText("Single VLM call extracts regions & translates directly — fastest and most token-efficient.")
            elif use_vision:
                hint_lbl.setText(f"AI Vision detects dialogue boxes first, then translates via {tr_short} + Glossary/Style.")
            elif trans_mode == 'ai_ocr':
                hint_lbl.setText("Local RF-DETR detection + AI OCR translates each bubble in one vision pass.")
            else:
                hint_lbl.setText(
                    f"Deteksi RF-DETR lokal -> OCR ({ocr_short}) -> inpaint {inpaint_short} -> terjemah batch ({tr_short}) + Glossary/Style."
                )
        if summary_lbl is not None:
            target_lang = _combo_text(getattr(self, 'translate_combo', None)) or "Indonesian"
            summary_lbl.setText(
                f"Target: {target_lang}  ·  Inpaint: {inpaint_short}\n"
                f"OCR: {ocr_short}  ·  Translate: {tr_short}"
            )

    def _create_full_translate_tab(self):
        """Tab khusus 'Full': one-click full-page auto translation dengan UI modern."""
        tab = QWidget()
        self._full_translate_tab = tab
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(12, 14, 12, 12)
        layout.setSpacing(12)

        # ── Hero banner card ──────────────────────────────────────────────────
        hero = QFrame()
        hero.setStyleSheet(
            f"QFrame {{ background: {theme.COLORS['card']}; border: 1px solid {theme.COLORS['border']}; "
            f"border-left: 3px solid {theme.COLORS['accent']}; border-radius: 8px; }}"
        )
        hero_v = QVBoxLayout(hero)
        hero_v.setContentsMargins(12, 10, 12, 10)
        hero_v.setSpacing(6)

        hero_top = QHBoxLayout()
        hero_top.setSpacing(6)
        hero_title = QLabel("Full-Page Translate")
        hero_title.setMinimumWidth(0)
        hero_title.setStyleSheet(f"color: {theme.COLORS['text']}; font-weight: 800; font-size: 10pt; border: none;")
        hero_badge = QLabel("AI PIPELINE")
        hero_badge.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        hero_badge.setStyleSheet(
            f"color: {theme.COLORS['accent']}; background: rgba(56, 189, 248, 0.12); "
            f"border: 1px solid rgba(56, 189, 248, 0.35); border-radius: 999px; "
            f"padding: 2px 8px; font-size: 7.5pt; font-weight: 700;"
        )
        hero_top.addWidget(hero_title)
        hero_top.addStretch()
        hero_top.addWidget(hero_badge)
        hero_v.addLayout(hero_top)

        hero_sub = QLabel("Detects bubbles, runs AI OCR, cleans original text via IOPaint, and typesets automatically.")
        hero_sub.setWordWrap(True)
        hero_sub.setMinimumWidth(0)
        hero_sub.setStyleSheet(f"color: {theme.COLORS['muted']}; font-size: 8.5pt; border: none;")
        hero_v.addWidget(hero_sub)

        self.full_pipeline_summary_label = QLabel("")
        self.full_pipeline_summary_label.setWordWrap(True)
        self.full_pipeline_summary_label.setMinimumWidth(0)
        self.full_pipeline_summary_label.setStyleSheet(
            f"color: {theme.COLORS['accent_hover']}; background: {theme.COLORS['card_alt']}; "
            f"border: 1px solid {theme.COLORS['border']}; border-radius: 6px; "
            f"padding: 5px 8px; font-size: 8pt;"
        )
        hero_v.addWidget(self.full_pipeline_summary_label)

        inpaint_cfg_btn = QPushButton("Inpaint Settings")
        inpaint_cfg_btn.setMinimumWidth(0)
        inpaint_cfg_btn.setIcon(app_icon("settings", theme.COLORS['text'], size=13))
        inpaint_cfg_btn.setIconSize(QSize(13, 13))
        inpaint_cfg_btn.setToolTip("Configure IOPaint Server & cleanup settings")
        inpaint_cfg_btn.clicked.connect(lambda: self.open_settings_dialog('cleanup'))
        hero_v.addWidget(inpaint_cfg_btn)
        layout.addWidget(hero)

        # ── Pipeline settings card ────────────────────────────────────────────
        full_group = QGroupBox("Pipeline Configuration")
        full_layout = QVBoxLayout(full_group)
        full_layout.setContentsMargins(12, 14, 12, 12)
        full_layout.setSpacing(8)

        _lbl_style = f"color: {theme.COLORS['muted']}; font-size: 8.5pt; font-weight: 600;"

        mode_lbl = QLabel("Mode:")
        mode_lbl.setStyleSheet(_lbl_style)
        full_layout.addWidget(mode_lbl)
        self.full_mode_combo = QComboBox()
        # itemData = nilai use_ai_vision yang dibaca worker
        self.full_mode_combo.addItem("Lokal per-region (RF-DETR)", False)
        self.full_mode_combo.addItem("AI Vision full-page (1 API call)", True)
        self.full_mode_combo.setCurrentIndex(0)
        self._fit_workspace_combo(self.full_mode_combo, 12)
        self.full_mode_combo.setToolTip(
            "Lokal per-region (RF-DETR): deteksi layout RF-DETR lokal + OCR per balon + terjemah batch.\n"
            "AI Vision: kirim full page ke VLM untuk deteksi kotak + OCR sekaligus."
        )
        full_layout.addWidget(self.full_mode_combo)

        trans_lbl = QLabel("Translator:")
        trans_lbl.setStyleSheet(_lbl_style)
        full_layout.addWidget(trans_lbl)
        self.full_translator_combo = QComboBox()
        # itemData: 'ai_translate' = model dari tab AI Cfg; 'ai_ocr' = terjemahan
        # langsung oleh model AI OCR/Vision dalam panggilan yang sama
        self.full_translator_combo.addItem("Model AI Translate (tab AI Cfg)", 'ai_translate')
        self.full_translator_combo.addItem("Langsung dari AI OCR/Vision", 'ai_ocr')
        self.full_translator_combo.setCurrentIndex(0)
        self._fit_workspace_combo(self.full_translator_combo, 12)
        self.full_translator_combo.setToolTip(
            "Model AI Translate: OCR first, then translate with your AI Cfg model & custom style.\n"
            "Langsung: AI OCR/Vision translates in the same call."
        )
        full_layout.addWidget(self.full_translator_combo)

        scope_lbl = QLabel("Scope:")
        scope_lbl.setStyleSheet(_lbl_style)
        full_layout.addWidget(scope_lbl)
        self.full_scope_combo = QComboBox()
        self.full_scope_combo.addItem(FullPageBatchText.SCOPE_CURRENT, 'current')
        self.full_scope_combo.addItem(FullPageBatchText.SCOPE_SELECTED, 'selected')
        self.full_scope_combo.addItem(FullPageBatchText.SCOPE_PROJECT, 'project')
        self._fit_workspace_combo(self.full_scope_combo, 12)
        self.full_scope_combo.setToolTip(
            f"{FullPageBatchText.SCOPE_CURRENT_TIP}\n"
            f"{FullPageBatchText.SCOPE_SELECTED_TIP}\n"
            f"{FullPageBatchText.SCOPE_PROJECT_TIP}"
        )
        full_layout.addWidget(self.full_scope_combo)

        self._full_selected_pages = []
        self.full_pick_pages_btn = QPushButton(FullPageBatchText.PICK_PAGES_BTN.format(count=0))
        self.full_pick_pages_btn.setMinimumWidth(0)
        self.full_pick_pages_btn.setToolTip(FullPageBatchText.SCOPE_SELECTED_TIP)
        self.full_pick_pages_btn.clicked.connect(lambda: self._open_full_page_picker())
        self.full_pick_pages_btn.setVisible(False)
        self.full_scope_combo.currentIndexChanged.connect(self._on_full_scope_changed)

        full_layout.addWidget(self.full_pick_pages_btn)

        inpaint_eng_lbl = QLabel(InpaintText.WORKSPACE_ENGINE_LABEL)
        inpaint_eng_lbl.setStyleSheet(_lbl_style)
        full_layout.addWidget(inpaint_eng_lbl)
        self.full_inpaint_engine_combo = QComboBox()
        self._populate_inpaint_engine_combo(self.full_inpaint_engine_combo, "full")
        self._fit_workspace_combo(self.full_inpaint_engine_combo, 12)
        self.full_inpaint_engine_combo.setToolTip(
            "Pilih model inpainting terpadu yang dipakai untuk Full-Page Translate dan Inpainting Brush."
        )
        self.full_inpaint_engine_combo.currentIndexChanged.connect(
            lambda *_: self._on_inpaint_engine_changed(self.full_inpaint_engine_combo)
        )
        full_layout.addWidget(self.full_inpaint_engine_combo)

        self.full_inpaint_status_row = QWidget()
        self.full_inpaint_status_row.setMinimumWidth(0)
        full_status_hl = QHBoxLayout(self.full_inpaint_status_row)
        full_status_hl.setContentsMargins(0, 0, 0, 0)
        full_status_hl.setSpacing(6)
        self.full_inpaint_status_label = QLabel("")
        self.full_inpaint_status_label.setMinimumWidth(0)
        self.full_inpaint_status_label.setWordWrap(True)
        self.full_inpaint_status_label.setStyleSheet(
            f"color: {theme.COLORS['warning']}; font-size: 8pt;"
        )
        full_status_hl.addWidget(self.full_inpaint_status_label, 1)
        self.full_inpaint_download_btn = QPushButton(InpaintText.BTN_DOWNLOAD_INLINE)
        self.full_inpaint_download_btn.setMinimumWidth(0)
        self.full_inpaint_download_btn.setStyleSheet("padding: 4px 10px;")
        self.full_inpaint_download_btn.setIcon(app_icon("download", theme.COLORS['accent'], 13))
        self.full_inpaint_download_btn.setIconSize(QSize(13, 13))
        self.full_inpaint_download_btn.setToolTip("Unduh model inpainting Full-Page langsung tanpa membuka Settings.")
        self.full_inpaint_download_btn.clicked.connect(
            lambda: self._download_selected_workspace_inpaint_engine("full")
        )
        full_status_hl.addWidget(self.full_inpaint_download_btn)
        self.full_inpaint_status_row.setVisible(False)
        full_layout.addWidget(self.full_inpaint_status_row)

        self.full_inpaint_dl_bar = QProgressBar()
        self.full_inpaint_dl_bar.setFixedHeight(6)
        self.full_inpaint_dl_bar.setRange(0, 100)
        self.full_inpaint_dl_bar.setTextVisible(False)
        self.full_inpaint_dl_bar.setVisible(False)
        full_layout.addWidget(self.full_inpaint_dl_bar)

        self.full_mode_hint_label = QLabel("")
        self.full_mode_hint_label.setWordWrap(True)
        self.full_mode_hint_label.setMinimumWidth(0)
        self.full_mode_hint_label.setStyleSheet(
            f"background: {theme.COLORS['card_alt']}; color: {theme.COLORS['muted']}; "
            f"border-radius: 6px; padding: 6px 10px; font-size: 8.5pt;"
        )
        full_layout.addWidget(self.full_mode_hint_label)
        self.full_mode_combo.currentIndexChanged.connect(lambda *_: self._update_full_tab_hints())
        self.full_translator_combo.currentIndexChanged.connect(lambda *_: self._update_full_tab_hints())

        self.auto_translate_page_btn = QPushButton(ActionText.FULL_PAGE_TRANSLATE)
        self.auto_translate_page_btn.setMinimumWidth(0)
        self.auto_translate_page_btn.setIcon(app_icon("rocket", theme.COLORS['bg'], size=15))
        self.auto_translate_page_btn.setIconSize(QSize(15, 15))
        self.auto_translate_page_btn.setMinimumHeight(38)
        self.auto_translate_page_btn.setStyleSheet(compact_primary_button_qss())
        self.auto_translate_page_btn.clicked.connect(self.start_full_page_translation)
        full_layout.addWidget(self.auto_translate_page_btn)
        layout.addWidget(full_group)

        # ── Inpaint recovery card ─────────────────────────────────────────────
        recovery_group = QGroupBox("Inpaint Recovery")
        inpaint_restore_row = QVBoxLayout(recovery_group)
        inpaint_restore_row.setContentsMargins(12, 12, 12, 12)
        inpaint_restore_row.setSpacing(6)
        self.full_restore_area_inpaint_btn = QPushButton(FullPageBatchText.RESTORE_AREA_INPAINT_BTN)
        self.full_restore_area_inpaint_btn.setIcon(app_icon("undo", theme.COLORS['text'], size=14))
        self.full_restore_area_inpaint_btn.setIconSize(QSize(14, 14))
        self.full_restore_area_inpaint_btn.setToolTip(FullPageBatchText.RESTORE_AREA_INPAINT_TIP)
        self.full_restore_area_inpaint_btn.setEnabled(False)
        self.full_restore_area_inpaint_btn.clicked.connect(lambda: self.restore_selected_area_inpaint())
        inpaint_restore_row.addWidget(self.full_restore_area_inpaint_btn)

        self.full_cancel_page_inpaint_btn = QPushButton(FullPageBatchText.CANCEL_PAGE_INPAINT_BTN)
        self.full_cancel_page_inpaint_btn.setIcon(app_icon("x", theme.COLORS['danger'], size=14))
        self.full_cancel_page_inpaint_btn.setIconSize(QSize(14, 14))
        self.full_cancel_page_inpaint_btn.setToolTip(FullPageBatchText.CANCEL_PAGE_INPAINT_TIP)
        self.full_cancel_page_inpaint_btn.setEnabled(False)
        self.full_cancel_page_inpaint_btn.clicked.connect(self.cancel_inpaint_result)
        inpaint_restore_row.addWidget(self.full_cancel_page_inpaint_btn)
        layout.addWidget(recovery_group)

        self._refresh_inpaint_summary_badges()
        layout.addStretch()
        return tab

    def increment_translated_count(self):
        self.translated_count += 1
        self._touch_profile_activity(translated=1)
        if hasattr(self, "translated_label"):
            self.translated_label.setText(str(self.translated_count))

    def on_translation_mode_changed(self):
        # AI-Only Translate is the streamlined default; guard optional legacy checkboxes safely.
        ai_cb = getattr(self, 'ai_only_translate_checkbox', None)
        deepl_cb = getattr(self, 'deepl_only_checkbox', None)
        enh_cb = getattr(self, 'enhanced_pipeline_checkbox', None)

        sender = self.sender()
        if ai_cb and deepl_cb:
            if sender == ai_cb and ai_cb.isChecked():
                deepl_cb.setChecked(False)
            elif sender == deepl_cb and deepl_cb.isChecked():
                ai_cb.setChecked(False)

        is_ai_only = ai_cb.isChecked() if ai_cb is not None else True
        is_enhanced = enh_cb.isChecked() if enh_cb is not None else False

        if getattr(self, 'translate_combo', None) is not None:
            self.translate_combo.setEnabled(True)
        if getattr(self, 'style_combo', None) is not None:
            self.style_combo.setEnabled(is_ai_only)
        if getattr(self, 'ai_model_combo', None) is not None:
            self.ai_model_combo.setEnabled(is_ai_only or is_enhanced)

    # [DIUBAH] Fungsi abstrak untuk memanggil AI dengan perulangan percobaan hingga 5x
    def translate_with_ai(self, text_to_translate, target_lang, provider, model_name, settings, is_enhanced=False, ocr_results=None):
        import time
        max_attempts = 5
        last_exc = None
        for attempt in range(1, max_attempts + 1):
            try:
                if provider == 'Gemini':
                    result = self.translate_with_gemini(text_to_translate, target_lang, model_name, settings, is_enhanced, ocr_results)
                elif provider == 'OpenAI':
                    result = self.translate_with_openai(text_to_translate, target_lang, model_name, settings, is_enhanced, ocr_results)
                elif get_translate_provider_key(provider) in LOCAL_TRANSLATE_PROVIDERS:
                    model_info = self.AI_PROVIDERS.get(provider, {}).get(model_name, {})
                    result = self.translate_with_openrouter(text_to_translate, target_lang, model_name, settings, model_info, is_enhanced, ocr_results, provider)
                else:
                    return f"[ERROR: Unknown AI provider '{provider}']"

                # Cek apakah hasil menunjukkan kegagalan/error
                if isinstance(result, str):
                    upper_result = result.upper()
                    stripped_upper = upper_result.lstrip()
                    is_provider_error = (
                        any(err in upper_result for err in ("[ERROR", "[FAILED", "API KEY NOT CONFIGURED", "REQUEST ERROR"))
                        or (stripped_upper.startswith("[") and (" ERROR:" in stripped_upper or " ERROR]" in stripped_upper))
                    )
                    if is_provider_error:
                        raise Exception(f"AI Provider error: {result}")
                
                # Pasca-proses: Hapus tanda titik tunggal di akhir baris/kalimat agar tidak kelihatan seperti hasil AI kaku
                if isinstance(result, str) and result:
                    processed_lines = []
                    for line in result.splitlines():
                        stripped = line.rstrip()
                        if stripped.endswith('。'):
                            stripped = stripped[:-1].rstrip()
                        elif stripped.endswith('.') and not stripped.endswith('..'):
                            stripped = stripped[:-1].rstrip()
                        processed_lines.append(stripped)
                    result = '\n'.join(processed_lines)
                
                return result
            except Exception as e:
                last_exc = e
                print(f"[AI TRANSLATE] Percobaan {attempt}/{max_attempts} gagal untuk provider {provider}: {e}")
                if attempt < max_attempts:
                    time.sleep(1.0)
        
        # Setelah 5x gagal, lemparkan exception agar penangan fallback di worker terpicu
        raise Exception(f"Seluruh {max_attempts} percobaan terjemahan AI gagal. Error terakhir: {last_exc}")

    # Kirim prompt batch mentah (sudah berisi instruksi penomoran) ke provider AI pilihan
    def call_ai_for_batch(self, prompt, provider, model_name, max_output_tokens=500012):
        if not prompt or not prompt.strip():
            return ""
        try:
            if provider == 'Gemini':
                model = genai.GenerativeModel(model_name)
                response = model.generate_content(
                    prompt,
                    generation_config={"max_output_tokens": max_output_tokens, "temperature": 0.5},
                    request_options={"timeout": 120},
                    safety_settings=[
                        {"category": "HARM_CATEGORY_SEXUALLY_EXPLICIT", "threshold": "BLOCK_NONE"},
                        {"category": "HARM_CATEGORY_DANGEROUS_CONTENT", "threshold": "BLOCK_NONE"},
                        {"category": "HARM_CATEGORY_HARASSMENT", "threshold": "BLOCK_NONE"},
                        {"category": "HARM_CATEGORY_HATE_SPEECH", "threshold": "BLOCK_NONE"},
                    ]
                )
                if response.parts:
                    if hasattr(self, "api_cost_signal"):
                        self.api_cost_signal.emit(len(prompt), len(response.text), 'Gemini', model_name)
                    return clean_ai_text_output(response.text)
                return "[GEMINI ERROR] Empty response"

            if provider == 'OpenAI':
                client = getattr(self, "openai_client", None) or openai_client
                if client is None:
                    return "[OPENAI ERROR] Client not configured"
                response = client.chat.completions.create(
                    model=model_name,
                    messages=[{"role": "user", "content": prompt}],
                    max_tokens=max(1024, min(max_output_tokens, 16384)),
                )
                output = (response.choices[0].message.content or "").strip()
                if hasattr(response, "usage") and hasattr(self, "api_cost_signal"):
                    self.api_cost_signal.emit(response.usage.prompt_tokens, response.usage.completion_tokens, "OpenAI", model_name)
                return output or "[OPENAI ERROR] Empty response"

            provider_key = get_translate_provider_key(provider)
            if provider_key in LOCAL_TRANSLATE_PROVIDERS:
                provider_meta = LOCAL_TRANSLATE_PROVIDERS.get(provider_key, {})
                provider_display = provider_meta.get('display', provider or 'OpenRouter')
                provider_cfg = get_translate_provider_settings(provider_key)
                api_key = provider_cfg.get('api_key', '').strip()
                if not api_key and provider_key == 'openrouter':
                    api_key = SETTINGS.get('ocr', {}).get('openrouter', {}).get('api_key', '').strip() or get_openrouter_api_key()
                if not api_key and not provider_meta.get('api_key_optional'):
                    return f"[{provider_display.upper()} API KEY NOT CONFIGURED]"
                url = provider_cfg.get('url', '').strip() or provider_meta.get('url', "https://openrouter.ai/api/v1/chat/completions")
                model_info = self.AI_PROVIDERS.get(provider, {}).get(model_name, {})
                headers = {"Content-Type": "application/json"}
                if api_key:
                    headers["Authorization"] = f"Bearer {api_key}"
                payload = {
                    "model": model_name,
                    "messages": [{"role": "user", "content": prompt}],
                    "temperature": float(model_info.get('temperature', 0.3)) if model_info else 0.3,
                    "max_tokens": int(model_info.get('max_tokens', 2048)) if model_info else 2048,
                }
                pr_timeout = int(provider_cfg.get('timeout', 60) or 60)
                response = robust_post(url, headers=headers, json_payload=payload,
                                       timeout=pr_timeout, max_retries=3, backoff_factor=1.5)
                data = response.json()
                output_text = clean_ai_text_output(extract_chat_completion_text(data))
                if not output_text:
                    if isinstance(data, dict) and 'error' in data:
                        return f"[{provider_display.upper()} ERROR: {data['error'].get('message', 'Unknown error')}]"
                    return f"[{provider_display.upper()} ERROR: Empty response]"
                usage = (data.get('usage') or {}) if isinstance(data, dict) else {}
                if hasattr(self, "api_cost_signal"):
                    self.api_cost_signal.emit(usage.get('prompt_tokens', 0), usage.get('completion_tokens', 0), provider_display, model_name)
                return output_text

            return f"[ERROR: Unknown AI provider '{provider}']"
        except Exception as exc:
            return f"[ERROR] Batch AI call failed: {exc}"

    # [DIUBAH] Fungsi terjemahan Gemini yang dimodifikasi
    def translate_with_gemini(
        self,
        text_to_translate,
        target_lang,
        model_name,
        settings,
        is_enhanced=False,
        ocr_results=None,
        selected_style="Santai (Default)"
    ):
        if not text_to_translate.strip():
            return ""
        if not GEMINI_API_KEY or "your_gemini_key_here" in GEMINI_API_KEY:
            return "[GEMINI API KEY NOT CONFIGURED]"
        try:
            model = genai.GenerativeModel(model_name)
            prompt_enhancements = self._build_prompt_enhancements(settings)
            prompt_enhancements += indonesian_slang_rule(
                target_lang, [text_to_translate], ocr_results if is_enhanced else None
            )

            base_rule = (
                f"Your response must ONLY contain the final translation in {target_lang}, as RAW plain text.\n"
                f"- Do NOT wrap output in quotes, brackets, parentheses, or code fences.\n"
                f"- Do NOT include explanations, notes, the original text, markdown, or labels.\n"
                f"- Preserve line breaks if the input has multiple lines.\n"
            )

            if is_enhanced and ocr_results:
                prompt = f"""
    You are an expert manga translator.

    1. Automatically detect the language of the OCR text.
    2. If the text is Japanese:
    - Merge the following two OCR results into the most accurate Japanese text.
    - Silently correct any OCR mistakes.
    - Translate into natural, colloquial {target_lang}.
    3. If the text is already {target_lang}, return it exactly as-is.
    4. If the text is another language (not Japanese and not {target_lang}), translate it into {target_lang}.
    {prompt_enhancements}
    {base_rule}

    OCR Results:
    - Manga-OCR: {ocr_results.get('manga_ocr', '')}
    - Tesseract: {ocr_results.get('tesseract', '')}
    """
            else:
                prompt = f"""
    You are an expert manga translator.

    1. Automatically detect the language of the input text.
    2. If the text is Japanese:
    - Silently correct OCR mistakes.
    - Translate into natural, colloquial {target_lang}.
    3. If the text is already {target_lang}, return it exactly as-is.
    4. If the text is another language (not Japanese and not {target_lang}), translate it into {target_lang}.
    {prompt_enhancements}
    {base_rule}

    Raw OCR Text:
    {text_to_translate}
    """

            # ? Tambah config untuk batasi output tokens + longgarkan safety_settings
            # request_options.timeout mencegah panggilan Gemini menggantung tanpa batas
            response = model.generate_content(
                prompt,
                generation_config={
                    "max_output_tokens": 500012,  # batas aman
                    "temperature": settings.get("temperature", 0.5) if isinstance(settings, dict) else 0.5
                },
                request_options={"timeout": 120},
                safety_settings=[
                    {"category": "HARM_CATEGORY_SEXUALLY_EXPLICIT", "threshold": "BLOCK_NONE"},
                    {"category": "HARM_CATEGORY_DANGEROUS_CONTENT", "threshold": "BLOCK_NONE"},
                    {"category": "HARM_CATEGORY_HARASSMENT", "threshold": "BLOCK_NONE"},
                    {"category": "HARM_CATEGORY_HATE_SPEECH", "threshold": "BLOCK_NONE"},
                ]
            )

            if response.parts:
                if hasattr(self, "api_cost_signal"):
                    self.api_cost_signal.emit(len(prompt), len(response.text), 'Gemini', model_name)

                # ? Update counter
                if hasattr(self, "snippet_translated_signal"):
                    self.snippet_translated_signal.emit()

                return clean_ai_text_output(response.text)
            return "[GEMINI FAILED]"
        except Exception as e:
            print(f"Error calling Gemini API for full translation: {e}")
            return "[GEMINI ERROR]"

    # [BARU] Fungsi terjemahan OpenAI
    def translate_with_openai(
        self,
        text_to_translate: str,
        target_lang: str,
        model_name: str,
        settings: dict,
        is_enhanced: bool = False,
        ocr_results: dict | None = None,
    ):
        """
        Terjemahkan teks manga via OpenAI Chat Completions.
        - Gunakan caching untuk system prompt (biar hemat).
        - OCR text user tidak dicache karena selalu berbeda.
        """

        # ---------- Guard ----------
        if not text_to_translate or not text_to_translate.strip():
            return ""
        if not getattr(self, "is_openai_available", False):
            return "[OPENAI NOT CONFIGURED]"

        try:
            # --- Build prompts ---
            prompt_enhancements = self._build_prompt_enhancements(settings) if hasattr(self, "_build_prompt_enhancements") else ""
            target_lang = (target_lang or "Indonesian").strip()
            prompt_enhancements += indonesian_slang_rule(
                target_lang, [text_to_translate], ocr_results if is_enhanced else None
            )

            base_rule = (
                f"Output ONLY the final translation in {target_lang}, as RAW plain text. "
                f"No quotes, no code fences, no markdown, no labels, no explanations, "
                f"no original text, no notes, no extra commentary. "
                f"Preserve line breaks if the OCR text is multi-line dialogue."
            )

            style_rules = (
                "Translation style rules:\n"
                "- Dialogue should sound natural and colloquial, like authentic manga speech.\n"
                "- Adapt tone: casual for friends, polite for formal situations, exaggerated for comedic or dramatic scenes.\n"
                "- Keep character-specific quirks (stuttering, slang, verbal tics) if detectable.\n"
                "- Keep consistency of names, nicknames, and terms across translations.\n"
                "- If OCR contains sound effects (e.g., '????', '???'), translate to natural equivalents or expressive onomatopoeia.\n"
                "- Do NOT add translator notes.\n"
            )

            if is_enhanced and ocr_results:
                system_prompt = (
                    f"You are an expert manga translator.\n"
                    f"1. Automatically detect the language of the text.\n"
                    f"2. If Japanese ? merge and correct the following OCR outputs, then translate into natural {target_lang}.\n"
                    f"3. If already in {target_lang} ? return as-is with no changes.\n"
                    f"4. If in another language ? translate into {target_lang}.\n"
                    f"{style_rules} {prompt_enhancements} {base_rule}"
                )
                user_prompt = (
                    "OCR Results:\n"
                    f"1. Manga-OCR: {ocr_results.get('manga_ocr', '')}\n"
                    f"2. Tesseract: {ocr_results.get('tesseract', '')}"
                )
            else:
                system_prompt = (
                    f"You are an expert manga translator.\n"
                    f"1. Automatically detect the language of the input text.\n"
                    f"2. If Japanese ? silently correct OCR mistakes, then translate into natural {target_lang}.\n"
                    f"3. If already in {target_lang} ? return as-is with no changes.\n"
                    f"4. If in another language ? translate into {target_lang}.\n"
                    f"{style_rules} {prompt_enhancements} {base_rule}"
                )
                user_prompt = f"Raw OCR Text:\n{text_to_translate}"

            # --- Build request ---
            model_lower = (model_name or "").lower()
            supports_temperature = not (
                model_lower.startswith("gpt-5-mini") or model_lower.startswith("gpt-5-nano")
            )
            desired_temp = settings.get("temperature", 0.5) if isinstance(settings, dict) else 0.5

            req_kwargs = {
                "model": model_name,
                "messages": [
                    {
                        "role": "system",
                        "content": system_prompt,
                        # ?? simpan system prompt di cache biar hemat
                        "cache_control": {"type": "ephemeral"}
                    },
                    {"role": "user", "content": user_prompt},  # OCR text ? tidak dicache
                ],
            }
            if supports_temperature and desired_temp is not None:
                req_kwargs["temperature"] = float(desired_temp)

            # --- Call API ---
            client = getattr(self, "openai_client", None)
            if client is None:
                client = openai_client

            response = client.chat.completions.create(**req_kwargs)
            output_text = clean_ai_text_output(response.choices[0].message.content or "")

            # --- Hitung biaya dengan token usage dari API ---
            if hasattr(response, "usage"):
                in_tokens = response.usage.prompt_tokens
                out_tokens = response.usage.completion_tokens
                if hasattr(self, "api_cost_signal"):
                    self.api_cost_signal.emit(in_tokens, out_tokens, "OpenAI", model_name)

            # ? Update counter
            if hasattr(self, "snippet_translated_signal"):
                self.snippet_translated_signal.emit()

            return output_text or ""

        except Exception as e:
            err_msg = str(e)
            if "Unsupported value" in err_msg and "temperature" in err_msg:
                return "[OPENAI ERROR] Model ini tidak mendukung parameter temperature. Abaikan 'temperature' untuk model ini."
            if "invalid_request_error" in err_msg or "Error code: 400" in err_msg:
                return "[OPENAI ERROR] Permintaan tidak valid. Periksa parameter (model, messages, dsb)."
            if "rate_limit" in err_msg or "Rate limit" in err_msg:
                return "[OPENAI ERROR] Kena rate limit. Coba lagi beberapa saat."
            print(f"Error calling OpenAI API: {e}")
            return "[OPENAI ERROR]"

    def translate_with_openrouter(
        self,
        text_to_translate: str,
        target_lang: str,
        model_id: str,
        settings: dict | None = None,
        model_info: dict | None = None,
        is_enhanced: bool = False,
        ocr_results: dict | None = None,
        provider: str = 'OpenRouter'
    ):
        if not text_to_translate.strip():
            return ""

        provider_key = get_translate_provider_key(provider)
        provider_meta = LOCAL_TRANSLATE_PROVIDERS.get(provider_key, {})
        provider_display = provider_meta.get('display', provider or 'OpenRouter')
        error_prefix = provider_display.upper()

        provider_cfg = get_translate_provider_settings(provider_key)
        api_key = provider_cfg.get('api_key', '').strip()
        if not api_key and provider_key == 'openrouter':
            api_key = SETTINGS.get('ocr', {}).get('openrouter', {}).get('api_key', '').strip() or get_openrouter_api_key()
        if not api_key and not provider_meta.get('api_key_optional'):
            return f"[{error_prefix} API KEY NOT CONFIGURED]"

        url = provider_cfg.get('url', '').strip() or provider_meta.get('url', "https://openrouter.ai/api/v1/chat/completions")
        if provider_key == 'openrouter' and url and url.startswith("http://") and not ('localhost' in url or '127.0.0.1' in url):
            url = "https://" + url[7:]

        messages = build_openrouter_translate_messages(
            text_to_translate,
            target_lang,
            settings,
            is_enhanced=is_enhanced,
            ocr_results=ocr_results,
            glossary=SETTINGS.get('glossary', {}),
        )

        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        payload = {
            "model": model_id,
            "messages": messages,
            "temperature": float(model_info.get('temperature', 0.3)) if model_info else 0.3,
            "max_tokens": int(model_info.get('max_tokens', 2048)) if model_info else 2048,
        }

        pr_timeout = int(provider_cfg.get('timeout', 60) or 60)
        pr_retries = int(provider_cfg.get('retries', 3) or 3)
        pr_backoff = float(provider_cfg.get('backoff', 1.5) or 1.5)

        try:
            response = robust_post(url, headers=headers, json_payload=payload,
                                timeout=pr_timeout, max_retries=pr_retries, backoff_factor=pr_backoff)
            status_code = int(getattr(response, 'status_code', 200) or 200)
            data = response.json()
        except Exception as exc:
            return f"[{error_prefix} REQUEST ERROR: {exc}]"

        if isinstance(data, dict) and 'error' in data:
            err_obj = data.get('error')
            err_msg = err_obj.get('message', 'Unknown error') if isinstance(err_obj, dict) else str(err_obj)
            return f"[{error_prefix} ERROR: {err_msg}]"
        if status_code >= 400:
            return f"[{error_prefix} ERROR: HTTP {status_code}]"

        cleaned_output = clean_ai_text_output(extract_chat_completion_text(data))
        if not cleaned_output:
            logger.warning(f"{provider_display} returned empty response: {response.text}")
            return f"[{error_prefix} ERROR: Empty response]"

        usage = (data.get('usage') or {}) if isinstance(data, dict) else {}
        if hasattr(self, "api_cost_signal"):
            self.api_cost_signal.emit(usage.get('prompt_tokens', 0), usage.get('completion_tokens', 0), provider_display, model_id)
        return cleaned_output

    def get_translation_styles(self):
        return list(self.translation_styles)

    def load_translation_styles_from_disk(self):
        try:
            if os.path.exists(self._styles_storage_path):
                with open(self._styles_storage_path, 'r', encoding='utf-8') as fh:
                    data = json.load(fh)
                    if isinstance(data, list):
                        # merge unique while preserving built-ins first
                        new_styles = []
                        for s in data:
                            if s and s not in self.translation_styles:
                                self.translation_styles.append(s)
                                new_styles.append(s)

                        # If the style combo exists (UI already created), add loaded styles to it
                        try:
                            if getattr(self, 'style_combo', None) and new_styles:
                                for s in new_styles:
                                    try:
                                        self.style_combo.addItem(s)
                                    except Exception:
                                        pass
                        except Exception:
                            pass
        except Exception:
            # ignore load failures
            pass

    def save_translation_styles_to_disk(self):
        try:
            # ensure dir
            d = os.path.dirname(self._styles_storage_path)
            if d and not os.path.exists(d):
                os.makedirs(d, exist_ok=True)
            with open(self._styles_storage_path, 'w', encoding='utf-8') as fh:
                json.dump([s for s in self.translation_styles if s], fh, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def translate_text(self, text, target_lang):
        if not text or not text.strip():
            return ""

        # If DeepL has an active key, prefer it for non-AI translations
        deepl_key = get_active_key('deepl')
        if deepl_key:
            try:
                lang_map = {"Indonesian": "ID", "English": "EN-US", "Japanese": "JA", "Chinese": "ZH", "Korean": "KO"}
                url = "https://api-free.deepl.com/v2/translate"
                params = {"auth_key": deepl_key, "text": text, "target_lang": lang_map.get(target_lang, "ID")}
                response = requests.post(url, data=params, timeout=20); response.raise_for_status()
                return response.json()["translations"][0]["text"]
            except Exception as e:
                return f"[Translation Error (DeepL): {e}]"

        # If any API provider has active key, let higher-level logic use AI providers.
        any_key = False
        for prov in SETTINGS.get('apis', {}).values():
            if any(k.get('active') for k in (prov.get('keys') or [])):
                any_key = True
                break

        if not any_key:
            # No API keys at all: fallback to free translator library
            # Try googletrans first, then deep-translator
            try:
                from googletrans import Translator as GoogleTranslator
                tr = GoogleTranslator()
                res = tr.translate(text, dest=("id" if target_lang.lower().startswith("ind") else "en"))
                return getattr(res, 'text', str(res))
            except Exception:
                try:
                    from deep_translator import GoogleTranslator as DTGoogle
                    dest = 'id' if target_lang.lower().startswith('ind') else 'en'
                    return DTGoogle(source='auto', target=dest).translate(text)
                except Exception as e:
                    return f"[No API keys and no fallback translator available: {e}]"

        return "[No translation performed: use AI providers]"

    def _update_recent_translations_list(self):
        recent_list = getattr(self, 'typeset_recent_list', None)
        if not recent_list:
            return
        
        recent_list.clear()
        
        # Get up to 20 unique recent translations
        recent_texts = []
        for entry in reversed(getattr(self, 'history_entries', [])):
            text = entry.get('translated_text', '').strip()
            if text and text not in recent_texts:
                recent_texts.append(text)
                if len(recent_texts) >= 20:
                    break
                    
        for text in recent_texts:
            # truncate display if too long
            display_text = text if len(text) <= 60 else text[:57] + '...'
            item = QListWidgetItem(display_text)
            item.setData(Qt.UserRole, text)
            recent_list.addItem(item)

    def _on_recent_translation_clicked(self, item):
        text = item.data(Qt.UserRole)
        if text and self.selected_typeset_area:
            snippet = text[:20] + ('…' if len(text) > 20 else '')
            self._push_undo_snapshot(f"Apply Recent: {snippet}")
            self.selected_typeset_area.text = text
            self.redraw_all_typeset_areas()
            self.update_undo_redo_buttons_state()

    def _queue_ocr_translate_rect(self, unzoomed_rect, source_pil_image=None, settings_overrides=None):
        source = source_pil_image or self.current_image_pil
        if source is None or not unzoomed_rect:
            return False
        left = max(0, int(unzoomed_rect.x()))
        top = max(0, int(unzoomed_rect.y()))
        right = min(source.width, int(unzoomed_rect.x() + unzoomed_rect.width()))
        bottom = min(source.height, int(unzoomed_rect.y() + unzoomed_rect.height()))
        if right <= left or bottom <= top:
            return False

        safe_rect = QRect(left, top, right - left, bottom - top)
        cropped_img = source.crop((left, top, right, bottom))
        cropped_cv_img = cv2.cvtColor(np.array(cropped_img), cv2.COLOR_RGB2BGR)
        job_settings = self.get_current_settings()
        if isinstance(settings_overrides, dict):
            job_settings.update(settings_overrides)
        job = {
            'image_path': self.get_current_data_key(),
            'rect': safe_rect,
            'polygon': None,
            'cropped_cv_img': cropped_cv_img,
            'settings': job_settings
        }
        batch_cb = getattr(self, 'batch_mode_checkbox', None)
        if batch_cb is not None and batch_cb.isChecked():
            self.add_to_batch_queue(job)
        else:
            self.add_job_to_queue(job)
        return True

    def trigger_click_to_translate(self, point):
        """Memproses klik pengguna pada kanvas untuk mendeteksi balon teks secara asinkron dan menerjemahkannya."""
        if not self.current_image_pil:
            return
        
        settings = self.get_current_settings()
        self.statusBar().showMessage("Detecting bubble at clicked point...")
        QApplication.processEvents()
        
        try:
            cv_image = cv2.cvtColor(np.array(self.current_image_pil), cv2.COLOR_RGB2BGR)
            # Create a 2x2 rect centered at the click point
            click_rect = QRect(point.x() - 1, point.y() - 1, 2, 2)
            
            mask = self.find_speech_bubble_mask(cv_image, click_rect, settings)
            if mask is None or cv2.countNonZero(mask) == 0:
                # Fallback to a neat manual rectangle centered at the click point
                self.statusBar().showMessage("No bubble found. Creating manual area...", 3000)
                fallback_rect = QRect(point.x() - 60, point.y() - 30, 120, 60)
                w, h = self.current_image_pil.width, self.current_image_pil.height
                x = max(0, min(fallback_rect.x(), w - 1))
                y = max(0, min(fallback_rect.y(), h - 1))
                width = max(10, min(fallback_rect.width(), w - x))
                height = max(10, min(fallback_rect.height(), h - y))
                fallback_rect = QRect(x, y, width, height)
                
                # Directly process this rect area!
                self.process_rect_area(self.zoom_coords(fallback_rect))
                return

            contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            if not contours:
                self.statusBar().showMessage("No speech bubble contours found.", 3000)
                return

            best_contour = max(contours, key=cv2.contourArea)
            full_image_polygon = QPolygon([QPoint(int(p[0][0]), int(p[0][1])) for p in best_contour])
            
            # Directly process this polygon area for OCR & Translation!
            self.statusBar().showMessage("Bubble detected! Running AI OCR and translation...", 3000)
            self.process_confirmed_polygon(full_image_polygon)
            
        except Exception as e:
            self.statusBar().showMessage(f"Click-to-Translate failed: {e}", 4000)

    def _close_full_page_progress_dialog(self):
        dialog = getattr(self, '_full_page_dialog', None)
        if dialog is not None:
            self._full_page_dialog = None
            try:
                dialog.mark_finished()
                dialog.accept()
            except Exception:
                pass

    def _build_full_page_area(self, area_payload, page_cleaned=False):
        """Construct a TypesetArea from a full-page payload, anchoring cleanup_rect to original polygon."""
        polygon = area_payload.get('polygon')
        settings = area_payload['settings']
        text = area_payload['text']
        width = area_payload.get('page_width', 0)
        readable_pt = 0
        if (width and settings.get('orientation_mode', 'horizontal') == 'horizontal'
                and settings.get('auto_font_size', SETTINGS.get('typeset', {}).get('auto_font_size', True))):
            # Limit the em to 3.2% of a page, independent of display scaling.
            from src.core import rust_geometry as _rg
            dpi = QGuiApplication.primaryScreen().logicalDotsPerInchY()
            rect = area_payload['rect']
            raw_margins = dict(settings.get('margins') or {})
            readable_pt, full_page_max_pt, padded = _rg.compute_full_page_typography_limits(
                width,
                dpi,
                rect.width(),
                rect.height(),
                polygon is not None,
                (
                    raw_margins.get('left', 0),
                    raw_margins.get('right', 0),
                    raw_margins.get('top', 0),
                    raw_margins.get('bottom', 0),
                ),
            )
            settings = dict(settings, full_page_max_pt=full_page_max_pt)
            if polygon is not None and min(rect.width(), rect.height()) >= 80:
                # Keep the renderer's wrap width inside curved bubble edges.
                ml, mr, mt, mb = padded
                raw_margins.update(left=ml, right=mr, top=mt, bottom=mb)
                settings['margins'] = raw_margins
        def compose(value):
            if value and any(c in value for c in '—「」『』'):
                font = QRawFont.fromFont(settings['font'])
                for char in '—「」『』':
                    if char in value and not font.supportsCharacter(ord(char)):
                        value = value.replace(char, '--' if char == '—' else '"')
            return self._create_typeset_area(
                rect=area_payload['rect'], text=value, settings=settings, polygon=polygon,
                original_text=area_payload.get('original_text', ''), manual_inpaint=False,
                is_manual=False,
            )

        area = compose(text)
        warnings = list(area_payload.get('auto_qc', []))
        draft = area_payload.get('qc_draft')
        if readable_pt:
            if area.get_font().pointSizeF() < readable_pt and area_payload.get('short'):
                compact = compose(area_payload['short'])
                if compact.get_font().pointSizeF() > area.get_font().pointSizeF():
                    draft, area = text, compact
            if hasattr(self, '_create_document_from_segments'):
                margins = area.get_margins()
                available_w = max(1, rect.width() - margins['left'] - margins['right'])
                available_h = rect.height() - margins['top'] - margins['bottom']
                # The fitter reserves extra padding. Recover it only when the
                # actual renderer fits complete words inside the real margins.
                original_pt = area.get_font().pointSizeF()
                if original_pt < readable_pt:
                    area.apply_point_size(math.ceil(readable_pt * 10) / 10)
                    probe = self._create_document_from_segments(area)
                    option = probe.defaultTextOption()
                    option.setWrapMode(QTextOption.WordWrap)
                    probe.setDefaultTextOption(option)
                    probe.setTextWidth(available_w)
                    if probe.size().height() > available_h or probe.idealWidth() > available_w:
                        area.apply_point_size(original_pt)
                from src.core import rust_geometry as _rg
                doc = self._create_document_from_segments(area)
                doc.setTextWidth(available_w)
                if _rg.check_text_overflow(doc.size().width(), doc.size().height(), available_w, available_h, 1.0):
                    warnings.append(FullPageBatchText.QC_OVERFLOW)
            if area.get_font().pointSizeF() < readable_pt:
                warnings.append(FullPageBatchText.QC_SMALL)
        if draft:
            area.review_notes['qc_draft'] = draft
        if area_payload.get('qc_source'):
            area.review_notes['qc_source'] = area_payload['qc_source']
        if warnings:
            area.review_notes['auto_qc'] = warnings
        if polygon is not None and hasattr(polygon, 'isEmpty') and not polygon.isEmpty():
            area.set_cleanup_rect(polygon.boundingRect())
        area.set_override('use_inpaint', False)
        if page_cleaned:
            # Latar sudah bersih — kotak background hanya menutupi artwork
            area.set_override('use_background_box', False)
        return area

    def on_full_page_translation_finished(self, created_areas, msg):
        worker = getattr(self, '_full_page_worker', None)
        cleaned_pil = getattr(worker, 'cleaned_image_pil', None) if worker is not None else None
        inpaint_requested = bool(getattr(worker, 'settings', {}).get('use_inpaint', True)) if worker is not None else False
        target_key = (
            getattr(worker, 'target_key', None)
            or (getattr(worker, 'image_path', None) if worker is not None else None)
            or self.get_current_data_key()
        )
        target_path = getattr(worker, 'image_path', None) if worker is not None else None
        was_cancelled = bool(getattr(worker, '_is_cancelled', False)) if worker is not None else False

        self.auto_translate_page_btn.setText(ActionText.FULL_PAGE_TRANSLATE)
        self.auto_translate_page_btn.setIcon(app_icon("rocket", theme.COLORS['bg'], size=15))
        self.auto_translate_page_btn.setEnabled(True)
        if worker is not None:
            worker.wait(3000)  # pastikan thread benar-benar berhenti sebelum referensi dilepas
        self._full_page_worker = None
        self._close_full_page_progress_dialog()

        if was_cancelled:
            self.statusBar().showMessage("Full-page translation dibatalkan.", 3000)
            self.show_toast("Dibatalkan", str(msg or "Full-page translation dibatalkan."), kind="info")
            return

        if not created_areas:
            self.show_toast("Selesai", str(msg), kind="info")
            return

        active_key = self.get_current_data_key()
        is_active_page = bool(target_key and active_key and target_key == active_key)

        if not is_active_page and target_key:
            # Defense-in-depth: jika halaman aktif berbeda dari target_key worker,
            # simpan hasil ke record halaman target tanpa menyentuh canvas/halaman aktif.
            page_cleaned = False
            cleaned_state = None
            if cleaned_pil is not None:
                try:
                    orig_pil = open_source_image_for_key(
                        target_key, pdf_document=getattr(self, 'pdf_document', None)
                    )
                    if orig_pil is None and target_path:
                        orig_pil = safe_open_pil(target_path)
                    cleaned_state = self._encode_cleaned_state(cleaned_pil, orig_pil=orig_pil)
                    page_cleaned = bool(cleaned_state)
                except Exception as e:
                    print(f"Gagal meng-encode hasil inpaint halaman target ({target_key}): {e}")
            new_areas = []
            for area_payload in created_areas:
                try:
                    new_areas.append(self._build_full_page_area(area_payload, page_cleaned=page_cleaned))
                except Exception as e:
                    print(f"Gagal membuat area typeset ({target_key}): {e}")
            update_kwargs = {'areas': new_areas, 'redo': []}
            if isinstance(cleaned_state, dict):
                update_kwargs['cleaned_state'] = cleaned_state
            self._update_typeset_record(target_key, **update_kwargs)
            page_label = os.path.basename(target_path or str(target_key))
            self.show_toast(
                "Page translated",
                f"Halaman {page_label} selesai diterjemahkan ({len(new_areas)} balon) dan disimpan ke record halaman tersebut.",
                kind="success",
            )
            return

        self._push_undo_snapshot("Full-Page Translate")

        # Pasang hasil inpaint full-page (satu panggilan dari worker) sebagai base
        # image — mekanisme yang sama dengan Inpaint Brush (cleaned/pre_inpaint
        # record), jadi Undo/Cancel Inpaint tetap bekerja seperti biasa.
        page_cleaned = False
        cleaned_state = None
        pre_inpaint_state = None
        record_key = target_key
        if cleaned_pil is not None:
            try:
                record = self.all_typeset_data.get(record_key, {}) if record_key else {}
                cleaned_state, pre_inpaint_state = self._prepare_inpaint_commit_states(record_key, record, cleaned_pil)
                self._apply_base_image(cleaned_pil)
                page_cleaned = True
            except Exception as e:
                print(f"Gagal menerapkan hasil inpaint halaman: {e}")
        elif inpaint_requested:
            self.show_banner(
                "full-page-inpaint-miss", "Inpaint halaman gagal",
                "Teks digambar tanpa pembersihan latar. Cek server IOPaint (127.0.0.1:8080) lalu ulangi.",
                kind="warning"
            )

        applied = 0
        for area_payload in created_areas:
            try:
                area = self._build_full_page_area(area_payload, page_cleaned=page_cleaned)
                self.typeset_areas.append(area)
                applied += 1
            except Exception as e:
                # Satu area gagal tidak boleh menggagalkan seluruh halaman
                print(f"Gagal membuat area typeset: {e}")

        if record_key:
            if page_cleaned:
                self._update_typeset_record(
                    record_key,
                    areas=list(self.typeset_areas),
                    redo=list(self.redo_stack),
                    cleaned_state=cleaned_state,
                    pre_inpaint_state=pre_inpaint_state,
                )
                self._refresh_inpaint_result_controls()
            else:
                self._update_typeset_record(
                    record_key,
                    areas=list(self.typeset_areas),
                    redo=list(self.redo_stack),
                )

        self.redraw_all_typeset_areas(refresh_layers=True)
        if applied < len(created_areas):
            self.show_banner(
                "full-page-partial", "Sebagian area gagal",
                f"{applied} dari {len(created_areas)} balon berhasil diterapkan ke canvas.",
                kind="warning"
            )
        self.statusBar().showMessage(f"Berhasil menerjemahkan {applied} balon teks di halaman ini.", 4000)
        self.show_toast("Page translated", f"Berhasil menerjemahkan {applied} balon teks di halaman ini.", kind="success")

    def on_full_page_translation_error(self, err_msg):
        self.auto_translate_page_btn.setText(ActionText.FULL_PAGE_TRANSLATE)
        self.auto_translate_page_btn.setIcon(app_icon("rocket", theme.COLORS['bg'], size=15))
        self.auto_translate_page_btn.setEnabled(True)
        worker = getattr(self, '_full_page_worker', None)
        if worker is not None:
            worker.wait(3000)  # pastikan thread benar-benar berhenti sebelum referensi dilepas
        self._full_page_worker = None
        self._close_full_page_progress_dialog()
        self.statusBar().showMessage("Penerjemahan halaman gagal.", 3000)
        self.show_banner("full-page-translation-error", "Penerjemahan halaman gagal", str(err_msg), kind="error")

    # ── Batch Full-Page Translation ────────────────────────────────────

    _is_typeset_output_file = staticmethod(is_typeset_output_file)

    def _has_typeset_pair(self, path) -> bool:
        """True bila halaman asli (mis. 01.jpg) sudah punya hasil *_typeset di disk atau di daftar file."""
        if not path or self._is_typeset_output_file(path):
            return False
        if hasattr(self, 'check_if_saved') and self.check_if_saved(path):
            return True
        path_part, _ = os.path.splitext(str(path))
        for ext in ('.png', '.jpg', '.jpeg', '.webp', '.bmp', '.PNG', '.JPG', '.JPEG', '.WEBP'):
            if os.path.exists(f"{path_part}_typeset{ext}"):
                return True
        norm_dir = os.path.normcase(os.path.abspath(os.path.dirname(str(path)))) if os.path.dirname(str(path)) else ''
        stem_lower = os.path.splitext(os.path.basename(str(path)))[0].lower()
        target_prefix = f"{stem_lower}_typeset"
        for other in getattr(self, 'image_files', []) or []:
            other_dir = os.path.normcase(os.path.abspath(os.path.dirname(str(other)))) if os.path.dirname(str(other)) else ''
            if norm_dir and other_dir and norm_dir != other_dir:
                continue
            other_stem = os.path.splitext(os.path.basename(str(other)))[0].lower()
            if other_stem == target_prefix or other_stem.startswith(f"{target_prefix}."):
                return True
        return False

    def _is_page_already_typeset(self, path) -> bool:
        """True bila file adalah *_typeset, punya pasangan *_typeset, atau sudah punya area typeset."""
        if not path:
            return True
        if self._is_typeset_output_file(path):
            return True
        if self._has_typeset_pair(path):
            return True
        key = self.get_current_data_key(path)
        record = self.all_typeset_data.get(key)
        if isinstance(record, dict) and record.get('areas'):
            return True
        return False

    def _on_full_scope_changed(self, _idx):
        scope = self.full_scope_combo.currentData()
        self.full_pick_pages_btn.setVisible(scope == 'selected')

    def _update_full_pick_pages_btn(self):
        valid = {p for p in self.image_files if not self._is_page_already_typeset(p)}
        count = sum(1 for p in self._full_selected_pages if p in valid)
        self.full_pick_pages_btn.setText(FullPageBatchText.PICK_PAGES_BTN.format(count=count))

    def _open_full_page_picker(self):
        """Dialog centang halaman. Return list path terpilih, None bila dibatalkan."""
        valid = set(self.image_files)
        if not valid:
            self.show_banner(
                "full-batch-no-files", "Tidak ada halaman",
                "Buka folder atau proyek manga terlebih dahulu.", kind="warning"
            )
            return None

        if self.current_image_path:
            active_key = self.get_current_data_key()
            self._update_typeset_record(active_key, areas=list(self.typeset_areas), redo=list(self.redo_stack))

        dlg = QDialog(self)
        dlg.setWindowTitle(FullPageBatchText.PICK_TITLE)
        dlg.setModal(True)
        dlg.resize(440, 520)
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(16, 14, 16, 12)
        lay.setSpacing(10)

        hint = QLabel(FullPageBatchText.PICK_HINT)
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#4a5c78; font-size:8.5pt; font-style:italic;")
        lay.addWidget(hint)

        lst = QListWidget()
        prev_picked = set(self._full_selected_pages)
        for path in self.image_files:
            # Sembunyikan file output *_typeset (mis. 01_typeset.png) dari daftar pilih
            if self._is_typeset_output_file(path):
                continue
            already_done = self._is_page_already_typeset(path)
            item = QListWidgetItem(os.path.basename(path))
            item.setData(Qt.UserRole, path)
            item.setData(Qt.UserRole + 1, already_done)
            item.setCheckState(
                Qt.Checked if (path in prev_picked and not already_done) else Qt.Unchecked
            )
            if already_done:
                suffix = "(sudah _typeset)" if self._has_typeset_pair(path) else "(sudah typeset)"
                item.setText(f"{os.path.basename(path)}  {suffix}")
                item.setForeground(QColor("#4a5c78"))
            lst.addItem(item)
        lay.addWidget(lst)

        btn_row = QHBoxLayout()
        check_all = QPushButton(FullPageBatchText.PICK_CHECK_ALL)
        uncheck_all = QPushButton(FullPageBatchText.PICK_UNCHECK_ALL)
        check_all.clicked.connect(
            lambda: [
                lst.item(i).setCheckState(Qt.Checked)
                for i in range(lst.count())
                if not lst.item(i).data(Qt.UserRole + 1)
            ]
        )
        uncheck_all.clicked.connect(
            lambda: [lst.item(i).setCheckState(Qt.Unchecked) for i in range(lst.count())]
        )
        btn_row.addWidget(check_all)
        btn_row.addWidget(uncheck_all)
        btn_row.addStretch()
        lay.addLayout(btn_row)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        lay.addWidget(buttons)

        if dlg.exec_() != QDialog.Accepted:
            return None
        picked = [
            lst.item(i).data(Qt.UserRole)
            for i in range(lst.count())
            if lst.item(i).checkState() == Qt.Checked
        ]
        self._full_selected_pages = [p for p in picked if p in valid]
        self._update_full_pick_pages_btn()
        return self._full_selected_pages

    def _qc_prior_dialogue(self, path):
        """Snapshot prior project dialogue on the UI thread, including resumed runs."""
        pages = getattr(self, 'image_files', [])
        if path not in pages:
            return []
        pairs = []
        budget = 2500
        for previous in reversed(pages[:pages.index(path)]):
            record = self.all_typeset_data.get(self.get_current_data_key(path=previous)) or {}
            for area in reversed(record.get('areas') or []):
                source = getattr(area, 'original_text', '')
                text = getattr(area, 'text', '')
                if not source or not text or (getattr(area, 'review_notes', {}) or {}).get('auto_qc'):
                    continue
                if text.startswith('[TRANSLATION ERROR') or len(source) > 160 or len(text) > 240:
                    continue
                budget -= len(source) + len(text) + 10
                if budget < 0 or len(pairs) >= 40:
                    return pairs[::-1]
                pairs.append((source, text))
        return pairs[::-1]

    def _collect_full_page_settings(self):
        """Rakit settings pipeline full-page (dipakai mode tunggal & batch)."""
        settings = self.get_current_settings()

        def _canon_provider(name):
            return {'gemini': 'Gemini', 'openai': 'OpenAI', 'openrouter': 'OpenRouter'}.get(
                str(name).lower(), name
            )

        tr_combo = getattr(self, 'full_translator_combo', None)
        translator_choice = (tr_combo.currentData() if tr_combo is not None else None) or 'ai_translate'
        settings['full_translator'] = translator_choice

        # Model penerjemah (dipakai _translate_batch): default model AI Translate
        # dari tab AI Cfg; pilihan 'ai_ocr' memakai provider/model AI OCR langsung.
        if translator_choice == 'ai_ocr' and settings.get('ocr_engine') == 'AI_OCR' and settings.get('ocr_ai_provider'):
            provider = _canon_provider(settings.get('ocr_ai_provider', ''))
            model_name = settings.get('ocr_ai_model_id', '')
        else:
            provider, model_name = self.get_selected_model_name()
            if hasattr(self, 'ai_model_combo'):
                idx = self.ai_model_combo.currentIndex()
                if idx >= 0:
                    data = self.ai_model_combo.itemData(idx, Qt.UserRole)
                    if data:
                        provider, model_name = data

        settings['ai_model'] = (provider, model_name)

        # Model untuk panggilan AI Vision full-page: selalu pakai model AI OCR (VLM)
        # bila dikonfigurasi — model translate belum tentu bisa menerima gambar.
        if settings.get('ocr_ai_provider') and settings.get('ocr_ai_model_id'):
            settings['vision_model'] = (
                _canon_provider(settings.get('ocr_ai_provider')),
                settings.get('ocr_ai_model_id'),
            )
        else:
            settings['vision_model'] = (provider, model_name)
        settings['target_lang'] = self.translate_combo.currentText()
        # Pipeline Full selalu membersihkan teks (deteksi → OCR → inpaint → translate);
        # tidak bergantung pada checkbox cleanup global — itu milik flow default.
        settings['use_inpaint'] = True

        combo = getattr(self, 'full_mode_combo', None)
        use_ai_vision = bool(combo.currentData()) if combo is not None else False
        return settings, use_ai_vision

    def _start_full_page_batch(self, scope):
        """Jalankan full-page translation utk cakupan 'selected' / 'project'."""
        from src.ui.main_window import BatchFullPageWorker  # hindari circular import

        if not self.image_files:
            self.show_banner(
                "full-batch-no-files", "Tidak ada halaman",
                "Buka folder atau proyek manga terlebih dahulu.", kind="warning"
            )
            return
        worker = getattr(self, '_full_page_worker', None)
        if worker is not None and worker.isRunning():
            self.show_banner(
                "full-page-busy", "Sedang berjalan",
                "Penerjemahan halaman masih diproses. Tunggu hingga selesai.", kind="warning"
            )
            return
        batch = getattr(self, '_full_batch_worker', None)
        if batch is not None and batch.isRunning():
            self.show_banner(
                "full-batch-busy", "Sedang berjalan",
                FullPageBatchText.BATCH_BUSY, kind="warning"
            )
            return

        if self.current_image_path:
            active_key = self.get_current_data_key()
            self._update_typeset_record(active_key, areas=list(self.typeset_areas), redo=list(self.redo_stack))

        if scope == 'selected':
            candidates = [p for p in getattr(self, '_full_selected_pages', []) if p in set(self.image_files)]
            if not candidates:
                picked = self._open_full_page_picker()
                if not picked:
                    self.show_banner(
                        "full-batch-need-pick", "Pilih halaman",
                        FullPageBatchText.START_NEED_PICK, kind="warning"
                    )
                    return
                candidates = picked
        else:
            candidates = list(self.image_files)

        # Halaman yang sudah di-typeset, file *_typeset, maupun halaman asli yang sudah
        # punya pasangan *_typeset (mis. 01.jpg + 01_typeset.png) dianggap selesai → dilewati.
        targets = []
        for path in candidates:
            if self._is_page_already_typeset(path):
                continue
            targets.append(path)
        if not targets:
            self.show_toast("Batch full-page", FullPageBatchText.START_NO_TARGETS, kind="info")
            return

        settings, use_ai_vision = self._collect_full_page_settings()

        self._full_batch_worker = BatchFullPageWorker(self, targets, settings, use_ai_vision)
        self._full_qc_areas = []
        self._full_batch_worker.seed_dialogue(self._qc_prior_dialogue(targets[0]))
        dialog = FullPageBatchProgressDialog(self, total_pages=len(targets))
        self._full_batch_dialog = dialog

        batch_worker = self._full_batch_worker
        batch_worker.page_started.connect(
            lambda cur, tot, name: (
                dialog.set_page(cur, tot, name),
                dialog.set_step(FullPageBatchText.DIALOG_STEP_WAIT),
            )
        )
        batch_worker.page_step.connect(lambda _pct, msg: dialog.set_step(msg))
        batch_worker.page_finished.connect(self._on_batch_page_finished)
        batch_worker.stats_updated.connect(
            lambda done, skipped, failed: (
                dialog.set_stats(done, skipped, failed),
                dialog.set_done_pages(done),
            )
        )
        batch_worker.batch_finished.connect(self._on_full_batch_finished)
        dialog.cancel_requested.connect(batch_worker.cancel)
        # Cleanup referensi thread hanya setelah QThread benar-benar selesai.
        batch_worker.finished.connect(self._on_full_batch_thread_done)
        batch_worker.finished.connect(batch_worker.deleteLater)

        dialog.show()
        batch_worker.start()

    def _on_batch_page_finished(self, path, created_areas, cleaned_payload, pre_payload=None):
        """Terapkan hasil satu halaman batch ke record data (bukan canvas)."""
        if self._is_page_already_typeset(path):
            return  # sudah di-typeset / punya pasangan _typeset — jangan menimpa (penjaga race)
        key = self.get_current_data_key(path)
        page_cleaned = bool(cleaned_payload)
        new_areas = []
        for payload in created_areas:
            try:
                new_areas.append(self._build_full_page_area(payload, page_cleaned=page_cleaned))
                if hasattr(self, '_full_qc_areas'):
                    self._full_qc_areas.append((new_areas[-1], payload, page_cleaned))
            except Exception as e:
                print(f"Gagal membuat area typeset ({os.path.basename(path)}): {e}")
        update_kwargs = {'areas': new_areas, 'redo': []}
        if isinstance(cleaned_payload, dict):
            update_kwargs['cleaned_state'] = cleaned_payload
        elif isinstance(cleaned_payload, str) and cleaned_payload:
            update_kwargs['cleaned_image_png'] = cleaned_payload
        if isinstance(pre_payload, dict):
            update_kwargs['pre_inpaint_state'] = pre_payload
        elif isinstance(pre_payload, str) and pre_payload:
            update_kwargs['pre_inpaint_image_png'] = pre_payload
        self._update_typeset_record(key, **update_kwargs)
        if key == self.get_current_data_key():
            self.typeset_areas = list(new_areas)
            self.redo_stack = []

    def _finalize_batch_qc(self, terms):
        # Revisit only newly translated areas. Later pages may have established
        # the spelling that was still ambiguous on the first occurrence.
        pending, self._full_qc_areas = self._full_qc_areas, []
        for area, payload, cleaned in pending:
            revised, issues = terms.check(area.original_text, area.text, learn=False)
            if revised != area.text:
                refit = self._build_full_page_area(dict(payload, text=revised, short=None), cleaned)
                area.review_notes.setdefault('qc_draft', area.text)
                area.update_plain_text(refit.text)
                area.apply_point_size(refit.get_font().pointSizeF())
                area.review_notes.pop('auto_qc', None)
                issues.extend(refit.review_notes.get('auto_qc', []))
            if issues:
                notes = area.review_notes.setdefault('auto_qc', [])
                notes.extend(issue for issue in issues if issue not in notes)
        return sum(bool(area.review_notes.get('auto_qc')) for area, _, _ in pending)

    def _on_full_batch_finished(self, done, skipped, failed):
        flagged = 0
        if getattr(self, '_full_qc_areas', None):
            flagged = self._finalize_batch_qc(self._full_batch_worker._terms)
        dialog = getattr(self, '_full_batch_dialog', None)
        if dialog is not None:
            dialog.mark_finished()
            dialog.accept()
            self._full_batch_dialog = None
        # Muat ulang halaman aktif agar hasil batch (bila halaman ini ikut
        # diproses / sudah punya record baru) tampil di canvas.
        if self.current_image_path:
            self.load_image(self.current_image_path)
        summary = FullPageBatchText.TOAST_DONE_FMT.format(done=done, skipped=skipped, failed=failed)
        if flagged:
            summary += FullPageBatchText.QC_SUMMARY.format(count=flagged)
        self.show_toast("Batch full-page", summary, kind="warning" if failed or flagged else "success")

    def _on_full_batch_thread_done(self):
        # Dipanggil dari sinyal QThread.finished — thread sudah benar-benar
        # mati, aman melepas referensi.
        self._full_batch_worker = None


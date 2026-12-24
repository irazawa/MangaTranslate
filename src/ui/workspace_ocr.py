"""Compact model summary for the modern OCR tab."""

import re

from PyQt5.QtCore import QObject, Qt, QTimer
from PyQt5.QtWidgets import QFrame, QGridLayout, QLabel, QSizePolicy

from src.core.inpaint import engine_display_label
from src.ui import theme
from src.ui.texts import OCR_SUMMARY_LABELS


class ModernOcr(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        window.modern_ocr = self
        self.card = QFrame()
        self.card.setObjectName("ocrSummary")
        self.card.hide()
        layout = QGridLayout(self.card)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setHorizontalSpacing(12)
        layout.setVerticalSpacing(8)
        layout.setColumnStretch(1, 1)
        self.values = []
        for row, name in enumerate(OCR_SUMMARY_LABELS):
            caption = QLabel(name)
            caption.setObjectName("ocrCaption")
            value = QLabel()
            value.setTextFormat(Qt.PlainText)
            value.setWordWrap(True)
            value.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            layout.addWidget(caption, row, 0, Qt.AlignTop)
            layout.addWidget(value, row, 1)
            self.values.append(value)
        window.ocr_hero.parentWidget().layout().insertWidget(0, self.card)

        # Provider reloads can repopulate the translator while signals are blocked.
        model = window.ai_model_combo.model()
        self.reload_timer = QTimer(self)
        self.reload_timer.setSingleShot(True)
        self.reload_timer.timeout.connect(self.refresh)
        model.rowsInserted.connect(self._schedule)
        model.rowsRemoved.connect(self._schedule)
        for combo in (window.ocr_lang_combo, window.ai_model_combo, window.full_inpaint_engine_combo):
            combo.currentIndexChanged.connect(self._schedule)
        window.force_ai_ocr_checkbox.toggled.connect(self._schedule)

    def _schedule(self):
        self.reload_timer.start(0)

    def set_active(self, active):
        self.window.ocr_hero.setVisible(not active)
        self.window.ocr_engine_info_label.setVisible(not active)
        self.card.setVisible(active)
        if active:
            colors = theme.COLORS
            self.card.setStyleSheet(
                f"QFrame#ocrSummary {{ background: {colors['card']}; "
                f"border: 1px solid {colors['border']}; border-radius: 10px; }}"
                f"QLabel {{ background: transparent; border: none; color: {colors['text']}; "
                "font-size: 9pt; font-weight: 600; padding: 0; }"
                f"QLabel#ocrCaption {{ color: {colors['accent']}; font-weight: 700; }}"
            )
            self.refresh()

    def refresh(self):
        if self.card.isHidden():
            return
        window = self.window
        ocr = window.ocr_lang_combo.currentText()
        if window.force_ai_ocr_checkbox.isChecked() and not ocr.startswith("AI OCR ("):
            entries = window._get_ai_ocr_entries()
            if entries:
                ocr = entries[0]["display"]
        if ocr.startswith("AI OCR (") and ocr.endswith(")"):
            ocr = ocr[8:-1]
        inpaint = window.full_inpaint_engine_combo
        models = (
            ocr,
            ocr if window.full_translator_combo.currentData() == 'ai_ocr' else window.ai_model_combo.currentText(),
            engine_display_label(inpaint.currentData()) if inpaint.currentData() else inpaint.currentText(),
        )
        for label, name in zip(self.values, models):
            # Give Qt break opportunities even inside long, unspaced model IDs.
            wrapped = re.sub(r"([/_.:-]|[^\s/_.:-]{10})(?=[^\s/_.:-])", r"\1" + "\u200b", name or "—")
            label.setText(wrapped)
            label.setToolTip(name)

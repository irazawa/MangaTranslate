"""Modern chapter controls on top of the existing, index-stable file list."""

from PyQt5.QtCore import QObject, Qt, QTimer
from PyQt5.QtWidgets import (
    QButtonGroup, QHBoxLayout, QLabel, QProgressBar, QPushButton, QVBoxLayout, QWidget,
)

from src.ui import theme
from src.ui.texts import WorkspaceText


class ModernPages(QObject):
    ALL, QC, PENDING = range(3)
    TODO, DONE, ALERTS = range(3)

    def __init__(self, window):
        super().__init__(window)
        self.active = False
        self.pages = window.file_list_widget
        self.controls = QWidget(window.left_panel_widget)
        self.controls.hide()
        layout = QVBoxLayout(self.controls)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(6)
        layout.addWidget(self.progress)
        row = QHBoxLayout()
        row.setSpacing(4)
        layout.addLayout(row)
        self.filters = QButtonGroup(self)
        labels = (
            (WorkspaceText.PAGE_FILTER_ALL, ""),
            (WorkspaceText.PAGE_FILTER_QC, WorkspaceText.PAGE_QC_HINT),
            (WorkspaceText.PAGE_FILTER_PENDING, WorkspaceText.PAGE_PENDING_HINT),
        )
        for index, (label, hint) in enumerate(labels):
            button = QPushButton(label)
            button.setCheckable(True)
            button.setToolTip(hint)
            button.setCursor(Qt.PointingHandCursor)
            self.filters.addButton(button, index)
            row.addWidget(button)
        self.filters.button(self.ALL).setChecked(True)
        self.filters.buttonClicked.connect(self.refresh)
        self.review_row = QWidget()
        review_layout = QHBoxLayout(self.review_row)
        review_layout.setContentsMargins(0, 0, 0, 0)
        review_layout.setSpacing(4)
        self.review_filters = QButtonGroup(self)
        self.review_labels = (WorkspaceText.QC_TODO, WorkspaceText.QC_DONE, WorkspaceText.QC_ALERTS)
        for index, label in enumerate(self.review_labels):
            button = QPushButton(label)
            button.setCheckable(True)
            button.setCursor(Qt.PointingHandCursor)
            self.review_filters.addButton(button, index)
            review_layout.addWidget(button)
        self.review_filters.button(self.TODO).setChecked(True)
        self.review_filters.buttonClicked.connect(self.refresh)
        layout.addWidget(self.review_row)
        self.empty = QLabel(WorkspaceText.PAGE_NO_MATCH)
        self.empty.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.empty)
        panel = window.left_panel_layout
        panel.insertWidget(panel.indexOf(self.pages), self.controls)

        # One refresh per batch of status, icon and tooltip changes.
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.refresh)
        model = self.pages.model()
        model.dataChanged.connect(self._schedule)
        model.rowsInserted.connect(self._schedule)
        model.rowsRemoved.connect(self._schedule)
        model.modelReset.connect(self._reset)
        self.pages.currentItemChanged.connect(self._reveal_current)

    def _schedule(self):
        if self.active and not self.timer.isActive():
            self.timer.start(0)

    def _reset(self):
        self.filters.button(self.ALL).setChecked(True)
        self.review_filters.button(self.TODO).setChecked(True)
        self._schedule()

    def _reveal_current(self, item):
        # Previous/Next and proofreader jumps can target a filtered-out page.
        if self.active and item is not None and item.isHidden():
            reviewed, total = item.data(Qt.UserRole + 2) or (0, 0)
            if self.filters.checkedId() == self.QC and total:
                self.review_filters.button(self.DONE if reviewed == total else self.TODO).setChecked(True)
            else:
                self.filters.button(self.ALL).setChecked(True)
            self.refresh()
            self.pages.scrollToItem(item)

    def set_active(self, active):
        if active:
            if not self.active:
                self._classic_style = self.pages.styleSheet()
            self.pages.setStyleSheet(theme.list_widget_qss())
            self.controls.setStyleSheet("""
                QProgressBar { background: %(border)s; border: none; border-radius: 3px; }
                QProgressBar::chunk { background: %(accent)s; border-radius: 3px; }
                QPushButton { background: %(card)s; color: %(text)s; border-radius: 6px;
                    border: 1px solid %(border)s; padding: 4px; min-height: 18px; min-width: 0; }
                QPushButton:hover { border-color: %(accent_hover)s; }
                QPushButton:checked { background: %(card_alt)s; color: %(accent)s;
                    border-color: %(accent)s; font-weight: 600; }
            """ % theme.COLORS)
            self.active = True
            self.refresh()
        elif self.active:
            self.timer.stop()
            self._reset()
            self.refresh()
            self.active = False
            self.pages.setStyleSheet(self._classic_style)
        self.controls.setVisible(active)

    def refresh(self):
        self.timer.stop()
        selected = self.filters.checkedId()
        self.review_row.setVisible(selected == self.QC)
        review_filter = self.review_filters.checkedId()
        counts = [0, 0, 0]
        total = self.pages.count()
        typeset = visible = 0
        for row in range(total):
            item = self.pages.item(row)
            status, qc = item.data(Qt.UserRole + 1) or ("untranslated", False)
            ready = status in ("typeset", "saved")
            typeset += ready
            reviewed, bubbles = item.data(Qt.UserRole + 2) or (0, 0)
            states = (reviewed < bubbles, bool(bubbles and reviewed == bubbles), qc)
            for i, state in enumerate(states):
                counts[i] += int(state)
            show = selected == self.ALL or (states[review_filter] if selected == self.QC else not ready)
            if item.isHidden() == show:
                item.setHidden(not show)
            visible += show
        for i, label in enumerate(self.review_labels):
            self.review_filters.button(i).setText(f'{label} {counts[i]}')
        if selected == self.QC:
            self.progress.setRange(0, max(1, counts[self.TODO] + counts[self.DONE]))
            self.progress.setValue(counts[self.DONE])
        else:
            self.progress.setRange(0, max(1, total))
            self.progress.setValue(typeset)
        self.empty.setVisible(total > 0 and not visible)

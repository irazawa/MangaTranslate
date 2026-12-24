"""Permanent project save feedback shared by both workspace layouts."""
import os
from datetime import datetime

from PyQt5.QtCore import QTimer, pyqtSignal
from PyQt5.QtWidgets import QAbstractButton, QComboBox, QLabel, QAbstractSpinBox

from src.ui import theme
from src.ui.texts import ProjectStatusText as Text


class ProjectStatus(QLabel):
    schedule = pyqtSignal()

    def __init__(self, window):
        super().__init__(window)
        self.window_ref = window
        self.timer = QTimer(self, singleShot=True, interval=300)
        self.timer.timeout.connect(self.refresh)
        self.schedule.connect(self.timer.start)
        self.reset()
        # Project settings can change without repainting a bubble.
        for control in window.findChildren((QAbstractButton, QComboBox, QAbstractSpinBox)):
            if isinstance(control, QAbstractButton):
                control.toggled.connect(self.schedule)
            elif isinstance(control, QComboBox):
                control.currentTextChanged.connect(self.schedule)
            else:
                control.editingFinished.connect(self.schedule)

    def reset(self, loaded=False):
        self.state = None
        self.timer.stop()
        self.pending = None
        self.baseline = None
        self.last_saved = None
        if loaded:
            self.baseline = self._live(copy_metadata=True)
            self._read_time()
            self._show(Text.CURRENT, "success")
        else:
            self.refresh()

    def _read_time(self):
        try:
            stamp = os.path.getmtime(self.window_ref.current_project_path)
            self.last_saved = datetime.fromtimestamp(stamp).strftime("%d %b %Y %H:%M:%S")
        except OSError:
            self.last_saved = None

    @staticmethod
    def _content(snapshot):
        # Page navigation alone does not change the chapter's work.
        return {k: v for k, v in snapshot.items() if k not in ("current_image_path", "current_pdf_page")}

    def _live(self, copy_metadata=False):
        return self._content(self.window_ref._build_project_snapshot(
            preview=True, copy_metadata=copy_metadata))

    def saving(self, snapshot):
        self.pending = self._content(snapshot)
        self._show(Text.SAVING, "accent")

    def finished(self, success):
        if self.pending is None:  # The user already opened another project.
            return False
        if success:
            self.baseline = self.pending
            self.pending = None
            self._read_time()
            self.refresh()
        else:
            self.failed()
        return True

    def failed(self):
        self.pending = None
        self._show(Text.FAILED, "danger")

    def refresh(self):
        if self.pending is not None or self.state == Text.FAILED:
            return
        if not self.window_ref.project_dir:
            self._show(Text.EMPTY, "muted")
        elif self.baseline is None:
            self._show(Text.NEVER, "warning")
        else:
            try:
                current = self._live() == self.baseline
            except Exception as exc:
                print(f"[Project status] {exc}")
                current = False
            if current:
                self._show(Text.CURRENT, "success")
            else:
                self._show(Text.DIRTY, "warning")

    def _show(self, state, color):
        self.state = state
        label = Text.LABEL.format(state=state)
        if self.last_saved:
            label += Text.TIME.format(time=self.last_saved)
        self.setText(label)
        self.setStyleSheet(f"color: {theme.COLORS[color]}; padding: 0 8px;")
        path = self.window_ref.current_project_path
        self.setToolTip(Text.TIP.format(path=path) if path else "")

"""Configure local acceleration without loading model runtimes on startup."""

from PyQt5.QtCore import QObject, QRunnable, QThreadPool, Qt, pyqtSignal, pyqtSlot
from PyQt5.QtWidgets import (
    QCheckBox, QComboBox, QGroupBox, QHBoxLayout, QLabel, QPushButton,
    QSpinBox, QVBoxLayout, QWidget,
)

from src.core.config import PERFORMANCE_DEFAULTS
from src.ui.texts import PerformanceText as Text


class _ReportSignals(QObject):
    ready = pyqtSignal(str)


class _HardwareCheck(QRunnable):
    def __init__(self, benchmark):
        super().__init__()
        self.benchmark = benchmark
        self.signals = _ReportSignals()

    def run(self):
        try:
            from src.core.acceleration import hardware_report, benchmark_layout

            report = benchmark_layout() if self.benchmark else hardware_report()
        except Exception as exc:
            report = Text.FAILED.format(error=exc)
        self.signals.ready.emit(report)


class PerformancePanel(QGroupBox):
    def __init__(self, settings, option_row):
        super().__init__()
        self.setObjectName("settings-card")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 8, 0, 8)
        layout.setSpacing(4)

        def choices(key, items):
            combo = QComboBox()
            for label, value in items:
                combo.addItem(label, value)
            index = combo.findData(settings.get(key))
            combo.setCurrentIndex(index if index >= 0 else combo.findData(PERFORMANCE_DEFAULTS[key]))
            return combo

        def spin(key, low, high):
            box = QSpinBox()
            box.setRange(low, high)
            value = settings.get(key)
            box.setValue(value if type(value) is int and low <= value <= high else PERFORMANCE_DEFAULTS[key])
            return box

        self.device = choices("compute_device", Text.DEVICES)
        layout.addWidget(option_row(Text.DEVICE, Text.DEVICE_HINT, self.device))
        self.tasks = QWidget()
        checks = QHBoxLayout(self.tasks)
        checks.setContentsMargins(0, 0, 0, 0)
        self.gpu = {}
        for label, key in Text.TASKS:
            check = QCheckBox(label)
            check.setChecked(bool(settings.get(key, PERFORMANCE_DEFAULTS[key])))
            self.gpu[key] = check
            checks.addWidget(check)
        layout.addWidget(option_row(Text.GPU, Text.GPU_HINT, self.tasks))
        self.vram = spin("vram_limit_percent", 25, 95)
        self.vram.setSuffix(" %")
        layout.addWidget(option_row(Text.VRAM, Text.VRAM_HINT, self.vram))
        self.mode = choices("performance_mode", Text.MODES)
        layout.addWidget(option_row(Text.MODE, Text.MODE_HINT, self.mode))
        self.workers = spin("cpu_workers", 0, 8)
        self.workers.setSpecialValueText(Text.AUTO)
        layout.addWidget(option_row(Text.WORKERS, Text.WORKERS_HINT, self.workers))
        self.device.currentIndexChanged.connect(self._sync_controls)
        self.mode.currentIndexChanged.connect(self._sync_controls)
        self._sync_controls()

        self.test_button = QPushButton(Text.TEST)
        self.test_button.clicked.connect(lambda: self._test_hardware(False))
        self.bench_button = QPushButton(Text.BENCHMARK)
        self.bench_button.setToolTip(Text.BENCHMARK_HINT)
        self.bench_button.clicked.connect(lambda: self._test_hardware(True))
        self.report = QLabel(Text.TEST_HINT)
        self.report.setObjectName("settings-option-desc")
        self.report.setTextFormat(Qt.PlainText)
        self.report.setWordWrap(True)
        self.report.setTextInteractionFlags(Qt.TextSelectableByMouse)
        footer = QHBoxLayout()
        footer.setContentsMargins(16, 12, 16, 12)
        footer.addWidget(self.report, 1)
        footer.addWidget(self.test_button)
        footer.addWidget(self.bench_button)
        layout.addLayout(footer)

    def _sync_controls(self):
        gpu = self.device.currentData() != "cpu"
        self.tasks.setEnabled(gpu)
        self.vram.setEnabled(self.device.currentData() in ("auto", "cuda"))
        self.workers.setEnabled(self.mode.currentData() == "custom")

    def _test_hardware(self, benchmark):
        self.bench_button.setEnabled(False)
        self.test_button.setEnabled(False)
        self.report.setText(Text.CHECKING)
        job = _HardwareCheck(benchmark)
        job.signals.ready.connect(self._show_report, Qt.QueuedConnection)
        QThreadPool.globalInstance().start(job)

    @pyqtSlot(str)
    def _show_report(self, report):
        self.report.setText(report)
        self.test_button.setEnabled(True)
        self.bench_button.setEnabled(True)

    def export_settings(self):
        return {
            "compute_device": self.device.currentData(),
            "performance_mode": self.mode.currentData(),
            "cpu_workers": self.workers.value(),
            "vram_limit_percent": self.vram.value(),
            **{key: check.isChecked() for key, check in self.gpu.items()},
        }

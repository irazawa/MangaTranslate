import os
import threading

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("HF_HUB_OFFLINE", "1")

# Follow main.py's Windows DLL load order.
try:
    import torch  # noqa: F401
except (ImportError, OSError):
    pass

from PyQt5.QtCore import QThreadPool
from PyQt5.QtWidgets import QApplication, QWidget

from src.core import acceleration, config
from src.ui import dialogs
from src.ui.settings_workspace import APP_SETTINGS_KEYS


@pytest.fixture
def dialog(monkeypatch):
    app = QApplication.instance() or QApplication([])
    parent = QWidget()
    monkeypatch.setattr(dialogs, "SETTINGS", config.default_settings())
    window = dialogs.SettingsCenterDialog(parent, initial_tab="performance")
    yield window
    window.close()
    app.processEvents()


def test_performance_roundtrip(dialog, monkeypatch, tmp_path):
    path = str(tmp_path / "settings.json")
    monkeypatch.setattr(dialogs, "save_settings", lambda cfg: config.save_settings(cfg, path))
    assert "performance" in APP_SETTINGS_KEYS
    panel = dialog.performance_panel
    assert panel.export_settings() == config.PERFORMANCE_DEFAULTS
    assert not panel.workers.isEnabled()
    panel.device.setCurrentIndex(panel.device.findData("cpu"))
    assert not panel.tasks.isEnabled() and not panel.vram.isEnabled()
    panel.vram.setValue(60)
    panel.device.setCurrentIndex(panel.device.findData("directml"))
    assert not panel.vram.isEnabled()
    panel.mode.setCurrentIndex(panel.mode.findData("custom"))
    assert panel.workers.isEnabled() and panel.tasks.isEnabled()
    panel.workers.setValue(6)
    panel.gpu["gpu_ocr"].click()
    assert dialog._commit_settings()
    saved = config.load_or_create_settings(path)["performance"]
    assert saved == {
        **config.PERFORMANCE_DEFAULTS, "compute_device": "directml", "performance_mode": "custom",
        "gpu_ocr": False, "cpu_workers": 6, "vram_limit_percent": 60,
    }
    monkeypatch.setattr(dialogs, "SETTINGS", {"performance": saved})
    reopened = dialogs.SettingsCenterDialog(dialog.main_window, initial_tab="performance")
    assert reopened.performance_panel.export_settings() == saved


def test_hardware_report_runs_off_thread(dialog, monkeypatch):
    threads = []

    def probe():
        threads.append(threading.get_ident())
        return "Available: CPU"

    monkeypatch.setattr(acceleration, "hardware_report", probe)
    panel = dialog.performance_panel
    panel.test_button.click()
    assert not panel.test_button.isEnabled()
    assert QThreadPool.globalInstance().waitForDone(5000)
    QApplication.processEvents()
    assert len(threads) == 1 and threads[0] != threading.get_ident()
    assert panel.test_button.isEnabled()
    assert panel.report.text() == "Available: CPU"


def test_benchmark_report(dialog, monkeypatch):
    monkeypatch.setattr(acceleration, "benchmark_layout", lambda: "RF-DETR · CPU · 500 ms")
    panel = dialog.performance_panel
    panel.bench_button.click()
    assert not panel.test_button.isEnabled()
    assert QThreadPool.globalInstance().waitForDone(5000)
    QApplication.processEvents()
    assert panel.bench_button.isEnabled()
    assert "500 ms" in panel.report.text()

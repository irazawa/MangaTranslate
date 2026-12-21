# Manga OCR & Typeset Tool v14.9.9.19
import os
import sys
import traceback
import warnings

root_dir = os.path.dirname(os.path.abspath(__file__))

# Sedini mungkin: di bawah pythonw.exe sys.stdout adalah None, jadi tanpa ini
# semua print() dan traceback hilang tanpa jejak.
from src.core.logging_setup import setup as _setup_logging
_setup_logging()

warnings.filterwarnings("ignore")

# CRITICAL: Preload Windows System32 VC++ 2015-2022 runtime BEFORE importing torch/PyQt5/cv2.
# PyInstaller's _MEI* bundle and PyQt5/Qt5/bin ship older MSVCP140.dll (14.26), which shadows
# System32's newer runtime and triggers [WinError 1114] in PyTorch 2.12 c10.dll.
def _preload_system_vc_runtime():
    if os.name != "nt":
        return
    parts = os.environ.get("PATH", "").split(os.pathsep)
    cleaned = [p for p in parts if "_mei" not in p.lower()]
    if len(cleaned) != len(parts):
        os.environ["PATH"] = os.pathsep.join(cleaned)
    try:
        import ctypes
        sys32 = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
        for dll in ("vcruntime140.dll", "vcruntime140_1.dll", "msvcp140.dll", "msvcp140_1.dll"):
            dll_path = os.path.join(sys32, dll)
            if os.path.isfile(dll_path):
                ctypes.WinDLL(dll_path)
    except OSError as exc:
        import logging
        logging.getLogger("mangatranslate").warning("Failed to preload System32 VC++ runtime: %s", exc)


_preload_system_vc_runtime()

# CRITICAL: Import torch BEFORE cv2/PyQt5/anything else that loads DLLs.
# On Windows, OpenCV's DLLs conflict with PyTorch's c10.dll if cv2 is loaded
# first, causing [WinError 1114] during torch initialisation.
# Loading torch here pins its DLLs into the process before any other library
# can interfere.
try:
    import torch  # noqa: F401  — side-effect import to pre-load DLLs
except Exception as _torch_exc:
    import logging
    logging.getLogger("mangatranslate").warning("PyTorch preload failed: %s", _torch_exc)

from PyQt5.QtGui import QIcon, QPalette
from PyQt5.QtWidgets import QApplication, QMessageBox

from src.core.app_info import APP_VERSION
from src.ui.theme import apply_appearance_from_settings_file
from src.ui.startup_splash import StartupSplash
from src.ui.texts import StartupText


def show_main_window(window, app):
    screen_fn = getattr(window, "screen", None)
    screen = screen_fn() if callable(screen_fn) else None
    if screen is None:
        screen = app.primaryScreen()

    if screen is None:
        window.resize(1280, 760)
        window.show()
        return

    available = screen.availableGeometry()
    max_width = max(640, available.width() - 24)
    max_height = max(480, available.height() - 24)
    width = min(max(1000, int(available.width() * 0.92)), max_width)
    height = min(max(650, int(available.height() * 0.90)), max_height)
    x = available.left() + max(0, (available.width() - width) // 2)
    y = available.top() + max(0, (available.height() - height) // 2)

    window.setGeometry(x, y, width, height)
    window.show()


def configure_windows_app_id():
    if os.name != 'nt':
        return
    try:
        import ctypes
        app_version_id = APP_VERSION.replace('.', '_')
        myappid = f'irazawa.mangatranslate.app.v{app_version_id}'
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(myappid)
    except Exception:
        pass


def main():
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)  # Mencegah aplikasi keluar premature saat dialog peringatan ditutup

    configure_windows_app_id()
    try:
        system_dark = app.palette().color(QPalette.Window).lightness() < 128
    except Exception:
        system_dark = True
    apply_appearance_from_settings_file(root_dir, system_dark=system_dark)

    # Set icon untuk aplikasi global
    icon_path = os.path.join(root_dir, "src", "icon.png")
    if os.path.exists(icon_path):
        app.setWindowIcon(QIcon(icon_path))

    splash = StartupSplash(icon_path if os.path.exists(icon_path) else None)
    splash.show_centered()

    try:
        import fitz
    except ImportError:
        splash.close()
        QMessageBox.critical(None, "Dependency Missing", "PyMuPDF not installed. 'pip install PyMuPDF'.")
        return 1

    try:
        splash.set_status(StartupText.STATUS_IMPORTING_APP)
        from src.ui.main_window import MangaOCRApp
    except Exception as e:
        splash.close()
        traceback.print_exc()
        QMessageBox.critical(None, "Startup Error", f"Could not load application modules.\n\n{e}")
        return 1

    # Suppress initial warning dialogs for engines and API keys
    pass

    try:
        from src.core.rust_bridge import get_rust_backend_status
        print("Rust extension", get_rust_backend_status())
        window = MangaOCRApp(startup_status_callback=splash.set_status)
        if os.path.exists(icon_path):
            window.setWindowIcon(QIcon(icon_path))
        show_main_window(window, app)
        splash.finish(window)
        app.setQuitOnLastWindowClosed(True)  # Kembalikan perilaku standar agar aplikasi keluar normal saat window utama ditutup
        return app.exec_()
    except Exception as e:
        splash.close()
        traceback.print_exc()
        QMessageBox.critical(None, "Startup Error", f"Could not start application.\n\n{e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())

"""Device policy shared by local models. Remote OCR and translation never enter this queue."""
import logging
import os
from functools import lru_cache
from threading import RLock

_lock = RLock()
_log = logging.getLogger(__name__)


def gpu_slot():
    # DirectML forbids concurrent Run calls on a session. Reentrant for nested loaders.
    return _lock


def _settings():
    from src.core.config import SETTINGS
    return SETTINGS.get("performance", {})


def report_fallback(feature, exception):
    _log.warning("%s GPU unavailable, falling back to CPU: %s", feature, exception)


def _cuda():
    try:
        import torch
        return torch.cuda.is_available()
    except Exception:
        return False


@lru_cache(maxsize=1)
def _dml_adapter():
    try:
        import onnxruntime as ort
        if "DmlExecutionProvider" not in ort.get_available_providers():
            return None
        adapters = [dict(ep.device.metadata) for ep in ort.get_ep_devices()
                    if ep.ep_name == "DmlExecutionProvider"]
        if adapters:
            return min(adapters, key=lambda a: int(a.get("DxgiHighPerformanceIndex", 999)))
    except Exception as exc:
        _log.debug("DirectML enumeration: %s", exc)
    return None


def _limit():
    try:
        return min(95, max(25, int(_settings().get("vram_limit_percent", 75))))
    except (ValueError, TypeError):
        return 75


def resolve_device(feature):
    cfg = _settings()
    mode = cfg.get("compute_device", "auto")
    if mode == "cpu" or not cfg.get("gpu_" + feature, True):
        return "cpu"
    if mode in ("auto", "cuda") and _cuda():
        import torch
        try:
            free, total = torch.cuda.mem_get_info()
            if total - free - torch.cuda.memory_reserved() + torch.cuda.memory_allocated() > total * _limit() / 100:
                return "cpu"
        except (RuntimeError, AttributeError):
            return "cpu"
        return "cuda"
    if feature in ("detection", "inpaint") and mode == "directml" and _dml_adapter() is not None:
        return "directml"
    return "cpu"


def current_export(source):
    if not source:
        return False
    try:
        return os.path.getmtime(os.path.splitext(source)[0] + ".onnx") >= os.path.getmtime(source)
    except OSError:
        return False


def directml_session(path):
    import onnxruntime as ort
    adapter = _dml_adapter()
    if adapter is None:
        raise RuntimeError("DirectML adapter unavailable")
    options = ort.SessionOptions()
    options.enable_mem_pattern = False
    options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    providers = [("DmlExecutionProvider", {"device_id": int(adapter["DxgiAdapterNumber"])}),
                 "CPUExecutionProvider"]
    with gpu_slot():
        session = ort.InferenceSession(os.fspath(path), sess_options=options, providers=providers)
        if session.get_providers()[0] != "DmlExecutionProvider":
            raise RuntimeError("DirectML session creation failed")
        session.disable_fallback()
        return session


def hardware_report():
    lines = []
    if _cuda():
        import torch
        lines.append("CUDA · " + torch.cuda.get_device_name())
    adapter = _dml_adapter()
    if adapter:
        lines.append("DirectML · {} · {}".format(adapter.get("Description"), adapter.get("DxgiVideoMemory")))
    if not lines:
        lines.append("CPU")
    from src.core.rfdetr_detector import MODEL_WEIGHTS
    from src.core.inpaint import resolve_engine_model_paths
    engines = []
    manga = resolve_engine_model_paths("manga_inpaintor")
    for key, name, source in (("detection", "RF-DETR", MODEL_WEIGHTS),
                              ("inpaint", "LaMa Large", resolve_engine_model_paths("lama_large").get("lama_large_512px.ckpt")),
                              ("inpaint", "AOT", resolve_engine_model_paths("aot").get("aot_inpainting.ckpt")),
                              ("inpaint", "MI-GAN", resolve_engine_model_paths("migan").get("migan_traced.pt")),
                              ("inpaint", "Manga Inpaintor", manga.get("manga_inpaintor.jit")),
                              ("ocr", "Manga-OCR", None)):
        device = resolve_device(key).upper()
        if device == "DIRECTML" and (not current_export(source) or
                                     (name == "Manga Inpaintor" and not current_export(manga.get("erika.jit")))):
            device = "CPU (ONNX missing or outdated)"
        engines.append(f"{name} {device}")
    lines.append("  |  ".join(engines))
    return "\n".join(lines)


class MangaReader:
    """Load lazily on a device change and recover once if CUDA fails."""

    def __init__(self, factory):
        self._factory = factory
        self._reader = None
        self._lock = RLock()
        self._cuda_failed = False
        self._device = None
        self._invoke(None)

    def __call__(self, image):
        return self._invoke(image)

    def _invoke(self, image):
        with self._lock:
            if not self._cuda_failed and resolve_device("ocr") == "cuda":
                try:
                    with gpu_slot():
                        return self._read("cuda", image)
                except (RuntimeError, MemoryError, OSError) as exc:
                    report_fallback("ocr", exc)
                    self._cuda_failed = True
            return self._read("cpu", image)

    def _read(self, device, image):
        if self._device != device:
            self._reader = None
            self._device = None
            self._reader = self._factory(force_cpu=device == "cpu")
            self._device = device
        if image is not None:
            return self._reader(image)


def predict_yolo(model, image, allow_gpu):
    if allow_gpu and resolve_device("detection") == "cuda":
        try:
            with gpu_slot():
                return model(image, verbose=False, device="cuda")
        except (RuntimeError, ValueError, MemoryError, OSError) as exc:
            report_fallback("yolo", exc)
    return model(image, verbose=False, device="cpu")

def benchmark_layout():
    """Time a synthetic page using saved preferences, without OCR, translation or downloads."""
    from time import perf_counter
    from statistics import median
    import numpy as np
    from src.core.rfdetr_detector import is_model_available, detect_layout_regions
    if not is_model_available():
        raise FileNotFoundError("RF-DETR")
    image = np.full((1200, 836, 3), 255, dtype=np.uint8)
    image[100:800:32, 200:450] = 0
    devices, samples = [], []
    for index in range(4):
        start = perf_counter()
        detect_layout_regions(image, on_device=devices.append)
        if index:
            samples.append((perf_counter() - start) * 1000)
    return "RF-DETR · {} · {:.0f} ms".format("/".join(sorted(set(devices))).upper(), median(samples))

"""Deteksi layout halaman manga berbasis RF-DETR Seg 2XL (koharu).

Model lokal di `src/models/mayocreamkoharu-layout-rfdetr-seg-2xl-1152`
(checkpoint mayocream/koharu-layout-rfdetr-seg-2xl-1152, format rfdetr==1.7.0:
model.safetensors + inference_config.json).

Kelas deteksi: 0=text, 1=onomatopoeia, 2=bubble, 3=panel — semuanya
dikembalikan oleh `detect_layout_regions`; pemanggil memilih kelas yang
dipakai. Pipeline full-page memakai instance kelas "text" sebagai region
OCR apa adanya (satu instance = satu area terjemahan, tanpa penggabungan
antar instance); onomatopoeia/SFX dikecualikan agar konsisten dengan prompt
AI Vision full-page yang juga mengabaikan SFX, termasuk teks dobel-kelas
yang juga terdeteksi sebagai onomatopoeia.
"""

import os
import threading
import warnings

import cv2
from PIL import Image

from src.core import acceleration
from src.core.config import ROOT_DIR

MODEL_DIR_NAME = "mayocreamkoharu-layout-rfdetr-seg-2xl-1152"
MODEL_WEIGHTS = os.path.join(ROOT_DIR, "src", "models", MODEL_DIR_NAME, "model.safetensors")
MODEL_ONNX = os.path.splitext(MODEL_WEIGHTS)[0] + ".onnx"
MODEL_RESOLUTION = 1152
CLASS_NAMES = ["text", "onomatopoeia", "bubble", "panel"]
# Threshold rekomendasi dari inference_config.json checkpoint.
CLASS_THRESHOLDS = {"text": 0.25, "onomatopoeia": 0.20, "bubble": 0.50, "panel": 0.50}
# Predict memakai ambang serendah threshold kelas mana pun, lalu disaring
# ulang per kelas (pola dari model card checkpoint ini).
PREDICT_THRESHOLD = 0.20

_lock = threading.Lock()
_infer_lock = threading.Lock()
_model = None
_model_device = None
_dml_forward = None


def is_model_available():
    return os.path.exists(MODEL_WEIGHTS)


def _directml_predictor():
    import torch

    if not os.path.isfile(MODEL_ONNX) or os.path.getmtime(MODEL_ONNX) < os.path.getmtime(MODEL_WEIGHTS):
        raise FileNotFoundError("Run python -m rust_core.export_rfdetr to refresh " + MODEL_ONNX)
    session = acceleration.directml_session(MODEL_ONNX)

    def forward(batch):
        boxes, logits = session.run(["boxes", "logits"], {"images": batch.numpy()})
        return torch.from_numpy(boxes), torch.from_numpy(logits)

    return forward


def _get_model(device="cpu"):
    """Load model sekali secara lazy; aman dipanggil dari worker thread."""
    global _model, _model_device
    with _lock:
        # DirectML only replaces the forward pass. Keep RF-DETR transforms and postprocess on CPU.
        torch_device = "cuda" if device == "cuda" else "cpu"
        if _model is None or _model_device != torch_device:
            _model = None
            if not is_model_available():
                raise FileNotFoundError(f"Model RF-DETR tidak ditemukan: {MODEL_WEIGHTS}")
            import torch
            from rfdetr import RFDETRSeg2XLarge
            from rfdetr.config import PretrainWeightsCompatibilityWarning
            from safetensors.torch import load_file

            if torch_device == "cpu":
                try:
                    torch.set_num_threads(max(4, os.cpu_count() or 4))
                except Exception:
                    pass

            with warnings.catch_warnings():
                warnings.simplefilter("ignore", PretrainWeightsCompatibilityWarning)
                model = RFDETRSeg2XLarge(
                    device=torch_device,
                    pretrain_weights=None,
                    resolution=MODEL_RESOLUTION,
                    num_select=160,
                    num_classes=len(CLASS_NAMES),
                )
            incompatible = model.model.model.load_state_dict(
                load_file(MODEL_WEIGHTS, device="cpu"), strict=True
            )
            if incompatible.missing_keys or incompatible.unexpected_keys:
                raise RuntimeError(f"Bobot RF-DETR tidak cocok: {incompatible}")
            model.model.class_names = CLASS_NAMES.copy()
            # Pipeline hanya memakai bounding box (xyxy, class_id, confidence);
            # matikan head & postprocess mask segmentasi agar tidak menginterpolasi
            # 160 mask resolusi penuh per halaman di CPU.
            try:
                if hasattr(model.model, "postprocess") and hasattr(model.model.postprocess, "segmentation"):
                    model.model.postprocess.segmentation = False
                if hasattr(model.model.model, "segmentation_head"):
                    model.model.model.segmentation_head = None
                model.model.model.eval()
                if hasattr(model.model.model, "export"):
                    model.model.model.export()
                model.model.inference_model = model.model.model
                model._is_optimized_for_inference = True
                model._optimized_dtype = torch.float32
                model._optimized_resolution = MODEL_RESOLUTION
            except Exception:
                pass
            _model = model
            _model_device = torch_device
        return _model


def _predict(image, device):
    global _dml_forward
    if device != "directml":
        _dml_forward = None
    model = _get_model(device)
    original = model.model.inference_model
    if device == "directml":
        if not model._is_optimized_for_inference:
            raise RuntimeError("RF-DETR export mode unavailable")
        if _dml_forward is None:
            _dml_forward = _directml_predictor()
        model.model.inference_model = _dml_forward
    try:
        return model.predict(
            image,
            threshold=PREDICT_THRESHOLD,
            shape=(MODEL_RESOLUTION, MODEL_RESOLUTION),
            include_source_image=False,
        )
    finally:
        model.model.inference_model = original


def detect_layout_regions(cv_image, *, on_device=None):
    """Deteksi elemen layout halaman manga (ndarray BGR).

    Mengembalikan list dict `{'xyxy': (x1, y1, x2, y2), 'class': str, 'score': float}`
    untuk semua kelas (text/onomatopoeia/bubble/panel) yang lolos threshold
    per kelasnya. Raise exception bila model/dependency tidak tersedia —
    pemanggil yang memutuskan fallback.
    """
    import torch
    rgb = cv2.cvtColor(cv_image, cv2.COLOR_BGR2RGB)
    pil_rgb = Image.fromarray(rgb)
    device = acceleration.resolve_device("detection")
    with _infer_lock, torch.inference_mode():
        if device == "cpu":
            detections = _predict(pil_rgb, device)
        else:
            try:
                with acceleration.gpu_slot():
                    detections = _predict(pil_rgb, device)
            except Exception as exc:
                acceleration.report_fallback("detection", exc)
                device = "cpu"
                detections = _predict(pil_rgb, device)
    if on_device is not None:
        on_device(device)
    regions = []
    for xyxy, class_id, confidence in zip(detections.xyxy, detections.class_id, detections.confidence):
        class_idx = int(class_id)
        name = CLASS_NAMES[class_idx] if 0 <= class_idx < len(CLASS_NAMES) else None
        if name is None or float(confidence) < CLASS_THRESHOLDS.get(name, PREDICT_THRESHOLD):
            continue
        x1, y1, x2, y2 = (int(round(float(v))) for v in xyxy)
        regions.append({"xyxy": (x1, y1, x2, y2), "class": name, "score": float(confidence)})

    # Buang teks yang juga terdeteksi sebagai onomatopoeia (SFX dobel-kelas):
    # model kadang memberi skor "text" rendah pada SFX yang menempel di artwork
    # (atau memecah SFX 2 baris menjadi beberapa box onomatopoeia), padahal SFX
    # dikecualikan dari pipeline full-page.
    sfx_regions = [r for r in regions if r["class"] == "onomatopoeia"]

    def _covered_by_sfx(region):
        rx1, ry1, rx2, ry2 = region["xyxy"]
        rw, rh = max(1, rx2 - rx1), max(1, ry2 - ry1)
        area = rw * rh
        r_score = region["score"]
        covered = None
        for sfx in sfx_regions:
            if sfx["score"] < 0.5 and sfx["score"] < r_score:
                continue
            sx1, sy1, sx2, sy2 = sfx["xyxy"]
            ix1, iy1 = max(rx1, sx1), max(ry1, sy1)
            ix2, iy2 = min(rx2, sx2), min(ry2, sy2)
            if ix2 <= ix1 or iy2 <= iy1:
                continue
            if (ix2 - ix1) * (iy2 - iy1) >= 0.5 * area:
                return True
            if covered is None:
                import numpy as np
                covered = np.zeros((rh, rw), dtype=np.uint8)
            covered[iy1 - ry1:iy2 - ry1, ix1 - rx1:ix2 - rx1] = 1
        return bool(covered is not None and int(covered.sum()) >= 0.5 * area)

    return [
        r for r in regions
        if r["class"] != "text" or not _covered_by_sfx(r)
    ]

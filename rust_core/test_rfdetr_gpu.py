"""RF-DETR device routing, safe retry and opt-in local hardware parity."""
import os
import sys
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

if os.environ.get("TEST_RFDETR_DML") == "1":
    import torch  # Pin Windows DLLs before Qt, as in main.py.

from src.core import rfdetr_detector as detector


@pytest.mark.parametrize("device", ["cuda", "directml"])
def test_failed_forward_retries_cpu(monkeypatch, device):
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(inference_mode=nullcontext))
    monkeypatch.setattr(detector.acceleration, "resolve_device", lambda feature: device)
    report = Mock()
    monkeypatch.setattr(detector.acceleration, "report_fallback", report)
    original = object()
    model = SimpleNamespace(model=SimpleNamespace(inference_model=original),
                            _is_optimized_for_inference=True)
    error = RuntimeError("GPU unavailable")
    detections = SimpleNamespace(xyxy=[(1, 2, 3, 4)], class_id=[0], confidence=[0.8])
    model.predict = Mock(side_effect=[error, detections])
    get_model = Mock(return_value=model)
    monkeypatch.setattr(detector, "_get_model", get_model)
    monkeypatch.setattr(detector, "_dml_forward", object())
    assert detector.detect_layout_regions(np.zeros((10, 10, 3), np.uint8)) == [
        {"xyxy": (1, 2, 3, 4), "class": "text", "score": 0.8}
    ]
    assert [call.args[0] for call in get_model.call_args_list] == [device, "cpu"]
    assert model.model.inference_model is original
    report.assert_called_once_with("detection", error)


def test_missing_onnx(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "torch", Mock())
    monkeypatch.setattr(detector, "MODEL_ONNX", str(tmp_path / "model.onnx"))
    with pytest.raises(FileNotFoundError, match="export_rfdetr"):
        detector._directml_predictor()


@pytest.mark.skipif(os.environ.get("TEST_RFDETR_DML") != "1", reason="requires local GPU and QC pages")
def test_local_directml(monkeypatch):
    def fail(feature, error):
        raise error

    monkeypatch.setattr(detector.acceleration, "report_fallback", fail)
    images = [detector.cv2.imread(f"Manga/QC/{i:03}.jpg") for i in range(1, 4)]
    monkeypatch.setattr(detector.acceleration, "resolve_device", lambda feature: "cpu")
    expected = [detector.detect_layout_regions(image) for image in images]
    monkeypatch.setattr(detector.acceleration, "resolve_device", lambda feature: "directml")
    for image, regions in zip(images, expected):
        actual = detector.detect_layout_regions(image)
        assert len(actual) == len(regions) > 0
        for region in regions:
            # Scores can change ranking. Match each box once.
            candidates = [r for r in actual if r["class"] == region["class"]]
            def distance(r):
                return max(abs(x - y) for x, y in zip(r["xyxy"], region["xyxy"]))
            closest = min(candidates, key=distance)
            assert distance(closest) <= 3
            assert abs(closest["score"] - region["score"]) < 0.06
            actual.remove(closest)

"""Policy and failure tests independent of installed GPU hardware."""
import os
from unittest.mock import Mock
import pytest
import torch
import numpy as np
from PIL import Image

from src.core import acceleration as accel
from src.core.inpaint import InpaintEngineManager


@pytest.fixture
def policy(monkeypatch):
    cfg = {"compute_device": "auto"}
    monkeypatch.setattr(accel, "_settings", lambda: cfg)
    monkeypatch.setattr(accel, "_cuda", lambda: False)
    monkeypatch.setattr(accel, "_dml_adapter", lambda: {"DxgiAdapterNumber": "0"})
    return cfg


def test_opt_in_and_supported_models(policy):
    mgr = InpaintEngineManager()
    assert accel.resolve_device("detection") == "cpu"
    policy["compute_device"] = "directml"
    assert accel.resolve_device("detection") == "directml"
    assert accel.resolve_device("ocr") == "cpu"
    assert mgr.resolve_device("auto", "big_lama") == "cpu"
    assert mgr.resolve_device("auto", "migan") == "directml"
    assert mgr.resolve_device("cpu", "migan") == "cpu"
    policy["gpu_inpaint"] = False
    assert mgr.resolve_device("auto", "migan") == "cpu"


def test_cuda_budget(policy, monkeypatch):
    monkeypatch.setattr(accel, "_cuda", lambda: True)
    monkeypatch.setattr(torch.cuda, "mem_get_info", lambda: (20, 100))
    monkeypatch.setattr(torch.cuda, "memory_reserved", lambda: 0)
    monkeypatch.setattr(torch.cuda, "memory_allocated", lambda: 0)
    assert accel.resolve_device("ocr") == "cpu"
    policy["vram_limit_percent"] = 90
    assert accel.resolve_device("ocr") == "cuda"
    policy["compute_device"] = "cpu"
    assert accel.resolve_device("ocr") == "cpu"


def test_ocr_oom_retries_cpu_once(monkeypatch):
    monkeypatch.setattr(accel, "resolve_device", lambda _: "cuda")
    factory = Mock(side_effect=[Mock(side_effect=RuntimeError("OOM")), Mock(return_value="OK")])
    reader = accel.MangaReader(factory)
    assert reader("image") == reader("second") == "OK"
    assert [c.kwargs["force_cpu"] for c in factory.call_args_list] == [False, True]


def test_inpaint_failure_and_cancel(policy, monkeypatch):
    policy["compute_device"] = "directml"
    mgr = InpaintEngineManager()
    load = Mock(side_effect=[RuntimeError("OOM"), {}])
    monkeypatch.setattr(mgr, "_ensure_loaded", load)
    monkeypatch.setattr(mgr, "_run_migan_crop", lambda model, dev, rgb, mask: rgb)
    image = Image.new("RGB", (64, 64), "white")
    mask = Image.new("L", image.size, 255)
    mgr.inpaint(image, mask, "migan")
    assert [c.args[1] for c in load.call_args_list] == ["directml", "cpu"]
    with pytest.raises(RuntimeError):
        mgr.inpaint(image, mask, "migan", check_cancel=lambda: True)
    assert load.call_count == 2


@pytest.mark.skipif(os.getenv("TEST_MIGAN_DML") != "1", reason="needs DirectML and MI-GAN export")
def test_real_migan(monkeypatch):
    from pathlib import Path
    from src.core.config import SETTINGS
    mgr = InpaintEngineManager()
    for page in ("005", "008"):
        with Image.open(Path("Manga/QC_auto") / (page + ".jpg")) as source:
            image = source.convert("RGB")
        mask = Image.new("L", image.size)
        mask.paste(255, (150, 125, 256, 187))
        results = []
        for device in ("cpu", "directml"):
            monkeypatch.setitem(SETTINGS, "performance", {"compute_device": device})
            out = np.asarray(mgr.inpaint(image, mask, "migan", auto_download=False))
            assert mgr.loaded_engine_key[-1] == device
            outside = np.asarray(mask) == 0
            assert np.array_equal(out[outside], np.asarray(image)[outside])
            results.append(out.astype(int))
        assert np.abs(results[0] - results[1]).max() <= 2

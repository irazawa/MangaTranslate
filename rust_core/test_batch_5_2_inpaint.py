"""Batch 5.2 unit & RX 6600 DirectML parity tests for LaMa Large 512px, AOT, and Smart Auto."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from unittest.mock import Mock

import numpy as np
from PIL import Image
import pytest
import torch

from src.core import acceleration as accel
from src.core import inpaint as inpaint_mod
from src.core.inpaint import (
    DEFAULT_INPAINT_ENGINE,
    InpaintEngineManager,
    normalize_inpaint_engine_id,
    verify_file_md5,
)
from src.core.inpaint_models import AOTGenerator, AOTInpaintNet, LamaLargeGenerator
from src.core.smart_inpaint import smart_inpaint


def test_aliases_checksums_and_default_preserved(tmp_path):
    # Default stays big_lama until final chapter-wide approval.
    assert DEFAULT_INPAINT_ENGINE == "big_lama"

    for alias in (
        "lama_large",
        "lama-large",
        "LaMa Large 512px (Anime/Manga)",
        "Built-in LaMa Large 512px",
        "anime_lama",
    ):
        assert normalize_inpaint_engine_id(alias) == "lama_large", alias

    for alias in ("aot", "lama_aot", "lama-aot", "AOT (Alternatif Artwork)", "Built-in AOT Inpainter"):
        assert normalize_inpaint_engine_id(alias) == "aot", alias

    assert normalize_inpaint_engine_id("big_lama") == "big_lama"
    assert normalize_inpaint_engine_id("lama") == "big_lama"

    # Both 32-char MD5 and 64-char SHA256 verify cleanly
    blob = b"manga-inpaint-checksum-test"
    f = tmp_path / "sample.bin"
    f.write_bytes(blob)
    assert verify_file_md5(str(f), hashlib.md5(blob).hexdigest()) is True
    assert verify_file_md5(str(f), hashlib.sha256(blob).hexdigest()) is True
    assert verify_file_md5(str(f), "0" * 64) is False


def test_matmul_fft_and_aot_ws_fold_parity():
    torch.manual_seed(0)
    img = torch.rand(1, 3, 64, 64)
    msk = torch.zeros(1, 1, 64, 64)
    msk[:, :, 16:40, 20:48] = 1.0

    # LaMa 2-block FFT vs MatMulFourier2D parity
    net_fft = LamaLargeGenerator(n_blocks=2, fixed_hw=None).eval()
    net_mm = LamaLargeGenerator(n_blocks=2, fixed_hw=(64, 64)).eval()
    net_mm.load_state_dict(net_fft.state_dict(), strict=True)
    with torch.inference_mode():
        y_fft = net_fft(img, msk)
        y_mm = net_mm(img, msk)
    assert float((y_fft - y_mm).abs().max()) < 1e-3

    # AOT unfolded vs folded ScaledWS weights parity (128x128 -> 32x32 feature map for ReflectionPad2d(16))
    img_aot = torch.rand(1, 3, 128, 128)
    msk_aot = torch.zeros(1, 1, 128, 128)
    msk_aot[:, :, 32:80, 40:96] = 1.0
    gen = AOTGenerator().eval()
    net_raw = AOTInpaintNet(gen).eval()
    with torch.inference_mode():
        y_raw = net_raw(img_aot, msk_aot)
    net_raw.fold_ws_weights()
    with torch.inference_mode():
        y_folded = net_raw(img_aot, msk_aot)
    assert float((y_raw - y_folded).abs().max()) < 1e-5
    # Masked-outside pixels must remain strictly unchanged
    outside = msk_aot.expand_as(img_aot) == 0
    assert torch.equal(y_folded[outside], img_aot[outside])


def test_directml_routing_and_missing_onnx_fallback(monkeypatch):
    cfg = {"compute_device": "directml", "gpu_inpaint": True}
    monkeypatch.setattr(accel, "_settings", lambda: cfg)
    monkeypatch.setattr(accel, "_cuda", lambda: False)
    monkeypatch.setattr(accel, "_dml_adapter", lambda: {"DxgiAdapterNumber": "0"})

    mgr = InpaintEngineManager()
    assert mgr.resolve_device("auto", "lama_large") == "directml"
    assert mgr.resolve_device("auto", "aot") == "directml"
    assert mgr.resolve_device("auto", "big_lama") == "cpu"
    assert mgr.resolve_device("cpu", "lama_large") == "cpu"
    assert mgr.resolve_device("cpu", "aot") == "cpu"

    # Simulated DirectML init error falls back to CPU once cleanly
    for eid in ("lama_large", "aot"):
        mgr2 = InpaintEngineManager()
        loader = Mock(side_effect=[RuntimeError("ONNX missing"), {"model": object()}])
        monkeypatch.setattr(mgr2, "_ensure_loaded", loader)
        monkeypatch.setattr(mgr2, "_run_fixed512_01_crop", lambda _p, _d, rgb, _m, label="": rgb)
        img = Image.new("RGB", (64, 64), "white")
        msk = Image.new("L", img.size, 255)
        mgr2.inpaint(img, msk, eid, auto_download=False)
        assert [c.args[1] for c in loader.call_args_list] == ["directml", "cpu"]


def test_smart_auto_5_2_routing_and_fallback():
    # Regions: plain white | smooth color (migan) | high-var color manhwa (lama_large)
    # | midtone monochrome (manga_inpaintor) | high-contrast mono artwork (lama_large)
    page = np.full((40, 160, 3), 250, np.uint8)
    # smooth color: slight R/G/B separation, low std (<28)
    page[:, 32:64] = (120, 150, 165)
    # high-variance color manhwa: checker of bright orange & dark violet
    yy, xx = np.indices((40, 32))
    checker = ((xx // 2 + yy // 2) % 2) == 0
    page[:, 64:96] = np.where(checker[..., None], (240, 130, 60), (40, 35, 110))
    # midtone monochrome texture (10 <= std <= 45)
    page[:, 96:128:2] = 100
    page[:, 97:128:2] = 150
    # high-contrast monochrome lineart (std > 45)
    page[:, 128:160:2] = 10
    page[:, 129:160:2] = 240

    mask = np.zeros(page.shape[:2], np.uint8)
    for i in range(5):
        mask[14:26, i * 32 + 10:i * 32 + 22] = 255
    page[mask != 0] = 0

    audit, calls = [], {}

    def run(engine, rgb, subset):
        calls[engine] = calls.get(engine, 0) + int(np.count_nonzero(subset))
        return np.full_like(rgb, 125)

    out = smart_inpaint(page, mask, run, audit=audit, prefer_lama_large=True, fallback_lama="big_lama")
    assert [r["engine"] for r in audit] == [
        "plain_fill",
        "migan",
        "lama_large",
        "manga_inpaintor",
        "lama_large",
    ]
    assert audit[4]["qc"] == "review_artwork"
    assert calls == {"migan": 144, "lama_large": 288, "manga_inpaintor": 144}
    assert np.array_equal(out[mask == 0], page[mask == 0])

    # Failure on lama_large falls back to big_lama when available
    fb_audit, fb_calls = [], []

    def fail_lama(engine, rgb, subset):
        fb_calls.append(engine)
        if engine == "lama_large":
            raise RuntimeError("boom")
        return np.full_like(rgb, 123)

    color_patch = np.where(checker[..., None], (240, 130, 60), (40, 35, 110)).astype(np.uint8)
    cmask = np.zeros((40, 32), np.uint8)
    cmask[14:26, 10:22] = 255
    color_patch[cmask != 0] = 0
    fb_out = smart_inpaint(
        color_patch, cmask, fail_lama, audit=fb_audit, prefer_lama_large=True, fallback_lama="big_lama"
    )
    assert fb_calls == ["lama_large", "big_lama"]
    assert fb_audit[0]["fallback"] == "big_lama"
    assert np.all(fb_out[cmask != 0] == 123)


@pytest.mark.parametrize(
    "env_flag,engine_id",
    [("TEST_LAMA_LARGE_DML", "lama_large"), ("TEST_AOT_DML", "aot")],
)
def test_real_dml_parity(monkeypatch, env_flag, engine_id):
    if os.getenv(env_flag) != "1":
        pytest.skip(f"Set {env_flag}=1 to test real RX 6600 DirectML parity for {engine_id}")
    from src.core.config import SETTINGS

    mgr = InpaintEngineManager()
    with Image.open(Path("Manga/QC_auto/005.jpg")) as source:
        image = source.convert("RGB")
    mask = Image.new("L", image.size, 0)
    mask.paste(255, (150, 125, 256, 187))
    outs = []
    for dev in ("cpu", "directml"):
        monkeypatch.setitem(SETTINGS, "performance", {"compute_device": dev})
        out = np.asarray(mgr.inpaint(image, mask, engine_id, device=dev, auto_download=False))
        assert mgr.loaded_engine_key[-1] == dev
        outside = np.asarray(mask) == 0
        assert np.array_equal(out[outside], np.asarray(image)[outside])
        outs.append(out.astype(np.int16))
    mgr.unload_loaded_model()
    assert int(np.max(np.abs(outs[0] - outs[1]))) <= 2

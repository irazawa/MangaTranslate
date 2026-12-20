"""Offline tests for Smart Auto routing, batching, preservation and QC."""

import numpy as np
import pytest

from src.core.smart_inpaint import smart_inpaint


def test_mixed_routes_and_exact_preservation():
    page = np.full((32, 192, 3), 250, np.uint8)
    page[:, 32:64] = 5
    page[:, 64:96] = (90, 130, 150)
    page[:, 96:128] = 138
    page[:, 128:160:2] = 80
    page[:, 160:] = (130, 110, 95)
    mask = np.zeros(page.shape[:2], np.uint8)
    for i in range(6):
        mask[12:20, i*32+12:i*32+20] = i+1
    page[mask != 0] = 0
    audit, calls = [], {}

    def run(engine, rgb, subset):
        assert engine not in calls
        calls[engine] = np.count_nonzero(subset)
        return np.full_like(rgb, 140)

    out = smart_inpaint(page, mask, run, audit=audit)
    assert calls == {"migan": 128, "big_lama": 64, "manga_inpaintor": 64}
    assert len(audit) == 6
    assert np.array_equal(out[mask == 0], page[mask == 0])
    assert list(out[15, 15::32, 0]) == [250, 5, 140, 140, 140, 140]


def _sample():
    page = np.full((20, 20, 3), (130, 150, 170), np.uint8)
    mask = np.zeros(page.shape[:2], np.uint8)
    mask[8:12, 8:12] = 255
    page[mask != 0] = 0
    return page, mask


@pytest.mark.parametrize("failure,alt", [
    ("unchanged", "big_lama"), ("color_shift", "big_lama"),
    ("FileNotFoundError", "opencv_telea"), ("residual", "big_lama"),
])
def test_single_retry(failure, alt):
    page, mask = _sample()
    audit, calls = [], []

    def run(engine, rgb, subset):
        calls.append(engine)
        if engine != "migan":
            return np.full_like(rgb, 150)
        if failure == "FileNotFoundError":
            raise FileNotFoundError()
        if failure == "residual":
            output = np.full_like(rgb, 160)
            output[8:10, 8:10] = 0
            output[10, 8] = 0
            return output
        return rgb if failure == "unchanged" else np.full_like(rgb, 255)

    out = smart_inpaint(page, mask, run, audit=audit)
    assert calls == ["migan", alt]
    assert audit[0]["reason"] == failure
    assert audit[0]["fallback"] == alt
    assert np.all(out[mask != 0] == 150)


def test_cancel_during_engine_never_retries():
    calls = []

    def run(engine, rgb, subset):
        calls.append(engine)
        raise RuntimeError("interrupted")

    with pytest.raises(RuntimeError, match="dibatalkan"):
        smart_inpaint(*_sample(), run, check_cancel=lambda: bool(calls))
    assert calls == ["migan"]


def test_unavailable_retry_keeps_primary():
    audit = []

    def run(engine, rgb, subset):
        if engine == "big_lama":
            raise FileNotFoundError()
        return np.full_like(rgb, 253)

    page, mask = _sample()
    out = smart_inpaint(page, mask, run, audit=audit)
    assert np.all(out[mask != 0] == 253)
    assert audit[0]["fallback_error"] == "FileNotFoundError"


@pytest.mark.parametrize("transpose", [False, True])
def test_regular_tone_matches_known_background(transpose):
    y, x = np.indices((112, 180))
    screen = np.where((x + y) % 4 < 2, 55, 245).astype(np.uint8)
    if transpose:
        screen = screen.T.copy()
    rgb = np.repeat(screen[:, :, None], 3, axis=2)
    mask = np.zeros((112, 180), dtype=np.uint8)
    mask[35:77, 30:140] = 255
    if transpose:
        mask = mask.T.copy()
    original = rgb.copy()
    rgb[mask != 0] = 0
    audit = []
    output = smart_inpaint(rgb, mask, lambda *_: pytest.fail("unexpected AI"), audit=audit)
    assert audit[0]["engine"] == "screentone"
    assert np.array_equal(output, original)


def test_manager_and_visual_warning():
    from PIL import Image
    from src.core.inpaint import InpaintEngineManager, resolve_inpaint_engine_id
    from src.ui.main_window import FullPageTranslateWorker
    from PyQt5.QtCore import QRect
    config = {"inpaint_engine": "smart_auto"}
    assert resolve_inpaint_engine_id(config) == "smart_auto"
    image = Image.new("RGB", (64, 64), "white")
    image.paste(0, (20, 20, 44, 44))
    mask = Image.new("L", image.size)
    mask.paste(255, (20, 20, 44, 44))
    audit = []
    result = InpaintEngineManager().inpaint(image, mask, "smart_auto", audit=audit)
    assert np.asarray(result).min() == 255
    assert audit[0]["engine"] == "plain_fill"
    worker = FullPageTranslateWorker(None, "page.jpg", config, False)
    worker._smart_audit = [dict(audit[0], qc="review_artwork")]
    areas = [{"rect": QRect(20, 20, 24, 24)}, {"rect": QRect(50, 50, 5, 5)}]
    worker._flag_inpaint_review(areas)
    assert areas[0]["auto_qc"] and "auto_qc" not in areas[1]

"""Bit-exact parity and fallback tests for Batch 3 Rust image processing engine."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import cv2
import numpy as np
import pytest
from PyQt5.QtCore import QRect
from PyQt5.QtGui import QPolygon

from src.core import rust_bridge as bridge
from src.core import rust_imaging as ri
from src.core.inpaint import _merge_boxes_into_rois, boxes_from_mask, pad_img_to_modulo
from src.core.project_archive import read_project_archive
from src.ui.canvas import SelectableImageLabel
from src.ui.main_window import FullPageTranslateWorker, TypesetArea


ROOT = Path(__file__).resolve().parents[1]
QC_ARCHIVE = ROOT / "Manga" / "QC_auto" / "QC_auto.manga_proj"


@pytest.fixture
def rust_imaging_active(monkeypatch):
    monkeypatch.delenv("MANGATRANSLATE_DISABLE_RUST", raising=False)
    monkeypatch.delenv("MANGATRANSLATE_DISABLE_RUST_IMAGING", raising=False)
    bridge._probe.cache_clear()
    mod = bridge.get_rust_module("imaging")
    if mod is None:
        pytest.skip("mangatranslate_rs imaging module not installed")
    yield mod
    bridge._probe.cache_clear()


def _make_bold_kanji_bubble_image():
    img = np.full((320, 320, 3), 24, dtype=np.uint8)
    cv2.ellipse(img, (160, 160), (112, 122), 0, 0, 360, (255, 255, 255), -1)
    cv2.ellipse(img, (160, 160), (112, 122), 0, 0, 360, (0, 0, 0), 6)
    cv2.rectangle(img, (132, 92), (168, 212), (0, 0, 0), -1)
    cv2.rectangle(img, (108, 128), (176, 158), (0, 0, 0), -1)
    cv2.rectangle(img, (186, 118), (212, 172), (0, 0, 0), -1)
    return img


def test_buffer_conversion_and_crop_parity(rust_imaging_active):
    rng = np.random.default_rng(2026)
    bgr = rng.integers(0, 256, size=(123, 177, 3), dtype=np.uint8)
    assert np.array_equal(ri.bgr_to_gray(bgr), ri._py_bgr_to_gray(bgr))
    assert np.array_equal(ri.bgr_to_rgb(bgr), ri._py_bgr_to_rgb(bgr))

    # Strided input view
    strided = bgr[10:90, 15:140]
    assert not strided.flags["C_CONTIGUOUS"]
    assert np.array_equal(ri.bgr_to_gray(strided), ri._py_bgr_to_gray(strided))
    assert np.array_equal(ri.crop_roi_u8(strided, 5, 7, 50, 40, swap_rb=False), ri._py_crop_roi_u8(strided, 5, 7, 50, 40, False))
    assert np.array_equal(ri.crop_roi_u8(bgr, 12, 18, 95, 102, swap_rb=True), ri._py_crop_roi_u8(bgr, 12, 18, 95, 102, True))


def test_bubble_lobe_clamp_and_safe_interior_parity(rust_imaging_active):
    img = _make_bold_kanji_bubble_image()
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)

    # Bright bubble lobe clamp
    assert ri.clamp_expanded_rect_to_bubble_lobe(gray, (130, 100, 44, 102), (40, 30, 240, 260), 320, 320) == (
        ri._py_clamp_expanded_rect_to_bubble_lobe(gray, (130, 100, 44, 102), (40, 30, 240, 260), 320, 320)
    )
    # Dark bubble lobe clamp
    inv_gray = 255 - gray
    assert ri.clamp_expanded_rect_to_bubble_lobe(inv_gray, (130, 100, 44, 102), (40, 30, 240, 260), 320, 320) == (
        ri._py_clamp_expanded_rect_to_bubble_lobe(inv_gray, (130, 100, 44, 102), (40, 30, 240, 260), 320, 320)
    )
    # Non-bubble textured area
    rng = np.random.default_rng(7)
    noisy = rng.integers(90, 160, size=(120, 120), dtype=np.uint8)
    assert ri.clamp_expanded_rect_to_bubble_lobe(noisy, (40, 40, 30, 30), (20, 20, 70, 70), 120, 120) == (
        ri._py_clamp_expanded_rect_to_bubble_lobe(noisy, (40, 40, 30, 30), (20, 20, 70, 70), 120, 120)
    )

    zone = (gray >= 200).astype(np.uint8)
    _n, lbl, _st, _ = cv2.connectedComponentsWithStats(zone, connectivity=8)
    bubble_zone = (lbl == lbl[160, 95]).astype(np.uint8)
    assert np.array_equal(
        FullPageTranslateWorker._safe_bubble_interior(bubble_zone),
        ri._py_safe_bubble_interior(bubble_zone),
    )


def test_enclosed_holes_and_text_block_score_parity(rust_imaging_active):
    # Closed loop
    ring = np.zeros((100, 100), dtype=np.uint8)
    cv2.circle(ring, (50, 50), 25, 255, 4)
    got_ring = SelectableImageLabel._find_enclosed_mask_holes(ring)
    ref_ring = ri._py_find_enclosed_mask_holes(ring)
    assert got_ring is not None and ref_ring is not None
    assert np.array_equal(got_ring, ref_ring)

    # Open stroke -> None
    line = np.zeros((100, 100), dtype=np.uint8)
    cv2.line(line, (10, 50), (90, 50), 255, 4)
    assert SelectableImageLabel._find_enclosed_mask_holes(line) is None

    # Edge-touching closed corner loop (still enclosed with 1px 0-border)
    corner = np.zeros((80, 80), dtype=np.uint8)
    cv2.rectangle(corner, (0, 0), (40, 40), 255, 3)
    assert np.array_equal(
        SelectableImageLabel._find_enclosed_mask_holes(corner),
        ri._py_find_enclosed_mask_holes(corner),
    )

    # Text block score: compact blocks vs speed lines
    text_img = np.full((120, 160), 255, dtype=np.uint8)
    for x in (20, 50, 80, 110):
        cv2.rectangle(text_img, (x, 30), (x + 16, 60), 0, -1)
    assert ri.score_text_block(text_img, (10, 15, 130, 80)) == pytest.approx(
        ri._py_score_text_block(text_img, (10, 15, 130, 80))
    )
    lines_img = np.full((120, 160), 255, dtype=np.uint8)
    for y in range(10, 110, 12):
        cv2.line(lines_img, (5, y), (155, y), 0, 1)
    assert ri.score_text_block(lines_img, (0, 0, 160, 120)) == pytest.approx(
        ri._py_score_text_block(lines_img, (0, 0, 160, 120))
    )


def test_build_text_pixel_mask_synthetic_and_fallback_parity(rust_imaging_active):
    img = _make_bold_kanji_bubble_image()
    tight_poly = QPolygon(QRect(130, 100, 44, 102))
    expanded_rect = QRect(70, 56, 180, 208)

    for exp in ([expanded_rect], None):
        m_rs, d_rs = ri.build_text_pixel_mask(img, [tight_poly], expanded_rects=exp, inpaint_padding=5)
        m_py, d_py = ri._py_build_text_pixel_mask(img, [tight_poly], expanded_rects=exp, inpaint_padding=5)
        assert np.array_equal(m_rs, m_py)
        assert (d_rs is None) == (d_py is None)
        if d_rs is not None:
            assert np.array_equal(d_rs, d_py)

    # Textured gradient crop with no flat zone -> exercises adaptiveThreshold + fillPoly fallback
    rng = np.random.default_rng(19)
    textured = rng.integers(80, 190, size=(120, 120, 3), dtype=np.uint8)
    poly = QPolygon(QRect(25, 25, 60, 50))
    m_rs, d_rs = ri.build_text_pixel_mask(textured, [poly], expanded_rects=None, inpaint_padding=5)
    m_py, d_py = ri._py_build_text_pixel_mask(textured, [poly], expanded_rects=None, inpaint_padding=5)
    assert np.array_equal(m_rs, m_py)
    assert d_rs is None and d_py is None


@pytest.mark.skipif(not QC_ARCHIVE.exists(), reason="Local QC archive not present")
def test_qc_10_pages_bit_exact_mask_and_direct_bgr_parity(rust_imaging_active):
    data, _ = read_project_archive(str(QC_ARCHIVE))
    for name, record in sorted(data["typeset_data"].items()):
        orig = cv2.imread(str(QC_ARCHIVE.parent / name))
        source = [TypesetArea.from_payload(item) for item in record["areas"]]
        polygons = [a.get_cleanup_polygon() or QPolygon(a.get_cleanup_rect()) for a in source]
        rects = [a.get_text_rect() for a in source]

        m_rs, d_rs = ri.build_text_pixel_mask(orig, polygons, expanded_rects=rects, inpaint_padding=5)
        m_py, d_py = ri._py_build_text_pixel_mask(orig, polygons, expanded_rects=rects, inpaint_padding=5)
        assert np.array_equal(m_rs, m_py), f"Mask mismatch on {name}"
        assert (d_rs is None) == (d_py is None), f"direct_bgr presence mismatch on {name}"
        if d_rs is not None:
            assert np.array_equal(d_rs, d_py), f"direct_bgr mismatch on {name}"


def test_inpaint_prep_parity(rust_imaging_active):
    msk = np.zeros((1200, 850), dtype=np.uint8)
    msk[120:220, 120:260] = 255
    msk[700:820, 500:660] = 255

    assert set(map(tuple, boxes_from_mask(msk))) == set(map(tuple, ri._py_boxes_from_mask(msk)))
    assert set(_merge_boxes_into_rois(msk, margin=80, min_size=160)) == set(
        ri._py_merge_boxes_into_rois(msk, margin=80, min_size=160)
    )
    nz_rs, rois_rs, area_rs = ri.extract_page_inpaint_rois(msk, 48)
    nz_py, rois_py, area_py = ri._py_extract_page_inpaint_rois(msk, 48)
    assert nz_rs == nz_py and area_rs == area_py
    assert set(rois_rs) == set(rois_py)

    # Symmetric padding (2D & 3D, odd sizes, strided ROI slice, square 512)
    rng = np.random.default_rng(55)
    rgb = rng.integers(0, 256, size=(67, 53, 3), dtype=np.uint8)
    gray = rng.integers(0, 256, size=(67, 53), dtype=np.uint8)
    for mod, sq in [(8, False), (16, False), (512, True)]:
        assert np.array_equal(pad_img_to_modulo(rgb, mod, sq), ri._py_pad_img_to_modulo(rgb, 512 if sq else ((67 + mod - 1) // mod) * mod, 512 if sq else ((53 + mod - 1) // mod) * mod))
        assert np.array_equal(pad_img_to_modulo(gray, mod, sq), ri._py_pad_img_to_modulo(gray, 512 if sq else ((67 + mod - 1) // mod) * mod, 512 if sq else ((53 + mod - 1) // mod) * mod))
    strided_rgb = rgb[10:41, 5:33]
    assert np.array_equal(pad_img_to_modulo(strided_rgb, 16, False), ri._py_pad_img_to_modulo(strided_rgb, 32, 32))

    # In-place blend_inpainted_roi
    work_rs = rng.integers(0, 256, size=(200, 200, 3), dtype=np.uint8)
    work_py = work_rs.copy()
    full_m = np.zeros((200, 200), dtype=np.uint8)
    full_m[60:90, 70:110] = 255
    res_roi = np.full((80, 90, 3), 210, dtype=np.uint8)
    ri.blend_inpainted_roi(work_rs, (50, 40, 140, 120), res_roi, full_m)
    ri._py_blend_inpainted_roi(work_py, (50, 40, 140, 120), res_roi, full_m)
    assert np.array_equal(work_rs, work_py)

    # composite_unmasked
    filled = rng.integers(0, 256, size=(200, 200, 3), dtype=np.uint8)
    assert np.array_equal(ri.composite_unmasked(work_rs, full_m, filled), ri._py_composite_unmasked(work_rs, full_m, filled))


def test_imaging_fallback_switches_and_errors(monkeypatch):
    monkeypatch.delenv("MANGATRANSLATE_DISABLE_RUST", raising=False)
    monkeypatch.setenv("MANGATRANSLATE_DISABLE_RUST_IMAGING", "1")
    bridge._probe.cache_clear()
    if bridge.get_rust_backend_status()["state"] == "ready":
        assert bridge.rust_enabled("geometry") is True
    assert bridge.rust_enabled("imaging") is False
    assert bridge.get_rust_module("imaging") is None

    img = _make_bold_kanji_bubble_image()
    assert np.array_equal(ri.bgr_to_gray(img), ri._py_bgr_to_gray(img))

    monkeypatch.setenv("MANGATRANSLATE_DISABLE_RUST", "1")
    assert bridge.get_rust_module("imaging") is None
    assert np.array_equal(ri.bgr_to_rgb(img), ri._py_bgr_to_rgb(img))

    monkeypatch.delenv("MANGATRANSLATE_DISABLE_RUST", raising=False)
    monkeypatch.delenv("MANGATRANSLATE_DISABLE_RUST_IMAGING", raising=False)
    failing = SimpleNamespace(
        bgr_to_gray_into=Mock(side_effect=RuntimeError("boom")),
        build_text_pixel_mask_into=Mock(side_effect=ValueError("bad")),
        extract_page_inpaint_rois=Mock(side_effect=RuntimeError("fail")),
    )
    monkeypatch.setattr(ri, "get_rust_module", lambda name: failing)
    assert np.array_equal(ri.bgr_to_gray(img), ri._py_bgr_to_gray(img))
    m_fb, d_fb = ri.build_text_pixel_mask(img, [QPolygon(QRect(130, 100, 44, 102))])
    m_py, d_py = ri._py_build_text_pixel_mask(img, [QPolygon(QRect(130, 100, 44, 102))])
    assert np.array_equal(m_fb, m_py) and np.array_equal(d_fb, d_py)
    assert ri.extract_page_inpaint_rois(np.zeros((64, 64), dtype=np.uint8), 16) == (0, [], 0)

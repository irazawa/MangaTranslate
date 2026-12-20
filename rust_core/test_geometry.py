"""Parity and fallback tests for Batch 2 Rust geometry & layout engine."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PyQt5.QtCore import QPoint, QRect
from PyQt5.QtGui import QPolygon

from src.core import rust_bridge as bridge
from src.core import rust_geometry as rg
from src.core.project_archive import read_project_archive
from src.ui.main_window import FullPageTranslateWorker


ROOT = Path(__file__).resolve().parents[1]
QC_ARCHIVE = ROOT / "Manga" / "QC_auto" / "QC_auto.manga_proj"


@pytest.fixture
def rust_active(monkeypatch):
    monkeypatch.delenv("MANGATRANSLATE_DISABLE_RUST", raising=False)
    monkeypatch.delenv("MANGATRANSLATE_DISABLE_RUST_GEOMETRY", raising=False)
    bridge._probe.cache_clear()
    mod = bridge.get_rust_module("geometry")
    if mod is None:
        pytest.skip("mangatranslate_rs not installed")
    yield mod
    bridge._probe.cache_clear()


def test_geometry_primitives_parity(rust_active):
    rects = [
        (0, 0, 100, 100),
        (5, 5, 90, 90),
        (-10, -20, 40, 50),
        (800, 1180, 100, 100),
        (200, 200, 0, 10),
        (150, 10, 40, 30),
        (150, 15, 40, 30),
        (10, 90, 50, 20),
    ]
    for r in rects:
        assert rg.clamp_rect(r, 836, 1200) == rg._py_clamp_rect(r, 836, 1200)
        assert rg.clamp_rect(r, 10, 10) == rg._py_clamp_rect(r, 10, 10)

    for a in rects:
        for b in rects:
            assert rg.rect_distance(a, b) == pytest.approx(rg._py_rect_distance(a, b))
            for strict in (False, True):
                for gap in (0.0, 10.0, 40.0):
                    assert rg.rects_should_merge(a, b, strict, gap) == rg._py_rects_should_merge(a, b, strict, gap)

    for args in [(0, 10, 5, 15), (0, 10, 10, 20), (5, 5, 0, 10), (-5, 5, -2, 8)]:
        assert rg.axis_overlap_ratio(*args) == pytest.approx(rg._py_axis_overlap_ratio(*args))

    for strict in (False, True):
        assert rg.cluster_text_boxes(rects, 836, 1200, strict=strict) == rg._py_cluster_text_boxes(rects, 836, 1200, strict)
    assert rg.cluster_text_boxes([], 836, 1200, False) == []

    # Tie-breaking on equal area & confidence scores
    tie_rects = [(10, 10, 40, 40), (10, 10, 40, 40), (200, 200, 40, 40)]
    assert rg.dedupe_region_indices(tie_rects, None, 0.6) == rg._py_dedupe_region_indices(tie_rects, None, 0.6)
    assert rg.dedupe_region_indices(rects, None, 0.6) == rg._py_dedupe_region_indices(rects, None, 0.6)
    scores = [0.2, 0.9, 0.5, 0.9, 0.1, 0.7, 0.7, 0.4]
    assert rg.dedupe_region_indices(rects, scores, 0.6) == rg._py_dedupe_region_indices(rects, scores, 0.6)

    assert rg.sort_reading_order_indices(rects, 80) == rg._py_sort_reading_order_indices(rects, 80)
    assert rg.polygon_bounding_rect([]) == (0, 0, 0, 0)
    assert rg.polygon_bounding_rect([(10, 20), (-5, 40), (30, 15)]) == (-5, 15, 36, 26)

    pts = [(10.2, 20.5), (-3.5, 40.4), (835.7, 1199.9)]
    for dx, dy in [(1.3, -2.5), (-10.0, 5.5), (0.0, 0.0)]:
        assert rg.transform_polygon_delta(pts, dx, dy, 836, 1200) == rg._py_transform_polygon_delta(pts, dx, dy, 836, 1200)
        assert rg.transform_polygon_delta(pts, dx, dy, None, None) == rg._py_transform_polygon_delta(pts, dx, dy, None, None)
    assert rg.transform_polygon_scale(pts, 100.0, 200.0, 80.0, 60.0, 120.0, 45.0, 836, 1200) == rg._py_transform_polygon_scale(
        pts, 100.0, 200.0, 80.0, 60.0, 120.0, 45.0, 836, 1200
    )


def test_bubble_layout_and_003_006_parity(rust_active):
    cases = [
        ((595, 775, 173, 93), (723, 799, 25, 46)),
        ((111, 152, 181, 107), (240, 176, 25, 69)),
        ((403, 645, 117, 91), (477, 672, 20, 36)),
        ((20, 10, 100, 160), (50, 40, 40, 20)),
        ((290, 108, 230, 186), (387, 163, 93, 134)),
        ((20, 10, 140, 120), (76, 40, 20, 70)),
        ((20, 10, 140, 120), (0, 0, 0, 0)),
        ((1, 761, 78, 286), (45, 763, 32, 282)),
        ((10, 10, 100, 100), (5, 5, 100, 100)),
        ((10, 10, 100, 100), (15, 15, 100, 100)),
    ]
    for layout, source in cases:
        assert rg.anchor_bubble_rect(layout, source) == rg._py_anchor_bubble_rect(layout, source)
        assert FullPageTranslateWorker._anchor_bubble_rect(QRect(*layout), QRect(*source)) == QRect(
            *rg._py_anchor_bubble_rect(layout, source)
        )

    instances = [(20, 20, 20, 30), (80, 20, 20, 30), (200, 200, 25, 40), (205, 260, 25, 40), (500, 500, 30, 30)]
    bubbles = [(0, 0, 120, 80), (180, 180, 80, 160)]
    panels = [(0, 0, 100, 80), (180, 180, 120, 200)]
    assert rg.partition_bubble_rects(instances, bubbles, panels) == rg._py_partition_bubble_rects(instances, bubbles, panels)
    assert rg.partition_bubble_rects(instances, [], panels) == rg._py_partition_bubble_rects(instances, [], panels)

    for r, inst in [((0, 0, 120, 80), (20, 20, 30, 40)), ((0, 0, 12, 12), (2, 2, 10, 10)), ((820, 1180, 40, 40), (825, 1185, 20, 20))]:
        assert rg.finalize_bubble_rect(r, inst, 836, 1200) == rg._py_finalize_bubble_rect(r, inst, 836, 1200)

    ext = [(0, 0, 300, 100), (0, 0, 50, 200), (0, 0, 50, 50), (10, 10, 0, 40)]
    assert rg.split_extended_bubble_rects(ext, 2.5) == rg._py_split_extended_bubble_rects(ext, 2.5)


def test_typesetting_calculations_parity(rust_active):
    for rect in [(0.0, 0.0, 20.0, 20.0), (0.0, 0.0, 80.0, 80.0), (5.0, 5.0, 120.0, 100.0), (0.0, 0.0, 220.0, 260.0)]:
        for margins in [(0.0, 0.0, 0.0, 0.0), (5.0, 5.0, 5.0, 5.0), (12.0, 8.0, 12.0, 8.0)]:
            for tlen in (0, 5, 20, 60):
                assert rg.compute_usable_text_box(rect, margins, 0.84, tlen) == pytest.approx(
                    rg._py_compute_usable_text_box(rect, margins, 0.84, tlen)
                )

    for clen in (0, 4, 6, 10, 12, 18, 25, 40, 80):
        assert rg.compute_auto_font_bounds(110.0, 120.0, clen, 7.0, 64.0) == pytest.approx(
            rg._py_compute_auto_font_bounds(110.0, 120.0, clen, 7.0, 64.0)
        )
        assert rg.compute_density_expansion_targets(clen, max(1, clen // 3)) == pytest.approx(
            rg._py_compute_density_expansion_targets(clen, max(1, clen // 3))
        )

    for w, h, has_poly in [(60, 60, True), (100, 100, True), (140, 160, False), (210, 190, True)]:
        r_read, r_max, r_margins = rg.compute_full_page_typography_limits(836.0, 100.0, w, h, has_poly, (0, 0, 0, 0))
        p_read, p_max, p_margins = rg._py_compute_full_page_typography_limits(836.0, 100.0, w, h, has_poly, (0, 0, 0, 0))
        assert (r_read, r_max) == pytest.approx((p_read, p_max))
        assert r_margins == p_margins

    col_rects = [(0, 0, 50, 50), (49, 49, 50, 50), (101, 0, 30, 30), (200, 200, 0, 10)]
    for pad in (0, 2, 10):
        assert rg.check_rect_collisions(col_rects, pad) == rg._py_check_rect_collisions(col_rects, pad)

    for cw, ch in [(99.0, 80.0), (101.0, 80.0), (101.1, 80.0), (50.0, 80.1)]:
        assert rg.check_text_overflow(cw, ch, 100.0, 80.0, 1.0) == rg._py_check_text_overflow(cw, ch, 100.0, 80.0, 1.0)


@pytest.mark.skipif(not QC_ARCHIVE.exists(), reason="Local QC archive not present")
def test_qc_archive_pages_003_and_006_parity(rust_active):
    data, _ = read_project_archive(str(QC_ARCHIVE))
    for page in ("003.jpg", "006.jpg"):
        areas = data["typeset_data"][page]["areas"]
        rects = [(a["rect"]["x"], a["rect"]["y"], a["rect"]["width"], a["rect"]["height"]) for a in areas]
        assert rg.sort_reading_order_indices(rects, 80) == rg._py_sort_reading_order_indices(rects, 80)
        assert rg.dedupe_region_indices(rects, None, 0.6) == rg._py_dedupe_region_indices(rects, None, 0.6)
        assert rg.check_rect_collisions(rects, 0) == rg._py_check_rect_collisions(rects, 0)
        for a, rt in zip(areas, rects):
            poly = [(int(p[0]), int(p[1])) for p in a.get("polygon", [])]
            bbox = rg.polygon_bounding_rect(poly)
            assert bbox == rg._py_polygon_bounding_rect(poly)
            assert rg.anchor_bubble_rect(rt, bbox) == rg._py_anchor_bubble_rect(rt, bbox)
            tlen = len("".join((a.get("text") or "").split()))
            assert rg.compute_usable_text_box(tuple(float(v) for v in rt), (0.0, 0.0, 0.0, 0.0), 0.84, tlen) == pytest.approx(
                rg._py_compute_usable_text_box(tuple(float(v) for v in rt), (0.0, 0.0, 0.0, 0.0), 0.84, tlen)
            )


def test_geometry_fallback_switches_and_errors(monkeypatch):
    monkeypatch.setenv("MANGATRANSLATE_DISABLE_RUST", "1")
    assert bridge.get_rust_module("geometry") is None
    assert rg.anchor_bubble_rect((595, 775, 173, 93), (723, 799, 25, 46)) == rg._py_anchor_bubble_rect(
        (595, 775, 173, 93), (723, 799, 25, 46)
    )

    monkeypatch.delenv("MANGATRANSLATE_DISABLE_RUST", raising=False)
    monkeypatch.setenv("MANGATRANSLATE_DISABLE_RUST_GEOMETRY", "1")
    assert bridge.get_rust_module("geometry") is None
    assert rg.check_rect_collisions([(0, 0, 10, 10), (5, 5, 10, 10)], 0) == [(0, 1)]

    monkeypatch.delenv("MANGATRANSLATE_DISABLE_RUST_GEOMETRY", raising=False)
    failing_mod = SimpleNamespace(
        anchor_bubble_rect=Mock(side_effect=RuntimeError("boom")),
        compute_usable_text_box=Mock(side_effect=ValueError("bad")),
    )
    monkeypatch.setattr(rg, "get_rust_module", lambda name: failing_mod)
    assert rg.anchor_bubble_rect((595, 775, 173, 93), (723, 799, 25, 46)) == rg._py_anchor_bubble_rect(
        (595, 775, 173, 93), (723, 799, 25, 46)
    )
    assert rg.compute_usable_text_box((0.0, 0.0, 100.0, 100.0), (5.0, 5.0, 5.0, 5.0), 0.84, 15) == rg._py_compute_usable_text_box(
        (0.0, 0.0, 100.0, 100.0), (5.0, 5.0, 5.0, 5.0), 0.84, 15
    )

"""Offline benchmark comparing Python/OpenCV vs Rust Hybrid image processing engine."""
import json
from pathlib import Path
import statistics
import sys
from time import perf_counter

import cv2
import numpy as np
from PyQt5.QtGui import QPolygon

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.core import rust_bridge as bridge
from src.core import rust_imaging as ri
from src.core.project_archive import read_project_archive
from src.ui.main_window import TypesetArea


def _measure(fn, repeats=5):
    fn()  # warmup
    samples = []
    for _ in range(repeats):
        t0 = perf_counter()
        fn()
        samples.append((perf_counter() - t0) * 1000.0)
    return round(statistics.median(samples), 3), round(min(samples), 3), round(max(samples), 3)


def main():
    rust_mod = bridge.get_rust_module("imaging")
    if rust_mod is None:
        raise SystemExit(f"Rust imaging unavailable: {bridge.get_rust_backend_status()}")

    qc_path = ROOT / "Manga" / "QC_auto" / "QC_auto.manga_proj"
    if not qc_path.exists():
        raise SystemExit(f"Missing QC archive: {qc_path}")

    data, _ = read_project_archive(str(qc_path))
    pages = []
    zones = []
    for name, rec in sorted(data["typeset_data"].items()):
        orig = cv2.imread(str(qc_path.parent / name))
        source = [TypesetArea.from_payload(item) for item in rec["areas"]]
        polygons = [a.get_cleanup_polygon() or QPolygon(a.get_cleanup_rect()) for a in source]
        rects = [a.get_text_rect() for a in source]
        pages.append((name, orig, polygons, rects))
        gray = cv2.cvtColor(orig, cv2.COLOR_BGR2GRAY)
        for p in polygons:
            r = p.boundingRect()
            x1, y1 = max(0, r.x() - 40), max(0, r.y() - 40)
            x2, y2 = min(orig.shape[1], r.x() + r.width() + 40), min(orig.shape[0], r.y() + r.height() + 40)
            zones.append((gray[y1:y2, x1:x2] >= 200).astype(np.uint8))

    # Pre-verify bit-exact equality on all 10 QC pages
    py_masks = []
    rs_masks = []
    for name, orig, polygons, rects in pages:
        m_py, d_py = ri._py_build_text_pixel_mask(orig, polygons, expanded_rects=rects, inpaint_padding=5)
        m_rs, d_rs = ri.build_text_pixel_mask(orig, polygons, expanded_rects=rects, inpaint_padding=5)
        assert np.array_equal(m_py, m_rs), f"Mask mismatch on {name}"
        assert (d_py is None) == (d_rs is None)
        if d_py is not None:
            assert np.array_equal(d_py, d_rs), f"direct_bgr mismatch on {name}"
        py_masks.append(m_py)
        rs_masks.append(m_rs)

    # Buffer copy comparison across 10 full pages
    py_copy_med, py_copy_min, py_copy_max = _measure(
        lambda: [p[1].tobytes() and p[1].copy() for p in pages]
    )
    rs_out_bufs = [np.empty(p[1].shape[:2], dtype=np.uint8) for p in pages]
    rs_buf_med, rs_buf_min, rs_buf_max = _measure(
        lambda: [rust_mod.bgr_to_gray_into(p[1], ob) for p, ob in zip(pages, rs_out_bufs)]
    )

    sample_rgb = pages[0][1]
    sample_mask = py_masks[0]
    filled_rgb = np.full_like(sample_rgb, 240)
    # Use a non-empty mask for ROI prep benchmarking
    prep_masks = []
    for m in py_masks:
        if np.any(m):
            prep_masks.append(m)
        else:
            syn = np.zeros_like(m)
            syn[120:220, 120:260] = 255
            syn[700:820, 500:660] = 255
            prep_masks.append(syn)

    ops = [
        ("bgr_to_gray (10 pages)",
         lambda: [ri._py_bgr_to_gray(p[1]) for p in pages],
         lambda: [ri.bgr_to_gray(p[1]) for p in pages]),
        ("bgr_to_rgb (10 pages)",
         lambda: [ri._py_bgr_to_rgb(p[1]) for p in pages],
         lambda: [ri.bgr_to_rgb(p[1]) for p in pages]),
        ("crop_roi_u8 swap_rb (10 ROIs)",
         lambda: [ri._py_crop_roi_u8(p[1], 120, 180, 560, 740, swap_rb=True) for p in pages],
         lambda: [ri.crop_roi_u8(p[1], 120, 180, 560, 740, swap_rb=True) for p in pages]),
        ("safe_bubble_interior (72 crops)",
         lambda: [ri._py_safe_bubble_interior(z) for z in zones],
         lambda: [ri.safe_bubble_interior(z) for z in zones]),
        ("build_text_pixel_mask (10 QC pages)",
         lambda: [ri._py_build_text_pixel_mask(p[1], p[2], expanded_rects=p[3], inpaint_padding=5) for p in pages],
         lambda: [ri.build_text_pixel_mask(p[1], p[2], expanded_rects=p[3], inpaint_padding=5) for p in pages]),
        ("extract_page_inpaint_rois (10 masks)",
         lambda: [ri._py_extract_page_inpaint_rois(m, 48) for m in prep_masks],
         lambda: [ri.extract_page_inpaint_rois(m, 48) for m in prep_masks]),
        ("merge_boxes_into_rois (10 masks)",
         lambda: [ri._py_merge_boxes_into_rois(m, 80, 160) for m in prep_masks],
         lambda: [ri.merge_boxes_into_rois(m, 80, 160) for m in prep_masks]),
        ("pad_img_to_modulo 8/sq512 (10 pages)",
         lambda: [ri._py_pad_img_to_modulo(p[1], 1200, 840) for p in pages],
         lambda: [ri.pad_img_to_modulo(p[1], 1200, 840) for p in pages]),
        ("composite_unmasked (10 pages)",
         lambda: [ri._py_composite_unmasked(sample_rgb, m, filled_rgb) for m in prep_masks],
         lambda: [ri.composite_unmasked(sample_rgb, m, filled_rgb) for m in prep_masks]),
    ]

    report = [
        dict(
            op="buffer_baseline (copy+tobytes vs in-place gray)",
            python_ms=dict(median=py_copy_med, min=py_copy_min, max=py_copy_max),
            rust_ms=dict(median=rs_buf_med, min=rs_buf_min, max=rs_buf_max),
            speedup_x=round(py_copy_med / rs_buf_med, 2) if rs_buf_med > 0 else None,
        )
    ]
    print(f"buffer_baseline (np copy+tobytes vs Rust in-place PyBuffer gray): Python {py_copy_med:.3f} ms [{py_copy_min:.3f}-{py_copy_max:.3f}] | Rust {rs_buf_med:.3f} ms [{rs_buf_min:.3f}-{rs_buf_max:.3f}] | {report[0]['speedup_x']}x")

    for label, py_fn, rs_fn in ops:
        py_med, py_min, py_max = _measure(py_fn)
        rs_med, rs_min, rs_max = _measure(rs_fn)
        speedup = round(py_med / rs_med, 2) if rs_med > 0 else None
        report.append(dict(
            op=label,
            python_ms=dict(median=py_med, min=py_min, max=py_max),
            rust_ms=dict(median=rs_med, min=rs_min, max=rs_max),
            speedup_x=speedup,
        ))
        print(f"{label}: Python {py_med:.3f} ms [{py_min:.3f}-{py_max:.3f}] | Rust {rs_med:.3f} ms [{rs_min:.3f}-{rs_max:.3f}] | {speedup}x")

    if len(sys.argv) > 1:
        Path(sys.argv[1]).write_text(json.dumps(report, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()

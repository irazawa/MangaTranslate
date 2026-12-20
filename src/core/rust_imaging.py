"""Optional Rust image processing & inpainting-prep dispatch with Python/OpenCV fallback."""
from __future__ import annotations

import cv2
import numpy as np
from PyQt5.QtCore import QRect

from src.core.rust_bridge import get_rust_module


def _get_imaging_fn(func_name: str):
    module = get_rust_module("imaging")
    if module is None:
        return None
    return getattr(module, func_name, None)


def _as_contig_u8(arr: np.ndarray) -> np.ndarray:
    if arr.dtype == np.uint8 and arr.flags["C_CONTIGUOUS"]:
        return arr
    return np.ascontiguousarray(arr, dtype=np.uint8)


def _rect_tuple(rect: QRect) -> tuple[int, int, int, int]:
    return (rect.x(), rect.y(), rect.width(), rect.height())


# ---------------------------------------------------------------------------
# Batch 3A: Image buffer & conversion
# ---------------------------------------------------------------------------

def _py_bgr_to_gray(bgr: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)


def bgr_to_gray(bgr: np.ndarray) -> np.ndarray:
    fn = _get_imaging_fn("bgr_to_gray_into")
    if fn is not None and isinstance(bgr, np.ndarray) and bgr.ndim == 3 and bgr.shape[2] == 3 and bgr.dtype == np.uint8:
        try:
            src = _as_contig_u8(bgr)
            out = np.empty(src.shape[:2], dtype=np.uint8)
            fn(src, out)
            return out
        except Exception:
            pass
    return _py_bgr_to_gray(bgr)


def _py_bgr_to_rgb(bgr: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)


def bgr_to_rgb(bgr: np.ndarray) -> np.ndarray:
    fn = _get_imaging_fn("bgr_to_rgb_into")
    if fn is not None and isinstance(bgr, np.ndarray) and bgr.ndim == 3 and bgr.shape[2] == 3 and bgr.dtype == np.uint8:
        try:
            src = _as_contig_u8(bgr)
            out = np.empty_like(src)
            fn(src, out)
            return out
        except Exception:
            pass
    return _py_bgr_to_rgb(bgr)


def _py_crop_roi_u8(src: np.ndarray, x1: int, y1: int, x2: int, y2: int, swap_rb: bool = False) -> np.ndarray:
    roi = src[y1:y2, x1:x2]
    if swap_rb:
        return cv2.cvtColor(roi, cv2.COLOR_BGR2RGB)
    return np.ascontiguousarray(roi)


def crop_roi_u8(src: np.ndarray, x1: int, y1: int, x2: int, y2: int, swap_rb: bool = False) -> np.ndarray:
    fn = _get_imaging_fn("crop_roi_u8_into")
    if fn is not None and isinstance(src, np.ndarray) and src.ndim == 3 and src.shape[2] == 3 and src.dtype == np.uint8:
        try:
            csrc = _as_contig_u8(src)
            out = np.empty((y2 - y1, x2 - x1, 3), dtype=np.uint8)
            fn(csrc, int(x1), int(y1), int(x2), int(y2), bool(swap_rb), out)
            return out
        except Exception:
            pass
    return _py_crop_roi_u8(src, x1, y1, x2, y2, swap_rb=swap_rb)


def _py_clamp_expanded_rect_to_bubble_lobe(
    gray: np.ndarray,
    instance: tuple[int, int, int, int],
    expanded: tuple[int, int, int, int],
    img_w: int,
    img_h: int,
) -> tuple[int, int, int, int]:
    inst = QRect(*instance)
    exp = QRect(*expanded)
    x1 = max(0, min(inst.x(), exp.x()))
    y1 = max(0, min(inst.y(), exp.y()))
    x2 = min(img_w, max(inst.x() + inst.width(), exp.x() + exp.width()))
    y2 = min(img_h, max(inst.y() + inst.height(), exp.y() + exp.height()))
    if x2 - x1 < 12 or y2 - y1 < 12:
        return expanded
    crop = gray[y1:y2, x1:x2]
    ix1, iy1 = max(0, inst.x() - x1), max(0, inst.y() - y1)
    ix2 = min(x2 - x1, inst.x() + inst.width() - x1)
    iy2 = min(y2 - y1, inst.y() + inst.height() - y1)
    if ix2 <= ix1 or iy2 <= iy1:
        return expanded
    inner_area = max(1, (iy2 - iy1) * (ix2 - ix1))
    zone = None
    for thresh_val, is_bright in ((200, True), (55, False)):
        binary = ((crop >= thresh_val) if is_bright else (crop <= thresh_val)).astype(np.uint8)
        _n, lbl, _st, _ = cv2.connectedComponentsWithStats(binary, connectivity=8)
        inner = lbl[iy1:iy2, ix1:ix2]
        vals, counts = np.unique(inner[inner > 0], return_counts=True)
        if len(vals):
            best_i = int(counts.argmax())
            if int(counts[best_i]) >= 0.30 * inner_area:
                zone = (lbl == int(vals[best_i])).astype(np.uint8)
                break
    if zone is None:
        return expanded
    band_y = zone[iy1:iy2, :]
    xs = np.where(band_y.mean(axis=0) >= 0.5)[0]
    band_x = zone[:, ix1:ix2]
    ys = np.where(band_x.mean(axis=1) >= 0.5)[0]
    if xs.size == 0 or ys.size == 0:
        return expanded
    lobe_rect = QRect(
        int(xs.min() + x1),
        int(ys.min() + y1),
        int(xs.max() - xs.min() + 1),
        int(ys.max() - ys.min() + 1),
    )
    clamped = exp.intersected(lobe_rect)
    return _rect_tuple(clamped.united(inst)) if not clamped.isEmpty() else expanded


def clamp_expanded_rect_to_bubble_lobe(
    gray: np.ndarray,
    instance: tuple[int, int, int, int],
    expanded: tuple[int, int, int, int],
    img_w: int,
    img_h: int,
) -> tuple[int, int, int, int]:
    fn = _get_imaging_fn("clamp_expanded_rect_to_bubble_lobe")
    if fn is not None and isinstance(gray, np.ndarray) and gray.ndim == 2 and gray.dtype == np.uint8:
        try:
            cgray = _as_contig_u8(gray)
            return fn(cgray, instance, expanded, int(img_w), int(img_h))
        except Exception:
            pass
    return _py_clamp_expanded_rect_to_bubble_lobe(gray, instance, expanded, int(img_w), int(img_h))


# ---------------------------------------------------------------------------
# Batch 3B: Mask generation & morphology
# ---------------------------------------------------------------------------

def _py_safe_bubble_interior(zone: np.ndarray, close_k=None, erode_k=None) -> np.ndarray:
    if erode_k is None:
        erode_k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9))
    zpad = np.pad((zone > 0).astype(np.uint8) * 255, 16, mode="constant", constant_values=0)
    inv0 = np.where(zpad > 0, 0, 255).astype(np.uint8)
    ff0 = np.zeros((inv0.shape[0] + 2, inv0.shape[1] + 2), dtype=np.uint8)
    cv2.floodFill(inv0, ff0, (0, 0), 128)
    z_solid = np.where(inv0 == 128, 0, 255).astype(np.uint8)
    return cv2.erode(z_solid, erode_k)[16:-16, 16:-16]


def safe_bubble_interior(zone: np.ndarray, close_k=None, erode_k=None) -> np.ndarray:
    if close_k is None and erode_k is None:
        fn = _get_imaging_fn("safe_bubble_interior_into")
        if fn is not None and isinstance(zone, np.ndarray) and zone.ndim == 2 and zone.dtype in (np.uint8, np.bool_):
            try:
                czone = _as_contig_u8(zone)
                out = np.empty(czone.shape, dtype=np.uint8)
                fn(czone, out)
                return out
            except Exception:
                pass
    return _py_safe_bubble_interior(zone, close_k=close_k, erode_k=erode_k)


def _py_find_enclosed_mask_holes(binary_mask: np.ndarray) -> np.ndarray | None:
    if binary_mask is None or binary_mask.size == 0 or not np.any(binary_mask):
        return None
    h, w = binary_mask.shape[:2]
    inv = np.full((h + 2, w + 2), 255, dtype=np.uint8)
    inv[1:-1, 1:-1][binary_mask > 0] = 0
    ff_mask = np.zeros((h + 4, w + 4), dtype=np.uint8)
    cv2.floodFill(inv, ff_mask, (0, 0), 0)
    holes = inv[1:-1, 1:-1]
    return holes if np.any(holes) else None


def find_enclosed_mask_holes(binary_mask: np.ndarray) -> np.ndarray | None:
    if binary_mask is None or binary_mask.size == 0:
        return None
    fn = _get_imaging_fn("find_enclosed_mask_holes_into")
    if fn is not None and isinstance(binary_mask, np.ndarray) and binary_mask.ndim == 2 and binary_mask.dtype in (np.uint8, np.bool_):
        try:
            cbm = _as_contig_u8(binary_mask)
            out = np.empty(cbm.shape, dtype=np.uint8)
            any_hole = fn(cbm, out)
            return out if any_hole else None
        except Exception:
            pass
    return _py_find_enclosed_mask_holes(binary_mask)


def _py_score_text_block(gray: np.ndarray, block_rect: tuple[int, int, int, int]) -> float:
    gh, gw = gray.shape[:2]
    bx, by, bw, bh = block_rect
    x1 = max(0, bx)
    y1 = max(0, by)
    x2 = min(gw, bx + bw)
    y2 = min(gh, by + bh)
    if x2 - x1 < 8 or y2 - y1 < 8:
        return 0.0
    crop = gray[y1:y2, x1:x2]
    background = float(np.median(crop))
    strokes = (np.abs(crop.astype(np.int16) - background) > 60).astype(np.uint8)
    total_px = int(strokes.sum())
    if total_px < 20:
        return 0.0
    num, _labels, stats, _cent = cv2.connectedComponentsWithStats(strokes, connectivity=8)
    letter_px = 0
    letters = 0
    for i in range(1, num):
        cbw, cbh, area = int(stats[i, 2]), int(stats[i, 3]), int(stats[i, 4])
        if area < 10:
            continue
        fill = area / max(1, cbw * cbh)
        elongation = max(cbw, cbh) / max(1, min(cbw, cbh))
        if fill < 0.28 or elongation > 8:
            continue
        letters += 1
        letter_px += area
    if letters < 2:
        return 0.0
    coverage = letter_px / max(1, (y2 - y1) * (x2 - x1))
    if coverage < 0.02 or coverage > 0.75:
        return 0.0
    purity = letter_px / total_px
    return purity if purity >= 0.45 else 0.0


def score_text_block(gray: np.ndarray, block_rect: tuple[int, int, int, int]) -> float:
    fn = _get_imaging_fn("score_text_block")
    if fn is not None and isinstance(gray, np.ndarray) and gray.ndim == 2 and gray.dtype == np.uint8:
        try:
            cgray = _as_contig_u8(gray)
            return float(fn(cgray, block_rect))
        except Exception:
            pass
    return _py_score_text_block(gray, block_rect)


def _apply_adaptive_polygon_fallback(
    mask: np.ndarray,
    gray: np.ndarray,
    polygon,
    kernel: np.ndarray,
    h: int,
    w: int,
) -> None:
    rect = polygon.boundingRect()
    bx1 = max(0, rect.x())
    by1 = max(0, rect.y())
    bx2 = min(w, rect.x() + rect.width())
    by2 = min(h, rect.y() + rect.height())
    if bx2 - bx1 < 4 or by2 - by1 < 4:
        return
    crop_tight = gray[by1:by2, bx1:bx2]
    block_size = min(31, (min(crop_tight.shape) // 2) * 2 + 1)
    if block_size < 3:
        return
    thresh_type = cv2.THRESH_BINARY_INV if crop_tight.mean() >= 128 else cv2.THRESH_BINARY
    local = cv2.adaptiveThreshold(
        crop_tight, 255, cv2.ADAPTIVE_THRESH_MEAN_C, thresh_type, block_size, 9
    )
    poly_mask = np.zeros_like(local)
    pts = np.array([[p.x() - bx1, p.y() - by1] for p in polygon], dtype=np.int32)
    cv2.fillPoly(poly_mask, [pts], 255)
    local = cv2.bitwise_and(local, poly_mask)
    dil_local = cv2.dilate(local, kernel, iterations=2)
    mask[by1:by2, bx1:bx2] = cv2.bitwise_or(mask[by1:by2, bx1:bx2], dil_local)


def _py_build_text_pixel_mask(
    cv_image: np.ndarray,
    polygons,
    expanded_rects=None,
    inpaint_padding: int = 5,
) -> tuple[np.ndarray, np.ndarray | None]:
    h, w = cv_image.shape[:2]
    mask = np.zeros((h, w), dtype=np.uint8)
    gray = cv2.cvtColor(cv_image, cv2.COLOR_BGR2GRAY)
    pad = max(3, int(inpaint_padding))
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (pad, pad))
    close_k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (17, 17))
    erode_k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9))
    link_k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15, 15))

    direct_bgr = cv_image.copy()
    direct_any = False

    for idx, polygon in enumerate(polygons):
        rect = polygon.boundingRect()
        bx1 = max(0, rect.x())
        by1 = max(0, rect.y())
        bx2 = min(w, rect.x() + rect.width())
        by2 = min(h, rect.y() + rect.height())
        if bx2 - bx1 < 4 or by2 - by1 < 4:
            continue

        ex1, ey1, ex2, ey2 = bx1, by1, bx2, by2
        if expanded_rects and idx < len(expanded_rects) and expanded_rects[idx] is not None:
            erect = expanded_rects[idx]
            ex1 = max(0, min(bx1, erect.x()))
            ey1 = max(0, min(by1, erect.y()))
            ex2 = min(w, max(bx2, erect.x() + erect.width()))
            ey2 = min(h, max(by2, erect.y() + erect.height()))

        pad_ctx = max(40, min(112, max(bx2 - bx1, by2 - by1)))
        x1, y1 = max(0, ex1 - pad_ctx), max(0, ey1 - pad_ctx)
        x2, y2 = min(w, ex2 + pad_ctx), min(h, ey2 + pad_ctx)
        crop = gray[y1:y2, x1:x2]
        inner_area = max(1, (by2 - by1) * (bx2 - bx1))

        zone = None
        is_bright = True
        for thresh_val, bright_flag in ((200, True), (55, False)):
            binary = ((crop >= thresh_val) if bright_flag else (crop <= thresh_val)).astype(np.uint8)
            _n, lbl, st_lbl, _ = cv2.connectedComponentsWithStats(binary, connectivity=8)
            inner = lbl[by1 - y1:by2 - y1, bx1 - x1:bx2 - x1]
            vals, counts = np.unique(inner[inner > 0], return_counts=True)
            if len(vals):
                best_i = int(counts.argmax())
                best_lbl = int(vals[best_i])
                best_cnt = int(counts[best_i])
                comp_area = int(st_lbl[best_lbl, cv2.CC_STAT_AREA])
                if best_cnt >= 0.30 * inner_area or (
                    best_cnt >= 0.12 * inner_area and comp_area >= 1.6 * inner_area
                ):
                    zone = (lbl == best_lbl).astype(np.uint8)
                    is_bright = bright_flag
                    break

        if zone is not None:
            zint_raw = _py_safe_bubble_interior(zone, close_k=close_k, erode_k=erode_k)
            _nz, lbl_z, _stz, _ = cv2.connectedComponentsWithStats((zint_raw > 0).astype(np.uint8), connectivity=8)
            z_inner = lbl_z[by1 - y1:by2 - y1, bx1 - x1:bx2 - x1]
            z_vals = z_inner[z_inner > 0]
            if len(z_vals):
                zv, zc = np.unique(z_vals, return_counts=True)
                main_zid = int(zv[int(zc.argmax())])
                zint = np.where(lbl_z == main_zid, 255, 0).astype(np.uint8)
            else:
                zint = np.where(zint_raw > 0, 255, 0).astype(np.uint8)

            zone_vals = crop[zone > 0]
            is_flat_bubble = False
            zone_med = 255.0 if is_bright else 0.0
            if zone_vals.size > 0:
                q25, zone_med, q75 = np.percentile(zone_vals, [25, 50, 75])
                is_flat_bubble = ((q75 - q25) <= 12.0)

            if is_bright:
                stroke_thresh = 220 if (is_flat_bubble and zone_med >= 242.0) else 195
                all_dark = ((crop < stroke_thresh) & (zint > 0)).astype(np.uint8)
            else:
                stroke_thresh = 45 if (is_flat_bubble and zone_med <= 15.0) else 60
                all_dark = ((crop > stroke_thresh) & (zint > 0)).astype(np.uint8)

            n_s, lbl_s, st_s, _ = cv2.connectedComponentsWithStats(all_dark, connectivity=8)
            if n_s <= 1:
                continue

            poly_win = np.zeros_like(zint)
            px1 = max(0, bx1 - x1 - 4)
            py1 = max(0, by1 - y1 - 4)
            px2 = min(x2 - x1, bx2 - x1 + 4)
            py2 = min(y2 - y1, by2 - y1 + 4)
            poly_win[py1:py2, px1:px2] = 1

            seed_ids = {int(c) for c in np.unique(lbl_s[(poly_win > 0) & (lbl_s > 0)]) if c > 0}
            selected_ids = set(seed_ids)

            ch, cw = zone.shape[:2]
            zint_area = int(np.count_nonzero(zint))
            border_touches = (
                int(np.count_nonzero(zone[0, :])) + int(np.count_nonzero(zone[-1, :]))
                + int(np.count_nonzero(zone[:, 0])) + int(np.count_nonzero(zone[:, -1]))
            )

            if selected_ids and border_touches <= 8:
                seed_mask = np.isin(lbl_s, list(selected_ids)).astype(np.uint8) * 255
                for _hop in range(1):
                    frontier = cv2.dilate(seed_mask, link_k)
                    frontier[zint == 0] = 0
                    new_ids = {int(c) for c in np.unique(lbl_s[(frontier > 0) & (lbl_s > 0)]) if c > 0} - selected_ids
                    if not new_ids:
                        break
                    selected_ids |= new_ids
                    seed_mask = np.isin(lbl_s, list(selected_ids)).astype(np.uint8) * 255

            win_area = max(1, (px2 - px1) * (py2 - py1))
            sealed = (
                border_touches <= 2
                and 0 < zint_area < 0.85 * ch * cw
                and win_area >= 0.12 * zint_area
            )
            if sealed:
                for ci in range(1, n_s):
                    if int(st_s[ci, cv2.CC_STAT_AREA]) < 0.45 * zint_area:
                        selected_ids.add(ci)

            allowed_margin = max(8, pad * 2)
            if sealed and is_flat_bubble and seed_ids:
                allowed_margin = max(allowed_margin, min(32, min(bx2 - bx1, by2 - by1) * 2 // 3))
            ax1 = max(0, bx1 - x1 - allowed_margin)
            ay1 = max(0, by1 - y1 - allowed_margin)
            ax2 = min(x2 - x1, bx2 - x1 + allowed_margin)
            ay2 = min(y2 - y1, by2 - y1 + allowed_margin)
            filtered_ids = set()
            for ci in selected_ids:
                cx, cy, cbw, cbh, _carea = (int(v) for v in st_s[ci])
                ix1, iy1 = max(cx, ax1), max(cy, ay1)
                ix2, iy2 = min(cx + cbw, ax2), min(cy + cbh, ay2)
                if ix2 <= ix1 or iy2 <= iy1:
                    continue
                if (ix2 - ix1) * (iy2 - iy1) >= 0.50 * max(1, cbw * cbh):
                    filtered_ids.add(ci)
            selected_ids = filtered_ids

            if not selected_ids:
                continue
            strokes = np.isin(lbl_s, list(selected_ids)).astype(np.uint8) * 255
            dil = cv2.dilate(strokes, kernel, iterations=2)
            dil[zint == 0] = 0
            clamp_mask = np.zeros_like(dil)
            cx1_c = max(0, ax1 - pad)
            cy1_c = max(0, ay1 - pad)
            cx2_c = min(x2 - x1, ax2 + pad)
            cy2_c = min(y2 - y1, ay2 + pad)
            clamp_mask[cy1_c:cy2_c, cx1_c:cx2_c] = 255
            dil[clamp_mask == 0] = 0
            if not dil.any():
                continue

            if is_flat_bubble:
                bgr_crop = direct_bgr[y1:y2, x1:x2]
                fill_bgr = np.median(bgr_crop[zone > 0], axis=0).astype(np.uint8)
                bgr_crop[dil > 0] = fill_bgr
                direct_any = True
                continue

            mask[y1:y2, x1:x2] = cv2.bitwise_or(mask[y1:y2, x1:x2], dil)
            continue

        _apply_adaptive_polygon_fallback(mask, gray, polygon, kernel, h, w)

    return mask, (direct_bgr if direct_any else None)


def build_text_pixel_mask(
    cv_image: np.ndarray,
    polygons,
    expanded_rects=None,
    inpaint_padding: int = 5,
) -> tuple[np.ndarray, np.ndarray | None]:
    fn = _get_imaging_fn("build_text_pixel_mask_into")
    if fn is not None and isinstance(cv_image, np.ndarray) and cv_image.ndim == 3 and cv_image.shape[2] == 3 and cv_image.dtype == np.uint8:
        try:
            src = _as_contig_u8(cv_image)
            h, w = src.shape[:2]
            poly_bboxes = [_rect_tuple(p.boundingRect()) for p in polygons]
            exp_list = []
            for idx in range(len(polygons)):
                if expanded_rects and idx < len(expanded_rects) and expanded_rects[idx] is not None:
                    exp_list.append(_rect_tuple(expanded_rects[idx]))
                else:
                    exp_list.append(None)
            pad = max(3, int(inpaint_padding))
            mask_out = np.empty((h, w), dtype=np.uint8)
            direct_out = np.empty((h, w, 3), dtype=np.uint8)
            direct_any, fallback_indices = fn(
                src, poly_bboxes, exp_list, pad, mask_out, direct_out
            )
            if fallback_indices:
                gray = cv2.cvtColor(src, cv2.COLOR_BGR2GRAY)
                kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (pad, pad))
                for idx in fallback_indices:
                    _apply_adaptive_polygon_fallback(mask_out, gray, polygons[idx], kernel, h, w)
            return mask_out, (direct_out if direct_any else None)
        except Exception:
            pass
    return _py_build_text_pixel_mask(
        cv_image, polygons, expanded_rects=expanded_rects, inpaint_padding=inpaint_padding
    )


# ---------------------------------------------------------------------------
# Batch 3C: Inpainting preparation
# ---------------------------------------------------------------------------

def _py_extract_page_inpaint_rois(mask: np.ndarray, pad_roi: int) -> tuple[int, list[tuple[int, int, int, int]], int]:
    nz_count = int(cv2.countNonZero(mask))
    if nz_count < 16:
        return nz_count, [], 0
    h, w = mask.shape[:2]
    grp_k = cv2.getStructuringElement(cv2.MORPH_RECT, (33, 33))
    grouped = cv2.dilate(mask, grp_k)
    num_c, _lbl, stats, _ = cv2.connectedComponentsWithStats(grouped, connectivity=8)
    rois = []
    total_roi_area = 0
    for ci in range(1, num_c):
        rx, ry, rw, rh, _area = (int(v) for v in stats[ci])
        x1 = max(0, rx - pad_roi)
        y1 = max(0, ry - pad_roi)
        x2 = min(w, rx + rw + pad_roi)
        y2 = min(h, ry + rh + pad_roi)
        if cv2.countNonZero(mask[y1:y2, x1:x2]) < 12:
            continue
        rois.append((x1, y1, x2, y2))
        total_roi_area += (x2 - x1) * (y2 - y1)
    return nz_count, rois, total_roi_area


def extract_page_inpaint_rois(mask: np.ndarray, pad_roi: int) -> tuple[int, list[tuple[int, int, int, int]], int]:
    fn = _get_imaging_fn("extract_page_inpaint_rois")
    if fn is not None and isinstance(mask, np.ndarray) and mask.ndim == 2 and mask.dtype == np.uint8:
        try:
            cmask = _as_contig_u8(mask)
            return fn(cmask, int(pad_roi))
        except Exception:
            pass
    return _py_extract_page_inpaint_rois(mask, int(pad_roi))


def _py_boxes_from_mask(mask: np.ndarray) -> list[list[int]]:
    binary = ((mask > 0).astype(np.uint8)) * 255
    num_labels, _, stats, _ = cv2.connectedComponentsWithStats(binary)
    boxes: list[list[int]] = []
    for i in range(1, num_labels):
        x, y, w, h, area = stats[i]
        if area > 0 and w > 0 and h > 0:
            boxes.append([int(x), int(y), int(x + w), int(y + h)])
    return boxes


def boxes_from_mask(mask: np.ndarray) -> list[list[int]]:
    fn = _get_imaging_fn("boxes_from_mask")
    if fn is not None and isinstance(mask, np.ndarray) and mask.ndim == 2 and mask.dtype in (np.uint8, np.bool_):
        try:
            cmask = _as_contig_u8(mask)
            return [list(b) for b in fn(cmask)]
        except Exception:
            pass
    return _py_boxes_from_mask(mask)


def _py_expand_crop_box(
    img_w: int,
    img_h: int,
    box: list[int],
    margin: int = 80,
    min_size: int = 160,
) -> tuple[int, int, int, int]:
    cx1, cy1, cx2, cy2 = [int(v) for v in box]
    cx = (cx1 + cx2) // 2
    cy = (cy1 + cy2) // 2
    l = max(cx1 - margin, 0)
    t = max(cy1 - margin, 0)
    r = min(cx2 + margin, img_w)
    b = min(cy2 + margin, img_h)

    cur_h = b - t
    cur_w = r - l
    eff_min = max(0, int(min_size or 0))
    if eff_min > cur_h and img_h > 0:
        t = max(cy - eff_min // 2, 0)
        b = min(t + eff_min, img_h)
        if b - t < eff_min:
            t = max(img_h - eff_min, 0)
    if eff_min > cur_w and img_w > 0:
        l = max(cx - eff_min // 2, 0)
        r = min(l + eff_min, img_w)
        if r - l < eff_min:
            l = max(img_w - eff_min, 0)
    return int(l), int(t), int(r), int(b)


def _py_merge_boxes_into_rois(
    mask: np.ndarray,
    margin: int = 80,
    min_size: int = 160,
) -> list[tuple[int, int, int, int]]:
    h, w = mask.shape[:2]
    raw_boxes = _py_boxes_from_mask(mask)
    if not raw_boxes:
        return []
    merged: list[list[int]] = [
        list(_py_expand_crop_box(w, h, b, margin=margin, min_size=min_size))
        for b in raw_boxes
    ]
    changed = True
    while changed and len(merged) > 1:
        changed = False
        next_merged: list[list[int]] = []
        for box in merged:
            placed = False
            for m in next_merged:
                if not (box[2] < m[0] or box[0] > m[2] or box[3] < m[1] or box[1] > m[3]):
                    m[0] = min(m[0], box[0])
                    m[1] = min(m[1], box[1])
                    m[2] = max(m[2], box[2])
                    m[3] = max(m[3], box[3])
                    placed = True
                    changed = True
                    break
            if not placed:
                next_merged.append(box)
        merged = next_merged
    return [(b[0], b[1], b[2], b[3]) for b in merged]


def merge_boxes_into_rois(
    mask: np.ndarray,
    margin: int = 80,
    min_size: int = 160,
) -> list[tuple[int, int, int, int]]:
    fn = _get_imaging_fn("merge_boxes_into_rois")
    if fn is not None and isinstance(mask, np.ndarray) and mask.ndim == 2 and mask.dtype in (np.uint8, np.bool_):
        try:
            cmask = _as_contig_u8(mask)
            return fn(cmask, int(margin), int(min_size))
        except Exception:
            pass
    return _py_merge_boxes_into_rois(mask, margin=margin, min_size=min_size)


def _py_pad_img_to_modulo(img: np.ndarray, out_h: int, out_w: int) -> np.ndarray:
    h, w = img.shape[:2]
    pad_h = max(0, out_h - h)
    pad_w = max(0, out_w - w)
    if pad_h == 0 and pad_w == 0:
        return img
    if img.ndim == 2:
        return np.pad(img, ((0, pad_h), (0, pad_w)), mode="symmetric")
    return np.pad(img, ((0, pad_h), (0, pad_w), (0, 0)), mode="symmetric")


def pad_img_to_modulo(img: np.ndarray, out_h: int, out_w: int) -> np.ndarray:
    h, w = img.shape[:2]
    if out_h <= h and out_w <= w:
        return img
    fn = _get_imaging_fn("pad_img_to_modulo_into")
    if fn is not None and isinstance(img, np.ndarray) and img.dtype == np.uint8 and img.ndim in (2, 3):
        try:
            src = _as_contig_u8(img)
            out_shape = (out_h, out_w) if src.ndim == 2 else (out_h, out_w, src.shape[2])
            out = np.empty(out_shape, dtype=np.uint8)
            fn(src, out, int(out_h), int(out_w))
            return out
        except Exception:
            pass
    return _py_pad_img_to_modulo(img, out_h, out_w)


def _py_blend_inpainted_roi(
    work_bgr: np.ndarray,
    roi: tuple[int, int, int, int],
    res_bgr: np.ndarray,
    full_mask: np.ndarray,
) -> None:
    x1, y1, x2, y2 = roi
    crop_mask = full_mask[y1:y2, x1:x2]
    blend_m = cv2.dilate(crop_mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))) > 0
    work_bgr[y1:y2, x1:x2][blend_m] = res_bgr[blend_m]


def blend_inpainted_roi(
    work_bgr: np.ndarray,
    roi: tuple[int, int, int, int],
    res_bgr: np.ndarray,
    full_mask: np.ndarray,
) -> None:
    fn = _get_imaging_fn("blend_inpainted_roi_into")
    if (
        fn is not None
        and isinstance(work_bgr, np.ndarray)
        and work_bgr.flags["C_CONTIGUOUS"]
        and work_bgr.flags["WRITEABLE"]
        and work_bgr.dtype == np.uint8
        and work_bgr.ndim == 3
    ):
        try:
            cres = _as_contig_u8(res_bgr)
            cmask = _as_contig_u8(full_mask)
            x1, y1, x2, y2 = roi
            fn(work_bgr, (int(x1), int(y1), int(x2), int(y2)), cres, cmask)
            return
        except Exception:
            pass
    _py_blend_inpainted_roi(work_bgr, roi, res_bgr, full_mask)


def _py_composite_unmasked(orig_rgb: np.ndarray, mask: np.ndarray, filled_rgb: np.ndarray) -> np.ndarray:
    fg = (mask > 0)[:, :, None]
    return np.where(fg, filled_rgb, orig_rgb).astype(np.uint8)


def composite_unmasked(orig_rgb: np.ndarray, mask: np.ndarray, filled_rgb: np.ndarray) -> np.ndarray:
    fn = _get_imaging_fn("composite_unmasked_into")
    if (
        fn is not None
        and isinstance(orig_rgb, np.ndarray)
        and orig_rgb.dtype == np.uint8
        and orig_rgb.ndim == 3
        and orig_rgb.shape[2] == 3
        and filled_rgb.shape == orig_rgb.shape
        and mask.shape == orig_rgb.shape[:2]
    ):
        try:
            corig = _as_contig_u8(orig_rgb)
            cmask = _as_contig_u8(mask)
            cfill = _as_contig_u8(filled_rgb)
            out = np.empty_like(corig)
            fn(corig, cmask, cfill, out)
            return out
        except Exception:
            pass
    return _py_composite_unmasked(orig_rgb, mask, filled_rgb)

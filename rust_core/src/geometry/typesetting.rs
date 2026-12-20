use pyo3::prelude::*;

use super::primitives::Rect;

#[pyfunction]
#[pyo3(signature = (rect, margins = (0.0, 0.0, 0.0, 0.0), fill_ratio = 0.84, text_len = 0))]
pub fn compute_usable_text_box(
    rect: (f64, f64, f64, f64),
    margins: (f64, f64, f64, f64),
    fill_ratio: f64,
    text_len: usize,
) -> (f64, f64) {
    let (x, y, w, h) = rect;
    let (ml, mt, mr, mb) = margins;
    // Match QRectF.adjusted(ml, mt, -mr, -mb)
    let x1 = x + ml;
    let y1 = y + mt;
    let x2 = x + w - mr;
    let y2 = y + h - mb;
    let rw = (x2 - x1).max(1.0);
    let rh = (y2 - y1).max(1.0);
    if text_len > 0 {
        let area_px = rw * rh;
        let density = (text_len as f64) / (area_px / 100.0).max(1.0);
        let base_ratio = fill_ratio.max(0.88);
        let density_boost = ((density - 0.18) * 0.12).clamp(0.0, 0.08);
        let min_dim = rw.min(rh);
        let small_box_boost = if min_dim < 90.0 {
            0.04
        } else if min_dim < 130.0 {
            0.02
        } else {
            0.0
        };
        let ratio = (base_ratio + density_boost + small_box_boost).clamp(0.5, 0.96);
        let avail_w = if rw >= 36.0 {
            (rw * ratio).min((rw - 3.0).max(4.0))
        } else {
            (rw - 3.0).max(4.0)
        };
        let avail_h = if rh >= 36.0 {
            (rh * ratio).min((rh - 3.0).max(4.0))
        } else {
            (rh - 3.0).max(4.0)
        };
        (avail_w, avail_h)
    } else {
        let ratio = fill_ratio.clamp(0.5, 1.0);
        let avail_w = if rw >= 36.0 {
            rw * ratio
        } else {
            (rw - 4.0).max(4.0)
        };
        let avail_h = if rh >= 36.0 {
            rh * ratio
        } else {
            (rh - 4.0).max(4.0)
        };
        (avail_w, avail_h)
    }
}

#[pyfunction]
#[pyo3(signature = (avail_w, avail_h, compact_len, min_pt = 7.0, max_pt = 64.0))]
pub fn compute_auto_font_bounds(
    avail_w: f64,
    avail_h: f64,
    compact_len: usize,
    min_pt: f64,
    max_pt: f64,
) -> (f64, f64, f64, f64, f64) {
    let area_px = avail_w * avail_h;
    let px_per_char = area_px / (compact_len.max(1) as f64);
    let minor_dim = avail_w.min(avail_h);
    let major_dim = avail_w.max(avail_h);
    let eff_max = if compact_len <= 6 {
        (minor_dim * 0.20).max(14.0).min(max_pt).max(min_pt)
    } else if compact_len <= 12 {
        (minor_dim * 0.27).max(15.5).min(max_pt).max(min_pt)
    } else {
        (major_dim * 0.34).max(18.0).min(max_pt).max(min_pt)
    };
    let eff_min = min_pt.min(eff_max);
    let high_density = compact_len >= 18 && px_per_char < 340.0;
    let word_tol = if high_density { 1.05 } else { 1.02 };
    let width_tol = if high_density { 1.05 } else { 1.03 };
    let height_tol = if high_density { 1.03 } else { 1.00 };
    (eff_min, eff_max, word_tol, width_tol, height_tol)
}

#[pyfunction]
pub fn compute_full_page_typography_limits(
    page_width: f64,
    dpi: f64,
    rect_w: i32,
    rect_h: i32,
    has_polygon: bool,
    margins: (i32, i32, i32, i32),
) -> (f64, f64, (i32, i32, i32, i32)) {
    let readable_pt = page_width * 0.021 * 72.0 / dpi;
    let full_page_max_pt = (page_width * 0.032 * 72.0 / dpi).clamp(7.0, 64.0);
    let (mut ml, mut mr, mut mt, mut mb) = margins;
    let min_dim = rect_w.min(rect_h);
    if has_polygon && min_dim >= 80 {
        let edge_pad = ((min_dim as f64) * 0.05).round_ties_even() as i32;
        ml = ml.max(edge_pad);
        mr = mr.max(edge_pad);
        mt = mt.max(edge_pad);
        mb = mb.max(edge_pad);
    }
    (readable_pt, full_page_max_pt, (ml, mr, mt, mb))
}

#[pyfunction]
pub fn compute_density_expansion_targets(compact_len: usize, max_word_len: usize) -> (f64, i32, f64) {
    let target_pt = if compact_len <= 18 {
        12.8
    } else if compact_len <= 36 {
        12.0
    } else {
        11.5
    };
    let char_w = target_pt * 0.88;
    let line_h = target_pt * 1.48;
    let min_w_for_word = ((max_word_len as f64) * char_w + 10.0).ceil() as i32;
    let ideal_area = ((compact_len as f64) * char_w * line_h * 1.38)
        .max((min_w_for_word as f64) * line_h * 1.7);
    (target_pt, min_w_for_word, ideal_area)
}

#[pyfunction]
#[pyo3(signature = (rects, padding = 0))]
pub fn check_rect_collisions(
    rects: Vec<(i32, i32, i32, i32)>,
    padding: i32,
) -> Vec<(usize, usize)> {
    let padded: Vec<Rect> = rects
        .into_iter()
        .map(|rt| {
            let r = Rect::from_tuple(rt);
            if padding != 0 && !r.is_empty() {
                r.adjusted(-padding, -padding, padding, padding)
            } else {
                r
            }
        })
        .collect();
    let mut pairs = Vec::new();
    for i in 0..padded.len() {
        if padded[i].is_empty() {
            continue;
        }
        for j in (i + 1)..padded.len() {
            if padded[i].intersects(padded[j]) {
                pairs.push((i, j));
            }
        }
    }
    pairs
}

#[pyfunction]
#[pyo3(signature = (content_w, content_h, avail_w, avail_h, width_pad = 1.0))]
pub fn check_text_overflow(
    content_w: f64,
    content_h: f64,
    avail_w: f64,
    avail_h: f64,
    width_pad: f64,
) -> bool {
    content_h > avail_h || content_w > avail_w + width_pad
}

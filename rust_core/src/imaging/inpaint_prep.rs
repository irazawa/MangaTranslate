use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;

use super::buffer::{BorrowPair, BorrowPairMut, ReadBuf2D, ReadBuf3D, WriteBuf};
use super::mask::{dilate_ellipse, dilate_rect_bits, BitGrid, RleComponents};

#[inline]
pub(crate) fn count_nonzero_rect(mask: &[u8], w: usize, x1: usize, y1: usize, x2: usize, y2: usize) -> usize {
    let mut cnt = 0usize;
    for y in y1..y2 {
        let row = y * w;
        for &v in &mask[row + x1..row + x2] {
            if v > 0 {
                cnt += 1;
            }
        }
    }
    cnt
}

pub(crate) fn extract_page_inpaint_rois_inner(
    mask: &[u8],
    w: usize,
    h: usize,
    pad_roi: i32,
) -> (usize, Vec<(i32, i32, i32, i32)>, i64) {
    let grid = BitGrid::from_bytes(mask, w, h);
    let nz_count = grid.count_ones();
    if nz_count < 16 {
        return (nz_count, Vec::new(), 0);
    }
    let grouped = dilate_rect_bits(&grid, 33);
    let comps = RleComponents::from_bitgrid(&grouped);
    let wi = w as i32;
    let hi = h as i32;
    let mut rois = Vec::new();
    let mut total_roi_area = 0i64;
    for st in &comps.stats[1..comps.num_labels] {
        let (rx, ry, rw, rh) = (st[0], st[1], st[2], st[3]);
        let x1 = 0.max(rx - pad_roi);
        let y1 = 0.max(ry - pad_roi);
        let x2 = wi.min(rx + rw + pad_roi);
        let y2 = hi.min(ry + rh + pad_roi);
        if count_nonzero_rect(mask, w, x1 as usize, y1 as usize, x2 as usize, y2 as usize) < 12 {
            continue;
        }
        rois.push((x1, y1, x2, y2));
        total_roi_area += ((x2 - x1) as i64) * ((y2 - y1) as i64);
    }
    (nz_count, rois, total_roi_area)
}

#[pyfunction]
pub fn extract_page_inpaint_rois(
    py: Python<'_>,
    mask_obj: &Bound<'_, PyAny>,
    pad_roi: i32,
) -> PyResult<(usize, Vec<(i32, i32, i32, i32)>, i64)> {
    let mask = ReadBuf2D::get(mask_obj)?;
    let (w, h) = (mask.w, mask.h);
    let m = BorrowPair {
        data: unsafe { mask.as_slice() },
    };
    Ok(py.detach(move || extract_page_inpaint_rois_inner(m.data, w, h, pad_roi)))
}

pub(crate) fn boxes_from_mask_inner(mask: &[u8], w: usize, h: usize) -> Vec<(i32, i32, i32, i32)> {
    let comps = RleComponents::from_bytes(mask, w, h);
    let mut boxes = Vec::with_capacity(comps.num_labels.saturating_sub(1));
    for st in &comps.stats[1..comps.num_labels] {
        let (x, y, bw, bh, area) = (st[0], st[1], st[2], st[3], st[4]);
        if area > 0 && bw > 0 && bh > 0 {
            boxes.push((x, y, x + bw, y + bh));
        }
    }
    boxes
}

#[pyfunction]
pub fn boxes_from_mask(
    py: Python<'_>,
    mask_obj: &Bound<'_, PyAny>,
) -> PyResult<Vec<(i32, i32, i32, i32)>> {
    let mask = ReadBuf2D::get(mask_obj)?;
    let (w, h) = (mask.w, mask.h);
    let m = BorrowPair {
        data: unsafe { mask.as_slice() },
    };
    Ok(py.detach(move || boxes_from_mask_inner(m.data, w, h)))
}

fn expand_crop_box(
    img_w: i32,
    img_h: i32,
    box_t: (i32, i32, i32, i32),
    margin: i32,
    min_size: i32,
) -> [i32; 4] {
    let (cx1, cy1, cx2, cy2) = box_t;
    let cx = (cx1 + cx2).div_euclid(2);
    let cy = (cy1 + cy2).div_euclid(2);
    let mut l = 0.max(cx1 - margin);
    let mut t = 0.max(cy1 - margin);
    let mut r = img_w.min(cx2 + margin);
    let mut b = img_h.min(cy2 + margin);

    let cur_h = b - t;
    let cur_w = r - l;
    let eff_min = 0.max(min_size);
    if eff_min > cur_h && img_h > 0 {
        t = 0.max(cy - eff_min.div_euclid(2));
        b = img_h.min(t + eff_min);
        if b - t < eff_min {
            t = 0.max(img_h - eff_min);
        }
    }
    if eff_min > cur_w && img_w > 0 {
        l = 0.max(cx - eff_min.div_euclid(2));
        r = img_w.min(l + eff_min);
        if r - l < eff_min {
            l = 0.max(img_w - eff_min);
        }
    }
    [l, t, r, b]
}

pub(crate) fn merge_boxes_into_rois_inner(
    mask: &[u8],
    w: usize,
    h: usize,
    margin: i32,
    min_size: i32,
) -> Vec<(i32, i32, i32, i32)> {
    let raw_boxes = boxes_from_mask_inner(mask, w, h);
    if raw_boxes.is_empty() {
        return Vec::new();
    }
    let wi = w as i32;
    let hi = h as i32;
    let mut merged: Vec<[i32; 4]> = raw_boxes
        .into_iter()
        .map(|b| expand_crop_box(wi, hi, b, margin, min_size))
        .collect();
    let mut changed = true;
    while changed && merged.len() > 1 {
        changed = false;
        let mut next_merged: Vec<[i32; 4]> = Vec::with_capacity(merged.len());
        for b in merged {
            let mut placed = false;
            for m in next_merged.iter_mut() {
                if !(b[2] < m[0] || b[0] > m[2] || b[3] < m[1] || b[1] > m[3]) {
                    m[0] = m[0].min(b[0]);
                    m[1] = m[1].min(b[1]);
                    m[2] = m[2].max(b[2]);
                    m[3] = m[3].max(b[3]);
                    placed = true;
                    changed = true;
                    break;
                }
            }
            if !placed {
                next_merged.push(b);
            }
        }
        merged = next_merged;
    }
    merged.into_iter().map(|b| (b[0], b[1], b[2], b[3])).collect()
}

#[pyfunction]
#[pyo3(signature = (mask_obj, margin = 80, min_size = 160))]
pub fn merge_boxes_into_rois(
    py: Python<'_>,
    mask_obj: &Bound<'_, PyAny>,
    margin: i32,
    min_size: i32,
) -> PyResult<Vec<(i32, i32, i32, i32)>> {
    let mask = ReadBuf2D::get(mask_obj)?;
    let (w, h) = (mask.w, mask.h);
    let m = BorrowPair {
        data: unsafe { mask.as_slice() },
    };
    Ok(py.detach(move || merge_boxes_into_rois_inner(m.data, w, h, margin, min_size)))
}

#[inline]
fn symmetric_idx(i: usize, n: usize) -> usize {
    let period = 2 * n;
    let p = i % period;
    if p < n {
        p
    } else {
        period - 1 - p
    }
}

pub(crate) fn pad_symmetric_into_slice(
    src: &[u8],
    out: &mut [u8],
    h: usize,
    w: usize,
    c: usize,
    out_h: usize,
    out_w: usize,
) {
    let src_row_bytes = w * c;
    let dst_row_bytes = out_w * c;
    let tail_x: Vec<usize> = (w..out_w).map(|x| symmetric_idx(x, w)).collect();

    for oy in 0..h {
        let srow = &src[oy * src_row_bytes..(oy + 1) * src_row_bytes];
        let drow = &mut out[oy * dst_row_bytes..(oy + 1) * dst_row_bytes];
        drow[..src_row_bytes].copy_from_slice(srow);
        if c == 1 {
            for (i, &sx) in tail_x.iter().enumerate() {
                drow[w + i] = srow[sx];
            }
        } else {
            for (i, &sx) in tail_x.iter().enumerate() {
                let s = sx * c;
                let d = (w + i) * c;
                drow[d..d + c].copy_from_slice(&srow[s..s + c]);
            }
        }
    }
    for oy in h..out_h {
        let sy = symmetric_idx(oy, h);
        let src_start = sy * dst_row_bytes;
        let dst_start = oy * dst_row_bytes;
        out.copy_within(src_start..src_start + dst_row_bytes, dst_start);
    }
}

#[pyfunction]
pub fn pad_img_to_modulo_into(
    py: Python<'_>,
    img_obj: &Bound<'_, PyAny>,
    out_obj: &Bound<'_, PyAny>,
    out_h: usize,
    out_w: usize,
) -> PyResult<()> {
    let buf = pyo3::buffer::PyBuffer::<u8>::get(img_obj)?;
    if !buf.is_c_contiguous() || buf.item_size() != 1 {
        return Err(PyValueError::new_err("Expected C-contiguous uint8 image"));
    }
    let dims = buf.dimensions();
    if dims == 2 {
        let src = ReadBuf2D::get(img_obj)?;
        let mut dst = WriteBuf::get_2d(out_obj)?;
        if src.h == 0 || src.w == 0 || out_h < src.h || out_w < src.w || dst.h != out_h || dst.w != out_w {
            return Err(PyValueError::new_err("Invalid 2D symmetric pad dimensions"));
        }
        dst.ensure_disjoint_from(src.addr_len())?;
        let (h, w) = (src.h, src.w);
        let s = BorrowPair {
            data: unsafe { src.as_slice() },
        };
        let d = BorrowPairMut {
            data: unsafe { dst.as_mut_slice() },
        };
        py.detach(move || pad_symmetric_into_slice(s.data, d.data, h, w, 1, out_h, out_w));
        Ok(())
    } else if dims == 3 {
        let src = ReadBuf3D::get(img_obj)?;
        let mut dst = WriteBuf::get_3d(out_obj)?;
        if src.h == 0
            || src.w == 0
            || src.c == 0
            || out_h < src.h
            || out_w < src.w
            || dst.h != out_h
            || dst.w != out_w
            || dst.c != src.c
        {
            return Err(PyValueError::new_err("Invalid 3D symmetric pad dimensions"));
        }
        dst.ensure_disjoint_from(src.addr_len())?;
        let (h, w, c) = (src.h, src.w, src.c);
        let s = BorrowPair {
            data: unsafe { src.as_slice() },
        };
        let d = BorrowPairMut {
            data: unsafe { dst.as_mut_slice() },
        };
        py.detach(move || pad_symmetric_into_slice(s.data, d.data, h, w, c, out_h, out_w));
        Ok(())
    } else {
        Err(PyValueError::new_err("Expected 2D or 3D uint8 image"))
    }
}

/// Update work_bgr[y1:y2, x1:x2] in-place wherever 5x5-ellipse-dilated full_mask[y1:y2, x1:x2] > 0.
#[pyfunction]
pub fn blend_inpainted_roi_into(
    py: Python<'_>,
    work_bgr_obj: &Bound<'_, PyAny>,
    roi: (usize, usize, usize, usize),
    res_bgr_obj: &Bound<'_, PyAny>,
    full_mask_obj: &Bound<'_, PyAny>,
) -> PyResult<()> {
    let (x1, y1, x2, y2) = roi;
    if x1 >= x2 || y1 >= y2 {
        return Ok(());
    }
    let rw = x2 - x1;
    let rh = y2 - y1;

    let mut work = WriteBuf::get_3d(work_bgr_obj)?;
    let res = ReadBuf3D::get(res_bgr_obj)?;
    let mask = ReadBuf2D::get(full_mask_obj)?;
    if work.c != 3 || res.c != 3 || x2 > work.w || y2 > work.h {
        return Err(PyValueError::new_err("work_bgr shape or ROI mismatch"));
    }
    if res.h != rh || res.w != rw || mask.h != work.h || mask.w != work.w {
        return Err(PyValueError::new_err("res_bgr/full_mask shape mismatch"));
    }
    work.ensure_disjoint_from(res.addr_len())?;
    work.ensure_disjoint_from(mask.addr_len())?;

    let w = work.w;
    let wb = BorrowPairMut {
        data: unsafe { work.as_mut_slice() },
    };
    let rb = BorrowPair {
        data: unsafe { res.as_slice() },
    };
    let mb = BorrowPair {
        data: unsafe { mask.as_slice() },
    };
    py.detach(move || {
        let mut crop_mask = Vec::with_capacity(rw * rh);
        for y in y1..y2 {
            let row = y * w;
            crop_mask.extend_from_slice(&mb.data[row + x1..row + x2]);
        }
        let blend_m = dilate_ellipse(&crop_mask, rw, rh, 5, 1);
        for ry in 0..rh {
            let mrow = ry * rw;
            let wrow = (y1 + ry) * w;
            for rx in 0..rw {
                if blend_m[mrow + rx] > 0 {
                    let rbase = (mrow + rx) * 3;
                    let wbase = (wrow + x1 + rx) * 3;
                    wb.data[wbase..wbase + 3].copy_from_slice(&rb.data[rbase..rbase + 3]);
                }
            }
        }
    });
    Ok(())
}

pub(crate) fn composite_unmasked_into_slice(
    orig_rgb: &[u8],
    mask: &[u8],
    filled_rgb: &[u8],
    out_rgb: &mut [u8],
) {
    for (i, &mv) in mask.iter().enumerate() {
        let base = i * 3;
        if mv > 0 {
            out_rgb[base..base + 3].copy_from_slice(&filled_rgb[base..base + 3]);
        } else {
            out_rgb[base..base + 3].copy_from_slice(&orig_rgb[base..base + 3]);
        }
    }
}

#[pyfunction]
pub fn composite_unmasked_into(
    py: Python<'_>,
    orig_rgb_obj: &Bound<'_, PyAny>,
    mask_obj: &Bound<'_, PyAny>,
    filled_rgb_obj: &Bound<'_, PyAny>,
    out_rgb_obj: &Bound<'_, PyAny>,
) -> PyResult<()> {
    let orig = ReadBuf3D::get(orig_rgb_obj)?;
    let mask = ReadBuf2D::get(mask_obj)?;
    let filled = ReadBuf3D::get(filled_rgb_obj)?;
    let mut out = WriteBuf::get_3d(out_rgb_obj)?;
    if orig.c != 3
        || filled.c != 3
        || out.c != 3
        || mask.h != orig.h
        || mask.w != orig.w
        || filled.h != orig.h
        || filled.w != orig.w
        || out.h != orig.h
        || out.w != orig.w
    {
        return Err(PyValueError::new_err("Composite input shape mismatch"));
    }
    out.ensure_disjoint_from(orig.addr_len())?;
    out.ensure_disjoint_from(mask.addr_len())?;
    out.ensure_disjoint_from(filled.addr_len())?;
    let o = BorrowPair {
        data: unsafe { orig.as_slice() },
    };
    let m = BorrowPair {
        data: unsafe { mask.as_slice() },
    };
    let f = BorrowPair {
        data: unsafe { filled.as_slice() },
    };
    let d = BorrowPairMut {
        data: unsafe { out.as_mut_slice() },
    };
    py.detach(move || composite_unmasked_into_slice(o.data, m.data, f.data, d.data));
    Ok(())
}

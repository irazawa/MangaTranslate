use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;

use crate::imaging::buffer::{BorrowPair, BorrowPairMut, ReadBuf3D, WriteBuf};

#[inline]
pub(crate) fn diff_cleaned_bbox_slice(
    clean: &[u8],
    orig: &[u8],
    h: usize,
    w: usize,
) -> Option<(usize, usize, usize, usize)> {
    if h == 0 || w == 0 {
        return None;
    }
    let row_bytes = w * 3;
    let mut found = false;
    let mut min_y = 0usize;
    let mut max_y = 0usize;
    let mut min_x = 0usize;
    let mut max_x = 0usize;

    for y in 0..h {
        let start = y * row_bytes;
        let c_row = &clean[start..start + row_bytes];
        let o_row = &orig[start..start + row_bytes];
        if c_row == o_row {
            continue;
        }
        if !found {
            found = true;
            min_y = y;
            max_y = y;
            let mut lx = 0usize;
            for x in 0..w {
                let off = x * 3;
                if c_row[off] != o_row[off]
                    || c_row[off + 1] != o_row[off + 1]
                    || c_row[off + 2] != o_row[off + 2]
                {
                    lx = x;
                    break;
                }
            }
            let mut rx = lx;
            for x in (lx..w).rev() {
                let off = x * 3;
                if c_row[off] != o_row[off]
                    || c_row[off + 1] != o_row[off + 1]
                    || c_row[off + 2] != o_row[off + 2]
                {
                    rx = x;
                    break;
                }
            }
            min_x = lx;
            max_x = rx;
        } else {
            max_y = y;
            for x in 0..min_x {
                let off = x * 3;
                if c_row[off] != o_row[off]
                    || c_row[off + 1] != o_row[off + 1]
                    || c_row[off + 2] != o_row[off + 2]
                {
                    min_x = x;
                    break;
                }
            }
            for x in ((max_x + 1)..w).rev() {
                let off = x * 3;
                if c_row[off] != o_row[off]
                    || c_row[off + 1] != o_row[off + 1]
                    || c_row[off + 2] != o_row[off + 2]
                {
                    max_x = x;
                    break;
                }
            }
        }
    }

    if !found {
        None
    } else {
        Some((min_x, min_y, max_x - min_x + 1, max_y - min_y + 1))
    }
}

#[inline]
pub(crate) fn extract_cleaned_rgba_patch_slice(
    clean: &[u8],
    orig: &[u8],
    w: usize,
    x1: usize,
    y1: usize,
    pw: usize,
    ph: usize,
    dst: &mut [u8],
) {
    let row_bytes_src = w * 3;
    let sub_rgb_len = pw * 3;
    let sub_rgba_len = pw * 4;
    for ry in 0..ph {
        let s_off = (y1 + ry) * row_bytes_src + x1 * 3;
        let c_sub = &clean[s_off..s_off + sub_rgb_len];
        let o_sub = &orig[s_off..s_off + sub_rgb_len];
        let d_off = ry * sub_rgba_len;
        let d_sub = &mut dst[d_off..d_off + sub_rgba_len];
        if c_sub == o_sub {
            d_sub.fill(0);
            continue;
        }
        for ((cp, op), dp) in c_sub
            .chunks_exact(3)
            .zip(o_sub.chunks_exact(3))
            .zip(d_sub.chunks_exact_mut(4))
        {
            if cp[0] != op[0] || cp[1] != op[1] || cp[2] != op[2] {
                dp[0] = cp[0];
                dp[1] = cp[1];
                dp[2] = cp[2];
                dp[3] = 255;
            } else {
                dp[0] = 0;
                dp[1] = 0;
                dp[2] = 0;
                dp[3] = 0;
            }
        }
    }
}

#[inline]
pub(crate) fn apply_cleaned_patch_slice(
    base: &mut [u8],
    base_w: usize,
    patch: &[u8],
    patch_w: usize,
    dst_x: usize,
    dst_y: usize,
    src_x: usize,
    src_y: usize,
    copy_w: usize,
    copy_h: usize,
) {
    let base_row_bytes = base_w * 3;
    let patch_row_bytes = patch_w * 4;
    let copy_rgb_bytes = copy_w * 3;
    let copy_rgba_bytes = copy_w * 4;
    for ry in 0..copy_h {
        let b_off = (dst_y + ry) * base_row_bytes + dst_x * 3;
        let p_off = (src_y + ry) * patch_row_bytes + src_x * 4;
        let b_sub = &mut base[b_off..b_off + copy_rgb_bytes];
        let p_sub = &patch[p_off..p_off + copy_rgba_bytes];
        for (dp, sp) in b_sub.chunks_exact_mut(3).zip(p_sub.chunks_exact(4)) {
            let alpha = sp[3];
            if alpha == 0 {
                continue;
            }
            if alpha == 255 {
                dp[0] = sp[0];
                dp[1] = sp[1];
                dp[2] = sp[2];
            } else {
                let a = (alpha as f32) / 255.0_f32;
                let inv_a = 1.0_f32 - a;
                dp[0] = ((sp[0] as f32 * a + dp[0] as f32 * inv_a).clamp(0.0, 255.0)) as u8;
                dp[1] = ((sp[1] as f32 * a + dp[1] as f32 * inv_a).clamp(0.0, 255.0)) as u8;
                dp[2] = ((sp[2] as f32 * a + dp[2] as f32 * inv_a).clamp(0.0, 255.0)) as u8;
            }
        }
    }
}

#[pyfunction]
pub fn diff_cleaned_bbox(
    py: Python<'_>,
    clean_rgb_obj: &Bound<'_, PyAny>,
    orig_rgb_obj: &Bound<'_, PyAny>,
) -> PyResult<Option<(usize, usize, usize, usize)>> {
    let clean = ReadBuf3D::get(clean_rgb_obj)?;
    let orig = ReadBuf3D::get(orig_rgb_obj)?;
    if clean.c != 3 || orig.c != 3 || clean.h != orig.h || clean.w != orig.w {
        return Err(PyValueError::new_err("clean/orig RGB shape mismatch"));
    }
    if clean.h == 0 || clean.w == 0 {
        return Ok(None);
    }
    let h = clean.h;
    let w = clean.w;
    let c_ref = BorrowPair {
        data: unsafe { clean.as_slice() },
    };
    let o_ref = BorrowPair {
        data: unsafe { orig.as_slice() },
    };
    Ok(py.detach(move || diff_cleaned_bbox_slice(c_ref.data, o_ref.data, h, w)))
}

#[pyfunction]
#[allow(clippy::too_many_arguments)]
pub fn extract_cleaned_rgba_patch_into(
    py: Python<'_>,
    clean_rgb_obj: &Bound<'_, PyAny>,
    orig_rgb_obj: &Bound<'_, PyAny>,
    x1: usize,
    y1: usize,
    pw: usize,
    ph: usize,
    rgba_out_obj: &Bound<'_, PyAny>,
) -> PyResult<()> {
    let clean = ReadBuf3D::get(clean_rgb_obj)?;
    let orig = ReadBuf3D::get(orig_rgb_obj)?;
    let mut dst = WriteBuf::get_3d(rgba_out_obj)?;
    if clean.c != 3 || orig.c != 3 || dst.c != 4 || clean.h != orig.h || clean.w != orig.w {
        return Err(PyValueError::new_err("clean/orig/rgba shape mismatch"));
    }
    if dst.h != ph || dst.w != pw {
        return Err(PyValueError::new_err("Destination RGBA patch shape mismatch"));
    }
    let x_ok = x1.checked_add(pw).is_some_and(|x2| x2 <= clean.w);
    let y_ok = y1.checked_add(ph).is_some_and(|y2| y2 <= clean.h);
    if !x_ok || !y_ok {
        return Err(PyValueError::new_err("Patch bounds exceed image dimensions"));
    }
    dst.ensure_disjoint_from(clean.addr_len())?;
    dst.ensure_disjoint_from(orig.addr_len())?;
    let w = clean.w;
    let c_ref = BorrowPair {
        data: unsafe { clean.as_slice() },
    };
    let o_ref = BorrowPair {
        data: unsafe { orig.as_slice() },
    };
    let d_ref = BorrowPairMut {
        data: unsafe { dst.as_mut_slice() },
    };
    py.detach(move || {
        extract_cleaned_rgba_patch_slice(c_ref.data, o_ref.data, w, x1, y1, pw, ph, d_ref.data);
    });
    Ok(())
}

#[pyfunction]
#[allow(clippy::too_many_arguments)]
pub fn apply_cleaned_patch_into(
    py: Python<'_>,
    base_rgb_obj: &Bound<'_, PyAny>,
    patch_rgba_obj: &Bound<'_, PyAny>,
    dst_x: usize,
    dst_y: usize,
    src_x: usize,
    src_y: usize,
    copy_w: usize,
    copy_h: usize,
) -> PyResult<()> {
    let mut base = WriteBuf::get_3d(base_rgb_obj)?;
    let patch = ReadBuf3D::get(patch_rgba_obj)?;
    if base.c != 3 || patch.c != 4 {
        return Err(PyValueError::new_err("Expected RGB base and RGBA patch"));
    }
    let bx_ok = dst_x.checked_add(copy_w).is_some_and(|x2| x2 <= base.w);
    let by_ok = dst_y.checked_add(copy_h).is_some_and(|y2| y2 <= base.h);
    let sx_ok = src_x.checked_add(copy_w).is_some_and(|x2| x2 <= patch.w);
    let sy_ok = src_y.checked_add(copy_h).is_some_and(|y2| y2 <= patch.h);
    if !bx_ok || !by_ok || !sx_ok || !sy_ok {
        return Err(PyValueError::new_err("Patch copy bounds out of range"));
    }
    base.ensure_disjoint_from(patch.addr_len())?;
    let base_w = base.w;
    let patch_w = patch.w;
    let b_ref = BorrowPairMut {
        data: unsafe { base.as_mut_slice() },
    };
    let p_ref = BorrowPair {
        data: unsafe { patch.as_slice() },
    };
    py.detach(move || {
        apply_cleaned_patch_slice(
            b_ref.data,
            base_w,
            p_ref.data,
            patch_w,
            dst_x,
            dst_y,
            src_x,
            src_y,
            copy_w,
            copy_h,
        );
    });
    Ok(())
}

pub fn register(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(diff_cleaned_bbox, module)?)?;
    module.add_function(wrap_pyfunction!(extract_cleaned_rgba_patch_into, module)?)?;
    module.add_function(wrap_pyfunction!(apply_cleaned_patch_into, module)?)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn naive_diff_bbox(clean: &[u8], orig: &[u8], h: usize, w: usize) -> Option<(usize, usize, usize, usize)> {
        let mut min_x = usize::MAX;
        let mut min_y = usize::MAX;
        let mut max_x = 0usize;
        let mut max_y = 0usize;
        let mut found = false;
        for y in 0..h {
            for x in 0..w {
                let off = (y * w + x) * 3;
                if clean[off..off + 3] != orig[off..off + 3] {
                    found = true;
                    min_x = min_x.min(x);
                    min_y = min_y.min(y);
                    max_x = max_x.max(x);
                    max_y = max_y.max(y);
                }
            }
        }
        if found {
            Some((min_x, min_y, max_x - min_x + 1, max_y - min_y + 1))
        } else {
            None
        }
    }

    #[test]
    fn diff_bbox_matches_naive_across_shapes() {
        let w = 13usize;
        let h = 11usize;
        let orig = vec![100u8; w * h * 3];
        assert_eq!(diff_cleaned_bbox_slice(&orig, &orig, h, w), None);

        // Single pixel
        let mut single = orig.clone();
        single[(5 * w + 7) * 3] = 101;
        assert_eq!(
            diff_cleaned_bbox_slice(&single, &orig, h, w),
            naive_diff_bbox(&single, &orig, h, w)
        );
        assert_eq!(diff_cleaned_bbox_slice(&single, &orig, h, w), Some((7, 5, 1, 1)));

        // Corners
        let mut corners = orig.clone();
        corners[2] = 9;
        corners[(h * w - 1) * 3 + 1] = 200;
        assert_eq!(
            diff_cleaned_bbox_slice(&corners, &orig, h, w),
            Some((0, 0, w, h))
        );

        // L-shape expanding min_x and max_x on later rows
        let mut lshape = orig.clone();
        lshape[(2 * w + 5) * 3] = 1;
        lshape[(4 * w + 2) * 3 + 1] = 2;
        lshape[(6 * w + 10) * 3 + 2] = 3;
        assert_eq!(
            diff_cleaned_bbox_slice(&lshape, &orig, h, w),
            naive_diff_bbox(&lshape, &orig, h, w)
        );

        // Deterministic pseudo-random sparse trials
        let mut seed = 0x1234_5678_9abc_def0u64;
        for _ in 0..50 {
            let mut clean = orig.clone();
            for _ in 0..8 {
                seed = seed.wrapping_mul(6364136223846793005).wrapping_add(1);
                let idx = (seed >> 32) as usize % (w * h);
                let ch = (seed as usize) % 3;
                clean[idx * 3 + ch] ^= 0x55;
            }
            assert_eq!(
                diff_cleaned_bbox_slice(&clean, &orig, h, w),
                naive_diff_bbox(&clean, &orig, h, w)
            );
        }
    }

    #[test]
    fn extract_and_apply_patch_roundtrip_and_blend() {
        let w = 6usize;
        let h = 5usize;
        let mut orig = vec![40u8; w * h * 3];
        for i in 0..w * h {
            orig[i * 3] = (i * 4) as u8;
            orig[i * 3 + 1] = (i * 3 + 10) as u8;
            orig[i * 3 + 2] = (255 - i * 5) as u8;
        }
        let mut clean = orig.clone();
        // Change (2,1) and (4,3)
        clean[(1 * w + 2) * 3..=(1 * w + 2) * 3 + 2].copy_from_slice(&[200, 150, 100]);
        clean[(3 * w + 4) * 3..=(3 * w + 4) * 3 + 2].copy_from_slice(&[10, 20, 30]);

        let bbox = diff_cleaned_bbox_slice(&clean, &orig, h, w).unwrap();
        assert_eq!(bbox, (2, 1, 3, 3));
        let (x1, y1, pw, ph) = bbox;
        let mut patch = vec![99u8; pw * ph * 4];
        extract_cleaned_rgba_patch_slice(&clean, &orig, w, x1, y1, pw, ph, &mut patch);

        // Unchanged row y=2 inside bbox must be [0,0,0,0]
        assert_eq!(&patch[pw * 4..pw * 8], &[0u8; 12]);
        // Changed pixels have alpha 255
        assert_eq!(&patch[0..4], &[200, 150, 100, 255]);
        assert_eq!(&patch[(2 * pw + 2) * 4..(2 * pw + 2) * 4 + 4], &[10, 20, 30, 255]);

        let mut rebuilt = orig.clone();
        apply_cleaned_patch_slice(&mut rebuilt, w, &patch, pw, x1, y1, 0, 0, pw, ph);
        assert_eq!(rebuilt, clean);

        // Semi-transparent sub-region blend with offset
        let semi_patch = vec![
            0, 0, 0, 0,           255, 0, 128, 128,
            10, 20, 30, 255,      50, 100, 150, 64,
        ];
        let mut dst = vec![100u8; 4 * 4 * 3];
        let expected_r = ((255.0_f32 * (128.0_f32 / 255.0_f32)
            + 100.0_f32 * (1.0_f32 - 128.0_f32 / 255.0_f32))
            .clamp(0.0, 255.0)) as u8;
        let expected_g = ((0.0_f32 * (128.0_f32 / 255.0_f32)
            + 100.0_f32 * (1.0_f32 - 128.0_f32 / 255.0_f32))
            .clamp(0.0, 255.0)) as u8;
        let expected_b = ((128.0_f32 * (128.0_f32 / 255.0_f32)
            + 100.0_f32 * (1.0_f32 - 128.0_f32 / 255.0_f32))
            .clamp(0.0, 255.0)) as u8;
        // Copy only right column of 2x2 patch (src_x=1, copy_w=1, copy_h=2) into (dst_x=2, dst_y=1)
        apply_cleaned_patch_slice(&mut dst, 4, &semi_patch, 2, 2, 1, 1, 0, 1, 2);
        let p0 = (1 * 4 + 2) * 3;
        assert_eq!(&dst[p0..p0 + 3], &[expected_r, expected_g, expected_b]);
        // Neighboring pixel untouched
        assert_eq!(&dst[(1 * 4 + 1) * 3..(1 * 4 + 1) * 3 + 3], &[100, 100, 100]);
    }
}

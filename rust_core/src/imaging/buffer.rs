use pyo3::buffer::PyBuffer;
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;

use crate::geometry::primitives::Rect;

#[inline]
fn ranges_overlap(a_start: usize, a_len: usize, b_start: usize, b_len: usize) -> bool {
    if a_len == 0 || b_len == 0 {
        return false;
    }
    let a_end = a_start.saturating_add(a_len);
    let b_end = b_start.saturating_add(b_len);
    a_start < b_end && b_start < a_end
}

pub(crate) struct ReadBuf2D {
    _guard: PyBuffer<u8>,
    ptr: *const u8,
    pub h: usize,
    pub w: usize,
}

impl ReadBuf2D {
    pub fn get(obj: &Bound<'_, PyAny>) -> PyResult<Self> {
        let guard = PyBuffer::<u8>::get(obj)?;
        if guard.dimensions() != 2 || !guard.is_c_contiguous() || guard.item_size() != 1 {
            return Err(PyValueError::new_err("Expected C-contiguous 2D uint8 array"));
        }
        let shape = guard.shape();
        let (h, w) = (shape[0], shape[1]);
        let ptr = guard.buf_ptr() as *const u8;
        if h * w > 0 && ptr.is_null() {
            return Err(PyValueError::new_err("Null 2D buffer pointer"));
        }
        Ok(Self {
            _guard: guard,
            ptr,
            h,
            w,
        })
    }

    #[inline]
    pub fn addr_len(&self) -> (usize, usize) {
        (self.ptr as usize, self.h * self.w)
    }

    #[inline]
    pub unsafe fn as_slice(&self) -> &[u8] {
        let n = self.h * self.w;
        if n == 0 {
            &[]
        } else {
            unsafe { std::slice::from_raw_parts(self.ptr, n) }
        }
    }
}

pub(crate) struct ReadBuf3D {
    _guard: PyBuffer<u8>,
    ptr: *const u8,
    pub h: usize,
    pub w: usize,
    pub c: usize,
}

impl ReadBuf3D {
    pub fn get(obj: &Bound<'_, PyAny>) -> PyResult<Self> {
        let guard = PyBuffer::<u8>::get(obj)?;
        if guard.dimensions() != 3 || !guard.is_c_contiguous() || guard.item_size() != 1 {
            return Err(PyValueError::new_err("Expected C-contiguous 3D uint8 array"));
        }
        let shape = guard.shape();
        let (h, w, c) = (shape[0], shape[1], shape[2]);
        let ptr = guard.buf_ptr() as *const u8;
        if h * w * c > 0 && ptr.is_null() {
            return Err(PyValueError::new_err("Null 3D buffer pointer"));
        }
        Ok(Self {
            _guard: guard,
            ptr,
            h,
            w,
            c,
        })
    }

    #[inline]
    pub fn addr_len(&self) -> (usize, usize) {
        (self.ptr as usize, self.h * self.w * self.c)
    }

    #[inline]
    pub unsafe fn as_slice(&self) -> &[u8] {
        let n = self.h * self.w * self.c;
        if n == 0 {
            &[]
        } else {
            unsafe { std::slice::from_raw_parts(self.ptr, n) }
        }
    }
}

pub(crate) struct WriteBuf {
    _guard: PyBuffer<u8>,
    ptr: *mut u8,
    pub h: usize,
    pub w: usize,
    pub c: usize,
}

impl WriteBuf {
    pub fn get_2d(obj: &Bound<'_, PyAny>) -> PyResult<Self> {
        let guard = PyBuffer::<u8>::get(obj)?;
        if guard.dimensions() != 2
            || !guard.is_c_contiguous()
            || guard.item_size() != 1
            || guard.readonly()
        {
            return Err(PyValueError::new_err(
                "Expected writable C-contiguous 2D uint8 array",
            ));
        }
        let shape = guard.shape();
        let (h, w) = (shape[0], shape[1]);
        let ptr = guard.buf_ptr() as *mut u8;
        if h * w > 0 && ptr.is_null() {
            return Err(PyValueError::new_err("Null writable 2D buffer pointer"));
        }
        Ok(Self {
            _guard: guard,
            ptr,
            h,
            w,
            c: 1,
        })
    }

    pub fn get_3d(obj: &Bound<'_, PyAny>) -> PyResult<Self> {
        let guard = PyBuffer::<u8>::get(obj)?;
        if guard.dimensions() != 3
            || !guard.is_c_contiguous()
            || guard.item_size() != 1
            || guard.readonly()
        {
            return Err(PyValueError::new_err(
                "Expected writable C-contiguous 3D uint8 array",
            ));
        }
        let shape = guard.shape();
        let (h, w, c) = (shape[0], shape[1], shape[2]);
        let ptr = guard.buf_ptr() as *mut u8;
        if h * w * c > 0 && ptr.is_null() {
            return Err(PyValueError::new_err("Null writable 3D buffer pointer"));
        }
        Ok(Self {
            _guard: guard,
            ptr,
            h,
            w,
            c,
        })
    }

    #[inline]
    pub fn addr_len(&self) -> (usize, usize) {
        (self.ptr as usize, self.h * self.w * self.c)
    }

    #[inline]
    pub fn ensure_disjoint_from(&self, other: (usize, usize)) -> PyResult<()> {
        let (a, al) = self.addr_len();
        if ranges_overlap(a, al, other.0, other.1) {
            return Err(PyValueError::new_err("Overlapping input/output buffers"));
        }
        Ok(())
    }

    #[inline]
    pub unsafe fn as_mut_slice(&mut self) -> &mut [u8] {
        let n = self.h * self.w * self.c;
        if n == 0 {
            &mut []
        } else {
            unsafe { std::slice::from_raw_parts_mut(self.ptr, n) }
        }
    }
}

/// SAFETY: Caller pins buffers via PyBuffer guards (ReadBuf*/WriteBuf) and guarantees
/// disjoint writable slices. Send/Sync wrapper lets py.detach execute zero-copy.
struct SendReadSlice<'a>(&'a [u8]);
unsafe impl Send for SendReadSlice<'_> {}
unsafe impl Sync for SendReadSlice<'_> {}

struct SendWriteSlice<'a>(&'a mut [u8]);
unsafe impl Send for SendWriteSlice<'_> {}

/// Bit-exact OpenCV cv2.cvtColor(BGR2GRAY) 15-bit fixed-point conversion.
#[inline]
pub(crate) fn bgr_to_gray_pixel(b: u8, g: u8, r: u8) -> u8 {
    ((b as u32 * 3735 + g as u32 * 19235 + r as u32 * 9798 + 16384) >> 15) as u8
}

#[inline]
pub(crate) fn bgr_to_gray_into_slice(bgr: &[u8], gray: &mut [u8]) {
    for (px, out) in bgr.chunks_exact(3).zip(gray.iter_mut()) {
        *out = bgr_to_gray_pixel(px[0], px[1], px[2]);
    }
}

#[inline]
pub(crate) fn swap_rb_into_slice(src: &[u8], dst: &mut [u8]) {
    for (sp, dp) in src.chunks_exact(3).zip(dst.chunks_exact_mut(3)) {
        dp[0] = sp[2];
        dp[1] = sp[1];
        dp[2] = sp[0];
    }
}

#[pyfunction]
pub fn bgr_to_gray_into(
    py: Python<'_>,
    bgr_obj: &Bound<'_, PyAny>,
    gray_out_obj: &Bound<'_, PyAny>,
) -> PyResult<()> {
    let src = ReadBuf3D::get(bgr_obj)?;
    let mut dst = WriteBuf::get_2d(gray_out_obj)?;
    if src.c != 3 || dst.h != src.h || dst.w != src.w {
        return Err(PyValueError::new_err("BGR/gray shape mismatch"));
    }
    dst.ensure_disjoint_from(src.addr_len())?;
    let s = SendReadSlice(unsafe { src.as_slice() });
    let d = SendWriteSlice(unsafe { dst.as_mut_slice() });
    py.detach(move || bgr_to_gray_into_slice(s.0, d.0));
    Ok(())
}

#[pyfunction]
pub fn bgr_to_rgb_into(
    py: Python<'_>,
    src_obj: &Bound<'_, PyAny>,
    dst_obj: &Bound<'_, PyAny>,
) -> PyResult<()> {
    let src = ReadBuf3D::get(src_obj)?;
    let mut dst = WriteBuf::get_3d(dst_obj)?;
    if src.c != 3 || dst.c != 3 || dst.h != src.h || dst.w != src.w {
        return Err(PyValueError::new_err("BGR/RGB shape mismatch"));
    }
    dst.ensure_disjoint_from(src.addr_len())?;
    let s = SendReadSlice(unsafe { src.as_slice() });
    let d = SendWriteSlice(unsafe { dst.as_mut_slice() });
    py.detach(move || swap_rb_into_slice(s.0, d.0));
    Ok(())
}

/// Zero-copy single-pass ROI crop from full C-contiguous 3-channel image, optionally swapping R/B.
#[pyfunction]
pub fn crop_roi_u8_into(
    py: Python<'_>,
    src_obj: &Bound<'_, PyAny>,
    x1: usize,
    y1: usize,
    x2: usize,
    y2: usize,
    swap_rb: bool,
    dst_obj: &Bound<'_, PyAny>,
) -> PyResult<()> {
    let src = ReadBuf3D::get(src_obj)?;
    let mut dst = WriteBuf::get_3d(dst_obj)?;
    if src.c != 3 || dst.c != 3 {
        return Err(PyValueError::new_err("Expected 3-channel images"));
    }
    if x1 > x2 || y1 > y2 || x2 > src.w || y2 > src.h {
        return Err(PyValueError::new_err("ROI out of image bounds"));
    }
    let rh = y2 - y1;
    let rw = x2 - x1;
    if dst.h != rh || dst.w != rw {
        return Err(PyValueError::new_err("Destination ROI shape mismatch"));
    }
    dst.ensure_disjoint_from(src.addr_len())?;
    let w = src.w;
    let s = SendReadSlice(unsafe { src.as_slice() });
    let d = SendWriteSlice(unsafe { dst.as_mut_slice() });
    py.detach(move || {
        for ry in 0..rh {
            let srow = ((y1 + ry) * w + x1) * 3;
            let drow = ry * rw * 3;
            let s_sub = &s.0[srow..srow + rw * 3];
            let d_sub = &mut d.0[drow..drow + rw * 3];
            if swap_rb {
                swap_rb_into_slice(s_sub, d_sub);
            } else {
                d_sub.copy_from_slice(s_sub);
            }
        }
    });
    Ok(())
}

#[pyfunction]
pub fn clamp_expanded_rect_to_bubble_lobe(
    py: Python<'_>,
    gray_obj: &Bound<'_, PyAny>,
    instance: (i32, i32, i32, i32),
    expanded: (i32, i32, i32, i32),
    img_w: i32,
    img_h: i32,
) -> PyResult<(i32, i32, i32, i32)> {
    let inst = Rect::from_tuple(instance);
    let exp = Rect::from_tuple(expanded);
    let x1 = 0.max(inst.x.min(exp.x));
    let y1 = 0.max(inst.y.min(exp.y));
    let x2 = img_w.min((inst.x + inst.w).max(exp.x + exp.w));
    let y2 = img_h.min((inst.y + inst.h).max(exp.y + exp.h));
    if x2 - x1 < 12 || y2 - y1 < 12 {
        return Ok(expanded);
    }

    let gray_buf = ReadBuf2D::get(gray_obj)?;
    let (gh, gw) = (gray_buf.h as i32, gray_buf.w as i32);
    if x1 < 0 || y1 < 0 || x2 > gw || y2 > gh {
        return Err(PyValueError::new_err("Crop bounds exceed gray image"));
    }
    let cw = (x2 - x1) as usize;
    let ch = (y2 - y1) as usize;
    let ix1 = 0.max(inst.x - x1) as usize;
    let iy1 = 0.max(inst.y - y1) as usize;
    let ix2 = cw.min(0.max(inst.x + inst.w - x1) as usize);
    let iy2 = ch.min(0.max(inst.y + inst.h - y1) as usize);
    if ix2 <= ix1 || iy2 <= iy1 {
        return Ok(expanded);
    }

    let inner_area = ((iy2 - iy1) * (ix2 - ix1)).max(1);
    let g_stride = gray_buf.w;
    let g_slice = SendReadSlice(unsafe { gray_buf.as_slice() });

    let result = py.detach(move || {
        let mut chosen: Option<(super::mask::RleComponents, u32)> = None;
        for (thresh_val, is_bright) in [(200u8, true), (55u8, false)] {
            let comps = super::mask::RleComponents::from_strided_gray(
                g_slice.0,
                g_stride,
                x1 as usize,
                y1 as usize,
                cw,
                ch,
                |v| if is_bright { v >= thresh_val } else { v <= thresh_val },
            );
            let mut counts = vec![0usize; comps.num_labels];
            for run in &comps.runs {
                let ry = run.y as usize;
                if ry >= iy1 && ry < iy2 {
                    let ox0 = (run.x0 as usize).max(ix1);
                    let ox1 = (run.x1 as usize).min(ix2);
                    if ox1 > ox0 {
                        counts[run.label as usize] += ox1 - ox0;
                    }
                }
            }
            let mut best_lbl = 0usize;
            let mut best_cnt = 0usize;
            for l in 1..comps.num_labels {
                if counts[l] > best_cnt {
                    best_cnt = counts[l];
                    best_lbl = l;
                }
            }
            if best_lbl > 0 && (best_cnt as f64) >= 0.30 * (inner_area as f64) {
                chosen = Some((comps, best_lbl as u32));
                break;
            }
        }
        let Some((comps, target)) = chosen else {
            return expanded;
        };

        let mut col_sums = vec![0usize; cw];
        let mut row_sums = vec![0usize; ch];
        for run in &comps.runs {
            if run.label != target {
                continue;
            }
            let ry = run.y as usize;
            let rx0 = run.x0 as usize;
            let rx1 = run.x1 as usize;
            if ry >= iy1 && ry < iy2 {
                for s in &mut col_sums[rx0..rx1] {
                    *s += 1;
                }
            }
            let ox0 = rx0.max(ix1);
            let ox1 = rx1.min(ix2);
            if ox1 > ox0 {
                row_sums[ry] += ox1 - ox0;
            }
        }

        let band_y_h = (iy2 - iy1) as f64;
        let min_x = col_sums.iter().position(|&c| (c as f64) / band_y_h >= 0.5);
        let max_x = col_sums.iter().rposition(|&c| (c as f64) / band_y_h >= 0.5);
        let band_x_w = (ix2 - ix1) as f64;
        let min_y = row_sums.iter().position(|&c| (c as f64) / band_x_w >= 0.5);
        let max_y = row_sums.iter().rposition(|&c| (c as f64) / band_x_w >= 0.5);

        let (Some(lx1), Some(lx2), Some(ly1), Some(ly2)) = (min_x, max_x, min_y, max_y) else {
            return expanded;
        };
        let lobe_rect = Rect {
            x: lx1 as i32 + x1,
            y: ly1 as i32 + y1,
            w: (lx2 - lx1 + 1) as i32,
            h: (ly2 - ly1 + 1) as i32,
        };
        let clamped = exp.intersected(lobe_rect);
        if !clamped.is_empty() {
            clamped.united(inst).to_tuple()
        } else {
            expanded
        }
    });

    Ok(result)
}

pub(crate) struct BorrowPairMut<'a> {
    pub data: &'a mut [u8],
}
unsafe impl Send for BorrowPairMut<'_> {}

pub(crate) struct BorrowPair<'a> {
    pub data: &'a [u8],
}
unsafe impl Send for BorrowPair<'_> {}
unsafe impl Sync for BorrowPair<'_> {}

use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;

use super::buffer::{bgr_to_gray_pixel, BorrowPair, BorrowPairMut, ReadBuf2D, ReadBuf3D, WriteBuf};

// ---------------------------------------------------------------------------
// Bit-packed u64 row grid for fast morphology
// ---------------------------------------------------------------------------

#[derive(Clone)]
pub(crate) struct BitGrid {
    pub w: usize,
    pub h: usize,
    pub wpr: usize,
    pub last_mask: u64,
    pub words: Vec<u64>,
    pub row_nonzero: Vec<bool>,
}

impl BitGrid {
    #[inline]
    pub fn new(w: usize, h: usize) -> Self {
        let wpr = w.div_ceil(64);
        let rem = w % 64;
        let last_mask = if rem == 0 { u64::MAX } else { (1u64 << rem) - 1 };
        Self {
            w,
            h,
            wpr,
            last_mask,
            words: vec![0u64; h * wpr],
            row_nonzero: vec![false; h],
        }
    }

    #[inline]
    pub fn from_bytes(src: &[u8], w: usize, h: usize) -> Self {
        let mut g = Self::new(w, h);
        for y in 0..h {
            let srow = y * w;
            let grow = y * g.wpr;
            let mut any = false;
            for wi in 0..g.wpr {
                let x0 = wi * 64;
                let x1 = (x0 + 64).min(w);
                let mut word = 0u64;
                for (bit, &v) in src[srow + x0..srow + x1].iter().enumerate() {
                    if v > 0 {
                        word |= 1u64 << bit;
                    }
                }
                if word != 0 {
                    g.words[grow + wi] = word;
                    any = true;
                }
            }
            g.row_nonzero[y] = any;
        }
        g
    }

    #[inline]
    pub fn set_run(&mut self, y: usize, x0: usize, x1: usize) {
        if x0 >= x1 {
            return;
        }
        self.row_nonzero[y] = true;
        let row = y * self.wpr;
        let w0 = x0 / 64;
        let b0 = x0 % 64;
        let last = x1 - 1;
        let w1 = last / 64;
        let b1 = last % 64;
        if w0 == w1 {
            let hi = if b1 == 63 { u64::MAX } else { (1u64 << (b1 + 1)) - 1 };
            let lo = u64::MAX << b0;
            self.words[row + w0] |= hi & lo;
        } else {
            self.words[row + w0] |= u64::MAX << b0;
            for wi in (w0 + 1)..w1 {
                self.words[row + wi] = u64::MAX;
            }
            let hi = if b1 == 63 { u64::MAX } else { (1u64 << (b1 + 1)) - 1 };
            self.words[row + w1] |= hi;
        }
    }

    #[inline]
    pub fn to_bytes_with(&self, on_val: u8) -> Vec<u8> {
        let mut out = vec![0u8; self.w * self.h];
        for y in 0..self.h {
            if !self.row_nonzero[y] {
                continue;
            }
            let grow = y * self.wpr;
            let orow = y * self.w;
            for wi in 0..self.wpr {
                let mut word = self.words[grow + wi];
                while word != 0 {
                    let b = word.trailing_zeros() as usize;
                    out[orow + wi * 64 + b] = on_val;
                    word &= word - 1;
                }
            }
        }
        out
    }

    #[inline]
    pub fn count_ones(&self) -> usize {
        self.words.iter().map(|w| w.count_ones() as usize).sum()
    }
}

/// dst[i] |= src shifted right by `d` bits (dst bit x receives src bit x + d).
/// Valid for 0 <= d < 64.
#[inline]
fn row_or_shift_right(dst: &mut [u64], src: &[u64], d: usize) {
    let wpr = dst.len();
    if d == 0 {
        for (o, &s) in dst.iter_mut().zip(src.iter()) {
            *o |= s;
        }
        return;
    }
    let inv = 64 - d;
    for i in 0..wpr {
        let mut v = src[i] >> d;
        if i + 1 < wpr {
            v |= src[i + 1] << inv;
        }
        dst[i] |= v;
    }
}

/// dst[i] |= src shifted left by `d` bits (dst bit x receives src bit x - d).
/// Valid for 0 <= d < 64.
#[inline]
fn row_or_shift_left(dst: &mut [u64], src: &[u64], d: usize, last_mask: u64) {
    let wpr = dst.len();
    if d == 0 {
        for (o, &s) in dst.iter_mut().zip(src.iter()) {
            *o |= s;
        }
        return;
    }
    let inv = 64 - d;
    for i in 0..wpr {
        let mut v = src[i] << d;
        if i > 0 {
            v |= src[i - 1] >> inv;
        }
        dst[i] |= v;
    }
    if wpr > 0 {
        dst[wpr - 1] &= last_mask;
    }
}

/// dst[i] &= src shifted right by `d` bits (0 shifted in from right).
#[inline]
fn row_and_shift_right(dst: &mut [u64], src: &[u64], d: usize) {
    let wpr = dst.len();
    if d == 0 {
        for (o, &s) in dst.iter_mut().zip(src.iter()) {
            *o &= s;
        }
        return;
    }
    let inv = 64 - d;
    for i in 0..wpr {
        let mut v = src[i] >> d;
        if i + 1 < wpr {
            v |= src[i + 1] << inv;
        }
        dst[i] &= v;
    }
}

/// dst[i] &= src shifted left by `d` bits (0 shifted in from left).
#[inline]
fn row_and_shift_left(dst: &mut [u64], src: &[u64], d: usize) {
    let wpr = dst.len();
    if d == 0 {
        for (o, &s) in dst.iter_mut().zip(src.iter()) {
            *o &= s;
        }
        return;
    }
    let inv = 64 - d;
    for i in 0..wpr {
        let mut v = src[i] << d;
        if i > 0 {
            v |= src[i - 1] >> inv;
        }
        dst[i] &= v;
    }
}

/// Expand row horizontally by OR over [-r ..= r] using exact log2 decomposition.
/// Caller ensures r < 64 and tmp1/tmp2 have len == wpr.
#[inline]
fn expand_row_or_sym(
    src: &[u64],
    dst: &mut [u64],
    r: usize,
    last_mask: u64,
    blk: &mut [u64],
    next_blk: &mut [u64],
) {
    dst.copy_from_slice(src);
    if r == 0 {
        return;
    }
    // Right half: OR_{d=0..=r} src[x + d]
    let total = r + 1;
    let mut offset = 0usize;
    blk.copy_from_slice(src);
    let mut len = 1usize;
    let mut res_r_init = false;
    while len <= total {
        if (total & len) != 0 {
            if !res_r_init {
                dst.copy_from_slice(blk);
                res_r_init = true;
            } else {
                row_or_shift_right(dst, blk, offset);
            }
            offset += len;
        }
        let half = len;
        len <<= 1;
        if len <= total {
            next_blk.copy_from_slice(blk);
            row_or_shift_right(next_blk, blk, half);
            blk.copy_from_slice(next_blk);
        }
    }
    // Left half: OR_{d=1..=r} src[x - d]
    let mut offset_l = 1usize;
    blk.copy_from_slice(src);
    let mut len_l = 1usize;
    while len_l <= r {
        if (r & len_l) != 0 {
            row_or_shift_left(dst, blk, offset_l, last_mask);
            offset_l += len_l;
        }
        let half = len_l;
        len_l <<= 1;
        if len_l <= r {
            next_blk.copy_from_slice(blk);
            row_or_shift_left(next_blk, blk, half, last_mask);
            blk.copy_from_slice(next_blk);
        }
    }
}

/// Contract row horizontally by AND over [-r ..= r] (0 outside [0..w)) using exact log2 decomposition.
#[inline]
fn expand_row_and_sym(
    src: &[u64],
    dst: &mut [u64],
    r: usize,
    last_mask: u64,
    blk: &mut [u64],
    next_blk: &mut [u64],
) {
    if r == 0 {
        dst.copy_from_slice(src);
        return;
    }
    let total = r + 1;
    let mut offset = 0usize;
    blk.copy_from_slice(src);
    let mut len = 1usize;
    let mut res_init = false;
    while len <= total {
        if (total & len) != 0 {
            if !res_init {
                dst.copy_from_slice(blk);
                res_init = true;
            } else {
                row_and_shift_right(dst, blk, offset);
            }
            offset += len;
        }
        let half = len;
        len <<= 1;
        if len <= total {
            next_blk.copy_from_slice(blk);
            row_and_shift_right(next_blk, blk, half);
            blk.copy_from_slice(next_blk);
        }
    }
    let mut offset_l = 1usize;
    blk.copy_from_slice(src);
    let mut len_l = 1usize;
    while len_l <= r {
        if (r & len_l) != 0 {
            row_and_shift_left(dst, blk, offset_l);
            offset_l += len_l;
        }
        let half = len_l;
        len_l <<= 1;
        if len_l <= r {
            next_blk.copy_from_slice(blk);
            row_and_shift_left(next_blk, blk, half);
            blk.copy_from_slice(next_blk);
        }
    }
    if let Some(last) = dst.last_mut() {
        *last &= last_mask;
    }
}

/// Compute symmetric half-widths (dy, radius_dx) matching OpenCV getStructuringElement(MORPH_ELLIPSE, (k, k)).
pub(crate) fn ellipse_radii(k: usize) -> Vec<(i32, usize)> {
    let k_i = k.max(1) as i32;
    let r = k_i / 2;
    let mut out = Vec::with_capacity(k_i as usize);
    for i in 0..k_i {
        let dy = i - r;
        let dx = if r > 0 {
            let num = (r * r - dy * dy) as f64;
            let den = (r * r) as f64;
            ((r as f64) * (num / den).sqrt() + 0.5).floor() as i32
        } else {
            0
        };
        let eff_r = dx.min(r).max(0) as usize;
        out.push((dy, eff_r));
    }
    out
}

/// Fast bit-packed elliptical dilation (0-border, matches OpenCV dilate on binary masks).
pub(crate) fn dilate_ellipse_bits(src: &BitGrid, k: usize) -> BitGrid {
    let mut out = BitGrid::new(src.w, src.h);
    if src.w == 0 || src.h == 0 {
        return out;
    }
    let radii = ellipse_radii(k);
    let mut unique_r: Vec<usize> = radii.iter().map(|&(_, r)| r).collect();
    unique_r.sort_unstable();
    unique_r.dedup();

    let wpr = src.wpr;
    let mut expanded_by_r: Vec<Vec<u64>> = vec![Vec::new(); unique_r.len()];
    let mut row_buf = vec![0u64; wpr];
    let mut blk = vec![0u64; wpr];
    let mut next_blk = vec![0u64; wpr];

    // Map each radius value to its slot in expanded_by_r
    let max_r = *unique_r.last().unwrap_or(&0);
    let mut r_slot = vec![0usize; max_r + 1];
    for (slot, &rv) in unique_r.iter().enumerate() {
        r_slot[rv] = slot;
        expanded_by_r[slot] = vec![0u64; src.h * wpr];
    }

    for y in 0..src.h {
        if !src.row_nonzero[y] {
            continue;
        }
        let srow = &src.words[y * wpr..(y + 1) * wpr];
        for (slot, &rv) in unique_r.iter().enumerate() {
            if rv == 0 {
                expanded_by_r[slot][y * wpr..(y + 1) * wpr].copy_from_slice(srow);
            } else {
                expand_row_or_sym(srow, &mut row_buf, rv, src.last_mask, &mut blk, &mut next_blk);
                expanded_by_r[slot][y * wpr..(y + 1) * wpr].copy_from_slice(&row_buf);
            }
        }
    }

    let hi_h = src.h as i32 - 1;
    // Scatter/gather: iterate source non-zero rows and OR into affected dst rows.
    for sy in 0..src.h {
        if !src.row_nonzero[sy] {
            continue;
        }
        let sy_i = sy as i32;
        for &(dy, rv) in &radii {
            let oy = sy_i - dy;
            if oy < 0 || oy > hi_h {
                continue;
            }
            let oy_u = oy as usize;
            let slot = r_slot[rv];
            let erow = &expanded_by_r[slot][sy * wpr..(sy + 1) * wpr];
            let orow = &mut out.words[oy_u * wpr..(oy_u + 1) * wpr];
            for (o, &e) in orow.iter_mut().zip(erow.iter()) {
                *o |= e;
            }
            out.row_nonzero[oy_u] = true;
        }
    }
    out
}

/// Fast bit-packed elliptical erosion (0-border for safe_bubble_interior).
pub(crate) fn erode_ellipse_bits(src: &BitGrid, k: usize) -> BitGrid {
    let mut out = BitGrid::new(src.w, src.h);
    if src.w == 0 || src.h == 0 {
        return out;
    }
    let radii = ellipse_radii(k);
    let mut unique_r: Vec<usize> = radii.iter().map(|&(_, r)| r).collect();
    unique_r.sort_unstable();
    unique_r.dedup();
    let max_r = *unique_r.last().unwrap_or(&0);
    let mut r_slot = vec![0usize; max_r + 1];
    let wpr = src.wpr;
    let mut eroded_by_r: Vec<Vec<u64>> = Vec::with_capacity(unique_r.len());
    for (slot, &rv) in unique_r.iter().enumerate() {
        r_slot[rv] = slot;
        eroded_by_r.push(vec![0u64; src.h * wpr]);
    }
    let mut row_buf = vec![0u64; wpr];
    let mut blk = vec![0u64; wpr];
    let mut next_blk = vec![0u64; wpr];
    for y in 0..src.h {
        if !src.row_nonzero[y] {
            continue;
        }
        let srow = &src.words[y * wpr..(y + 1) * wpr];
        for (slot, &rv) in unique_r.iter().enumerate() {
            expand_row_and_sym(srow, &mut row_buf, rv, src.last_mask, &mut blk, &mut next_blk);
            eroded_by_r[slot][y * wpr..(y + 1) * wpr].copy_from_slice(&row_buf);
        }
    }

    let hi_h = src.h as i32 - 1;
    let half_y = (k / 2) as i32;
    for y in 0..src.h {
        let yi = y as i32;
        if yi < half_y || yi > hi_h - half_y {
            continue;
        }
        let mut all_nz = true;
        for &(dy, _) in &radii {
            if !src.row_nonzero[(yi + dy) as usize] {
                all_nz = false;
                break;
            }
        }
        if !all_nz {
            continue;
        }
        let orow = &mut out.words[y * wpr..(y + 1) * wpr];
        orow.fill(u64::MAX);
        if let Some(last) = orow.last_mut() {
            *last = src.last_mask;
        }
        for &(dy, rv) in &radii {
            let ny = (yi + dy) as usize;
            let slot = r_slot[rv];
            let erow = &eroded_by_r[slot][ny * wpr..(ny + 1) * wpr];
            for (o, &e) in orow.iter_mut().zip(erow.iter()) {
                *o &= e;
            }
        }
        out.row_nonzero[y] = orow.iter().any(|&w| w != 0);
    }
    out
}

/// Fast separable bit-packed rectangular dilation (0-border, matches cv2.dilate(..., MORPH_RECT(k, k))).
pub(crate) fn dilate_rect_bits(src: &BitGrid, k: usize) -> BitGrid {
    let mut out = BitGrid::new(src.w, src.h);
    if src.w == 0 || src.h == 0 {
        return out;
    }
    let r = k / 2;
    let wpr = src.wpr;
    let mut horiz = vec![0u64; src.h * wpr];
    let mut horiz_nz = vec![false; src.h];
    let mut blk = vec![0u64; wpr];
    let mut next_blk = vec![0u64; wpr];
    for y in 0..src.h {
        if !src.row_nonzero[y] {
            continue;
        }
        expand_row_or_sym(
            &src.words[y * wpr..(y + 1) * wpr],
            &mut horiz[y * wpr..(y + 1) * wpr],
            r,
            src.last_mask,
            &mut blk,
            &mut next_blk,
        );
        horiz_nz[y] = true;
    }
    // Vertical OR over [y - r ..= y + r] using row-scatter (skip empty rows).
    let hi_h = src.h as i32 - 1;
    // Fast path: when r is small, direct row-OR with doubling vertically using 2^j row OR pyramid.
    // Even simpler: compute vertical OR of [0..=2*r] shifted by -r via sparse pyramid!
    let mut active_rows = Vec::new();
    for (y, &nz) in horiz_nz.iter().enumerate() {
        if nz {
            active_rows.push(y);
        }
    }
    if active_rows.is_empty() {
        return out;
    }
    for y in active_rows {
        let y0 = 0.max(y as i32 - r as i32) as usize;
        let y1 = hi_h.min(y as i32 + r as i32) as usize;
        let hrow = &horiz[y * wpr..(y + 1) * wpr];
        for oy in y0..=y1 {
            let orow = &mut out.words[oy * wpr..(oy + 1) * wpr];
            for (o, &hv) in orow.iter_mut().zip(hrow.iter()) {
                *o |= hv;
            }
            out.row_nonzero[oy] = true;
        }
    }
    out
}

pub(crate) fn dilate_ellipse(src: &[u8], w: usize, h: usize, k: usize, on_val: u8) -> Vec<u8> {
    let g = BitGrid::from_bytes(src, w, h);
    dilate_ellipse_bits(&g, k).to_bytes_with(on_val)
}

#[cfg(test)]
pub(crate) fn dilate_rect(src: &[u8], w: usize, h: usize, k: usize) -> Vec<u8> {
    let g = BitGrid::from_bytes(src, w, h);
    dilate_rect_bits(&g, k).to_bytes_with(255)
}

// ---------------------------------------------------------------------------
// Zero-division scanline span exterior flood-fill
// ---------------------------------------------------------------------------

/// 4-connected exterior flood-fill from (1, 1) on sentinel-walled (w + 4) x (h + 4) grid.
/// State: 0 = wall / mask pixel, 1 = open non-mask, 2 = exterior-reachable.
fn scanline_exterior_flood_fill_4(
    mask_nonzero: &[u8],
    w: usize,
    h: usize,
) -> (Vec<u8>, usize) {
    let pw = w + 4;
    let ph = h + 4;
    let mut state = vec![1u8; pw * ph];
    // Outer 1px sentinel wall = 0 eliminates all bounds checks during scanline sweeps.
    state[..pw].fill(0);
    state[(ph - 1) * pw..].fill(0);
    for y in 0..ph {
        let row = y * pw;
        state[row] = 0;
        state[row + pw - 1] = 0;
    }
    for y in 0..h {
        let srow = y * w;
        let prow = (y + 2) * pw + 2;
        for x in 0..w {
            if mask_nonzero[srow + x] > 0 {
                state[prow + x] = 0;
            }
        }
    }

    let mut stack = Vec::with_capacity((pw + ph) * 2);
    let seed = pw + 1; // (1, 1), guaranteed inside the 1px open margin around the image
    state[seed] = 2;
    stack.push(seed);
    while let Some(idx) = stack.pop() {
        let mut xl = idx;
        while state[xl - 1] == 1 {
            xl -= 1;
        }
        let mut xr = idx;
        while state[xr + 1] == 1 {
            xr += 1;
        }
        for p in xl..=xr {
            state[p] = 2;
        }
        for delta_row in [xl - pw..=xr - pw, xl + pw..=xr + pw] {
            let mut in_span = false;
            for np in delta_row {
                if state[np] == 1 {
                    if !in_span {
                        stack.push(np);
                        in_span = true;
                    }
                } else {
                    in_span = false;
                }
            }
        }
    }
    (state, pw)
}

/// Exact scanline flood-fill directly from a BitGrid, outputting a solid BitGrid (bubble + enclosed holes).
fn safe_bubble_interior_bits(zone: &BitGrid) -> BitGrid {
    let (w, h) = (zone.w, zone.h);
    let pw = w + 4;
    let ph = h + 4;
    let mut state = vec![1u8; pw * ph];
    state[..pw].fill(0);
    state[(ph - 1) * pw..].fill(0);
    for y in 0..ph {
        let row = y * pw;
        state[row] = 0;
        state[row + pw - 1] = 0;
    }
    for y in 0..h {
        if !zone.row_nonzero[y] {
            continue;
        }
        let grow = y * zone.wpr;
        let prow = (y + 2) * pw + 2;
        for wi in 0..zone.wpr {
            let mut word = zone.words[grow + wi];
            while word != 0 {
                let b = word.trailing_zeros() as usize;
                state[prow + wi * 64 + b] = 0;
                word &= word - 1;
            }
        }
    }

    let mut stack = Vec::with_capacity((pw + ph) * 2);
    let seed = pw + 1;
    state[seed] = 2;
    stack.push(seed);
    while let Some(idx) = stack.pop() {
        let mut xl = idx;
        while state[xl - 1] == 1 {
            xl -= 1;
        }
        let mut xr = idx;
        while state[xr + 1] == 1 {
            xr += 1;
        }
        for p in xl..=xr {
            state[p] = 2;
        }
        for delta_row in [xl - pw..=xr - pw, xl + pw..=xr + pw] {
            let mut in_span = false;
            for np in delta_row {
                if state[np] == 1 {
                    if !in_span {
                        stack.push(np);
                        in_span = true;
                    }
                } else {
                    in_span = false;
                }
            }
        }
    }

    let mut solid = BitGrid::new(w, h);
    for y in 0..h {
        let prow = (y + 2) * pw + 2;
        let grow = y * solid.wpr;
        let mut any = false;
        for wi in 0..solid.wpr {
            let x0 = wi * 64;
            let x1 = (x0 + 64).min(w);
            let mut word = 0u64;
            for (bit, &st) in state[prow + x0..prow + x1].iter().enumerate() {
                if st != 2 {
                    word |= 1u64 << bit;
                }
            }
            if word != 0 {
                solid.words[grow + wi] = word;
                any = true;
            }
        }
        solid.row_nonzero[y] = any;
    }
    erode_ellipse_bits(&solid, 9)
}

pub(crate) fn safe_bubble_interior_into_slice(zone: &[u8], out: &mut [u8], w: usize, h: usize) {
    if w == 0 || h == 0 {
        return;
    }
    let g = BitGrid::from_bytes(zone, w, h);
    let eroded = safe_bubble_interior_bits(&g);
    out.fill(0);
    for y in 0..h {
        if !eroded.row_nonzero[y] {
            continue;
        }
        let grow = y * eroded.wpr;
        let orow = y * w;
        for wi in 0..eroded.wpr {
            let mut word = eroded.words[grow + wi];
            while word != 0 {
                let b = word.trailing_zeros() as usize;
                out[orow + wi * 64 + b] = 255;
                word &= word - 1;
            }
        }
    }
}

#[cfg(test)]
pub(crate) fn safe_bubble_interior_inner(zone: &[u8], w: usize, h: usize) -> Vec<u8> {
    let mut out = vec![0u8; w * h];
    safe_bubble_interior_into_slice(zone, &mut out, w, h);
    out
}

pub(crate) fn find_enclosed_mask_holes_into_slice(
    binary: &[u8],
    out: &mut [u8],
    w: usize,
    h: usize,
) -> bool {
    if w == 0 || h == 0 || !binary.iter().any(|&v| v > 0) {
        return false;
    }
    let (ext, pw) = scanline_exterior_flood_fill_4(binary, w, h);
    let mut any_hole = false;
    for y in 0..h {
        let orow = y * w;
        let prow = (y + 2) * pw + 2;
        for x in 0..w {
            if ext[prow + x] == 1 {
                out[orow + x] = 255;
                any_hole = true;
            } else {
                out[orow + x] = 0;
            }
        }
    }
    any_hole
}

// ---------------------------------------------------------------------------
// Run-Length 8-Way Connected Components (RleComponents)
// ---------------------------------------------------------------------------

#[derive(Clone, Copy, Debug)]
pub(crate) struct Run {
    pub y: u32,
    pub x0: u32,
    pub x1: u32, // exclusive
    pub label: u32,
}

pub(crate) struct RleComponents {
    pub num_labels: usize,
    pub runs: Vec<Run>,
    pub stats: Vec<[i32; 5]>, // [min_x, min_y, w, h, area]
}

#[inline]
fn uf_find(parent: &mut [u32], mut x: u32) -> u32 {
    while parent[x as usize] != x {
        let gp = parent[parent[x as usize] as usize];
        parent[x as usize] = gp;
        x = gp;
    }
    x
}

#[inline]
fn uf_union(parent: &mut [u32], a: u32, b: u32) {
    let ra = uf_find(parent, a);
    let rb = uf_find(parent, b);
    if ra != rb {
        if ra < rb {
            parent[rb as usize] = ra;
        } else {
            parent[ra as usize] = rb;
        }
    }
}

impl RleComponents {
    fn finalize(mut runs: Vec<Run>, mut parent: Vec<u32>) -> Self {
        let mut remap = vec![0u32; parent.len()];
        let mut num_labels = 1usize;
        for i in 1..parent.len() {
            let r = uf_find(&mut parent, i as u32) as usize;
            if r == i {
                remap[i] = num_labels as u32;
                num_labels += 1;
            } else {
                remap[i] = remap[r];
            }
        }
        let mut min_x = vec![i32::MAX; num_labels];
        let mut min_y = vec![i32::MAX; num_labels];
        let mut max_x = vec![i32::MIN; num_labels];
        let mut max_y = vec![i32::MIN; num_labels];
        let mut area = vec![0i32; num_labels];
        for run in &mut runs {
            let lbl = remap[run.label as usize];
            run.label = lbl;
            let li = lbl as usize;
            let x0 = run.x0 as i32;
            let x1_inc = run.x1 as i32 - 1;
            let y = run.y as i32;
            if x0 < min_x[li] {
                min_x[li] = x0;
            }
            if x1_inc > max_x[li] {
                max_x[li] = x1_inc;
            }
            if y < min_y[li] {
                min_y[li] = y;
            }
            if y > max_y[li] {
                max_y[li] = y;
            }
            area[li] += (run.x1 - run.x0) as i32;
        }
        let mut stats = vec![[0i32; 5]; num_labels];
        for li in 1..num_labels {
            if area[li] > 0 {
                stats[li] = [
                    min_x[li],
                    min_y[li],
                    max_x[li] - min_x[li] + 1,
                    max_y[li] - min_y[li] + 1,
                    area[li],
                ];
            }
        }
        Self {
            num_labels,
            runs,
            stats,
        }
    }

    #[inline]
    fn link_row(
        runs: &mut [Run],
        parent: &mut Vec<u32>,
        prev_start: usize,
        prev_end: usize,
        cur_start: usize,
        cur_end: usize,
    ) {
        let mut p = prev_start;
        for c in cur_start..cur_end {
            let x0 = runs[c].x0;
            let x1 = runs[c].x1;
            while p < prev_end && runs[p].x1 < x0 {
                p += 1;
            }
            let mut q = p;
            let mut lbl = 0u32;
            while q < prev_end && runs[q].x0 <= x1 {
                let pl = uf_find(parent, runs[q].label);
                if lbl == 0 {
                    lbl = pl;
                } else if pl != lbl {
                    uf_union(parent, lbl, pl);
                    lbl = lbl.min(pl);
                }
                q += 1;
            }
            if lbl == 0 {
                let nid = parent.len() as u32;
                parent.push(nid);
                runs[c].label = nid;
            } else {
                runs[c].label = lbl;
            }
        }
    }

    pub fn from_pred<F>(w: usize, h: usize, mut pred: F) -> Self
    where
        F: FnMut(usize, usize) -> bool,
    {
        let mut runs: Vec<Run> = Vec::with_capacity(h * 2);
        let mut parent: Vec<u32> = vec![0];
        let mut prev_start = 0usize;
        let mut prev_end = 0usize;
        for y in 0..h {
            let cur_start = runs.len();
            let mut x = 0usize;
            while x < w {
                if !pred(x, y) {
                    x += 1;
                    continue;
                }
                let x0 = x;
                x += 1;
                while x < w && pred(x, y) {
                    x += 1;
                }
                runs.push(Run {
                    y: y as u32,
                    x0: x0 as u32,
                    x1: x as u32,
                    label: 0,
                });
            }
            let cur_end = runs.len();
            Self::link_row(&mut runs, &mut parent, prev_start, prev_end, cur_start, cur_end);
            prev_start = cur_start;
            prev_end = cur_end;
        }
        Self::finalize(runs, parent)
    }

    pub fn from_strided_gray<F>(
        gray: &[u8],
        stride: usize,
        ox: usize,
        oy: usize,
        cw: usize,
        ch: usize,
        mut pred: F,
    ) -> Self
    where
        F: FnMut(u8) -> bool,
    {
        let mut runs: Vec<Run> = Vec::with_capacity(ch * 2);
        let mut parent: Vec<u32> = vec![0];
        let mut prev_start = 0usize;
        let mut prev_end = 0usize;
        for y in 0..ch {
            let row = &gray[(oy + y) * stride + ox..(oy + y) * stride + ox + cw];
            let cur_start = runs.len();
            let mut x = 0usize;
            while x < cw {
                if !pred(row[x]) {
                    x += 1;
                    continue;
                }
                let x0 = x;
                x += 1;
                while x < cw && pred(row[x]) {
                    x += 1;
                }
                runs.push(Run {
                    y: y as u32,
                    x0: x0 as u32,
                    x1: x as u32,
                    label: 0,
                });
            }
            let cur_end = runs.len();
            Self::link_row(&mut runs, &mut parent, prev_start, prev_end, cur_start, cur_end);
            prev_start = cur_start;
            prev_end = cur_end;
        }
        Self::finalize(runs, parent)
    }

    pub fn from_bytes(mask: &[u8], w: usize, h: usize) -> Self {
        Self::from_strided_gray(mask, w, 0, 0, w, h, |v| v > 0)
    }

    pub fn from_bitgrid(grid: &BitGrid) -> Self {
        let (w, h, wpr) = (grid.w, grid.h, grid.wpr);
        let mut runs: Vec<Run> = Vec::with_capacity(h * 2);
        let mut parent: Vec<u32> = vec![0];
        let mut prev_start = 0usize;
        let mut prev_end = 0usize;
        for y in 0..h {
            let cur_start = runs.len();
            if grid.row_nonzero[y] {
                let row = &grid.words[y * wpr..(y + 1) * wpr];
                let mut open_x0: Option<u32> = None;
                for (wi, &word_orig) in row.iter().enumerate() {
                    let base = wi * 64;
                    if word_orig == 0 {
                        if let Some(x0) = open_x0.take() {
                            runs.push(Run {
                                y: y as u32,
                                x0,
                                x1: base as u32,
                                label: 0,
                            });
                        }
                        continue;
                    }
                    if word_orig == u64::MAX {
                        if open_x0.is_none() {
                            open_x0 = Some(base as u32);
                        }
                        continue;
                    }
                    let mut word = word_orig;
                    let mut bit = 0usize;
                    while bit < 64 {
                        if word == 0 {
                            if let Some(x0) = open_x0.take() {
                                runs.push(Run {
                                    y: y as u32,
                                    x0,
                                    x1: (base + bit) as u32,
                                    label: 0,
                                });
                            }
                            break;
                        }
                        let tz = word.trailing_zeros() as usize;
                        if tz > 0 {
                            if let Some(x0) = open_x0.take() {
                                runs.push(Run {
                                    y: y as u32,
                                    x0,
                                    x1: (base + bit) as u32,
                                    label: 0,
                                });
                            }
                            bit += tz;
                            word >>= tz;
                        }
                        let to = word.trailing_ones() as usize;
                        if open_x0.is_none() {
                            open_x0 = Some((base + bit) as u32);
                        }
                        bit += to;
                        if to < 64 {
                            word >>= to;
                        } else {
                            word = 0;
                        }
                        if bit < 64 {
                            if let Some(x0) = open_x0.take() {
                                runs.push(Run {
                                    y: y as u32,
                                    x0,
                                    x1: (base + bit) as u32,
                                    label: 0,
                                });
                            }
                        }
                    }
                }
                if let Some(x0) = open_x0.take() {
                    runs.push(Run {
                        y: y as u32,
                        x0,
                        x1: w as u32,
                        label: 0,
                    });
                }
            }
            let cur_end = runs.len();
            Self::link_row(&mut runs, &mut parent, prev_start, prev_end, cur_start, cur_end);
            prev_start = cur_start;
            prev_end = cur_end;
        }
        Self::finalize(runs, parent)
    }

    #[inline]
    pub fn label_to_bitgrid(&self, w: usize, h: usize, target: u32) -> BitGrid {
        let mut g = BitGrid::new(w, h);
        for run in &self.runs {
            if run.label == target {
                g.set_run(run.y as usize, run.x0 as usize, run.x1 as usize);
            }
        }
        g
    }

    #[inline]
    pub fn flags_to_bitgrid(&self, w: usize, h: usize, flags: &[bool]) -> BitGrid {
        let mut g = BitGrid::new(w, h);
        for run in &self.runs {
            if flags[run.label as usize] {
                g.set_run(run.y as usize, run.x0 as usize, run.x1 as usize);
            }
        }
        g
    }
}

#[inline]
pub(crate) fn hist_quantile(hist: &[usize; 256], n: usize, q_num: usize, q_den: usize) -> f64 {
    if n == 0 {
        return 0.0;
    }
    let num = (n - 1) * q_num;
    let lo_idx = num / q_den;
    let rem = num % q_den;
    let hi_idx = lo_idx + usize::from(rem > 0);
    let mut cum = 0usize;
    let mut lo_val = 0usize;
    let mut hi_val = 0usize;
    let mut got_lo = false;
    for (v, &c) in hist.iter().enumerate() {
        cum += c;
        if !got_lo && cum > lo_idx {
            lo_val = v;
            got_lo = true;
        }
        if cum > hi_idx {
            hi_val = v;
            break;
        }
    }
    let frac = (rem as f64) / (q_den as f64);
    (lo_val as f64) + ((hi_val as f64) - (lo_val as f64)) * frac
}

#[inline]
pub(crate) fn hist_quantiles_25_50_75(hist: &[usize; 256], n: usize) -> (f64, f64, f64) {
    (
        hist_quantile(hist, n, 1, 4),
        hist_quantile(hist, n, 1, 2),
        hist_quantile(hist, n, 3, 4),
    )
}

#[inline]
pub(crate) fn hist_median_u8(hist: &[usize; 256], n: usize) -> u8 {
    hist_quantile(hist, n, 1, 2) as u8
}

#[pyfunction]
pub fn safe_bubble_interior_into(
    py: Python<'_>,
    zone_obj: &Bound<'_, PyAny>,
    out_obj: &Bound<'_, PyAny>,
) -> PyResult<()> {
    let src = ReadBuf2D::get(zone_obj)?;
    let mut dst = WriteBuf::get_2d(out_obj)?;
    if dst.h != src.h || dst.w != src.w {
        return Err(PyValueError::new_err("zone/out shape mismatch"));
    }
    dst.ensure_disjoint_from(src.addr_len())?;
    let (w, h) = (src.w, src.h);
    let s = BorrowPair {
        data: unsafe { src.as_slice() },
    };
    let d = BorrowPairMut {
        data: unsafe { dst.as_mut_slice() },
    };
    py.detach(move || safe_bubble_interior_into_slice(s.data, d.data, w, h));
    Ok(())
}

#[pyfunction]
pub fn find_enclosed_mask_holes_into(
    py: Python<'_>,
    binary_mask_obj: &Bound<'_, PyAny>,
    out_obj: &Bound<'_, PyAny>,
) -> PyResult<bool> {
    let src = ReadBuf2D::get(binary_mask_obj)?;
    let mut dst = WriteBuf::get_2d(out_obj)?;
    if dst.h != src.h || dst.w != src.w {
        return Err(PyValueError::new_err("binary_mask/out shape mismatch"));
    }
    dst.ensure_disjoint_from(src.addr_len())?;
    let (w, h) = (src.w, src.h);
    let s = BorrowPair {
        data: unsafe { src.as_slice() },
    };
    let d = BorrowPairMut {
        data: unsafe { dst.as_mut_slice() },
    };
    Ok(py.detach(move || find_enclosed_mask_holes_into_slice(s.data, d.data, w, h)))
}

#[pyfunction]
pub fn score_text_block(
    py: Python<'_>,
    gray_obj: &Bound<'_, PyAny>,
    block_rect: (i32, i32, i32, i32),
) -> PyResult<f64> {
    let gray = ReadBuf2D::get(gray_obj)?;
    let (bx, by, bw, bh) = block_rect;
    let x1 = 0.max(bx);
    let y1 = 0.max(by);
    let x2 = (gray.w as i32).min(bx + bw);
    let y2 = (gray.h as i32).min(by + bh);
    if x2 - x1 < 8 || y2 - y1 < 8 {
        return Ok(0.0);
    }
    let gw = gray.w;
    let cw = (x2 - x1) as usize;
    let ch = (y2 - y1) as usize;
    let g = BorrowPair {
        data: unsafe { gray.as_slice() },
    };
    let score = py.detach(move || {
        let mut hist = [0usize; 256];
        for y in y1..y2 {
            let row = (y as usize) * gw;
            for &v in &g.data[row + x1 as usize..row + x2 as usize] {
                hist[v as usize] += 1;
            }
        }
        let background = hist_quantile(&hist, cw * ch, 1, 2);
        let comps = RleComponents::from_strided_gray(
            g.data,
            gw,
            x1 as usize,
            y1 as usize,
            cw,
            ch,
            |v| ((v as f64) - background).abs() > 60.0,
        );
        let mut total_px = 0usize;
        let mut letter_px = 0usize;
        let mut letters = 0usize;
        for st in &comps.stats[1..comps.num_labels] {
            let (cbw, cbh, carea) = (st[2], st[3], st[4]);
            total_px += carea as usize;
            if carea < 10 {
                continue;
            }
            let fill = (carea as f64) / (1.max(cbw * cbh) as f64);
            let elongation = (cbw.max(cbh) as f64) / (1.max(cbw.min(cbh)) as f64);
            if fill < 0.28 || elongation > 8.0 {
                continue;
            }
            letters += 1;
            letter_px += carea as usize;
        }
        if total_px < 20 || letters < 2 {
            return 0.0;
        }
        let coverage = (letter_px as f64) / (1.max((y2 - y1) * (x2 - x1)) as f64);
        if !(0.02..=0.75).contains(&coverage) {
            return 0.0;
        }
        let purity = (letter_px as f64) / (total_px as f64);
        if purity >= 0.45 {
            purity
        } else {
            0.0
        }
    });
    Ok(score)
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn build_text_pixel_mask_zero_copy(
    bgr: &[u8],
    mask_out: &mut [u8],
    direct_out: &mut [u8],
    h: usize,
    w: usize,
    poly_bboxes: &[(i32, i32, i32, i32)],
    expanded_rects: &[Option<(i32, i32, i32, i32)>],
    inpaint_padding: i32,
) -> (bool, Vec<usize>) {
    mask_out.fill(0);
    let pad = inpaint_padding.max(3) as usize;
    let hi_w = w as i32;
    let hi_h = h as i32;
    let mut direct_any = false;
    let mut fallback_indices = Vec::new();
    let mut crop: Vec<u8> = Vec::with_capacity(256 * 256);

    for (idx, &(rx, ry, rw, rh)) in poly_bboxes.iter().enumerate() {
        let bx1 = 0.max(rx);
        let by1 = 0.max(ry);
        let bx2 = hi_w.min(rx + rw);
        let by2 = hi_h.min(ry + rh);
        if bx2 - bx1 < 4 || by2 - by1 < 4 {
            continue;
        }

        let mut ex1 = bx1;
        let mut ey1 = by1;
        let mut ex2 = bx2;
        let mut ey2 = by2;
        if let Some(Some((erx, ery, erw, erh))) = expanded_rects.get(idx) {
            ex1 = 0.max(bx1.min(*erx));
            ey1 = 0.max(by1.min(*ery));
            ex2 = hi_w.min(bx2.max(*erx + *erw));
            ey2 = hi_h.min(by2.max(*ery + *erh));
        }

        let pad_ctx = (bx2 - bx1).max(by2 - by1).clamp(40, 112);
        let x1 = 0.max(ex1 - pad_ctx) as usize;
        let y1 = 0.max(ey1 - pad_ctx) as usize;
        let x2 = hi_w.min(ex2 + pad_ctx) as usize;
        let y2 = hi_h.min(ey2 + pad_ctx) as usize;
        let cw = x2 - x1;
        let ch = y2 - y1;
        let cn = cw * ch;

        // Crop-local BGR->Gray directly from source (or updated direct_out? Python uses original gray!).
        crop.clear();
        crop.reserve(cn);
        for y in y1..y2 {
            let row = (y * w + x1) * 3;
            for px in bgr[row..row + cw * 3].chunks_exact(3) {
                crop.push(bgr_to_gray_pixel(px[0], px[1], px[2]));
            }
        }

        let ix1 = (bx1 as usize) - x1;
        let iy1 = (by1 as usize) - y1;
        let ix2 = (bx2 as usize) - x1;
        let iy2 = (by2 as usize) - y1;
        let inner_area = ((by2 - by1) * (bx2 - bx1)).max(1) as f64;

        let mut found_zone: Option<(BitGrid, bool)> = None;
        for (thresh_val, bright_flag) in [(200u8, true), (55u8, false)] {
            let comps = RleComponents::from_strided_gray(&crop, cw, 0, 0, cw, ch, |v| {
                if bright_flag {
                    v >= thresh_val
                } else {
                    v <= thresh_val
                }
            });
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
            if best_lbl > 0 {
                let comp_area = comps.stats[best_lbl][4] as f64;
                let bc = best_cnt as f64;
                if bc >= 0.30 * inner_area
                    || (bc >= 0.12 * inner_area && comp_area >= 1.6 * inner_area)
                {
                    let zgrid = comps.label_to_bitgrid(cw, ch, best_lbl as u32);
                    found_zone = Some((zgrid, bright_flag));
                    break;
                }
            }
        }

        let Some((zone, is_bright)) = found_zone else {
            fallback_indices.push(idx);
            continue;
        };

        let zint_raw = safe_bubble_interior_bits(&zone);
        let z_comps = RleComponents::from_bitgrid(&zint_raw);
        let mut z_counts = vec![0usize; z_comps.num_labels];
        let mut any_z = false;
        for run in &z_comps.runs {
            let ry = run.y as usize;
            if ry >= iy1 && ry < iy2 {
                let ox0 = (run.x0 as usize).max(ix1);
                let ox1 = (run.x1 as usize).min(ix2);
                if ox1 > ox0 {
                    z_counts[run.label as usize] += ox1 - ox0;
                    any_z = true;
                }
            }
        }
        let zint = if any_z {
            let mut main_zid = 0usize;
            let mut main_cnt = 0usize;
            for l in 1..z_comps.num_labels {
                if z_counts[l] > main_cnt {
                    main_cnt = z_counts[l];
                    main_zid = l;
                }
            }
            z_comps.label_to_bitgrid(cw, ch, main_zid as u32)
        } else {
            zint_raw
        };

        let mut z_hist = [0usize; 256];
        let mut z_cnt = 0usize;
        for y in 0..ch {
            if !zone.row_nonzero[y] {
                continue;
            }
            let grow = y * zone.wpr;
            let crow = y * cw;
            for wi in 0..zone.wpr {
                let mut word = zone.words[grow + wi];
                while word != 0 {
                    let b = word.trailing_zeros() as usize;
                    z_hist[crop[crow + wi * 64 + b] as usize] += 1;
                    z_cnt += 1;
                    word &= word - 1;
                }
            }
        }
        let (q25, zone_med, q75, is_flat_bubble) = if z_cnt > 0 {
            let (q25, med, q75) = hist_quantiles_25_50_75(&z_hist, z_cnt);
            (q25, med, q75, (q75 - q25) <= 12.0)
        } else {
            let m = if is_bright { 255.0 } else { 0.0 };
            (m, m, m, false)
        };
        let _ = (q25, q75);

        let stroke_thresh = if is_bright {
            if is_flat_bubble && zone_med >= 242.0 {
                220u8
            } else {
                195u8
            }
        } else if is_flat_bubble && zone_med <= 15.0 {
            45u8
        } else {
            60u8
        };

        let s_comps = RleComponents::from_pred(cw, ch, |x, y| {
            if !zint.row_nonzero[y] {
                return false;
            }
            let inside = ((zint.words[y * zint.wpr + x / 64] >> (x % 64)) & 1) != 0;
            if !inside {
                return false;
            }
            let v = crop[y * cw + x];
            if is_bright {
                v < stroke_thresh
            } else {
                v > stroke_thresh
            }
        });
        if s_comps.num_labels <= 1 {
            continue;
        }

        let px1 = ix1.saturating_sub(4);
        let py1 = iy1.saturating_sub(4);
        let px2 = cw.min(ix2 + 4);
        let py2 = ch.min(iy2 + 4);

        let mut selected = vec![false; s_comps.num_labels];
        let mut has_seed = false;
        for run in &s_comps.runs {
            let ry = run.y as usize;
            if ry >= py1 && ry < py2 && (run.x1 as usize) > px1 && (run.x0 as usize) < px2 {
                selected[run.label as usize] = true;
                has_seed = true;
            }
        }

        let zint_area = zint.count_ones();
        // Match Python: sum of 4 border edges WITHOUT deduplicating corners.
        let mut border_touches = 0usize;
        for wi in 0..zone.wpr {
            border_touches += zone.words[wi].count_ones() as usize;
            border_touches += zone.words[(ch - 1) * zone.wpr + wi].count_ones() as usize;
        }
        let last_x = cw - 1;
        let last_w = last_x / 64;
        let last_b = last_x % 64;
        for y in 0..ch {
            if !zone.row_nonzero[y] {
                continue;
            }
            let row = y * zone.wpr;
            border_touches += (zone.words[row] & 1) as usize;
            border_touches += ((zone.words[row + last_w] >> last_b) & 1) as usize;
        }

        if has_seed && border_touches <= 8 {
            let seed_grid = s_comps.flags_to_bitgrid(cw, ch, &selected);
            let mut frontier = dilate_ellipse_bits(&seed_grid, 15);
            for (fw, &zw) in frontier.words.iter_mut().zip(zint.words.iter()) {
                *fw &= zw;
            }
            for run in &s_comps.runs {
                let l = run.label as usize;
                if selected[l] {
                    continue;
                }
                let ry = run.y as usize;
                if !frontier.row_nonzero[ry] {
                    continue;
                }
                let frow = ry * frontier.wpr;
                let rx0 = run.x0 as usize;
                let rx1 = run.x1 as usize;
                let mut hit = false;
                let w0 = rx0 / 64;
                let w1 = (rx1 - 1) / 64;
                let b0 = rx0 % 64;
                let b1 = (rx1 - 1) % 64;
                if w0 == w1 {
                    let hi = if b1 == 63 { u64::MAX } else { (1u64 << (b1 + 1)) - 1 };
                    let lo = u64::MAX << b0;
                    if (frontier.words[frow + w0] & (hi & lo)) != 0 {
                        hit = true;
                    }
                } else {
                    if (frontier.words[frow + w0] & (u64::MAX << b0)) != 0 {
                        hit = true;
                    }
                    if !hit {
                        for wi in (w0 + 1)..w1 {
                            if frontier.words[frow + wi] != 0 {
                                hit = true;
                                break;
                            }
                        }
                    }
                    if !hit {
                        let hi = if b1 == 63 { u64::MAX } else { (1u64 << (b1 + 1)) - 1 };
                        if (frontier.words[frow + w1] & hi) != 0 {
                            hit = true;
                        }
                    }
                }
                if hit {
                    selected[l] = true;
                }
            }
        }

        let win_area = ((px2 - px1) * (py2 - py1)).max(1) as f64;
        let sealed = border_touches <= 2
            && zint_area > 0
            && (zint_area as f64) < 0.85 * (cn as f64)
            && win_area >= 0.12 * (zint_area as f64);
        if sealed {
            let limit = 0.45 * (zint_area as f64);
            for ci in 1..s_comps.num_labels {
                if (s_comps.stats[ci][4] as f64) < limit {
                    selected[ci] = true;
                }
            }
        }

        let mut allowed_margin = 8usize.max(pad * 2);
        if sealed && is_flat_bubble && has_seed {
            let min_box = (bx2 - bx1).min(by2 - by1) as usize;
            allowed_margin = allowed_margin.max(32.min((min_box * 2) / 3));
        }
        let ax1 = ix1.saturating_sub(allowed_margin);
        let ay1 = iy1.saturating_sub(allowed_margin);
        let ax2 = cw.min(ix2 + allowed_margin);
        let ay2 = ch.min(iy2 + allowed_margin);
        let (ax1_i, ay1_i, ax2_i, ay2_i) = (ax1 as i32, ay1 as i32, ax2 as i32, ay2 as i32);

        let mut any_kept = false;
        for ci in 1..s_comps.num_labels {
            if !selected[ci] {
                continue;
            }
            let st = s_comps.stats[ci];
            let (cx, cy, cbw, cbh) = (st[0], st[1], st[2], st[3]);
            let ix_a = cx.max(ax1_i);
            let iy_a = cy.max(ay1_i);
            let ix_b = (cx + cbw).min(ax2_i);
            let iy_b = (cy + cbh).min(ay2_i);
            if ix_b > ix_a
                && iy_b > iy_a
                && ((ix_b - ix_a) * (iy_b - iy_a)) as f64 >= 0.50 * (1.max(cbw * cbh) as f64)
            {
                any_kept = true;
            } else {
                selected[ci] = false;
            }
        }
        if !any_kept {
            continue;
        }

        let strokes = s_comps.flags_to_bitgrid(cw, ch, &selected);
        let dil1 = dilate_ellipse_bits(&strokes, pad);
        let mut dil = dilate_ellipse_bits(&dil1, pad);

        let cx1_c = ax1.saturating_sub(pad);
        let cy1_c = ay1.saturating_sub(pad);
        let cx2_c = cw.min(ax2 + pad);
        let cy2_c = ch.min(ay2 + pad);

        let mut dil_any = false;
        for y in 0..ch {
            if !dil.row_nonzero[y] {
                continue;
            }
            let grow = y * dil.wpr;
            if y < cy1_c || y >= cy2_c || !zint.row_nonzero[y] {
                dil.words[grow..grow + dil.wpr].fill(0);
                dil.row_nonzero[y] = false;
                continue;
            }
            let mut row_any = false;
            for wi in 0..dil.wpr {
                let bx0 = wi * 64;
                let bx1_w = bx0 + 64;
                let mut cmask = u64::MAX;
                if bx1_w <= cx1_c || bx0 >= cx2_c {
                    cmask = 0;
                } else {
                    if cx1_c > bx0 {
                        cmask &= u64::MAX << (cx1_c - bx0);
                    }
                    if cx2_c < bx1_w {
                        let keep = cx2_c - bx0;
                        cmask &= if keep == 64 { u64::MAX } else { (1u64 << keep) - 1 };
                    }
                }
                let v = dil.words[grow + wi] & zint.words[grow + wi] & cmask;
                dil.words[grow + wi] = v;
                if v != 0 {
                    row_any = true;
                    dil_any = true;
                }
            }
            dil.row_nonzero[y] = row_any;
        }
        if !dil_any {
            continue;
        }

        if is_flat_bubble {
            if !direct_any {
                direct_out.copy_from_slice(bgr);
                direct_any = true;
            }
            let mut hb = [0usize; 256];
            let mut hg = [0usize; 256];
            let mut hr = [0usize; 256];
            let mut cnt = 0usize;
            for y in 0..ch {
                if !zone.row_nonzero[y] {
                    continue;
                }
                let zrow = y * zone.wpr;
                let brow = (y1 + y) * w;
                for wi in 0..zone.wpr {
                    let mut word = zone.words[zrow + wi];
                    while word != 0 {
                        let b = word.trailing_zeros() as usize;
                        let base = (brow + x1 + wi * 64 + b) * 3;
                        hb[direct_out[base] as usize] += 1;
                        hg[direct_out[base + 1] as usize] += 1;
                        hr[direct_out[base + 2] as usize] += 1;
                        cnt += 1;
                        word &= word - 1;
                    }
                }
            }
            let fb = hist_median_u8(&hb, cnt);
            let fg = hist_median_u8(&hg, cnt);
            let fr = hist_median_u8(&hr, cnt);
            for y in 0..ch {
                if !dil.row_nonzero[y] {
                    continue;
                }
                let drow = y * dil.wpr;
                let brow = (y1 + y) * w;
                for wi in 0..dil.wpr {
                    let mut word = dil.words[drow + wi];
                    while word != 0 {
                        let b = word.trailing_zeros() as usize;
                        let base = (brow + x1 + wi * 64 + b) * 3;
                        direct_out[base] = fb;
                        direct_out[base + 1] = fg;
                        direct_out[base + 2] = fr;
                        word &= word - 1;
                    }
                }
            }
            continue;
        }

        for y in 0..ch {
            if !dil.row_nonzero[y] {
                continue;
            }
            let drow = y * dil.wpr;
            let mrow = (y1 + y) * w + x1;
            for wi in 0..dil.wpr {
                let mut word = dil.words[drow + wi];
                while word != 0 {
                    let b = word.trailing_zeros() as usize;
                    mask_out[mrow + wi * 64 + b] = 255;
                    word &= word - 1;
                }
            }
        }
    }

    (direct_any, fallback_indices)
}

#[pyfunction]
#[allow(clippy::too_many_arguments)]
pub fn build_text_pixel_mask_into(
    py: Python<'_>,
    bgr_obj: &Bound<'_, PyAny>,
    poly_bboxes: Vec<(i32, i32, i32, i32)>,
    expanded_rects: Vec<Option<(i32, i32, i32, i32)>>,
    inpaint_padding: i32,
    mask_out_obj: &Bound<'_, PyAny>,
    direct_bgr_out_obj: &Bound<'_, PyAny>,
) -> PyResult<(bool, Vec<usize>)> {
    let bgr = ReadBuf3D::get(bgr_obj)?;
    let mut mask_out = WriteBuf::get_2d(mask_out_obj)?;
    let mut direct_out = WriteBuf::get_3d(direct_bgr_out_obj)?;
    if bgr.c != 3
        || direct_out.c != 3
        || mask_out.h != bgr.h
        || mask_out.w != bgr.w
        || direct_out.h != bgr.h
        || direct_out.w != bgr.w
    {
        return Err(PyValueError::new_err("build_text_pixel_mask shape mismatch"));
    }
    mask_out.ensure_disjoint_from(bgr.addr_len())?;
    direct_out.ensure_disjoint_from(bgr.addr_len())?;
    mask_out.ensure_disjoint_from(direct_out.addr_len())?;

    let (h, w) = (bgr.h, bgr.w);
    let b = BorrowPair {
        data: unsafe { bgr.as_slice() },
    };
    let m = BorrowPairMut {
        data: unsafe { mask_out.as_mut_slice() },
    };
    let d = BorrowPairMut {
        data: unsafe { direct_out.as_mut_slice() },
    };
    Ok(py.detach(move || {
        build_text_pixel_mask_zero_copy(
            b.data,
            m.data,
            d.data,
            h,
            w,
            &poly_bboxes,
            &expanded_rects,
            inpaint_padding,
        )
    }))
}

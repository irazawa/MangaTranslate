use pyo3::prelude::*;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) struct Rect {
    pub x: i32,
    pub y: i32,
    pub w: i32,
    pub h: i32,
}

impl Rect {
    #[inline]
    pub fn from_tuple(t: (i32, i32, i32, i32)) -> Self {
        Self {
            x: t.0,
            y: t.1,
            w: t.2,
            h: t.3,
        }
    }

    #[inline]
    pub fn to_tuple(self) -> (i32, i32, i32, i32) {
        (self.x, self.y, self.w, self.h)
    }

    #[inline]
    pub fn empty() -> Self {
        Self {
            x: 0,
            y: 0,
            w: 0,
            h: 0,
        }
    }

    #[inline]
    pub fn left(self) -> i32 {
        self.x
    }

    #[inline]
    pub fn top(self) -> i32 {
        self.y
    }

    /// Qt5 QRect::right() == x + width - 1 (inclusive).
    #[inline]
    pub fn right(self) -> i32 {
        self.x + self.w - 1
    }

    /// Qt5 QRect::bottom() == y + height - 1 (inclusive).
    #[inline]
    pub fn bottom(self) -> i32 {
        self.y + self.h - 1
    }

    /// Qt5 QRect::isEmpty() == (x2 < x1 || y2 < y1), i.e. w <= 0 || h <= 0.
    #[inline]
    pub fn is_empty(self) -> bool {
        self.w <= 0 || self.h <= 0
    }

    #[inline]
    pub fn raw_area(self) -> i64 {
        (self.w as i64) * (self.h as i64)
    }

    /// Qt5 QRect::center() uses C++ truncating division toward zero.
    #[inline]
    pub fn center(self) -> (i32, i32) {
        let cx = ((self.left() as i64 + self.right() as i64) / 2) as i32;
        let cy = ((self.top() as i64 + self.bottom() as i64) / 2) as i32;
        (cx, cy)
    }

    /// Qt5 QRect::contains(QPoint) with proper=false (inclusive bounds).
    #[inline]
    pub fn contains_point(self, px: i32, py: i32) -> bool {
        if self.is_empty() {
            return false;
        }
        px >= self.left() && px <= self.right() && py >= self.top() && py <= self.bottom()
    }

    /// Qt5 QRect::contains(QRect) with proper=false (normalized containment).
    #[inline]
    pub fn contains_rect(self, other: Self) -> bool {
        if self.is_empty() || other.is_empty() {
            return false;
        }
        other.left() >= self.left()
            && other.right() <= self.right()
            && other.top() >= self.top()
            && other.bottom() <= self.bottom()
    }

    /// Qt5 QRect::intersects(QRect).
    #[inline]
    pub fn intersects(self, other: Self) -> bool {
        if self.is_empty() || other.is_empty() {
            return false;
        }
        let l1 = self.left();
        let r1 = self.right();
        let t1 = self.top();
        let b1 = self.bottom();
        let l2 = other.left();
        let r2 = other.right();
        let t2 = other.top();
        let b2 = other.bottom();
        l1.max(l2) <= r1.min(r2) && t1.max(t2) <= b1.min(b2)
    }

    /// Qt5 QRect::intersected(QRect).
    #[inline]
    pub fn intersected(self, other: Self) -> Self {
        if self.is_empty() || other.is_empty() {
            return Self::empty();
        }
        let l = self.left().max(other.left());
        let r = self.right().min(other.right());
        let t = self.top().max(other.top());
        let b = self.bottom().min(other.bottom());
        if l > r || t > b {
            return Self::empty();
        }
        Self {
            x: l,
            y: t,
            w: r - l + 1,
            h: b - t + 1,
        }
    }

    /// Qt5 QRect::united(QRect).
    #[inline]
    pub fn united(self, other: Self) -> Self {
        if self.is_empty() {
            return other;
        }
        if other.is_empty() {
            return self;
        }
        let l = self.left().min(other.left());
        let r = self.right().max(other.right());
        let t = self.top().min(other.top());
        let b = self.bottom().max(other.bottom());
        Self {
            x: l,
            y: t,
            w: r - l + 1,
            h: b - t + 1,
        }
    }

    /// Qt5 QRect::adjusted(dx1, dy1, dx2, dy2).
    #[inline]
    pub fn adjusted(self, dx1: i32, dy1: i32, dx2: i32, dy2: i32) -> Self {
        let x1 = self.x + dx1;
        let y1 = self.y + dy1;
        let x2 = self.right() + dx2;
        let y2 = self.bottom() + dy2;
        Self {
            x: x1,
            y: y1,
            w: x2 - x1 + 1,
            h: y2 - y1 + 1,
        }
    }

    /// Qt5 QRect::translated(dx, dy).
    #[inline]
    pub fn translated(self, dx: i32, dy: i32) -> Self {
        Self {
            x: self.x + dx,
            y: self.y + dy,
            w: self.w,
            h: self.h,
        }
    }
}

/// Qt5 qRound(double): floor(val + 0.5) (differs from f64::round on negative half-integers).
#[inline]
pub(crate) fn qround(val: f64) -> i32 {
    (val + 0.5).floor() as i32
}

#[inline]
pub(crate) fn clamp_rect_inner(rect: Rect, width: i32, height: i32) -> Rect {
    let x = rect.left().max(0);
    let y = rect.top().max(0);
    let mut right = rect.right().min(width - 1);
    let mut bottom = rect.bottom().min(height - 1);
    if right < x {
        right = x;
    }
    if bottom < y {
        bottom = y;
    }
    Rect {
        x,
        y,
        w: (right - x) + 1,
        h: (bottom - y) + 1,
    }
}

#[inline]
pub(crate) fn rect_distance_inner(a: Rect, b: Rect) -> f64 {
    let ax1 = a.left();
    let ax2 = a.right();
    let ay1 = a.top();
    let ay2 = a.bottom();
    let bx1 = b.left();
    let bx2 = b.right();
    let by1 = b.top();
    let by2 = b.bottom();
    let dx = 0.max((bx1 - ax2).max(ax1 - bx2)) as f64;
    let dy = 0.max((by1 - ay2).max(ay1 - by2)) as f64;
    dx.hypot(dy)
}

#[inline]
pub(crate) fn axis_overlap_ratio_inner(a_start: f64, a_end: f64, b_start: f64, b_end: f64) -> f64 {
    let overlap = (a_end.min(b_end) - a_start.max(b_start)).max(0.0);
    if overlap <= 0.0 {
        return 0.0;
    }
    let min_size = (a_end - a_start).min(b_end - b_start).max(1.0);
    overlap / min_size
}

#[inline]
pub(crate) fn rects_should_merge_inner(a: Rect, b: Rect, strict: bool, max_gap: f64) -> bool {
    if a.intersects(b) {
        return true;
    }
    let distance = rect_distance_inner(a, b);
    if distance > max_gap {
        return false;
    }
    // Match Python: uses left()+width() and top()+height() for axis ends.
    let vertical_overlap = axis_overlap_ratio_inner(
        a.top() as f64,
        (a.top() + a.h) as f64,
        b.top() as f64,
        (b.top() + b.h) as f64,
    );
    let horizontal_overlap = axis_overlap_ratio_inner(
        a.left() as f64,
        (a.left() + a.w) as f64,
        b.left() as f64,
        (b.left() + b.w) as f64,
    );
    if strict {
        if vertical_overlap >= 0.35 && distance <= max_gap * 0.75 {
            return true;
        }
        if horizontal_overlap >= 0.55 && distance <= max_gap * 0.75 {
            return true;
        }
        return false;
    }
    if vertical_overlap >= 0.2 || horizontal_overlap >= 0.65 {
        return true;
    }
    distance <= max_gap * 0.6
}

#[pyfunction]
pub fn clamp_rect(rect: (i32, i32, i32, i32), width: i32, height: i32) -> (i32, i32, i32, i32) {
    clamp_rect_inner(Rect::from_tuple(rect), width, height).to_tuple()
}

#[pyfunction]
pub fn rect_distance(a: (i32, i32, i32, i32), b: (i32, i32, i32, i32)) -> f64 {
    rect_distance_inner(Rect::from_tuple(a), Rect::from_tuple(b))
}

#[pyfunction]
pub fn axis_overlap_ratio(a_start: f64, a_end: f64, b_start: f64, b_end: f64) -> f64 {
    axis_overlap_ratio_inner(a_start, a_end, b_start, b_end)
}

#[pyfunction]
pub fn rects_should_merge(
    a: (i32, i32, i32, i32),
    b: (i32, i32, i32, i32),
    strict: bool,
    max_gap: f64,
) -> bool {
    rects_should_merge_inner(Rect::from_tuple(a), Rect::from_tuple(b), strict, max_gap)
}

#[pyfunction]
pub fn cluster_text_boxes(
    rects: Vec<(i32, i32, i32, i32)>,
    img_w: i32,
    img_h: i32,
    strict: bool,
) -> Vec<((i32, i32, i32, i32), Vec<usize>)> {
    if rects.is_empty() {
        return Vec::new();
    }
    let diag = (img_w as f64).hypot(img_h as f64);
    let max_gap = diag * if strict { 0.018 } else { 0.04 };

    let mut order: Vec<usize> = (0..rects.len()).collect();
    order.sort_by_key(|&idx| rects[idx].1);

    let mut clusters: Vec<(Rect, Vec<usize>)> = Vec::new();
    for idx in order {
        let clamped = clamp_rect_inner(Rect::from_tuple(rects[idx]), img_w, img_h);
        let mut merged = false;
        for (crect, members) in clusters.iter_mut() {
            if rects_should_merge_inner(clamped, *crect, strict, max_gap) {
                *crect = crect.united(clamped);
                members.push(idx);
                merged = true;
                break;
            }
        }
        if !merged {
            clusters.push((clamped, vec![idx]));
        }
    }

    clusters
        .into_iter()
        .map(|(r, members)| (r.to_tuple(), members))
        .collect()
}

#[pyfunction]
#[pyo3(signature = (rects, scores = None, overlap_threshold = 0.6))]
pub fn dedupe_region_indices(
    rects: Vec<(i32, i32, i32, i32)>,
    scores: Option<Vec<f64>>,
    overlap_threshold: f64,
) -> PyResult<Vec<usize>> {
    let mut order: Vec<usize> = (0..rects.len()).collect();
    if let Some(ref sc) = scores {
        if sc.len() != rects.len() {
            return Err(pyo3::exceptions::PyValueError::new_err(
                "scores length must match rects length",
            ));
        }
        order.sort_by(|&a, &b| {
            let ka = -sc[a];
            let kb = -sc[b];
            ka.total_cmp(&kb)
        });
    } else {
        order.sort_by_key(|&i| -(rects[i].2 as i64 * rects[i].3 as i64));
    }

    let mut kept_indices: Vec<usize> = Vec::new();
    let mut kept_rects: Vec<Rect> = Vec::new();
    for idx in order {
        let rect = Rect::from_tuple(rects[idx]);
        let rect_area = rect.raw_area();
        let mut is_duplicate = false;
        for &krect in &kept_rects {
            let inter = rect.intersected(krect);
            if inter.is_empty() {
                continue;
            }
            let inter_area = inter.raw_area();
            let smaller = rect_area.min(krect.raw_area());
            if smaller > 0 && (inter_area as f64) >= overlap_threshold * (smaller as f64) {
                is_duplicate = true;
                break;
            }
        }
        if !is_duplicate {
            kept_indices.push(idx);
            kept_rects.push(rect);
        }
    }
    Ok(kept_indices)
}

#[pyfunction]
#[pyo3(signature = (rects, band_height = 80))]
pub fn sort_reading_order_indices(
    rects: Vec<(i32, i32, i32, i32)>,
    band_height: i32,
) -> Vec<usize> {
    let band = band_height.max(1);
    let mut order: Vec<usize> = (0..rects.len()).collect();
    order.sort_by_key(|&idx| {
        let r = Rect::from_tuple(rects[idx]);
        (r.top().div_euclid(band), -r.right())
    });
    order
}

#[pyfunction]
pub fn polygon_bounding_rect(points: Vec<(i32, i32)>) -> (i32, i32, i32, i32) {
    let Some(&(first_x, first_y)) = points.first() else {
        return (0, 0, 0, 0);
    };
    let mut min_x = first_x;
    let mut max_x = first_x;
    let mut min_y = first_y;
    let mut max_y = first_y;
    for &(px, py) in &points[1..] {
        if px < min_x {
            min_x = px;
        } else if px > max_x {
            max_x = px;
        }
        if py < min_y {
            min_y = py;
        } else if py > max_y {
            max_y = py;
        }
    }
    (min_x, min_y, max_x - min_x + 1, max_y - min_y + 1)
}

#[pyfunction]
#[pyo3(signature = (points, dx, dy, img_w = None, img_h = None))]
pub fn transform_polygon_delta(
    points: Vec<(f64, f64)>,
    dx: f64,
    dy: f64,
    img_w: Option<i32>,
    img_h: Option<i32>,
) -> Vec<(i32, i32)> {
    points
        .into_iter()
        .map(|(px, py)| {
            let mut new_x = px + dx;
            let mut new_y = py + dy;
            if let Some(w) = img_w {
                if w > 0 {
                    new_x = new_x.clamp(0.0, (w - 1) as f64);
                }
            }
            if let Some(h) = img_h {
                if h > 0 {
                    new_y = new_y.clamp(0.0, (h - 1) as f64);
                }
            }
            (new_x.round_ties_even() as i32, new_y.round_ties_even() as i32)
        })
        .collect()
}

#[pyfunction]
#[pyo3(signature = (points, anchor_x, anchor_y, orig_w, orig_h, new_w, new_h, img_w = None, img_h = None))]
pub fn transform_polygon_scale(
    points: Vec<(f64, f64)>,
    anchor_x: f64,
    anchor_y: f64,
    orig_w: f64,
    orig_h: f64,
    new_w: f64,
    new_h: f64,
    img_w: Option<i32>,
    img_h: Option<i32>,
) -> Vec<(i32, i32)> {
    let scale_x = new_w.max(1.0) / orig_w.max(1.0);
    let scale_y = new_h.max(1.0) / orig_h.max(1.0);
    points
        .into_iter()
        .map(|(px, py)| {
            let mut new_x = anchor_x + (px - anchor_x) * scale_x;
            let mut new_y = anchor_y + (py - anchor_y) * scale_y;
            if let Some(w) = img_w {
                if w > 0 {
                    new_x = new_x.clamp(0.0, (w - 1) as f64);
                }
            }
            if let Some(h) = img_h {
                if h > 0 {
                    new_y = new_y.clamp(0.0, (h - 1) as f64);
                }
            }
            (new_x.round_ties_even() as i32, new_y.round_ties_even() as i32)
        })
        .collect()
}

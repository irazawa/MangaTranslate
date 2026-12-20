use pyo3::prelude::*;
use std::collections::BTreeMap;

use super::primitives::{qround, Rect};

#[inline]
fn trim_span(before: i32, after: i32, size: i32) -> (i32, i32) {
    let span = size + before + after;
    if before.min(after) * 10 < span || (before - after).abs() <= size.max(span.div_euclid(3)) {
        return (0, 0);
    }
    let slack = before.min(after).div_euclid(4);
    (0.max(before - after - slack), 0.max(after - before - slack))
}

#[pyfunction]
pub fn anchor_bubble_rect(
    rect: (i32, i32, i32, i32),
    cleanup_rect: (i32, i32, i32, i32),
) -> (i32, i32, i32, i32) {
    let r = Rect::from_tuple(rect);
    let c = Rect::from_tuple(cleanup_rect);
    if c.is_empty() {
        return r.to_tuple();
    }
    if !r.contains_rect(c) {
        let overlap = r.intersected(c);
        if (overlap.raw_area() as f64) < 0.9 * (c.raw_area() as f64) {
            return r.to_tuple();
        }
        let (ocx, ocy) = overlap.center();
        let (rcx, rcy) = r.center();
        let dx = ocx - rcx;
        let dy = ocy - rcy;
        if (dx.abs() as f64) > (r.w as f64) * 0.1 && (dy.abs() as f64) > (r.h as f64) * 0.1 {
            let sdx = qround((dx as f64) * 1.5);
            let sdy = qround((dy as f64) * 1.5);
            return r.intersected(r.translated(sdx, sdy)).united(overlap).to_tuple();
        }
        return r.to_tuple();
    }

    let (left, right) = trim_span(c.left() - r.left(), r.right() - c.right(), c.w);
    let (top, bottom) = trim_span(c.top() - r.top(), r.bottom() - c.bottom(), c.h);
    r.adjusted(left, top, -right, -bottom).to_tuple()
}

#[pyfunction]
pub fn partition_bubble_rects(
    instance_rects: Vec<(i32, i32, i32, i32)>,
    bubble_rects: Vec<(i32, i32, i32, i32)>,
    panel_rects: Vec<(i32, i32, i32, i32)>,
) -> Vec<((i32, i32, i32, i32), bool)> {
    let instances: Vec<Rect> = instance_rects.into_iter().map(Rect::from_tuple).collect();
    if instances.is_empty() || bubble_rects.is_empty() {
        return instances.into_iter().map(|r| (r.to_tuple(), false)).collect();
    }
    let bubbles: Vec<Rect> = bubble_rects.into_iter().map(Rect::from_tuple).collect();
    let panels: Vec<Rect> = panel_rects.into_iter().map(Rect::from_tuple).collect();

    let mut groups: BTreeMap<(isize, isize), Vec<usize>> = BTreeMap::new();
    for (i, rect) in instances.iter().enumerate() {
        let (cx, cy) = rect.center();
        let mut best_idx: isize = -1;
        let mut best_area: Option<i64> = None;
        for (b_idx, bubble) in bubbles.iter().enumerate() {
            if bubble.contains_point(cx, cy) {
                let area = bubble.raw_area();
                if best_area.is_none_or(|ba| area < ba) {
                    best_idx = b_idx as isize;
                    best_area = Some(area);
                }
            }
        }
        let mut best_panel: isize = -1;
        let mut best_parea: Option<i64> = None;
        for (p_idx, panel) in panels.iter().enumerate() {
            if panel.contains_point(cx, cy) {
                let parea = panel.raw_area();
                if best_parea.is_none_or(|pa| parea < pa) {
                    best_panel = p_idx as isize;
                    best_parea = Some(parea);
                }
            }
        }
        if best_idx >= 0 {
            groups.entry((best_idx, best_panel)).or_default().push(i);
        }
    }

    let mut expanded = instances.clone();
    let mut expanded_flags = vec![false; instances.len()];
    for ((b_idx, p_idx), members) in groups {
        let mut bubble = bubbles[b_idx as usize];
        if p_idx >= 0 {
            let clipped = bubble.intersected(panels[p_idx as usize]);
            if !clipped.is_empty() {
                bubble = clipped;
            }
        }
        if members.len() == 1 {
            let idx = members[0];
            expanded[idx] = bubble;
            expanded_flags[idx] = true;
            continue;
        }
        let centers: Vec<(i32, i32)> = members.iter().map(|&i| instances[i].center()).collect();
        let min_x = centers.iter().map(|c| c.0).min().unwrap_or(0);
        let max_x = centers.iter().map(|c| c.0).max().unwrap_or(0);
        let min_y = centers.iter().map(|c| c.1).min().unwrap_or(0);
        let max_y = centers.iter().map(|c| c.1).max().unwrap_or(0);
        let split_x = (max_x - min_x) >= (max_y - min_y);
        let keys: Vec<i32> = centers.iter().map(|c| if split_x { c.0 } else { c.1 }).collect();
        let mut order: Vec<usize> = (0..members.len()).collect();
        order.sort_by_key(|&k| keys[k]);
        for (pos, &k) in order.iter().enumerate() {
            let mut lo = if split_x { bubble.left() } else { bubble.top() };
            let mut hi = if split_x { bubble.right() } else { bubble.bottom() };
            if pos > 0 {
                lo = (keys[order[pos - 1]] + keys[k]).div_euclid(2);
            }
            if pos + 1 < order.len() {
                hi = (keys[k] + keys[order[pos + 1]]).div_euclid(2);
            }
            let target_idx = members[k];
            expanded[target_idx] = if split_x {
                Rect {
                    x: lo,
                    y: bubble.top(),
                    w: hi - lo,
                    h: bubble.h,
                }
            } else {
                Rect {
                    x: bubble.left(),
                    y: lo,
                    w: bubble.w,
                    h: hi - lo,
                }
            };
            expanded_flags[target_idx] = true;
        }
    }

    expanded
        .into_iter()
        .zip(expanded_flags)
        .map(|(r, flag)| (r.to_tuple(), flag))
        .collect()
}

#[pyfunction]
pub fn finalize_bubble_rect(
    rect: (i32, i32, i32, i32),
    instance: (i32, i32, i32, i32),
    img_w: i32,
    img_h: i32,
) -> (i32, i32, i32, i32) {
    let r = Rect::from_tuple(rect);
    let inst = Rect::from_tuple(instance);
    let pad_x = r.w.div_euclid(20).clamp(3, 9);
    let pad_y = r.h.div_euclid(20).clamp(3, 9);
    let page = Rect {
        x: 0,
        y: 0,
        w: img_w,
        h: img_h,
    };
    let mut out = r.adjusted(pad_x, pad_y, -pad_x, -pad_y).intersected(page);
    if out.w < inst.w || out.h < inst.h {
        out = out.united(inst);
    }
    out.to_tuple()
}

#[pyfunction]
#[pyo3(signature = (rects, split_threshold = 2.5))]
pub fn split_extended_bubble_rects(
    rects: Vec<(i32, i32, i32, i32)>,
    split_threshold: f64,
) -> Vec<(usize, (i32, i32, i32, i32), bool)> {
    let mut result = Vec::with_capacity(rects.len());
    for (idx, rt) in rects.into_iter().enumerate() {
        let r = Rect::from_tuple(rt);
        if r.w <= 0 || r.h <= 0 {
            continue;
        }
        let aspect_ratio = (r.w as f64) / (r.h as f64);
        if aspect_ratio > split_threshold {
            let half_w = r.w.div_euclid(2);
            let mid_x = r.left() + half_w;
            result.push((idx, (r.left(), r.top(), half_w, r.h), true));
            result.push((idx, (mid_x, r.top(), half_w, r.h), true));
        } else if (1.0 / aspect_ratio) > split_threshold {
            let half_h = r.h.div_euclid(2);
            let mid_y = r.top() + half_h;
            result.push((idx, (r.left(), r.top(), r.w, half_h), true));
            result.push((idx, (r.left(), mid_y, r.w, half_h), true));
        } else {
            result.push((idx, r.to_tuple(), false));
        }
    }
    result
}

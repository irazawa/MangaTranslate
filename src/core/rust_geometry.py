"""Optional Rust geometry & layout dispatch with automatic Python fallback."""
import math
from PyQt5.QtCore import QPoint, QRect

from src.core.rust_bridge import get_rust_module


def _call_rust(func_name, *args):
    module = get_rust_module("geometry")
    if module is None:
        return None, False
    fn = getattr(module, func_name, None)
    if fn is None:
        return None, False
    try:
        return fn(*args), True
    except Exception:
        return None, False


def _rect_tuple(rect):
    return (rect.x(), rect.y(), rect.width(), rect.height())


# ---------------------------------------------------------------------------
# Batch 2A: Geometry primitives
# ---------------------------------------------------------------------------

def _py_clamp_rect(rect, width, height):
    rx, ry, rw, rh = rect
    right_in = rx + rw - 1
    bottom_in = ry + rh - 1
    x = max(0, rx)
    y = max(0, ry)
    right = min(right_in, width - 1)
    bottom = min(bottom_in, height - 1)
    if right < x:
        right = x
    if bottom < y:
        bottom = y
    return (x, y, (right - x) + 1, (bottom - y) + 1)


def clamp_rect(rect, width, height):
    res, ok = _call_rust("clamp_rect", rect, int(width), int(height))
    return res if ok else _py_clamp_rect(rect, int(width), int(height))


def _py_rect_distance(a, b):
    ax1, ay1, aw, ah = a
    bx1, by1, bw, bh = b
    ax2, ay2 = ax1 + aw - 1, ay1 + ah - 1
    bx2, by2 = bx1 + bw - 1, by1 + bh - 1
    dx = max(0, max(bx1 - ax2, ax1 - bx2))
    dy = max(0, max(by1 - ay2, ay1 - by2))
    return math.hypot(dx, dy)


def rect_distance(a, b):
    res, ok = _call_rust("rect_distance", a, b)
    return res if ok else _py_rect_distance(a, b)


def _py_axis_overlap_ratio(a_start, a_end, b_start, b_end):
    overlap = max(0.0, min(a_end, b_end) - max(a_start, b_start))
    if overlap <= 0:
        return 0.0
    min_size = max(1.0, min(a_end - a_start, b_end - b_start))
    return overlap / min_size


def axis_overlap_ratio(a_start, a_end, b_start, b_end):
    res, ok = _call_rust(
        "axis_overlap_ratio", float(a_start), float(a_end), float(b_start), float(b_end)
    )
    return res if ok else _py_axis_overlap_ratio(a_start, a_end, b_start, b_end)


def _py_rects_should_merge(a, b, strict, max_gap):
    ra = QRect(*a)
    rb = QRect(*b)
    if ra.intersects(rb):
        return True
    distance = _py_rect_distance(a, b)
    if distance > max_gap:
        return False
    vertical_overlap = _py_axis_overlap_ratio(
        ra.top(), ra.top() + ra.height(),
        rb.top(), rb.top() + rb.height(),
    )
    horizontal_overlap = _py_axis_overlap_ratio(
        ra.left(), ra.left() + ra.width(),
        rb.left(), rb.left() + rb.width(),
    )
    if strict:
        if vertical_overlap >= 0.35 and distance <= max_gap * 0.75:
            return True
        if horizontal_overlap >= 0.55 and distance <= max_gap * 0.75:
            return True
        return False
    if vertical_overlap >= 0.2 or horizontal_overlap >= 0.65:
        return True
    return distance <= max_gap * 0.6


def rects_should_merge(a, b, strict, max_gap):
    res, ok = _call_rust("rects_should_merge", a, b, bool(strict), float(max_gap))
    return res if ok else _py_rects_should_merge(a, b, bool(strict), float(max_gap))


def _py_cluster_text_boxes(rects, img_w, img_h, strict):
    if not rects:
        return []
    diag = math.hypot(img_w, img_h)
    max_gap = diag * (0.018 if strict else 0.04)
    order = sorted(range(len(rects)), key=lambda i: rects[i][1])
    clusters = []
    for idx in order:
        clamped = QRect(*_py_clamp_rect(rects[idx], img_w, img_h))
        merged = False
        for cluster in clusters:
            ct = _rect_tuple(cluster[0])
            if _py_rects_should_merge(_rect_tuple(clamped), ct, strict, max_gap):
                cluster[0] = cluster[0].united(clamped)
                cluster[1].append(idx)
                merged = True
                break
        if not merged:
            clusters.append([clamped, [idx]])
    return [(_rect_tuple(r), members) for r, members in clusters]


def cluster_text_boxes(rects, img_w, img_h, strict=False):
    res, ok = _call_rust("cluster_text_boxes", rects, int(img_w), int(img_h), bool(strict))
    return res if ok else _py_cluster_text_boxes(rects, int(img_w), int(img_h), bool(strict))


def _py_dedupe_region_indices(rects, scores=None, overlap_threshold=0.6):
    if scores is not None:
        if len(scores) != len(rects):
            raise ValueError("scores length must match rects length")
        order = sorted(range(len(rects)), key=lambda i: -scores[i])
    else:
        order = sorted(range(len(rects)), key=lambda i: -(rects[i][2] * rects[i][3]))
    kept = []
    kept_rects = []
    for idx in order:
        rect = QRect(*rects[idx])
        rect_area = rect.width() * rect.height()
        is_duplicate = False
        for kept_rect in kept_rects:
            inter = rect.intersected(kept_rect)
            if inter.isEmpty():
                continue
            inter_area = inter.width() * inter.height()
            smaller = min(rect_area, kept_rect.width() * kept_rect.height())
            if smaller > 0 and inter_area >= overlap_threshold * smaller:
                is_duplicate = True
                break
        if not is_duplicate:
            kept.append(idx)
            kept_rects.append(rect)
    return kept


def dedupe_region_indices(rects, scores=None, overlap_threshold=0.6):
    res, ok = _call_rust("dedupe_region_indices", rects, scores, float(overlap_threshold))
    return res if ok else _py_dedupe_region_indices(rects, scores, float(overlap_threshold))


def _py_sort_reading_order_indices(rects, band_height=80):
    band = max(1, int(band_height))
    return sorted(
        range(len(rects)),
        key=lambda i: (rects[i][1] // band, -(rects[i][0] + rects[i][2] - 1)),
    )


def sort_reading_order_indices(rects, band_height=80):
    res, ok = _call_rust("sort_reading_order_indices", rects, int(band_height))
    return res if ok else _py_sort_reading_order_indices(rects, int(band_height))


def _py_polygon_bounding_rect(points):
    if not points:
        return (0, 0, 0, 0)
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    return (min_x, min_y, max_x - min_x + 1, max_y - min_y + 1)


def polygon_bounding_rect(points):
    res, ok = _call_rust("polygon_bounding_rect", points)
    return res if ok else _py_polygon_bounding_rect(points)


def _py_transform_polygon_delta(points, dx, dy, img_w=None, img_h=None):
    out = []
    for px, py in points:
        new_x = px + dx
        new_y = py + dy
        if img_w is not None and img_w > 0:
            new_x = max(0.0, min(new_x, img_w - 1))
        if img_h is not None and img_h > 0:
            new_y = max(0.0, min(new_y, img_h - 1))
        out.append((int(round(new_x)), int(round(new_y))))
    return out


def transform_polygon_delta(points, dx, dy, img_w=None, img_h=None):
    res, ok = _call_rust(
        "transform_polygon_delta", points, float(dx), float(dy), img_w, img_h
    )
    return res if ok else _py_transform_polygon_delta(points, dx, dy, img_w, img_h)


def _py_transform_polygon_scale(points, anchor_x, anchor_y, orig_w, orig_h, new_w, new_h, img_w=None, img_h=None):
    scale_x = max(1.0, float(new_w)) / max(1.0, float(orig_w))
    scale_y = max(1.0, float(new_h)) / max(1.0, float(orig_h))
    out = []
    for px, py in points:
        new_x = anchor_x + (px - anchor_x) * scale_x
        new_y = anchor_y + (py - anchor_y) * scale_y
        if img_w is not None and img_w > 0:
            new_x = max(0.0, min(new_x, img_w - 1))
        if img_h is not None and img_h > 0:
            new_y = max(0.0, min(new_y, img_h - 1))
        out.append((int(round(new_x)), int(round(new_y))))
    return out


def transform_polygon_scale(points, anchor_x, anchor_y, orig_w, orig_h, new_w, new_h, img_w=None, img_h=None):
    res, ok = _call_rust(
        "transform_polygon_scale",
        points,
        float(anchor_x),
        float(anchor_y),
        float(orig_w),
        float(orig_h),
        float(new_w),
        float(new_h),
        img_w,
        img_h,
    )
    return res if ok else _py_transform_polygon_scale(
        points, anchor_x, anchor_y, orig_w, orig_h, new_w, new_h, img_w, img_h
    )


# ---------------------------------------------------------------------------
# Batch 2B: Bubble layout
# ---------------------------------------------------------------------------

def _py_anchor_bubble_rect(rect, cleanup_rect):
    r = QRect(*rect)
    c = QRect(*cleanup_rect)
    if c.isEmpty():
        return rect
    if not r.contains(c):
        overlap = r.intersected(c)
        if overlap.width() * overlap.height() < 0.9 * c.width() * c.height():
            return rect
        delta = overlap.center() - r.center()
        if abs(delta.x()) > r.width() * 0.1 and abs(delta.y()) > r.height() * 0.1:
            return _rect_tuple(r.intersected(r.translated(delta * 1.5)).united(overlap))
        return rect

    def trim(before, after, size):
        span = size + before + after
        if min(before, after) * 10 < span or abs(before - after) <= max(size, span // 3):
            return 0, 0
        slack = min(before, after) // 4
        return max(0, before - after - slack), max(0, after - before - slack)

    left, right = trim(c.left() - r.left(), r.right() - c.right(), c.width())
    top, bottom = trim(c.top() - r.top(), r.bottom() - c.bottom(), c.height())
    return _rect_tuple(r.adjusted(left, top, -right, -bottom))


def anchor_bubble_rect(rect, cleanup_rect):
    res, ok = _call_rust("anchor_bubble_rect", rect, cleanup_rect)
    return res if ok else _py_anchor_bubble_rect(rect, cleanup_rect)


def _py_partition_bubble_rects(instance_rects, bubble_rects, panel_rects):
    instances = [QRect(*r) for r in instance_rects]
    if not instances or not bubble_rects:
        return [(r, False) for r in instance_rects]
    bubbles = [QRect(*r) for r in bubble_rects]
    panels = [QRect(*r) for r in panel_rects]

    groups = {}
    for i, rect in enumerate(instances):
        center = rect.center()
        best_idx, best_area = -1, None
        for b_idx, bubble in enumerate(bubbles):
            if bubble.contains(center):
                area = bubble.width() * bubble.height()
                if best_area is None or area < best_area:
                    best_idx, best_area = b_idx, area
        best_panel, best_parea = -1, None
        for p_idx, panel in enumerate(panels):
            if panel.contains(center):
                parea = panel.width() * panel.height()
                if best_parea is None or parea < best_parea:
                    best_panel, best_parea = p_idx, parea
        if best_idx >= 0:
            groups.setdefault((best_idx, best_panel), []).append(i)

    expanded = list(instances)
    expanded_flags = [False] * len(instances)
    for (b_idx, p_idx), members in groups.items():
        bubble = QRect(bubbles[b_idx])
        if p_idx >= 0:
            clipped_bubble = bubble.intersected(panels[p_idx])
            if not clipped_bubble.isEmpty():
                bubble = clipped_bubble
        if len(members) == 1:
            expanded[members[0]] = QRect(bubble)
            expanded_flags[members[0]] = True
            continue
        centers = [instances[i].center() for i in members]
        xs = [c.x() for c in centers]
        ys = [c.y() for c in centers]
        split_x = (max(xs) - min(xs)) >= (max(ys) - min(ys))
        keys = xs if split_x else ys
        order = sorted(range(len(members)), key=lambda k: keys[k])
        for pos, k in enumerate(order):
            lo = bubble.left() if split_x else bubble.top()
            hi = bubble.right() if split_x else bubble.bottom()
            if pos > 0:
                lo = (keys[order[pos - 1]] + keys[k]) // 2
            if pos < len(order) - 1:
                hi = (keys[k] + keys[order[pos + 1]]) // 2
            if split_x:
                expanded[members[k]] = QRect(lo, bubble.top(), hi - lo, bubble.height())
            else:
                expanded[members[k]] = QRect(bubble.left(), lo, bubble.width(), hi - lo)
            expanded_flags[members[k]] = True

    return [(_rect_tuple(r), flag) for r, flag in zip(expanded, expanded_flags)]


def partition_bubble_rects(instance_rects, bubble_rects, panel_rects):
    res, ok = _call_rust("partition_bubble_rects", instance_rects, bubble_rects, panel_rects)
    return res if ok else _py_partition_bubble_rects(instance_rects, bubble_rects, panel_rects)


def _py_finalize_bubble_rect(rect, instance, img_w, img_h):
    r = QRect(*rect)
    inst = QRect(*instance)
    pad_x = max(3, min(9, r.width() // 20))
    pad_y = max(3, min(9, r.height() // 20))
    r = r.adjusted(pad_x, pad_y, -pad_x, -pad_y)
    r = r.intersected(QRect(0, 0, img_w, img_h))
    if r.width() < inst.width() or r.height() < inst.height():
        r = r.united(inst)
    return _rect_tuple(r)


def finalize_bubble_rect(rect, instance, img_w, img_h):
    res, ok = _call_rust("finalize_bubble_rect", rect, instance, int(img_w), int(img_h))
    return res if ok else _py_finalize_bubble_rect(rect, instance, int(img_w), int(img_h))


def _py_split_extended_bubble_rects(rects, split_threshold=2.5):
    result = []
    for idx, rt in enumerate(rects):
        x, y, w, h = rt
        if w <= 0 or h <= 0:
            continue
        aspect_ratio = w / h
        if aspect_ratio > split_threshold:
            half_w = w // 2
            mid_x = x + half_w
            result.append((idx, (x, y, half_w, h), True))
            result.append((idx, (mid_x, y, half_w, h), True))
        elif (1 / aspect_ratio) > split_threshold:
            half_h = h // 2
            mid_y = y + half_h
            result.append((idx, (x, y, w, half_h), True))
            result.append((idx, (x, mid_y, w, half_h), True))
        else:
            result.append((idx, rt, False))
    return result


def split_extended_bubble_rects(rects, split_threshold=2.5):
    res, ok = _call_rust("split_extended_bubble_rects", rects, float(split_threshold))
    return res if ok else _py_split_extended_bubble_rects(rects, float(split_threshold))


# ---------------------------------------------------------------------------
# Batch 2C: Typesetting calculation
# ---------------------------------------------------------------------------

def _py_compute_usable_text_box(rect, margins, fill_ratio, text_len):
    x, y, w, h = rect
    ml, mt, mr, mb = margins
    rw = max(1.0, float((x + w - mr) - (x + ml)))
    rh = max(1.0, float((y + h - mb) - (y + mt)))
    if text_len > 0:
        area_px = rw * rh
        density = float(text_len) / max(1.0, area_px / 100.0)
        base_ratio = max(float(fill_ratio), 0.88)
        density_boost = min(0.08, max(0.0, (density - 0.18) * 0.12))
        small_box_boost = 0.04 if min(rw, rh) < 90.0 else (0.02 if min(rw, rh) < 130.0 else 0.0)
        ratio = max(0.5, min(0.96, base_ratio + density_boost + small_box_boost))
        avail_w = min(max(4.0, rw - 3.0), rw * ratio) if rw >= 36.0 else max(4.0, rw - 3.0)
        avail_h = min(max(4.0, rh - 3.0), rh * ratio) if rh >= 36.0 else max(4.0, rh - 3.0)
    else:
        ratio = max(0.5, min(1.0, float(fill_ratio)))
        avail_w = rw * ratio if rw >= 36.0 else max(4.0, rw - 4.0)
        avail_h = rh * ratio if rh >= 36.0 else max(4.0, rh - 4.0)
    return avail_w, avail_h


def compute_usable_text_box(rect, margins=(0.0, 0.0, 0.0, 0.0), fill_ratio=0.84, text_len=0):
    res, ok = _call_rust(
        "compute_usable_text_box", rect, margins, float(fill_ratio), int(text_len)
    )
    return res if ok else _py_compute_usable_text_box(rect, margins, fill_ratio, int(text_len))


def _py_compute_auto_font_bounds(avail_w, avail_h, compact_len, min_pt=7.0, max_pt=64.0):
    area_px = avail_w * avail_h
    px_per_char = area_px / max(1, compact_len)
    minor_dim = min(avail_w, avail_h)
    major_dim = max(avail_w, avail_h)
    if compact_len <= 6:
        eff_max = max(float(min_pt), min(float(max_pt), max(14.0, minor_dim * 0.20)))
    elif compact_len <= 12:
        eff_max = max(float(min_pt), min(float(max_pt), max(15.5, minor_dim * 0.27)))
    else:
        eff_max = max(float(min_pt), min(float(max_pt), max(18.0, major_dim * 0.34)))
    eff_min = min(float(min_pt), eff_max)
    high_density = compact_len >= 18 and px_per_char < 340.0
    word_tol = 1.05 if high_density else 1.02
    width_tol = 1.05 if high_density else 1.03
    height_tol = 1.03 if high_density else 1.00
    return (eff_min, eff_max, word_tol, width_tol, height_tol)


def compute_auto_font_bounds(avail_w, avail_h, compact_len, min_pt=7.0, max_pt=64.0):
    res, ok = _call_rust(
        "compute_auto_font_bounds",
        float(avail_w),
        float(avail_h),
        int(compact_len),
        float(min_pt),
        float(max_pt),
    )
    return res if ok else _py_compute_auto_font_bounds(avail_w, avail_h, int(compact_len), min_pt, max_pt)


def _py_compute_full_page_typography_limits(page_width, dpi, rect_w, rect_h, has_polygon, margins):
    readable_pt = page_width * 0.021 * 72 / dpi
    full_page_max_pt = min(64.0, max(7.0, page_width * 0.032 * 72 / dpi))
    ml, mr, mt, mb = margins
    if has_polygon and min(rect_w, rect_h) >= 80:
        edge_pad = round(min(rect_w, rect_h) * 0.05)
        ml = max(ml, edge_pad)
        mr = max(mr, edge_pad)
        mt = max(mt, edge_pad)
        mb = max(mb, edge_pad)
    return (readable_pt, full_page_max_pt, (ml, mr, mt, mb))


def compute_full_page_typography_limits(page_width, dpi, rect_w, rect_h, has_polygon, margins):
    res, ok = _call_rust(
        "compute_full_page_typography_limits",
        float(page_width),
        float(dpi),
        int(rect_w),
        int(rect_h),
        bool(has_polygon),
        margins,
    )
    return res if ok else _py_compute_full_page_typography_limits(
        page_width, dpi, rect_w, rect_h, bool(has_polygon), margins
    )


def _py_compute_density_expansion_targets(compact_len, max_word_len):
    if compact_len <= 18:
        target_pt = 12.8
    elif compact_len <= 36:
        target_pt = 12.0
    else:
        target_pt = 11.5
    char_w = target_pt * 0.88
    line_h = target_pt * 1.48
    min_w_for_word = int(math.ceil(max_word_len * char_w + 10))
    ideal_area = max(compact_len * char_w * line_h * 1.38, min_w_for_word * line_h * 1.7)
    return (target_pt, min_w_for_word, ideal_area)


def compute_density_expansion_targets(compact_len, max_word_len):
    res, ok = _call_rust(
        "compute_density_expansion_targets", int(compact_len), int(max_word_len)
    )
    return res if ok else _py_compute_density_expansion_targets(int(compact_len), int(max_word_len))


def _py_check_rect_collisions(rects, padding=0):
    padded = []
    for rt in rects:
        r = QRect(*rt)
        if padding != 0 and not r.isEmpty():
            r = r.adjusted(-padding, -padding, padding, padding)
        padded.append(r)
    pairs = []
    for i in range(len(padded)):
        if padded[i].isEmpty():
            continue
        for j in range(i + 1, len(padded)):
            if padded[i].intersects(padded[j]):
                pairs.append((i, j))
    return pairs


def check_rect_collisions(rects, padding=0):
    res, ok = _call_rust("check_rect_collisions", rects, int(padding))
    return res if ok else _py_check_rect_collisions(rects, int(padding))


def _py_check_text_overflow(content_w, content_h, avail_w, avail_h, width_pad=1.0):
    return content_h > avail_h or content_w > avail_w + width_pad


def check_text_overflow(content_w, content_h, avail_w, avail_h, width_pad=1.0):
    res, ok = _call_rust(
        "check_text_overflow",
        float(content_w),
        float(content_h),
        float(avail_w),
        float(avail_h),
        float(width_pad),
    )
    return res if ok else _py_check_text_overflow(content_w, content_h, avail_w, avail_h, width_pad)

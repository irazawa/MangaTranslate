# Manga OCR & Typeset Tool v14.9.9.3
# ==============================
# ?? Import modul bawaan Python
# ==============================
import math
import re
import traceback
import copy
import time

# ==============================
# ?? Library pihak ketiga
# ==============================
import cv2
import numpy as np

# ==============================
# ?? PyQt5 (dibagi per kategori)
# ==============================
from PyQt5.QtWidgets import (
    QApplication, QLabel
)
from PyQt5.QtGui import (
    QPainter, QPen, QColor, QFont, QPolygon, QPainterPath, QPolygonF,
    QBrush, QTransform, QImage, QFontMetrics, QFontMetricsF, QTextDocument,
    QTextCursor, QTextCharFormat, QTextBlockFormat
)
from PyQt5.QtCore import (
    Qt, QRect, QPoint, pyqtSignal, QTimer, QRectF, QPointF, QSize
)

from src.core.config import *
from src.utils.geometry import *
from src.ui.dialogs import *
from src.core.fonts import *
from src.core.prompts import format_heart_emoticon_lines


HEART_EMOTICON_CHARS = frozenset("♡♥❤❥❣💕💖💗💘💙💚💛💜🖤🤍")
HEART_EMOTICON_SPLIT_RE = re.compile(r"([♡♥❤❥❣💕💖💗💘💙💚💛💜🖤🤍]+)")
HEART_EMOTICON_SCALE = 1.70


def scaled_emoticon_qfont(base_font: QFont, scale: float = HEART_EMOTICON_SCALE) -> QFont:
    """Return a copy of *base_font* scaled up and bolded so heart emoticons stand out clearly."""
    f = QFont(base_font)
    pt_f = f.pointSizeF()
    if pt_f > 0:
        f.setPointSizeF(max(1.0, pt_f * scale))
    else:
        pt = f.pointSize()
        if pt > 0:
            f.setPointSize(max(1, int(round(pt * scale))))
    f.setBold(True)
    return f


def _measure_wrapped_segments(
    segments,
    scale=1.0,
    target_width=100.0,
    line_spacing=1.1,
    char_spacing=100.0,
    alignment='center',
):
    """Measure rendered width, height, and max single-word width via QTextDocument."""
    doc = QTextDocument()
    doc.setDocumentMargin(0)
    align_map = {
        'center': Qt.AlignHCenter,
        'left': Qt.AlignLeft,
        'right': Qt.AlignRight,
        'justify': Qt.AlignJustify,
    }
    option = doc.defaultTextOption()
    option.setAlignment(align_map.get(str(alignment or 'center').lower(), Qt.AlignHCenter))
    doc.setDefaultTextOption(option)

    cursor = QTextCursor(doc)
    cursor.movePosition(QTextCursor.Start)
    ls = max(0.6, float(line_spacing or 1.1))
    cs = float(char_spacing if char_spacing is not None else 100.0)
    block_format = QTextBlockFormat()
    block_format.setLineHeight(int(ls * 100), QTextBlockFormat.ProportionalHeight)
    block_format.setAlignment(option.alignment())
    cursor.setBlockFormat(block_format)

    max_word_w = 0.0
    first_segment = True
    for seg_font, seg_text in segments:
        if not seg_text:
            continue
        seg_text = format_heart_emoticon_lines(seg_text)
        test_font = QFont(seg_font)
        base_pt = test_font.pointSizeF() if test_font.pointSizeF() > 0 else float(max(1, test_font.pointSize() or 14))
        test_font.setPointSizeF(max(1.0, base_pt * scale))
        test_font.setLetterSpacing(QFont.PercentageSpacing, cs)

        fm = QFontMetrics(test_font)
        heart_font = scaled_emoticon_qfont(test_font)
        heart_fm = QFontMetrics(heart_font)
        # QTextDocument can break a line after a visible hyphen. Measure
        # each breakable part so a hyphenated name does not shrink the page.
        for token in re.split(r'\s+|(?<=-)(?=\w)', seg_text):
            if token:
                w_tok = 0.0
                for chunk in HEART_EMOTICON_SPLIT_RE.split(token):
                    if not chunk:
                        continue
                    cfm = heart_fm if chunk[0] in HEART_EMOTICON_CHARS else fm
                    w_tok += float(cfm.horizontalAdvance(chunk))
                if w_tok > max_word_w:
                    max_word_w = w_tok

        fmt = QTextCharFormat()
        fmt.setFont(test_font)
        heart_fmt = QTextCharFormat(fmt)
        heart_fmt.setFont(heart_font)
        parts = seg_text.split('\n')
        for idx, part in enumerate(parts):
            if not first_segment:
                cursor.mergeBlockFormat(block_format)
            if part:
                for chunk in HEART_EMOTICON_SPLIT_RE.split(part):
                    if not chunk:
                        continue
                    use_fmt = heart_fmt if chunk[0] in HEART_EMOTICON_CHARS else fmt
                    cursor.insertText(chunk, use_fmt)
            else:
                cursor.insertText('', fmt)
            first_segment = False
            if idx < len(parts) - 1:
                cursor.insertBlock(block_format)
                cursor.setBlockFormat(block_format)

    doc.setTextWidth(max(1.0, float(target_width)))
    size = doc.size()
    return float(size.width()), float(size.height()), max_word_w


def layout_vertical_upright_columns(
    segments,
    rect,
    line_spacing=1.1,
    char_spacing=100.0,
    alignment='center',
    wrap_to_height=True,
    scale=1.0,
):
    """Arrange rich-text segments into top-to-bottom upright glyph columns inside ``rect``.

    Characters remain horizontally upright and stack downward; explicit newlines or
    overflowing columns flow into subsequent columns left-to-right. Returns a dict
    with placed ``glyphs``, ``total_width``, ``total_height``, ``content_rect``, and
    ``had_forced_break``.
    """
    qrect = QRectF(to_qrect(rect)) if not isinstance(rect, (QRect, QRectF)) else QRectF(rect)
    ls = max(0.55, float(line_spacing if line_spacing is not None else 1.1))
    ls_ratio = ls / 1.1
    cs = float(char_spacing if char_spacing is not None else 100.0)
    sc = max(0.05, float(scale if scale is not None else 1.0))

    # Build normalized token stream of breaks, word gaps, and non-space word runs.
    units = []
    cur_word = []

    def _flush_word():
        if cur_word:
            units.append({'kind': 'word', 'glyphs': list(cur_word)})
            cur_word.clear()

    for seg in (segments or []):
        if isinstance(seg, dict):
            seg_font = QFont(seg['font'])
            seg_color = seg.get('color')
            seg_underline = bool(seg.get('underline', seg_font.underline()))
            seg_text = seg.get('text', '') or ''
        else:
            # Supports (font, text) or (font, color, underline, text)
            if len(seg) == 2:
                seg_font, seg_text = QFont(seg[0]), (seg[1] or '')
                seg_color, seg_underline = None, seg_font.underline()
            else:
                seg_font = QFont(seg[0])
                seg_color = seg[1]
                seg_underline = bool(seg[2])
                seg_text = seg[3] or ''

        if not seg_text:
            continue

        base_pt = seg_font.pointSizeF() if seg_font.pointSizeF() > 0 else float(max(1, seg_font.pointSize() or 14))
        glyph_font = QFont(seg_font)
        glyph_font.setPointSizeF(max(1.0, base_pt * sc))
        glyph_font.setUnderline(seg_underline)
        glyph_font.setLetterSpacing(QFont.PercentageSpacing, cs)

        fm = QFontMetricsF(glyph_font)
        heart_font = scaled_emoticon_qfont(glyph_font)
        heart_fm = QFontMetricsF(heart_font)
        ref_cap = max(float(fm.capHeight()), float(fm.tightBoundingRect('A').height()), float(fm.ascent()) * 0.72, 6.0)
        space_h = max(4.0, ref_cap * 0.58 * ls_ratio)
        space_w = max(2.0, ref_cap * 0.55)

        for ch in seg_text:
            if ch == '\r':
                continue
            if ch == '\n':
                _flush_word()
                units.append({'kind': 'break'})
                continue
            if ch.isspace():
                _flush_word()
                units.append({'kind': 'space', 'slot_h': space_h, 'col_w': space_w})
                continue

            is_heart = ch in HEART_EMOTICON_CHARS
            char_font = heart_font if is_heart else glyph_font
            char_fm = heart_fm if is_heart else fm
            tb = char_fm.tightBoundingRect(ch)
            adv = max(1.0, float(char_fm.horizontalAdvance(ch)))
            ink_h = float(tb.height()) if tb.isValid() and tb.height() > 0.5 else ref_cap * (1.1 if is_heart else 0.75)
            ink_w = float(tb.width()) if tb.isValid() and tb.width() > 0.3 else adv
            is_small_mark = ch in ".,'`~-_:" and ink_h < ref_cap * 0.45
            if is_small_mark:
                slot_h = max(ink_h + ref_cap * 0.24, ref_cap * 0.42) * ls_ratio
            else:
                slot_h = max(ref_cap * 1.08, ink_h + ref_cap * 0.16) * ls_ratio

            if tb.isValid() and tb.height() > 0.5:
                baseline_in_slot = (slot_h - ink_h) / 2.0 - float(tb.top())
            else:
                baseline_in_slot = slot_h * 0.8

            x_from_center = -float(tb.center().x()) if (tb.isValid() and tb.width() > 0.2) else (-adv / 2.0)
            col_w = max(ink_w + 2.0, adv, ref_cap * 0.58)
            cur_word.append({
                'kind': 'glyph',
                'char': ch,
                'font': char_font,
                'color': seg_color,
                'underline': seg_underline,
                'slot_h': slot_h,
                'col_w': col_w,
                'adv': adv,
                'baseline_in_slot': baseline_in_slot,
                'x_from_center': x_from_center,
                'ink_top_offset': float(tb.top()) if tb.isValid() else -ref_cap,
                'ink_bottom_offset': float(tb.bottom()) if tb.isValid() else 0.0,
            })

    _flush_word()
    if not any(u['kind'] == 'word' for u in units):
        return {
            'glyphs': [],
            'total_width': 0.0,
            'total_height': 0.0,
            'content_rect': QRectF(qrect.center().x(), qrect.center().y(), 0.0, 0.0),
            'had_forced_break': False,
        }

    avail_h = max(1.0, float(qrect.height())) if wrap_to_height else float('inf')
    columns = []
    cur_col = []
    cur_h = 0.0
    pending_space = None
    had_forced_break = False

    for unit in units:
        kind = unit['kind']
        if kind == 'break':
            if cur_col:
                columns.append(cur_col)
                cur_col = []
                cur_h = 0.0
            pending_space = None
            continue
        if kind == 'space':
            if cur_col:
                pending_space = unit
            continue

        word_glyphs = unit['glyphs']
        word_h = sum(g['slot_h'] for g in word_glyphs)
        gap_h = pending_space['slot_h'] if (cur_col and pending_space is not None) else 0.0

        if cur_col and wrap_to_height and (cur_h + gap_h + word_h > avail_h):
            columns.append(cur_col)
            cur_col = []
            cur_h = 0.0
            pending_space = None
        elif cur_col and pending_space is not None:
            cur_col.append(pending_space)
            cur_h += pending_space['slot_h']
            pending_space = None

        for g in word_glyphs:
            if cur_col and wrap_to_height and (cur_h + g['slot_h'] > avail_h):
                columns.append(cur_col)
                cur_col = []
                cur_h = 0.0
                had_forced_break = True
            cur_col.append(g)
            cur_h += g['slot_h']

    if cur_col:
        columns.append(cur_col)

    if not columns:
        return {
            'glyphs': [],
            'total_width': 0.0,
            'total_height': 0.0,
            'content_rect': QRectF(qrect.center().x(), qrect.center().y(), 0.0, 0.0),
            'had_forced_break': had_forced_break,
        }

    col_widths = [max((item['col_w'] for item in col), default=1.0) for col in columns]
    col_heights = [sum(item['slot_h'] for item in col) for col in columns]
    avg_w = sum(col_widths) / max(1, len(col_widths))
    col_gap = max(3.0, avg_w * 0.35) if len(columns) > 1 else 0.0
    total_width = sum(col_widths) + col_gap * max(0, len(columns) - 1)
    total_height = max(col_heights, default=0.0)

    align = str(alignment or 'center').lower()
    if align == 'left':
        block_x = qrect.left()
    elif align == 'right':
        block_x = qrect.right() - total_width
    else:
        block_x = qrect.left() + (qrect.width() - total_width) / 2.0
    block_y = qrect.top() + (qrect.height() - total_height) / 2.0

    placed_glyphs = []
    min_x = min_y = float('inf')
    max_x = max_y = float('-inf')

    col_x = block_x
    single_col = len(columns) == 1
    for col, cw, ch_sum in zip(columns, col_widths, col_heights):
        col_center_x = col_x + cw / 2.0
        # When single column fits smaller than total height (single column is already centered at block_y),
        # multi-column stacks share a uniform top edge at block_y for clean columnar reading.
        y_cursor = block_y if not single_col else qrect.top() + (qrect.height() - ch_sum) / 2.0
        for item in col:
            if item['kind'] == 'glyph':
                gx = col_center_x + item['x_from_center']
                gy = y_cursor + item['baseline_in_slot']
                placed_glyphs.append({
                    'char': item['char'],
                    'font': item['font'],
                    'color': item['color'],
                    'underline': item['underline'],
                    'pos': QPointF(gx, gy),
                    'adv': item['adv'],
                })
                min_x = min(min_x, col_x, gx)
                max_x = max(max_x, col_x + cw, gx + item['adv'])
                min_y = min(min_y, y_cursor, gy + item['ink_top_offset'])
                max_y = max(max_y, y_cursor + item['slot_h'], gy + item['ink_bottom_offset'])
            y_cursor += item['slot_h']
        col_x += cw + col_gap

    content_rect = (
        QRectF(min_x, min_y, max(1.0, max_x - min_x), max(1.0, max_y - min_y))
        if placed_glyphs and max_x > min_x and max_y > min_y
        else QRectF(block_x, block_y, max(1.0, total_width), max(1.0, total_height))
    )
    return {
        'glyphs': placed_glyphs,
        'total_width': float(total_width),
        'total_height': float(total_height),
        'content_rect': content_rect,
        'had_forced_break': had_forced_break,
    }


def _compute_usable_text_box(rect, margins=None, fill_ratio=0.84, text_len=0):
    """Return usable (width, height) after subtracting margins and density-aware inset."""
    qrect = QRectF(to_qrect(rect)) if not isinstance(rect, (QRect, QRectF)) else QRectF(rect)
    if margins and isinstance(margins, dict):
        qrect = qrect.adjusted(
            float(margins.get('left', 0) or 0),
            float(margins.get('top', 0) or 0),
            -float(margins.get('right', 0) or 0),
            -float(margins.get('bottom', 0) or 0),
        )
    rw = max(1.0, float(qrect.width()))
    rh = max(1.0, float(qrect.height()))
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


def compute_auto_font_size(
    rect,
    text,
    base_font,
    orientation='horizontal',
    line_spacing=1.1,
    char_spacing=100.0,
    margins=None,
    alignment='center',
    min_pt=7.0,
    max_pt=64.0,
    fill_ratio=0.84,
):
    """Compute the largest readable font pointSize that word-wraps cleanly inside rect."""
    clean_text = str(text or '').strip()
    fallback_pt = float(base_font.pointSizeF()) if base_font and base_font.pointSizeF() > 0 else float(
        max(1, base_font.pointSize() if base_font else 14)
    )
    if not clean_text or rect is None:
        return fallback_pt

    compact_len = len(re.sub(r'\s+', '', clean_text))
    avail_w, avail_h = _compute_usable_text_box(
        rect, margins=margins, fill_ratio=fill_ratio, text_len=compact_len
    )
    if avail_w < 8.0 or avail_h < 8.0:
        return fallback_pt

    orient_mode = str(orientation or 'horizontal').lower()
    is_vertical = orient_mode == 'vertical'
    target_w = avail_h if is_vertical else avail_w
    max_h = avail_w if is_vertical else avail_h

    # Short 1-2 word exclamations ("NO,", "TIDAK", "DRAIN!") shouldn't blow up to poster size inside big bubbles.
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

    high_density = (compact_len >= 18 and px_per_char < 340.0)
    word_tol = 1.05 if high_density else 1.02
    width_tol = 1.05 if high_density else 1.03
    height_tol = 1.03 if high_density else 1.00

    probe_font = QFont(base_font) if base_font is not None else QFont('Arial')
    probe_font.setPointSizeF(10.0)
    segments = [(probe_font, clean_text)]

    lo_scale = eff_min / 10.0
    hi_scale = eff_max / 10.0
    best_scale = lo_scale
    for _ in range(12):
        mid = (lo_scale + hi_scale) / 2.0
        if orient_mode == 'vertical_upright':
            layout = layout_vertical_upright_columns(
                segments,
                QRectF(0.0, 0.0, avail_w, avail_h),
                line_spacing=line_spacing,
                char_spacing=char_spacing,
                alignment=alignment,
                wrap_to_height=True,
                scale=mid,
            )
            fits = (
                (not layout['had_forced_break'] or (mid * 10.0) <= eff_min + 0.5)
                and layout['total_width'] <= avail_w * width_tol
                and layout['total_height'] <= avail_h * max(1.02, height_tol)
            )
        else:
            mw, mh, max_word_w = _measure_wrapped_segments(
                segments,
                scale=mid,
                target_width=target_w,
                line_spacing=line_spacing,
                char_spacing=char_spacing,
                alignment=alignment,
            )
            word_ok = (max_word_w <= target_w * word_tol) or ((mid * 10.0) <= eff_min + 0.5)
            fits = word_ok and mh <= max_h * height_tol and mw <= target_w * width_tol
        if fits:
            best_scale = mid
            lo_scale = mid
        else:
            hi_scale = mid

    return round(max(eff_min, min(eff_max, best_scale * 10.0)), 1)


def adapt_rect_for_text_density(
    rect,
    cleanup_rect,
    text,
    base_font,
    gray,
    other_rects=None,
    panel_rect=None,
    orientation='horizontal',
    line_spacing=1.1,
    char_spacing=100.0,
    margins=None,
    alignment='center',
):
    """Expand a cramped horizontal text box into clean obstacle-free surrounding space."""
    qrect = QRect(to_qrect(rect)) if rect is not None else QRect()
    crect = QRect(to_qrect(cleanup_rect)) if cleanup_rect is not None else QRect(qrect)
    clean_text = str(text or '').strip()
    if (
        not clean_text
        or gray is None
        or qrect.isEmpty()
        or str(orientation or 'horizontal').lower() != 'horizontal'
    ):
        return qrect

    gray_2d = cv2.cvtColor(gray, cv2.COLOR_BGR2GRAY) if getattr(gray, 'ndim', 2) == 3 else gray
    h, w = gray_2d.shape[:2]
    if h < 12 or w < 12:
        return qrect

    compact_len = len(re.sub(r'\s+', '', clean_text))
    words = clean_text.split()
    max_word_len = max((len(wd) for wd in words), default=0)
    if compact_len <= 18:
        target_pt = 12.8
    elif compact_len <= 36:
        target_pt = 12.0
    else:
        target_pt = 11.5

    cur_pt = compute_auto_font_size(
        qrect,
        clean_text,
        base_font,
        orientation=orientation,
        line_spacing=line_spacing,
        char_spacing=char_spacing,
        margins=margins,
        alignment=alignment,
    )
    if cur_pt >= target_pt:
        return qrect

    char_w = target_pt * 0.88
    line_h = target_pt * 1.48
    min_w_for_word = int(math.ceil(max_word_len * char_w + 10))
    ideal_area = max(compact_len * char_w * line_h * 1.38, min_w_for_word * line_h * 1.7)

    max_grow_x = 80
    max_grow_y = 80
    x1 = max(0, min(qrect.x(), w - 1))
    y1 = max(0, min(qrect.y(), h - 1))
    x2 = max(x1 + 1, min(qrect.x() + qrect.width(), w))
    y2 = max(y1 + 1, min(qrect.y() + qrect.height(), h))
    cx1 = max(0, min(crect.x(), w - 1))
    cy1 = max(0, min(crect.y(), h - 1))
    cx2 = max(cx1 + 1, min(crect.x() + crect.width(), w))
    cy2 = max(cy1 + 1, min(crect.y() + crect.height(), h))

    roi_x1 = max(0, x1 - max_grow_x - 8)
    roi_y1 = max(0, y1 - max_grow_y - 8)
    roi_x2 = min(w, x2 + max_grow_x + 8)
    roi_y2 = min(h, y2 + max_grow_y + 8)
    if panel_rect is not None and not panel_rect.isEmpty() and panel_rect.contains(qrect.center()):
        roi_x1 = max(roi_x1, panel_rect.x() + 4)
        roi_y1 = max(roi_y1, panel_rect.y() + 4)
        roi_x2 = min(roi_x2, panel_rect.x() + panel_rect.width() - 4)
        roi_y2 = min(roi_y2, panel_rect.y() + panel_rect.height() - 4)
    if roi_x2 <= x2 or roi_y2 <= y2 or roi_x1 >= x1 or roi_y1 >= y1:
        roi_x1 = min(roi_x1, x1)
        roi_y1 = min(roi_y1, y1)
        roi_x2 = max(roi_x2, x2)
        roi_y2 = max(roi_y2, y2)

    crop = gray_2d[roi_y1:roi_y2, roi_x1:roi_x2]
    if crop.size == 0:
        return qrect

    inner_crop = gray_2d[max(0, cy1 - 4):min(h, cy2 + 4), max(0, cx1 - 4):min(w, cx2 + 4)]
    is_bright = (np.percentile(inner_crop, 75) >= 180) if inner_crop.size else True
    bg_binary = ((crop >= 195) if is_bright else (crop <= 60)).astype(np.uint8)
    _n, lbl, _st, _ = cv2.connectedComponentsWithStats(bg_binary, connectivity=8)
    inner_lbl = lbl[
        max(0, cy1 - roi_y1):min(roi_y2 - roi_y1, cy2 - roi_y1),
        max(0, cx1 - roi_x1):min(roi_x2 - roi_x1, cx2 - roi_x1),
    ]
    vals, counts = np.unique(inner_lbl[inner_lbl > 0], return_counts=True)
    if len(vals):
        best_lbl = int(vals[counts.argmax()])
        zone = (lbl == best_lbl).astype(np.uint8)
        zpad = np.pad(zone * 255, 8, mode='constant', constant_values=0)
        inv0 = np.where(zpad > 0, 0, 255).astype(np.uint8)
        ff0 = np.zeros((inv0.shape[0] + 2, inv0.shape[1] + 2), dtype=np.uint8)
        cv2.floodFill(inv0, ff0, (0, 0), 128)
        obstacle = (inv0[8:-8, 8:-8] == 128).astype(np.uint8)
    else:
        obstacle = ((crop < 195) if is_bright else (crop > 60)).astype(np.uint8)

    ocx1 = max(0, min(x1, cx1) - roi_x1 - 2)
    ocy1 = max(0, min(y1, cy1) - roi_y1 - 2)
    ocx2 = min(roi_x2 - roi_x1, max(x2, cx2) - roi_x1 + 2)
    ocy2 = min(roi_y2 - roi_y1, max(y2, cy2) - roi_y1 + 2)
    obstacle[ocy1:ocy2, ocx1:ocx2] = 0
    obstacle = cv2.dilate(obstacle, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7)))
    obstacle[ocy1:ocy2, ocx1:ocx2] = 0

    other_mask = np.zeros_like(obstacle)
    for orect in (other_rects or ()):
        if orect is None or orect.isEmpty():
            continue
        ox1 = max(0, orect.x() - 4 - roi_x1)
        oy1 = max(0, orect.y() - 4 - roi_y1)
        ox2 = min(roi_x2 - roi_x1, orect.x() + orect.width() + 4 - roi_x1)
        oy2 = min(roi_y2 - roi_y1, orect.y() + orect.height() + 4 - roi_y1)
        if ox2 > ox1 and oy2 > oy1:
            other_mask[oy1:oy2, ox1:ox2] = 1

    def _strip_clear(sy1, sy2, sx1, sx2):
        if sy2 <= sy1 or sx2 <= sx1:
            return False
        if other_mask[sy1:sy2, sx1:sx2].any():
            return False
        return float((obstacle[sy1:sy2, sx1:sx2] > 0).mean()) <= 0.08

    gx1, gy1, gx2, gy2 = x1, y1, x2, y2
    step = 2
    for _ in range(42):
        cur_w = gx2 - gx1
        cur_h = gy2 - gy1
        if cur_w >= min_w_for_word and (cur_w * cur_h) >= ideal_area:
            break
        dyn_need_w = max(min_w_for_word, int(math.ceil(ideal_area / max(24.0, cur_h * 0.85))))
        dyn_need_h = int(math.ceil(ideal_area / max(24.0, cur_w * 0.85)))
        grew = False
        my = max(2, cur_h // 5)
        mx = max(2, cur_w // 5)
        if cur_w < dyn_need_w:
            if (gx1 - step >= roi_x1) and _strip_clear(
                gy1 - roi_y1 + my, gy2 - roi_y1 - my, gx1 - step - roi_x1, gx1 - roi_x1
            ):
                gx1 -= step
                grew = True
            if (gx2 - gx1) < dyn_need_w and (gx2 + step <= roi_x2) and _strip_clear(
                gy1 - roi_y1 + my, gy2 - roi_y1 - my, gx2 - roi_x1, gx2 + step - roi_x1
            ):
                gx2 += step
                grew = True
        if (gy2 - gy1) < dyn_need_h:
            if (gy1 - step >= roi_y1) and _strip_clear(
                gy1 - step - roi_y1, gy1 - roi_y1, gx1 - roi_x1 + mx, gx2 - roi_x1 - mx
            ):
                gy1 -= step
                grew = True
            if (gy2 - gy1) < dyn_need_h and (gy2 + step <= roi_y2) and _strip_clear(
                gy2 - roi_y1, gy2 + step - roi_y1, gx1 - roi_x1 + mx, gx2 - roi_x1 - mx
            ):
                gy2 += step
                grew = True
        if not grew:
            break

    return QRect(gx1, gy1, max(qrect.width(), gx2 - gx1), max(qrect.height(), gy2 - gy1))


def compute_auto_font_scale(rect, area, min_scale=0.15, max_scale=4.0, fill_ratio=0.92):
    """Compute uniform segment font scale factor so a TypesetArea wraps cleanly inside rect."""
    qrect = QRectF(rect)
    if qrect.width() <= 4.0 or qrect.height() <= 4.0:
        return 1.0
    raw_segments = area.get_segments() if hasattr(area, 'get_segments') else []
    segments = [
        (area.segment_to_qfont(seg), seg.get('text', '') or '')
        for seg in raw_segments
        if (seg.get('text', '') or '')
    ]
    if not segments:
        return 1.0

    ratio = max(0.5, min(1.0, float(fill_ratio)))
    avail_w = float(qrect.width()) * ratio if qrect.width() >= 36.0 else float(qrect.width())
    avail_h = float(qrect.height()) * ratio if qrect.height() >= 36.0 else float(qrect.height())
    orient_mode = str(area.get_orientation()).lower()
    is_vertical = orient_mode == 'vertical'
    target_w = avail_h if is_vertical else avail_w
    max_h = avail_w if is_vertical else avail_h
    line_spacing = area.get_line_spacing()
    char_spacing = area.get_char_spacing()
    alignment = area.get_alignment()

    lo = float(min_scale)
    hi = float(max_scale)
    best = 1.0
    found_fit = False
    for _ in range(10):
        mid = (lo + hi) / 2.0
        if orient_mode == 'vertical_upright':
            layout = layout_vertical_upright_columns(
                segments,
                QRectF(0.0, 0.0, avail_w, avail_h),
                line_spacing=line_spacing,
                char_spacing=char_spacing,
                alignment=alignment,
                wrap_to_height=True,
                scale=mid,
            )
            fits = (
                (not layout['had_forced_break'] or mid <= min_scale + 0.05)
                and layout['total_width'] <= avail_w * 1.03
                and layout['total_height'] <= avail_h * 1.02
            )
        else:
            mw, mh, max_word_w = _measure_wrapped_segments(
                segments,
                scale=mid,
                target_width=target_w,
                line_spacing=line_spacing,
                char_spacing=char_spacing,
                alignment=alignment,
            )
            word_ok = (max_word_w <= target_w * 1.02) or (mid <= min_scale + 0.05)
            fits = word_ok and mh <= max_h and mw <= target_w * 1.03
        if fits:
            best = mid
            found_fit = True
            lo = mid
        else:
            hi = mid
    return best if found_fit else float(min_scale)


class TypesetArea:
    def __init__(
        self,
        rect,
        text,
        font,
        color,
        polygon=None,
        orientation='horizontal',
        effect='none',
        effect_intensity=20.0,
        bezier_points=None,
        bubble_enabled=False,
        segments=None,
        bubble_fill='#ffffff',
        bubble_outline='#000000',
        bubble_outline_width=3.0,
        text_outline=False,
        text_outline_width=2.0,
        text_outline_color='#000000',
        text_outline_style='stroke',
        alignment='center',
        line_spacing=1.1,
        char_spacing=100.0,
        margins=None,
        history_id=None,
        original_text="",
        translation_style="",
        review_notes=None,
        overrides=None,
        rotation=0.0,
        cleanup_rect=None,
        cleanup_polygon=None,
        gradient_enabled=False,
        gradient_colors=None,
        gradient_angle=0.0,
        gradient_direction='Left -> Right',
        shadow_enabled=False,
        shadow_color='#000000',
        shadow_blur=4.0,
        shadow_offset_x=3.0,
        shadow_offset_y=3.0,
        shadow_opacity=0.7,
        outline_layers=None,
        pattern_fill_enabled=False,
        pattern_type='dot',
        pattern_scale=1.0,
        smart_fit_enabled=False,
        visible=True,
        locked=False,
        name="",
    ):
        self.rect = rect
        # Cleanup geometry keeps track of the original mask/box so it doesn't move when text is repositioned
        try:
            self.cleanup_rect = to_qrect(cleanup_rect) if cleanup_rect is not None else to_qrect(rect)
        except Exception:
            self.cleanup_rect = to_qrect(rect)
        self.rotation = float(rotation) if rotation is not None else 0.0
        raw_text = text or ""
        self.text = format_heart_emoticon_lines(raw_text) if orientation != 'vertical_upright' else raw_text
        self.font_info = self.font_to_dict(font)
        self.color_info = color.name()
        self.polygon = polygon
        try:
            self.cleanup_polygon = QPolygon(cleanup_polygon) if cleanup_polygon is not None else (QPolygon(polygon) if polygon is not None else None)
        except Exception:
            self.cleanup_polygon = None
        self.orientation = orientation
        self.effect = effect
        self.effect_intensity = effect_intensity
        self.bezier_points = bezier_points or [
            {'x': 0.25, 'y': 0.2},
            {'x': 0.75, 'y': 0.2},
        ]
        self.bubble_enabled = bubble_enabled
        self.bubble_fill = bubble_fill
        self.bubble_outline = bubble_outline
        self.bubble_outline_width = bubble_outline_width
        self.text_outline = bool(text_outline)
        try:
            self.text_outline_width = max(0.0, float(text_outline_width))
        except Exception:
            self.text_outline_width = 2.0
        if isinstance(text_outline_color, QColor):
            self.text_outline_color = text_outline_color.name()
        else:
            self.text_outline_color = str(text_outline_color or '#000000')
        self.text_outline_style = (text_outline_style or 'stroke').lower()
        self.alignment = alignment
        self.line_spacing = line_spacing
        self.char_spacing = char_spacing
        self.margins = margins or {'top': 0, 'right': 0, 'bottom': 0, 'left': 0}
        self.history_id = history_id
        self.original_text = original_text or ""
        self.translation_style = translation_style or ""
        self.review_notes = review_notes or {}
        self.overrides = overrides if isinstance(overrides, dict) else {}
        self.gradient_enabled = bool(gradient_enabled)
        self.gradient_colors = gradient_colors or ["#FF0000", "#0000FF"]
        self.gradient_angle = float(gradient_angle) if gradient_angle is not None else 0.0
        self.gradient_direction = str(gradient_direction or 'Left -> Right')
        self.shadow_enabled = bool(shadow_enabled)
        self.shadow_color = str(shadow_color or '#000000')
        self.shadow_blur = float(shadow_blur if shadow_blur is not None else 4.0)
        self.shadow_offset_x = float(shadow_offset_x if shadow_offset_x is not None else 3.0)
        self.shadow_offset_y = float(shadow_offset_y if shadow_offset_y is not None else 3.0)
        self.shadow_opacity = float(shadow_opacity if shadow_opacity is not None else 0.7)
        self.outline_layers = outline_layers if isinstance(outline_layers, list) else []
        self.pattern_fill_enabled = bool(pattern_fill_enabled)
        self.pattern_type = str(pattern_type or 'dot')
        self.pattern_scale = float(pattern_scale if pattern_scale is not None else 1.0)
        self.smart_fit_enabled = bool(smart_fit_enabled)
        self.visible = bool(visible)
        self.locked = bool(locked)
        self.name = str(name or "")
        self.text_segments = segments if segments is not None else self._build_segments_from_plain(self.text, font, color)
        self.ensure_defaults()

    def ensure_defaults(self):
        if not hasattr(self, 'overrides') or not isinstance(self.overrides, dict):
            self.overrides = {}
        if not hasattr(self, 'history_id'): self.history_id = None
        if not hasattr(self, 'original_text') or self.original_text is None: self.original_text = ''
        if not hasattr(self, 'translation_style') or self.translation_style is None: self.translation_style = ''
        if not hasattr(self, 'review_notes') or self.review_notes is None: self.review_notes = {}
        if not hasattr(self, 'orientation'): self.orientation = 'horizontal'
        if not hasattr(self, 'effect'): self.effect = 'none'
        if not hasattr(self, 'effect_intensity'): self.effect_intensity = 20.0
        if not hasattr(self, 'rotation') or self.rotation is None:
            try:
                self.rotation = float(self.rotation)
            except Exception:
                self.rotation = 0.0

        if not getattr(self, 'bezier_points', None):
            self.bezier_points = [{'x': 0.25, 'y': 0.2}, {'x': 0.75, 'y': 0.2}]
        if not hasattr(self, 'bubble_enabled'): self.bubble_enabled = False
        if not getattr(self, 'bubble_fill', None): self.bubble_fill = '#ffffff'
        if not getattr(self, 'bubble_outline', None): self.bubble_outline = '#000000'
        if not hasattr(self, 'bubble_outline_width'): self.bubble_outline_width = 3.0
        if not hasattr(self, 'text_outline'): self.text_outline = False
        if not hasattr(self, 'text_outline_width'):
            self.text_outline_width = 2.0
        else:
            try:
                self.text_outline_width = max(0.0, float(self.text_outline_width))
            except Exception:
                self.text_outline_width = 2.0
        if not getattr(self, 'text_outline_color', None):
            self.text_outline_color = '#000000'
        if not getattr(self, 'text_outline_style', None):
            self.text_outline_style = 'stroke'
        else:
            style = str(self.text_outline_style).lower()
            self.text_outline_style = style if style in ('stroke', 'glow') else 'stroke'
        if not hasattr(self, 'alignment'): self.alignment = 'center'
        if not hasattr(self, 'line_spacing') or self.line_spacing is None: self.line_spacing = 1.1
        if not hasattr(self, 'char_spacing') or self.char_spacing is None: self.char_spacing = 100.0
        if 'letterSpacing' not in self.font_info:
            self.font_info['letterSpacing'] = self.char_spacing
            self.font_info['letterSpacingType'] = QFont.PercentageSpacing
        if not getattr(self, 'margins', None): self.margins = {'top': 0, 'right': 0, 'bottom': 0, 'left': 0}
        if not getattr(self, 'cleanup_rect', None):
            try:
                self.cleanup_rect = to_qrect(self.rect)
            except Exception:
                self.cleanup_rect = QRect()
        if not hasattr(self, 'cleanup_polygon') or self.cleanup_polygon is None:
            try:
                self.cleanup_polygon = QPolygon(self.polygon) if getattr(self, 'polygon', None) is not None else None
            except Exception:
                self.cleanup_polygon = None
        if not hasattr(self, 'gradient_enabled'):
            self.gradient_enabled = False
        if not hasattr(self, 'gradient_colors') or not isinstance(self.gradient_colors, list):
            self.gradient_colors = ["#FF0000", "#0000FF"]
        if not hasattr(self, 'gradient_angle'):
            self.gradient_angle = 0.0
        if not hasattr(self, 'gradient_direction') or not self.gradient_direction:
            self.gradient_direction = 'Left -> Right'
        if not hasattr(self, 'shadow_enabled'): self.shadow_enabled = False
        if not getattr(self, 'shadow_color', None): self.shadow_color = '#000000'
        if not hasattr(self, 'shadow_blur'): self.shadow_blur = 4.0
        if not hasattr(self, 'shadow_offset_x'): self.shadow_offset_x = 3.0
        if not hasattr(self, 'shadow_offset_y'): self.shadow_offset_y = 3.0
        if not hasattr(self, 'shadow_opacity'): self.shadow_opacity = 0.7
        if not hasattr(self, 'outline_layers') or not isinstance(self.outline_layers, list): self.outline_layers = []
        if not hasattr(self, 'pattern_fill_enabled'): self.pattern_fill_enabled = False
        if not getattr(self, 'pattern_type', None): self.pattern_type = 'dot'
        if not hasattr(self, 'pattern_scale'): self.pattern_scale = 1.0
        if not hasattr(self, 'smart_fit_enabled'): self.smart_fit_enabled = False
        if not getattr(self, 'text_segments', None):
            self.text_segments = self._build_segments_from_plain(self.text, self.get_font(), self.get_color())
        if not getattr(self, 'text', None):
            self.text = self._segments_to_plain_text(self.text_segments)

    def get_text_rect(self):
        try:
            return to_qrect(self.rect)
        except Exception:
            return QRect()

    def get_cleanup_rect(self):
        try:
            if not getattr(self, 'cleanup_rect', None):
                self.cleanup_rect = to_qrect(self.rect)
            return to_qrect(self.cleanup_rect)
        except Exception:
            return to_qrect(self.rect) if hasattr(self, 'rect') else QRect()

    def set_cleanup_rect(self, rect):
        try:
            self.cleanup_rect = to_qrect(rect)
        except Exception:
            self.cleanup_rect = QRect()

    def get_cleanup_polygon(self):
        poly = getattr(self, 'cleanup_polygon', None)
        if poly is None:
            return None
        try:
            return QPolygon(poly)
        except Exception:
            return None

    def set_cleanup_polygon(self, polygon):
        try:
            self.cleanup_polygon = QPolygon(polygon) if polygon is not None else None
        except Exception:
            self.cleanup_polygon = None

    def get_extra(self, key, default=None):
        return getattr(self, key, default)

    def get_overrides(self):
        return self.overrides

    def has_override(self, key):
        return isinstance(self.overrides, dict) and key in self.overrides

    def get_override(self, key, default=None):
        if self.has_override(key):
            return self.overrides[key]
        return default

    def set_override(self, key, value):
        if not isinstance(self.overrides, dict):
            self.overrides = {}
        self.overrides[key] = value

    def clear_override(self, key):
        if isinstance(self.overrides, dict):
            self.overrides.pop(key, None)

    def clear_overrides(self):
        if isinstance(self.overrides, dict):
            self.overrides.clear()

    def __getstate__(self):
        return self.__dict__

    def __setstate__(self, state):
        self.__dict__.update(state)
        self.ensure_defaults()

    @staticmethod
    def font_to_dict(font):
        manager = get_font_manager()
        data = {
            'family': font.family(),
            'pointSize': font.pointSizeF() if hasattr(font, 'pointSizeF') else font.pointSize(),
            'weight': font.weight(),
            'italic': font.italic(),
            'underline': font.underline(),
            'letterSpacing': font.letterSpacing(),
            'letterSpacingType': font.letterSpacingType(),
        }
        if manager:
            display_name = manager.display_name_for_font(font, fallback=None)
            if display_name:
                data['displayName'] = display_name
        return data

    @staticmethod
    def font_from_dict(info):
        if isinstance(info, QFont):
            return QFont(info)

        font_manager = get_font_manager()
        base_font = None
        if isinstance(info, dict) and font_manager:
            display_name = info.get('displayName')
            if display_name:
                base_font = font_manager.create_qfont(display_name)

        font = QFont(base_font) if isinstance(base_font, QFont) else QFont()
        if not isinstance(info, dict):
            if not font.family():
                font.setFamily('Arial')
            if font.pointSize() <= 0:
                font.setPointSize(14)
            if font.weight() < 0:
                font.setWeight(QFont.Normal)
            return font

        family = info.get('family')
        if family:
            font.setFamily(str(family))

        point_size = coerce_float(info.get('pointSize', 14.0), default=14.0, minimum=1.0)
        if hasattr(font, 'setPointSizeF'):
            font.setPointSizeF(point_size)
        else:
            font.setPointSize(coerce_int(point_size, default=14, minimum=1))

        weight_value = info.get('weight', QFont.Normal)
        try:
            font.setWeight(coerce_int(weight_value, default=QFont.Normal))
        except Exception:
            font.setWeight(QFont.Normal)

        font.setItalic(bool(info.get('italic', False)))
        font.setUnderline(bool(info.get('underline', False)))

        spacing_type = coerce_int(info.get('letterSpacingType', QFont.PercentageSpacing), default=QFont.PercentageSpacing)
        spacing_value = coerce_float(info.get('letterSpacing', 100.0), default=100.0)
        font.setLetterSpacing(spacing_type, spacing_value)
        return font
    
    @classmethod
    def _sanitize_segments(cls, segments, fallback_font_dict, fallback_color):
        sanitized = []
        if not isinstance(segments, list):
            return sanitized
        fallback_font_dict = fallback_font_dict or cls.font_to_dict(cls.font_from_dict({}))
        fallback_color = fallback_color or '#000000'
        for seg in segments:
            if not isinstance(seg, dict):
                continue
            seg_copy = copy.deepcopy(seg)
            font_info = seg_copy.get('font')
            if isinstance(font_info, QFont):
                seg_copy['font'] = cls.font_to_dict(font_info)
            elif isinstance(font_info, dict):
                seg_copy['font'] = cls.font_to_dict(cls.font_from_dict(font_info))
            else:
                seg_copy['font'] = fallback_font_dict
            seg_copy['color'] = seg_copy.get('color') or fallback_color
            seg_copy['text'] = seg_copy.get('text', '')
            seg_copy['underline'] = bool(seg_copy.get('underline', False))
            sanitized.append(seg_copy)
        return sanitized
    
    def to_payload(self):
        base_font = copy.deepcopy(self.font_info)
        segments = self._sanitize_segments(self.text_segments or [], base_font, self.color_info)
        margins = self.get_margins() if hasattr(self, 'get_margins') else getattr(self, 'margins', {})
        sanitized_margins = {key: coerce_int(margins.get(key, 0)) for key in ('top', 'right', 'bottom', 'left')}
        bezier_points = []
        for pt in self.bezier_points or []:
            if isinstance(pt, dict):
                bx = coerce_float(pt.get('x', 0.0))
                by = coerce_float(pt.get('y', 0.0))
                bezier_points.append({'x': bx, 'y': by})
            elif isinstance(pt, (list, tuple)) and len(pt) >= 2:
                bx = coerce_float(pt[0])
                by = coerce_float(pt[1])
                bezier_points.append({'x': bx, 'y': by})
        bezier_points = bezier_points or None

        # --- Compact polygon serialisation (schema v4) ---
        # Encode as [[x,y],...] instead of [{"x":x,"y":y},...]
        # cleanup_polygon is ALWAYS stored explicitly — it represents the
        # inpainting/cleanup region which is semantically separate from the
        # text placement polygon and may differ intentionally.
        poly_list = polygon_to_list(self.polygon, compact=True)
        cleanup_poly = self.get_cleanup_polygon() or self.polygon
        cpoly_list = polygon_to_list(cleanup_poly, compact=True)

        payload = {
            'rect': rect_to_dict(self.rect),
            'cleanup_rect': rect_to_dict(self.get_cleanup_rect()),
            'text': self.text or '',
            'font': base_font,
            'color': self.color_info,
            'polygon': poly_list,
            'cleanup_polygon': cpoly_list,
            'orientation': self.get_orientation(),
            'effect': self.get_effect(),
            'effect_intensity': float(self.get_effect_intensity()),
            'bezier_points': bezier_points,
            'bubble_enabled': bool(self.bubble_enabled),
            'segments': segments,
            'bubble_fill': getattr(self, 'bubble_fill', '#ffffff') or '#ffffff',
            'bubble_outline': getattr(self, 'bubble_outline', '#000000') or '#000000',
            'bubble_outline_width': float(getattr(self, 'bubble_outline_width', 3.0) or 3.0),
            'text_outline': bool(self.has_text_outline()),
            'text_outline_width': float(self.get_text_outline_width()),
            'text_outline_color': self.get_text_outline_color().name(),
            'text_outline_style': self.get_text_outline_style(),
            'alignment': self.get_alignment(),
            'line_spacing': float(self.get_line_spacing()),
            'char_spacing': float(self.get_char_spacing()),
            'rotation': float(self.get_rotation()),
            'margins': sanitized_margins,
            'history_id': self.history_id,
            'original_text': self.original_text or '',
            'translation_style': self.translation_style or '',
            'review_notes': copy.deepcopy(self.review_notes if isinstance(self.review_notes, dict) else {}),
            'overrides': copy.deepcopy(self.get_overrides() if isinstance(self.get_overrides(), dict) else {}),
            'visible': bool(self.visible),
            'locked': bool(self.locked),
            'name': str(self.name or ''),
        }

        # --- Omit fields that equal their defaults to reduce file size ---
        # These are restored to defaults in from_payload() when absent.
        _gradient_enabled = getattr(self, 'gradient_enabled', False)
        if _gradient_enabled:
            payload['gradient_enabled'] = True
            payload['gradient_colors'] = getattr(self, 'gradient_colors', None)
            payload['gradient_angle'] = getattr(self, 'gradient_angle', 0.0)
            payload['gradient_direction'] = getattr(self, 'gradient_direction', 'Left -> Right')

        _shadow_enabled = bool(self.shadow_enabled)
        if _shadow_enabled:
            payload['shadow_enabled'] = True
            payload['shadow_color'] = str(self.shadow_color)
            payload['shadow_blur'] = float(self.shadow_blur)
            payload['shadow_offset_x'] = float(self.shadow_offset_x)
            payload['shadow_offset_y'] = float(self.shadow_offset_y)
            payload['shadow_opacity'] = float(self.shadow_opacity)

        _pattern_fill_enabled = bool(self.pattern_fill_enabled)
        if _pattern_fill_enabled:
            payload['pattern_fill_enabled'] = True
            payload['pattern_type'] = str(self.pattern_type)
            payload['pattern_scale'] = float(self.pattern_scale)

        if bool(self.smart_fit_enabled):
            payload['smart_fit_enabled'] = True

        _outline_layers = self.outline_layers
        if _outline_layers:
            payload['outline_layers'] = copy.deepcopy(_outline_layers)

        return payload
    
    @classmethod
    def from_payload(cls, data, fallback_font=None, fallback_color=None):
        if fallback_font is None:
            fallback_font = QFont('Arial', 12)
        if fallback_color is None:
            fallback_color = QColor('#000000')
        if not isinstance(data, dict):
            return cls(QRect(), '', fallback_font, fallback_color)
        rect = dict_to_rect(data.get('rect'))
        font = cls.font_from_dict(data.get('font')) or fallback_font
        color_value = data.get('color', fallback_color.name()) or fallback_color.name()
        color = QColor(color_value)
        polygon = list_to_polygon(data.get('polygon'))
        cleanup_rect = dict_to_rect(data.get('cleanup_rect')) if data.get('cleanup_rect') else None
        cleanup_polygon = list_to_polygon(data.get('cleanup_polygon')) if data.get('cleanup_polygon') else None
        orientation = data.get('orientation', 'horizontal') or 'horizontal'
        effect = data.get('effect', 'none') or 'none'
        effect_intensity = coerce_float(data.get('effect_intensity'), default=20.0)
        bezier_raw = data.get('bezier_points')
        bezier_points = None
        if isinstance(bezier_raw, list):
            normalized = []
            for pt in bezier_raw:
                if isinstance(pt, dict):
                    normalized.append({'x': coerce_float(pt.get('x', 0.0)), 'y': coerce_float(pt.get('y', 0.0))})
                elif isinstance(pt, (list, tuple)) and len(pt) >= 2:
                    normalized.append({'x': coerce_float(pt[0]), 'y': coerce_float(pt[1])})
            bezier_points = normalized if normalized else None
        bubble_enabled = bool(data.get('bubble_enabled', False))
        bubble_fill = data.get('bubble_fill', '#ffffff') or '#ffffff'
        bubble_outline = data.get('bubble_outline', '#000000') or '#000000'
        bubble_outline_width = coerce_float(data.get('bubble_outline_width'), default=3.0, minimum=0.0)
        text_outline = bool(data.get('text_outline', False))
        text_outline_width = coerce_float(data.get('text_outline_width'), default=2.0, minimum=0.0)
        text_outline_color = data.get('text_outline_color', '#000000') or '#000000'
        text_outline_style = (data.get('text_outline_style') or 'stroke')
        alignment = data.get('alignment', 'center') or 'center'
        line_spacing = coerce_float(data.get('line_spacing'), default=1.1)
        line_spacing = max(0.6, min(line_spacing, 5.0))
        char_spacing = coerce_float(data.get('char_spacing'), default=100.0)
        char_spacing = max(10.0, min(char_spacing, 500.0))
        rotation = coerce_float(data.get('rotation', 0.0))
        margins_data = data.get('margins')
        margins = {'top': 0, 'right': 0, 'bottom': 0, 'left': 0}
        if isinstance(margins_data, dict):
            for key in margins:
                margins[key] = coerce_int(margins_data.get(key, 0))
        segments = cls._sanitize_segments(data.get('segments'), cls.font_to_dict(font), color.name())
        history_id = data.get('history_id') or data.get('id')
        if history_id is not None:
            history_id = str(history_id)
        else:
            history_id = None
        original_text = data.get('original_text', '') or ''
        translation_style = data.get('translation_style', '') or ''
        review_notes = data.get('review_notes')
        if not isinstance(review_notes, dict):
            review_notes = {}
        overrides = data.get('overrides')
        if not isinstance(overrides, dict):
            overrides = {}
        legacy_override_keys = ('use_inpaint', 'use_background_box')
        for key in legacy_override_keys:
            if key in review_notes and key not in overrides:
                overrides[key] = review_notes.get(key)
                review_notes.pop(key, None)
    
        visible = bool(data.get('visible', True))
        locked = bool(data.get('locked', False))
        name = str(data.get('name', '') or '')

        gradient_enabled = bool(data.get('gradient_enabled', False))
        gradient_colors = data.get('gradient_colors') or ["#FF0000", "#0000FF"]
        gradient_angle = coerce_float(data.get('gradient_angle'), default=0.0)
        gradient_direction = data.get('gradient_direction', 'Left -> Right') or 'Left -> Right'
        
        shadow_enabled = bool(data.get('shadow_enabled', False))
        shadow_color = data.get('shadow_color', '#000000') or '#000000'
        shadow_blur = coerce_float(data.get('shadow_blur'), default=4.0)
        shadow_offset_x = coerce_float(data.get('shadow_offset_x'), default=3.0)
        shadow_offset_y = coerce_float(data.get('shadow_offset_y'), default=3.0)
        shadow_opacity = coerce_float(data.get('shadow_opacity'), default=0.7)
        
        outline_layers = data.get('outline_layers') or []
        pattern_fill_enabled = bool(data.get('pattern_fill_enabled', False))
        pattern_type = data.get('pattern_type', 'dot') or 'dot'
        pattern_scale = coerce_float(data.get('pattern_scale'), default=1.0)
        smart_fit_enabled = bool(data.get('smart_fit_enabled', False))
 
        area = cls(
            rect,
            data.get('text', '') or '',
            font,
            color,
            polygon=polygon,
            orientation=orientation,
            effect=effect,
            effect_intensity=effect_intensity,
            bezier_points=bezier_points,
            bubble_enabled=bubble_enabled,
            segments=segments or None,
            bubble_fill=bubble_fill,
            bubble_outline=bubble_outline,
            bubble_outline_width=bubble_outline_width,
            text_outline=text_outline,
            text_outline_width=text_outline_width,
            text_outline_color=text_outline_color,
            text_outline_style=text_outline_style,
            alignment=alignment,
            line_spacing=line_spacing,
            char_spacing=char_spacing,
            margins=margins,
            history_id=history_id,
            original_text=original_text,
            translation_style=translation_style,
            review_notes=review_notes,
            overrides=overrides,
            rotation=rotation,
            cleanup_rect=cleanup_rect if cleanup_rect is not None else rect,
            cleanup_polygon=cleanup_polygon if cleanup_polygon is not None else polygon,
            gradient_enabled=gradient_enabled,
            gradient_colors=gradient_colors,
            gradient_angle=gradient_angle,
            gradient_direction=gradient_direction,
            shadow_enabled=shadow_enabled,
            shadow_color=shadow_color,
            shadow_blur=shadow_blur,
            shadow_offset_x=shadow_offset_x,
            shadow_offset_y=shadow_offset_y,
            shadow_opacity=shadow_opacity,
            outline_layers=outline_layers,
            pattern_fill_enabled=pattern_fill_enabled,
            pattern_type=pattern_type,
            pattern_scale=pattern_scale,
            smart_fit_enabled=smart_fit_enabled,
            visible=visible,
            locked=locked,
            name=name,
        )
        return area
    
    def get_font(self):
        return self.font_from_dict(self.font_info)

    def get_color(self):
        return QColor(self.color_info)

    def get_rotation(self):
        try:
            return float(self.rotation)
        except Exception:
            return 0.0

    def set_rotation(self, value):
        try:
            self.rotation = float(value)
        except Exception:
            self.rotation = 0.0

    def segment_to_qfont(self, segment):
        info = segment.get('font', self.font_info) or self.font_info
        font = self.font_from_dict(info)
        underline = segment.get('underline')
        if underline is None and isinstance(info, dict):
            underline = info.get('underline', False)
        font.setUnderline(bool(underline))
        return font

    def segment_to_color(self, segment):
        return QColor(segment.get('color', self.color_info))

    def get_segments(self):
        self.ensure_defaults()
        return self.text_segments

    def has_text_outline(self):
        return bool(getattr(self, 'text_outline', False)) and self.get_text_outline_width() > 0.0

    def get_text_outline_width(self):
        try:
            return max(0.0, float(getattr(self, 'text_outline_width', 2.0)))
        except Exception:
            return 2.0

    def get_text_outline_color(self):
        value = getattr(self, 'text_outline_color', '#000000')
        if isinstance(value, QColor):
            color = QColor(value)
        else:
            color = QColor(str(value))
        if not color.isValid():
            color = QColor('#000000')
        return color

    def get_text_outline_style(self):
        style = getattr(self, 'text_outline_style', 'stroke') or 'stroke'
        style = str(style).lower()
        return style if style in ('stroke', 'glow') else 'stroke'

    def set_segments(self, segments):
        self.text_segments = segments or []
        self.text = self._segments_to_plain_text(self.text_segments)

    def update_plain_text(self, text):
        font = self.get_font()
        color = self.get_color()
        raw_text = text or ''
        self.text = (
            format_heart_emoticon_lines(raw_text)
            if getattr(self, 'orientation', 'horizontal') != 'vertical_upright'
            else raw_text
        )
        self.text_segments = self._build_segments_from_plain(self.text, font, color)

    def apply_point_size(self, point_size):
        """Apply a new pointSize to area.font_info and synchronize text_segments."""
        try:
            target_pt = max(1.0, float(point_size))
        except (TypeError, ValueError):
            return
        if not isinstance(getattr(self, 'font_info', None), dict):
            self.font_info = self.font_to_dict(self.get_font())
        old_pt = coerce_float(self.font_info.get('pointSize', 14.0), default=14.0, minimum=1.0)
        self.font_info['pointSize'] = round(target_pt, 1)

        segments = getattr(self, 'text_segments', None)
        if not isinstance(segments, list) or not segments:
            self.text_segments = self._build_segments_from_plain(self.text, self.get_font(), self.get_color())
            return

        distinct_sizes = {
            round(coerce_float(seg['font'].get('pointSize', old_pt), default=old_pt, minimum=1.0), 1)
            for seg in segments
            if isinstance(seg, dict) and isinstance(seg.get('font'), dict)
        }
        scale = (target_pt / old_pt) if (old_pt > 0 and len(distinct_sizes) > 1) else None
        for seg in segments:
            if not isinstance(seg, dict):
                continue
            seg_font = seg.get('font')
            if not isinstance(seg_font, dict):
                seg['font'] = copy.deepcopy(self.font_info)
            elif scale is not None:
                cur_pt = coerce_float(seg_font.get('pointSize', old_pt), default=old_pt, minimum=1.0)
                seg_font['pointSize'] = round(max(1.0, cur_pt * scale), 1)
            else:
                seg_font['pointSize'] = round(target_pt, 1)

    def apply_font(self, font):
        """Sync font_info and single-style text_segments when panel font changes."""
        new_dict = self.font_to_dict(font)
        old_pt = coerce_float((getattr(self, 'font_info', None) or {}).get('pointSize', 14.0), default=14.0, minimum=1.0)
        self.font_info = new_dict
        segments = getattr(self, 'text_segments', None)
        if not isinstance(segments, list) or not segments:
            return
        distinct_fonts = {
            (
                (seg['font'].get('family', '') if isinstance(seg.get('font'), dict) else ''),
                round(coerce_float(seg['font'].get('pointSize', old_pt), default=old_pt, minimum=1.0), 1)
                if isinstance(seg.get('font'), dict) else round(old_pt, 1),
            )
            for seg in segments
            if isinstance(seg, dict)
        }
        if len(distinct_fonts) <= 1:
            for seg in segments:
                if isinstance(seg, dict):
                    seg['font'] = copy.deepcopy(new_dict)
        else:
            new_pt = coerce_float(new_dict.get('pointSize', old_pt), default=old_pt, minimum=1.0)
            scale = (new_pt / old_pt) if old_pt > 0 else 1.0
            for seg in segments:
                if isinstance(seg, dict) and isinstance(seg.get('font'), dict):
                    cur_pt = coerce_float(seg['font'].get('pointSize', old_pt), default=old_pt, minimum=1.0)
                    seg['font']['pointSize'] = round(max(1.0, cur_pt * scale), 1)

    def get_orientation(self):
        return getattr(self, 'orientation', 'horizontal') or 'horizontal'

    def get_effect(self):
        return getattr(self, 'effect', 'none') or 'none'

    def get_effect_intensity(self):
        try:
            return float(getattr(self, 'effect_intensity', 20.0) or 20.0)
        except (TypeError, ValueError):
            return 20.0

    def get_bezier_points(self):
        self.ensure_defaults()
        return self.bezier_points

    def get_bubble_fill_color(self):
        return QColor(getattr(self, 'bubble_fill', '#ffffff'))

    def get_bubble_outline_color(self):
        return QColor(getattr(self, 'bubble_outline', '#000000'))

    def get_alignment(self):
        return getattr(self, 'alignment', 'center') or 'center'

    def get_line_spacing(self):
        try:
            val = float(getattr(self, 'line_spacing', 1.1) or 1.1)
            return max(0.6, min(val, 5.0))
        except (TypeError, ValueError):
            return 1.1

    def get_char_spacing(self):
        try:
            val = float(getattr(self, 'char_spacing', 100.0) or 100.0)
            return max(10.0, min(val, 500.0))
        except (TypeError, ValueError):
            return 100.0

    def get_margins(self):
        margins = getattr(self, 'margins', {'top': 0, 'right': 0, 'bottom': 0, 'left': 0})
        for key in ('top', 'right', 'bottom', 'left'):
            if key not in margins:
                margins[key] = 12
        return margins

    def _build_segments_from_plain(self, text, font, color):
        segment = {
            'text': text or '',
            'font': self.font_to_dict(font),
            'color': color.name(),
            'underline': font.underline(),
        }
        return [segment]

    def _segments_to_plain_text(self, segments):
        if not segments:
            return ''
        return ''.join(seg.get('text', '') for seg in segments)

class SelectableImageLabel(QLabel):
    areaDoubleClicked = pyqtSignal(TypesetArea)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.main_window = parent
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.selection_start = None
        self.selection_end = None
        self.selection_rect = QRect()
        self.dragging = False
        self.polygon_points = []
        self.current_mouse_pos = None
        self.setCursor(Qt.CrossCursor)
        self.hovered_area = None
        self.trash_icon_rect = QRect()
        self.edit_icon_rect = QRect()
        self.hovering_edit_icon = False

        self.transform_mode = False
        self.transform_handles = {}
        self.transform_hover_handle = None
        self._set_active_transform(None)
        self.transform_handle_size = 14

        # --- Variabel baru untuk deteksi interaktif ---
        self.pending_bubble_polygon = None
        self.pending_bubble_rect = QRect()
        self.pending_trash_icon_rect = QRect()
        self.hovering_pending_trash = False

        self.detected_items = [] # List of dicts {'polygon': QPolygon, 'text': str}
        self.hovered_item_index = -1
        # Hovered handle index for pen tool vertex highlighting
        self.hovered_handle_index = -1
        # Debug flag: when True, draw large red markers for polygon points and print coords
        self._debug_draw_pen_points = False

        self._transform_update_timer = QTimer(self)
        self._transform_update_timer.setSingleShot(True)
        self._transform_update_timer.timeout.connect(self._emit_transform_redraw)
        self._last_transform_canvas_update = 0.0
        self._transform_canvas_update_interval = 1.0 / 60.0
        self._transform_redraw_interval_ms = 75

        self.panning = False
        self.pan_last_mouse_pos = QPoint()

        # --- Variabel untuk Smart Brush Inpainting ---
        self.inpaint_mask = None  # QImage berskala gambar asli (grayscale)
        self.inpaint_brush_size = 25  # diameter dalam piksel gambar asli
        self.painting_mask = False  # status apakah sedang mendrag kuas
        self._last_paint_pos = None  # posisi terakhir saat stroke
        self._brush_stroke_points = []  # jejak koordinat satu tarikan kuas untuk deteksi loop tertutup

    def sizeHint(self):
        return QSize(0, 0)

    def minimumSizeHint(self):
        return QSize(0, 0)

    def restore_active_cursor(self):
        try:
            mode = self.get_selection_mode()
            manual_polygon = "Manual Text (Pen)" in mode
            pen_mode = (mode == "Pen Tool") or manual_polygon
            rect_mode = ("Rect" in mode or "Oval" in mode) and not manual_polygon
            transform_mode = (mode == "Transform (Hand)")
            
            if pen_mode:
                if not getattr(self.main_window, 'pen_cursor', None):
                    self.main_window.pen_cursor = self.main_window.create_pen_cursor()
                self.setCursor(self.main_window.pen_cursor)
            elif transform_mode:
                self.setCursor(Qt.OpenHandCursor)
            elif self._is_inpaint_brush_mode(mode):
                self.setCursor(Qt.CrossCursor)
            else:
                self.setCursor(Qt.CrossCursor if rect_mode else Qt.PointingHandCursor)
        except Exception:
            self.setCursor(Qt.CrossCursor)

    def get_inpaint_mask(self):
        return getattr(self, 'inpaint_mask', None)

    def _invalidate_inpaint_overlay(self):
        self._inpaint_overlay_dirty = True

    def clear_inpaint_mask(self):
        if getattr(self, 'inpaint_mask', None) is not None:
            self.inpaint_mask.fill(0)
        overlay = getattr(self, '_inpaint_overlay_image', None)
        if overlay is not None and not overlay.isNull():
            overlay.fill(Qt.transparent)
            self._inpaint_overlay_dirty = False
        self.update()

    def _get_inpaint_overlay_image(self):
        mask = getattr(self, 'inpaint_mask', None)
        if mask is None or mask.isNull():
            self._inpaint_overlay_image = None
            self._inpaint_overlay_dirty = False
            self._inpaint_overlay_source_id = None
            return None
        cached = getattr(self, '_inpaint_overlay_image', None)
        cache_valid = (
            cached is not None
            and not cached.isNull()
            and cached.size() == mask.size()
            and not getattr(self, '_inpaint_overlay_dirty', False)
            and getattr(self, '_inpaint_overlay_source_id', None) == id(mask)
        )
        if not cache_valid:
            overlay = QImage(mask.size(), QImage.Format_ARGB32_Premultiplied)
            overlay.fill(QColor(56, 189, 248, 160))
            overlay.setAlphaChannel(mask)
            self._inpaint_overlay_image = overlay
            self._inpaint_overlay_dirty = False
            self._inpaint_overlay_source_id = id(mask)
        return self._inpaint_overlay_image

    def _paint_event_image_dirty_rect(self, widget_rect, offset_x, offset_y, scale, img_size):
        if widget_rect is None or widget_rect.isEmpty() or img_size.isEmpty():
            return QRect(0, 0, img_size.width(), img_size.height())
        eff_scale = float(scale) if scale and scale > 0 else 1.0
        left = max(0, int(math.floor((widget_rect.left() - offset_x) / eff_scale)) - 2)
        top = max(0, int(math.floor((widget_rect.top() - offset_y) / eff_scale)) - 2)
        right = min(img_size.width(), int(math.ceil((widget_rect.right() + 1 - offset_x) / eff_scale)) + 2)
        bottom = min(img_size.height(), int(math.ceil((widget_rect.bottom() + 1 - offset_y) / eff_scale)) + 2)
        if right <= left or bottom <= top:
            return QRect()
        return QRect(left, top, right - left, bottom - top)

    def _brush_widget_dirty_rect(self, img_pt1, img_pt2=None):
        """Return widget-space bounding rect around one or two image points + brush radius."""
        pts = [p for p in (img_pt1, img_pt2) if p is not None]
        if not pts:
            return QRect()
        pixmap = self.pixmap()
        scale = getattr(self.main_window, 'zoom_factor', 1.0) or 1.0
        offset_x = 0
        offset_y = 0
        if pixmap and not pixmap.isNull():
            label_size = self.size()
            pixmap_size = pixmap.size()
            offset_x = max(0, (label_size.width() - pixmap_size.width()) // 2)
            offset_y = max(0, (label_size.height() - pixmap_size.height()) // 2)
        radius = float(getattr(self, 'inpaint_brush_size', 25)) / 2.0 + 4.0
        xs = [p.x() for p in pts]
        ys = [p.y() for p in pts]
        wl = int(math.floor((min(xs) - radius) * scale + offset_x)) - 4
        wt = int(math.floor((min(ys) - radius) * scale + offset_y)) - 4
        wr = int(math.ceil((max(xs) + radius) * scale + offset_x)) + 4
        wb = int(math.ceil((max(ys) + radius) * scale + offset_y)) + 4
        return QRect(wl, wt, max(1, wr - wl), max(1, wb - wt)).intersected(self.rect())

    def set_inpaint_brush_size(self, size):
        self.inpaint_brush_size = max(1, int(size))
        self.update()

    def _paint_mask_stroke(self, p1, p2):
        if self.inpaint_mask is None:
            return
        brush_w = float(getattr(self, 'inpaint_brush_size', 25))
        p = QPainter(self.inpaint_mask)
        p.setRenderHint(QPainter.Antialiasing)
        pen = QPen(Qt.white, brush_w,
                   Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        p.setPen(pen)
        p.drawLine(p1, p2)
        p.end()

        overlay = getattr(self, '_inpaint_overlay_image', None)
        if (
            overlay is None
            or overlay.isNull()
            or overlay.size() != self.inpaint_mask.size()
            or getattr(self, '_inpaint_overlay_dirty', False)
            or getattr(self, '_inpaint_overlay_source_id', None) != id(self.inpaint_mask)
        ):
            overlay = self._get_inpaint_overlay_image()
        if overlay is not None and not overlay.isNull():
            op = QPainter(overlay)
            op.setCompositionMode(QPainter.CompositionMode_Source)
            op.setPen(QPen(QColor(56, 189, 248, 160), brush_w,
                           Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            op.drawLine(p1, p2)
            op.end()

    @staticmethod
    def _find_enclosed_mask_holes(binary_mask):
        """Return uint8 0/255 mask of regions completely enclosed inside binary_mask (>0)."""
        if binary_mask is None or binary_mask.size == 0 or not np.any(binary_mask):
            return None
        h, w = binary_mask.shape[:2]
        # Pad 1px of 0 around the canvas so strokes touching image edges don't lock outside background.
        inv = np.full((h + 2, w + 2), 255, dtype=np.uint8)
        inv[1:-1, 1:-1][binary_mask > 0] = 0
        ff_mask = np.zeros((h + 4, w + 4), dtype=np.uint8)
        cv2.floodFill(inv, ff_mask, (0, 0), 0)
        holes = inv[1:-1, 1:-1]
        return holes if np.any(holes) else None

    def _auto_fill_enclosed_inpaint_loops(self):
        """Fill interior pixels when the painted brush mask forms a closed loop."""
        mask_img = getattr(self, 'inpaint_mask', None)
        if mask_img is None or mask_img.isNull():
            return False
        w, h = mask_img.width(), mask_img.height()
        if w < 3 or h < 3:
            return False

        if mask_img.format() != QImage.Format_Grayscale8:
            mask_img = mask_img.convertToFormat(QImage.Format_Grayscale8)
            self.inpaint_mask = mask_img

        bpl = mask_img.bytesPerLine()
        ptr = mask_img.bits()
        ptr.setsize(mask_img.byteCount())
        buf = np.frombuffer(ptr, dtype=np.uint8).reshape((h, bpl))
        mask_view = buf[:, :w]
        binary = (mask_view >= 128).astype(np.uint8) * 255

        holes = self._find_enclosed_mask_holes(binary)

        # If the user nearly closed a substantial loop, softly close tiny start->end gap (<= 0.85 * brush_size)
        pts = list(getattr(self, '_brush_stroke_points', []) or [])
        if holes is None and len(pts) >= 5:
            p_start = pts[0]
            p_end = pts[-1]
            brush_d = float(max(5, getattr(self, 'inpaint_brush_size', 25)))
            end_gap = math.hypot(p_end.x() - p_start.x(), p_end.y() - p_start.y())
            max_span = max(math.hypot(p.x() - p_start.x(), p.y() - p_start.y()) for p in pts)
            if max_span >= max(24.0, brush_d * 1.4) and 0.0 < end_gap <= max(14.0, brush_d * 0.85):
                probe = binary.copy()
                cv2.line(
                    probe,
                    (int(p_end.x()), int(p_end.y())),
                    (int(p_start.x()), int(p_start.y())),
                    255,
                    thickness=max(2, int(round(brush_d))),
                )
                probe_holes = self._find_enclosed_mask_holes(probe)
                if probe_holes is not None and int(np.count_nonzero(probe_holes)) >= max(16, int(brush_d)):
                    self._paint_mask_stroke(p_end, p_start)
                    binary = (mask_view >= 128).astype(np.uint8) * 255
                    holes = self._find_enclosed_mask_holes(binary)

        if holes is None:
            return False

        mask_view[holes > 0] = 255
        return True

    def _set_active_transform(self, transform_data):
        self.active_transform = transform_data
        try:
            self.main_window.set_transform_preview_active(bool(transform_data))
        except Exception:
            pass

    def _is_transform_area_valid(self):
        if not self.main_window:
            return False
        info = getattr(self, 'active_transform', None)
        if not isinstance(info, dict):
            return False
        area = info.get('area')
        if area is None or not getattr(self.main_window, 'original_pixmap', None):
            return False
        if area not in list(getattr(self.main_window, 'typeset_areas', [])):
            return False
        if not getattr(area, 'visible', True):
            return False
        return True

    def _cancel_active_transform(self):
        try:
            self._transform_update_timer.stop()
        except Exception:
            pass
        self._set_active_transform(None)
        self._refresh_transform_handles()
        self._set_transform_hover_handle(None)
        self.restore_active_cursor()
        self.update()

    def _request_transform_redraw(self):
        if not self._transform_update_timer.isActive():
            self._transform_update_timer.start(self._transform_redraw_interval_ms)

    def _request_transform_canvas_update(self):
        now = time.monotonic()
        if now - self._last_transform_canvas_update >= self._transform_canvas_update_interval:
            self._last_transform_canvas_update = now
            self.update()

    def get_selection_mode(self):
        return self.main_window.selection_mode_combo.currentText()

    def _is_inpaint_brush_mode(self, mode=None):
        mode = mode if mode is not None else self.get_selection_mode()
        return mode in ("Inpaint Brush", "Inpaint Brush + OCR Translate")

    def _is_inpaint_ocr_mode(self, mode=None):
        mode = mode if mode is not None else self.get_selection_mode()
        return mode == "Inpaint Brush + OCR Translate"

    def get_polygon_points(self):
        return self.polygon_points
    
    def set_transform_mode(self, enabled):
        if self.transform_mode == enabled:
            return
        self.transform_mode = bool(enabled)
        if not self.transform_mode:
            try:
                self._transform_update_timer.stop()
            except Exception:
                pass
        self._set_active_transform(None)
        self.transform_handles.clear()
        self.transform_hover_handle = None
        if self.transform_mode:
            self._refresh_transform_handles()
        self.update()
    
    def _rotate_point(self, point, angle_deg):
        rad = math.radians(angle_deg)
        cos_a = math.cos(rad)
        sin_a = math.sin(rad)
        return QPointF(point.x() * cos_a - point.y() * sin_a,
                       point.x() * sin_a + point.y() * cos_a)

    def _image_point_to_widget(self, point):
        pixmap = self.pixmap()
        if pixmap is None or pixmap.isNull():
            return QPointF(point)
        scale = getattr(self.main_window, "zoom_factor", 1.0) or 1.0
        label_size = self.size()
        pix_size = pixmap.size()
        offset_x = max(0.0, (label_size.width() - pix_size.width()) / 2.0)
        offset_y = max(0.0, (label_size.height() - pix_size.height()) / 2.0)
        return QPointF(point.x() * scale + offset_x, point.y() * scale + offset_y)

    def _widget_point_to_image(self, pos):
        result = self.main_window.unzoom_coords(pos, as_point=True)
        if isinstance(result, QPoint):
            return QPointF(result)
        if isinstance(result, QPointF):
            return result
        return None

    def _area_polygon(self, area):
        rect = QRectF(area.rect)
        points = [QPointF(rect.topLeft()), QPointF(rect.topRight()), QPointF(rect.bottomRight()), QPointF(rect.bottomLeft())]
        rotation = area.get_rotation() if hasattr(area, 'get_rotation') else float(getattr(area, 'rotation', 0.0))
        if abs(rotation) > 0.01:
            center = rect.center()
            transform = QTransform()
            transform.translate(center.x(), center.y())
            transform.rotate(rotation)
            transform.translate(-center.x(), -center.y())
            points = [transform.map(pt) for pt in points]
        return QPolygonF(points)

    def _area_polygon_widget(self, area):
        return [self._image_point_to_widget(pt) for pt in self._area_polygon(area)]

    def _point_in_area(self, area, image_point):
        if image_point is None:
            return False
        polygon = self._area_polygon(area)
        return polygon.containsPoint(QPointF(image_point), Qt.OddEvenFill)

    def _area_at_widget_pos(self, pos):
        image_point = self._widget_point_to_image(pos)
        if image_point is None:
            return None
        for area in reversed(list(getattr(self.main_window, 'typeset_areas', []))):
            if not getattr(area, 'visible', True):
                continue
            if self._point_in_area(area, image_point):
                return area
        return None

    def _image_dimensions(self):
        pixmap = getattr(self.main_window, 'original_pixmap', None)
        if pixmap is not None and not pixmap.isNull():
            return pixmap.width(), pixmap.height()
        pil_image = getattr(self.main_window, 'current_image_pil', None)
        if pil_image is not None:
            try:
                return pil_image.width, pil_image.height
            except AttributeError:
                try:
                    w, h = pil_image.size
                    return w, h
                except Exception:
                    pass
        return None, None

    def _clamp_rectf_to_image(self, rectf):
        w, h = self._image_dimensions()
        if rectf is None or w is None or h is None or w <= 0 or h <= 0:
            return QRectF(rectf)
        x = max(0.0, min(rectf.x(), float(w - 1)))
        y = max(0.0, min(rectf.y(), float(h - 1)))
        width = rectf.width()
        height = rectf.height()
        width = max(1.0, min(width, float(w) - x))
        height = max(1.0, min(height, float(h) - y))
        return QRectF(x, y, width, height)

    def _update_area_polygon_from_delta(self, area, orig_polygon_points, dx, dy):
        if not orig_polygon_points:
            return
        w, h = self._image_dimensions()
        updated_points = []
        for pt in orig_polygon_points:
            new_x = pt.x() + dx
            new_y = pt.y() + dy
            if w is not None and w > 0:
                new_x = max(0.0, min(new_x, w - 1))
            if h is not None and h > 0:
                new_y = max(0.0, min(new_y, h - 1))
            updated_points.append(QPoint(int(round(new_x)), int(round(new_y))))
        if updated_points:
            area.polygon = QPolygon(updated_points)

    def _update_area_polygon_for_scale(self, area, orig_polygon_points, anchor_point, orig_rect, new_rect):
        if not orig_polygon_points or anchor_point is None:
            return
        w, h = self._image_dimensions()
        orig_width = max(1.0, float(orig_rect.width()))
        orig_height = max(1.0, float(orig_rect.height()))
        new_width = max(1.0, float(new_rect.width()))
        new_height = max(1.0, float(new_rect.height()))
        scale_x = new_width / orig_width
        scale_y = new_height / orig_height
        anchor_x = anchor_point.x()
        anchor_y = anchor_point.y()
        updated_points = []
        for pt in orig_polygon_points:
            vec_x = pt.x() - anchor_x
            vec_y = pt.y() - anchor_y
            new_x = anchor_x + vec_x * scale_x
            new_y = anchor_y + vec_y * scale_y
            if w is not None and w > 0:
                new_x = max(0.0, min(new_x, w - 1))
            if h is not None and h > 0:
                new_y = max(0.0, min(new_y, h - 1))
            updated_points.append(QPoint(int(round(new_x)), int(round(new_y))))
        if updated_points:
            area.polygon = QPolygon(updated_points)

    def _build_local_transforms(self, area):
        rotation = area.get_rotation() if hasattr(area, 'get_rotation') else float(getattr(area, 'rotation', 0.0))
        center = QPointF(QRectF(area.rect).center())
        from_local = QTransform()
        from_local.translate(center.x(), center.y())
        from_local.rotate(rotation)
        to_local, invertible = from_local.inverted()
        if not invertible:
            to_local = QTransform()
            to_local.rotate(-rotation)
            to_local.translate(-center.x(), -center.y())
        return to_local, from_local, center, rotation

    def _ensure_transform_undo_snapshot(self, info, label="Transform Area"):
        if not isinstance(info, dict) or info.get('undo_pushed'):
            return
        info['undo_pushed'] = True
        if self.main_window and hasattr(self.main_window, '_push_undo_snapshot'):
            try:
                self.main_window._push_undo_snapshot(label)
            except Exception:
                pass

    def _refresh_transform_handles(self):
        self.transform_handles.clear()
        if not self.transform_mode:
            return
        area = getattr(self.main_window, 'selected_typeset_area', None)
        if not area or area not in list(getattr(self.main_window, 'typeset_areas', [])) or not getattr(area, 'visible', True):
            return
        polygon = self._area_polygon_widget(area)
        if len(polygon) < 4:
            return
        handle_size = float(self.transform_handle_size)
        half = handle_size / 2.0
        for key, point in zip(('nw', 'ne', 'se', 'sw'), polygon):
            self.transform_handles[key] = QRectF(point.x() - half, point.y() - half, handle_size, handle_size)
        center_widget = self._image_point_to_widget(QPointF(area.rect.center()))
        top_center = QPointF((polygon[0].x() + polygon[1].x()) / 2.0, (polygon[0].y() + polygon[1].y()) / 2.0)
        direction = QPointF(top_center.x() - center_widget.x(), top_center.y() - center_widget.y())
        length = math.hypot(direction.x(), direction.y())
        if length < 1e-3:
            direction = QPointF(0.0, -1.0)
        else:
            direction = QPointF(direction.x() / length, direction.y() / length)
        rotation_offset = max(30.0, handle_size * 2.0)
        rotation_center = QPointF(top_center.x() + direction.x() * rotation_offset,
                                  top_center.y() + direction.y() * rotation_offset)
        self.transform_handles['rotate'] = QRectF(rotation_center.x() - half, rotation_center.y() - half, handle_size, handle_size)
        self.transform_handles['_points_widget'] = polygon
        self.transform_handles['_rotation_line'] = (top_center, rotation_center)
        self.transform_handles['_center_widget'] = center_widget

    def _emit_transform_redraw(self):
        if not self.main_window:
            return
        if self.active_transform and not self._is_transform_area_valid():
            self._cancel_active_transform()
            return
        try:
            self.main_window.schedule_typeset_redraw(self._transform_redraw_interval_ms)
        except Exception:
            traceback.print_exc()

    def _set_transform_hover_handle(self, handle):
        if self.transform_hover_handle == handle:
            return
        self.transform_hover_handle = handle
        if not self.transform_mode or self.active_transform:
            return
        if handle == 'rotate':
            self.setCursor(Qt.SizeAllCursor)
        elif handle in ('nw', 'se'):
            self.setCursor(Qt.SizeFDiagCursor)
        elif handle in ('ne', 'sw'):
            self.setCursor(Qt.SizeBDiagCursor)
        else:
            self.setCursor(Qt.OpenHandCursor)

    def _handle_transform_mouse_press(self, event):
        if not self.transform_mode or self.main_window.is_in_confirmation_mode:
            return False
        if event.button() not in (Qt.LeftButton, Qt.RightButton):
            return False
        self._refresh_transform_handles()
        selected_area = getattr(self.main_window, 'selected_typeset_area', None)
        area_at = self._area_at_widget_pos(event.pos())
        if area_at and area_at is not selected_area:
            self.main_window.set_selected_area(area_at)
            selected_area = area_at
            self._refresh_transform_handles()
        if event.button() == Qt.RightButton:
            return selected_area is not None
        if not selected_area:
            self._set_active_transform(None)
            self.update()
            return False
        image_point = self._widget_point_to_image(event.pos())
        if image_point is None:
            return False
        self._last_transform_canvas_update = 0.0
        handle = None
        for key, rect in self.transform_handles.items():
            if key.startswith('_'):
                continue
            try:
                if rect and hasattr(rect, 'contains') and rect.contains(QPointF(event.pos())):
                    handle = key
                    break
            except Exception:
                # Defensive: ignore malformed transform handle entries
                continue
        if selected_area and getattr(selected_area, 'locked', False):
            # Locked areas can be selected, but cannot be transformed/dragged!
            if handle in ('rotate', 'nw', 'ne', 'se', 'sw') or self._point_in_area(selected_area, image_point):
                return True
        if handle == 'rotate':
            center = QPointF(selected_area.rect.center())
            vector = QPointF(image_point.x() - center.x(), image_point.y() - center.y())
            if math.hypot(vector.x(), vector.y()) < 1e-3:
                return False
            base_rotation = selected_area.get_rotation() if hasattr(selected_area, 'get_rotation') else float(getattr(selected_area, 'rotation', 0.0))
            start_angle = math.degrees(math.atan2(vector.y(), vector.x()))
            transform = {
                'type': 'rotate',
                'area': selected_area,
                'center': center,
                'base_rotation': base_rotation,
                'start_angle': start_angle,
                'orig_polygon': [QPointF(pt) for pt in selected_area.polygon] if getattr(selected_area, 'polygon', None) else None,
                'undo_pushed': False,
            }
            self._set_active_transform(transform)
            self.transform_hover_handle = None
            self.setCursor(Qt.ClosedHandCursor)
            event.accept()
            return True
        elif handle in ('nw', 'ne', 'se', 'sw'):
            orig_rect = QRectF(selected_area.rect)
            to_local, from_local, _center, rotation = self._build_local_transforms(selected_area)
            hw = orig_rect.width() / 2.0
            hh = orig_rect.height() / 2.0
            local_corner_map = {
                'nw': (QPointF(hw, hh), QPointF(-hw, -hh)),
                'ne': (QPointF(-hw, hh), QPointF(hw, -hh)),
                'se': (QPointF(-hw, -hh), QPointF(hw, hh)),
                'sw': (QPointF(hw, -hh), QPointF(-hw, hh)),
            }
            anchor_local_corner, moving_local_corner = local_corner_map[handle]
            anchor_point = from_local.map(anchor_local_corner)
            grab_offset_local = moving_local_corner - to_local.map(QPointF(image_point))
            x_dir = -1 if handle in ('nw', 'sw') else 1
            y_dir = -1 if handle in ('nw', 'ne') else 1
            transform = {
                'type': 'scale',
                'area': selected_area,
                'handle': handle,
                'orig_rect': orig_rect,
                'anchor_point': anchor_point,
                'grab_offset_local': grab_offset_local,
                'to_local': to_local,
                'from_local': from_local,
                'rotation': rotation,
                'x_dir': x_dir,
                'y_dir': y_dir,
                'min_size': 12.0,
                'orig_polygon': [QPointF(pt) for pt in selected_area.polygon] if getattr(selected_area, 'polygon', None) else None,
                'undo_pushed': False,
            }
            self._set_active_transform(transform)
            self.transform_hover_handle = None
            self.setCursor(Qt.SizeFDiagCursor if handle in ('nw', 'se') else Qt.SizeBDiagCursor)
            event.accept()
            return True
        elif self._point_in_area(selected_area, image_point):
            transform = {
                'type': 'move',
                'area': selected_area,
                'start_mouse': QPointF(image_point),
                'orig_rect': QRectF(selected_area.rect),
                'orig_polygon': [QPointF(pt) for pt in selected_area.polygon] if getattr(selected_area, 'polygon', None) else None,
                'undo_pushed': False,
            }
            self._set_active_transform(transform)
            self.transform_hover_handle = None
            self.setCursor(Qt.ClosedHandCursor)
            event.accept()
            return True
        else:
            self.main_window.clear_selected_area()
            self._set_active_transform(None)
            self.update()
            return False

    def _handle_transform_mouse_move(self, event):
        if not self.transform_mode:
            return False
        self.current_mouse_pos = event.pos()
        if self.active_transform:
            if not self._is_transform_area_valid():
                self._cancel_active_transform()
                return True
            try:
                image_point = self._widget_point_to_image(event.pos())
                transform_type = self.active_transform.get('type') if isinstance(self.active_transform, dict) else None
                if transform_type == 'move':
                    self._update_transform_move(image_point)
                elif transform_type == 'rotate':
                    self._update_transform_rotate(image_point)
                elif transform_type == 'scale':
                    self._update_transform_scale(image_point)
            except Exception as exc:
                # Defensive: if something unexpected happens during transform, cancel active transform to avoid crash
                try:
                    print(f"Warning: transform move error: {exc}")
                except Exception:
                    pass
                self._cancel_active_transform()
                return True
            self._refresh_transform_handles()
            self._request_transform_canvas_update()
            event.accept()
            return True
        self._refresh_transform_handles()
        handle = None
        for key, rect in self.transform_handles.items():
            if key.startswith('_'):
                continue
            if rect.contains(QPointF(event.pos())):
                handle = key
                break
        self._set_transform_hover_handle(handle)
        self.hovered_area = self._area_at_widget_pos(event.pos())
        self.update()
        return True

    def _handle_transform_mouse_release(self, event):
        if not self.transform_mode or not self.active_transform:
            return False
        if event.button() != Qt.LeftButton:
            return False
        try:
            self._transform_update_timer.stop()
        except Exception:
            pass
        self._set_active_transform(None)
        self._refresh_transform_handles()
        self._set_transform_hover_handle(None)
        self.setCursor(Qt.OpenHandCursor)
        if hasattr(self.main_window, 'redraw_all_typeset_areas'):
            self.main_window.redraw_all_typeset_areas()
        self.update()
        event.accept()
        return True

    def _update_transform_move(self, image_point):
        try:
            if image_point is None:
                return
            info = self.active_transform
            # Validate transform info
            if not info or not isinstance(info, dict):
                return
            if any(k not in info for k in ('area', 'orig_rect', 'start_mouse')):
                return

            area = info.get('area')
            start_rect = QRectF(info.get('orig_rect'))
            start_mouse = info.get('start_mouse')
            if start_mouse is None:
                return

            # Compute deltas and translate
            delta_x = image_point.x() - start_mouse.x()
            delta_y = image_point.y() - start_mouse.y()
            start_rect.translate(delta_x, delta_y)

            # Ensure area object is valid and has rect attribute
            if area is None:
                return
            clamped_rectf = self._clamp_rectf_to_image(start_rect)
            new_rect = QRect(
                int(round(clamped_rectf.x())),
                int(round(clamped_rectf.y())),
                max(1, int(round(clamped_rectf.width()))),
                max(1, int(round(clamped_rectf.height())))
            )

            orig_rect = QRectF(info.get('orig_rect'))
            dx = new_rect.x() - int(round(orig_rect.x()))
            dy = new_rect.y() - int(round(orig_rect.y()))

            try:
                self._ensure_transform_undo_snapshot(info, "Move Area")
                area.rect = new_rect
            except Exception:
                return

            if info.get('orig_polygon'):
                try:
                    self._update_area_polygon_from_delta(area, info['orig_polygon'], dx, dy)
                except Exception:
                    area.polygon = QPolygon([new_rect.topLeft(), new_rect.topRight(), new_rect.bottomRight(), new_rect.bottomLeft()])
        except Exception as exc:
            try:
                print(f"Warning: _update_transform_move failed: {exc}")
            except Exception:
                pass
            return
        if hasattr(self.main_window, 'redo_stack'):
            try:
                self.main_window.redo_stack.clear()
            except Exception:
                pass
        self._request_transform_redraw()

    def _update_transform_rotate(self, image_point):
        try:
            if image_point is None:
                return
            info = self.active_transform
            if not info or 'area' not in info or 'center' not in info or 'base_rotation' not in info or 'start_angle' not in info:
                return
            area = info.get('area')
            center = info.get('center')
            base_rotation = info.get('base_rotation')
            start_angle = info.get('start_angle')
            vector = QPointF(image_point.x() - center.x(), image_point.y() - center.y())
            if math.hypot(vector.x(), vector.y()) < 1e-3:
                return
            current_angle = math.degrees(math.atan2(vector.y(), vector.x()))
            new_rotation = (base_rotation + (current_angle - start_angle)) % 360.0
            self._ensure_transform_undo_snapshot(info, "Rotate Area")
            if hasattr(area, 'set_rotation'):
                area.set_rotation(new_rotation)
            else:
                try:
                    area.rotation = float(new_rotation)
                except Exception:
                    pass
            if hasattr(self.main_window, 'redo_stack'):
                try:
                    self.main_window.redo_stack.clear()
                except Exception:
                    pass
            self._request_transform_redraw()
        except Exception as exc:
            try:
                print(f"Warning: _update_transform_rotate failed: {exc}")
            except Exception:
                pass
            return

    def _update_transform_scale(self, image_point):
        try:
            if image_point is None:
                return
            info = self.active_transform
            if not info:
                return
            # Required fields
            required = ('area', 'to_local', 'from_local', 'anchor_point', 'x_dir', 'y_dir')
            if any(k not in info for k in required):
                return
            area = info['area']
            to_local = info['to_local']
            from_local = info['from_local']
            anchor_local = to_local.map(info['anchor_point'])
            grab_offset = info.get('grab_offset_local', QPointF(0.0, 0.0))
            current_local = to_local.map(QPointF(image_point)) + grab_offset
            min_size = float(info.get('min_size', 12.0))
            x_dir = info['x_dir']
            y_dir = info['y_dir']
            raw_width = (anchor_local.x() - current_local.x()) if x_dir == -1 else (current_local.x() - anchor_local.x())
            raw_height = (anchor_local.y() - current_local.y()) if y_dir == -1 else (current_local.y() - anchor_local.y())
            width = max(min_size, raw_width)
            height = max(min_size, raw_height)
            new_center_local = QPointF(anchor_local.x() + x_dir * width / 2.0,
                                       anchor_local.y() + y_dir * height / 2.0)
            new_center_global = from_local.map(new_center_local)
            new_rectf = QRectF(new_center_global.x() - width / 2.0,
                               new_center_global.y() - height / 2.0,
                               width,
                               height)
            clamped_rectf = self._clamp_rectf_to_image(new_rectf)
            new_rect = QRect(
                int(round(clamped_rectf.x())),
                int(round(clamped_rectf.y())),
                max(1, int(round(clamped_rectf.width()))),
                max(1, int(round(clamped_rectf.height())))
            )
            try:
                self._ensure_transform_undo_snapshot(info, "Resize Area")
                area.rect = new_rect
            except Exception:
                return

            orig_rect = QRectF(info.get('orig_rect', QRectF(area.rect)))
            orig_polygon = info.get('orig_polygon')
            anchor_point = info.get('anchor_point')
            if orig_polygon and anchor_point is not None:
                try:
                    self._update_area_polygon_for_scale(
                        area,
                        orig_polygon,
                        anchor_point,
                        orig_rect,
                        clamped_rectf
                    )
                except Exception:
                    area.polygon = QPolygon([new_rect.topLeft(), new_rect.topRight(), new_rect.bottomRight(), new_rect.bottomLeft()])

            if hasattr(self.main_window, 'redo_stack'):
                try:
                    self.main_window.redo_stack.clear()
                except Exception:
                    pass
            self._request_transform_redraw()
        except Exception as exc:
            try:
                print(f"Warning: _update_transform_scale failed: {exc}")
            except Exception:
                pass
            return

    def set_pending_item(self, polygon):
        """Menetapkan item yang terdeteksi untuk konfirmasi pengguna."""
        self.clear_selection()
        if polygon and not polygon.isEmpty():
            self.pending_bubble_polygon = polygon
            self.pending_bubble_rect = polygon.boundingRect()
        else:
            self.pending_bubble_polygon = None
            self.pending_bubble_rect = QRect()
        self.update()

    def cancel_pending_item(self):
        """Membatalkan item yang menunggu konfirmasi."""
        self.pending_bubble_polygon = None
        self.pending_bubble_rect = QRect()
        self.main_window.statusBar().showMessage("Deteksi dibatalkan.", 2000)
        self.update()

    def set_detected_items(self, items):
        self.detected_items = items
        self.hovered_item_index = -1
        self.update()

    def clear_detected_items(self):
        self.detected_items = []
        self.update()

    def wheelEvent(self, event):
        if event.modifiers() == Qt.ControlModifier:
            if event.angleDelta().y() > 0:
                self.main_window.zoom_in()
            else:
                self.main_window.zoom_out()
            event.accept()
        else:
            super().wheelEvent(event)

    def mouseDoubleClickEvent(self, event):
        if not self.main_window or not getattr(self.main_window, 'original_pixmap', None): return
        try:
            if getattr(self.main_window, 'dispatch_mouse_shortcut', None):
                if self.main_window.dispatch_mouse_shortcut('double', event.button()):
                    return
        except Exception:
            pass
        if self.main_window.is_in_confirmation_mode: return
        unzoomed_pos = self.main_window.unzoom_coords(event.pos(), as_point=True)
        if unzoomed_pos:
            posf = QPointF(unzoomed_pos) if isinstance(unzoomed_pos, QPoint) else unzoomed_pos
            for area in reversed(list(self.main_window.typeset_areas)):
                if self._point_in_area(area, posf):
                    self.areaDoubleClicked.emit(area)
                    return

    def mousePressEvent(self, event):
        if not self.main_window or not getattr(self.main_window, 'original_pixmap', None): return
        self.setFocus()

        # 1. Ctrl + Middle Click -> Save typeset image
        if event.button() == Qt.MiddleButton and event.modifiers() == Qt.ControlModifier:
            self.main_window.save_image()
            event.accept()
            return

        # 2. Middle Mouse (no Ctrl) -> Panning activation
        if event.button() == Qt.MiddleButton:
            if self.pending_bubble_polygon:
                self.cancel_pending_item()
                event.accept()
                return
            self.panning = True
            self.pan_last_mouse_pos = event.globalPos()
            self.setCursor(Qt.ClosedHandCursor)
            event.accept()
            return

        # Allow app-level mouse shortcuts to intercept the event
        try:
            if getattr(self.main_window, 'dispatch_mouse_shortcut', None):
                if self.main_window.dispatch_mouse_shortcut('press', event.button()):
                    return
        except Exception:
            pass
        
        # --- Logika baru untuk menangani item yang menunggu konfirmasi ---
        if self.pending_bubble_polygon:
            unzoomed_pos = self.main_window.unzoom_coords(event.pos(), as_point=True)
            if self.pending_trash_icon_rect.contains(event.pos()):
                self.cancel_pending_item()
                return

            if unzoomed_pos and self.pending_bubble_polygon.containsPoint(unzoomed_pos, Qt.OddEvenFill):
                if event.button() == Qt.RightButton:
                    self.main_window.confirm_pending_item(self.pending_bubble_polygon)
                    self.pending_bubble_polygon = None # Hapus setelah dikonfirmasi
                    self.update()
                    return
                if event.button() == Qt.MiddleButton:
                    self.cancel_pending_item()
                    return

        if self.main_window.is_in_confirmation_mode:
            if event.button() == Qt.LeftButton and self.hovered_item_index != -1:
                self.main_window.remove_detected_item(self.hovered_item_index)
                self.hovered_item_index = -1
                return

        # Determine selection mode early so pen/manual modes aren't blocked by hovered area logic
        mode = self.get_selection_mode()
        if "Click-to-Translate" in mode:
            if event.button() == Qt.LeftButton:
                unzoomed_pos = self._widget_point_to_image(event.pos())
                if unzoomed_pos:
                    self.main_window.trigger_click_to_translate(unzoomed_pos.toPoint())
                return

        if self._is_inpaint_brush_mode(mode):
            if getattr(self.main_window, 'original_pixmap', None) is None:
                return
            if event.button() == Qt.LeftButton:
                img_pt = self._widget_point_to_image(event.pos())
                if img_pt:
                    if self.inpaint_mask is None or self.inpaint_mask.size() != self.main_window.original_pixmap.size():
                        self.inpaint_mask = QImage(self.main_window.original_pixmap.size(), QImage.Format_Grayscale8)
                        self.inpaint_mask.fill(0)
                    self.painting_mask = True
                    pt_start = img_pt.toPoint()
                    self._last_paint_pos = pt_start
                    self._brush_stroke_points = [pt_start]
                    self._paint_mask_stroke(self._last_paint_pos, self._last_paint_pos)
                    self.update()
                return
            elif event.button() == Qt.RightButton:
                if getattr(self, 'inpaint_mask', None) is not None:
                    self.main_window.apply_inpaint_brush_selection(run_ocr_translate=self._is_inpaint_ocr_mode(mode))
                return

        manual_rect = "Manual Text (Rect)" in mode
        manual_polygon = "Manual Text (Pen)" in mode
        pen_mode = (mode == "Pen Tool")
        transform_mode = (mode == "Transform (Hand)")

        if transform_mode and not self.main_window.is_in_confirmation_mode:
            if self._handle_transform_mouse_press(event):
                return

        # If hovering over an existing area, allow area-level actions unless we're in pen/manual-pen mode
        if self.hovered_area and not (pen_mode or manual_polygon or transform_mode or self._is_inpaint_brush_mode(mode)):
            if self.trash_icon_rect.contains(event.pos()):
                if self.main_window.is_in_confirmation_mode: return
                if getattr(self.hovered_area, 'locked', False): return # Block delete for locked layers!
                self.main_window.delete_typeset_area(self.hovered_area)
                self.hovered_area = None
                self.update()
                return
            if self.edit_icon_rect.contains(event.pos()):
                if self.main_window.is_in_confirmation_mode: return
                self.hovering_edit_icon = False
                self.main_window.start_inline_edit(self.hovered_area)
                self.hovered_area = None
                self.update()
                return
            # Right-click on an area shows context menu for area-level actions
            mode = self.get_selection_mode()
            manual_polygon = "Manual Text (Pen)" in mode
            pen_mode = (mode == "Pen Tool")
            
            if event.button() == Qt.RightButton and not (pen_mode or manual_polygon):
                try:
                    from PyQt5.QtWidgets import QMenu
                    menu = QMenu(self)
                    
                    # Copy Action
                    copy_action = menu.addAction("Copy Typeset")
                    menu.addSeparator()
                    
                    revert_action = menu.addAction("Revert to Global Defaults")
                    
                    action = menu.exec_(self.mapToGlobal(event.pos()))
                    
                    if action == copy_action:
                        self.main_window.set_selected_area(self.hovered_area)
                        self.main_window.copy_selected_typeset_area()
                        return

                    if action == revert_action:
                        notes = self.hovered_area.review_notes if isinstance(getattr(self.hovered_area, 'review_notes', {}), dict) else {}
                        for legacy in ('manual_inpaint', 'manual'):
                            if legacy in notes:
                                notes.pop(legacy, None)
                        self.hovered_area.review_notes = notes
                        if hasattr(self.hovered_area, 'clear_override'):
                            self.hovered_area.clear_override('use_inpaint')
                            self.hovered_area.clear_override('use_background_box')
                            self.hovered_area.clear_override('constrain_text')
                            self.hovered_area.clear_override('use_auto_text_color')
                        try:
                            self.main_window.redraw_all_typeset_areas()
                        except Exception:
                            pass
                        if self.main_window.selected_typeset_area is self.hovered_area:
                            self.main_window._sync_cleanup_controls_from_selection()
                        self.main_window.statusBar().showMessage("Area reverted to global defaults.", 2500)
                        self.update()
                        return
                except Exception:
                    pass

        # Right click on empty space -> Paste option
        mode = self.get_selection_mode()
        manual_polygon = "Manual Text (Pen)" in mode
        pen_mode = (mode == "Pen Tool")

        if event.button() == Qt.RightButton and not self.hovered_area and not self.main_window.is_in_confirmation_mode and not self.pending_bubble_polygon and not (pen_mode or manual_polygon):
            try:
                clipboard = QApplication.clipboard()
                text = clipboard.text()
                if text and ('"type": "manga_ocr_typeset"' in text):
                    from PyQt5.QtWidgets import QMenu
                    menu = QMenu(self)
                    paste_action = menu.addAction("Paste Typeset")
                    action = menu.exec_(self.mapToGlobal(event.pos()))
                    if action == paste_action:
                        self.main_window.paste_typeset_area()
                        return
            except Exception:
                pass

        if event.button() == Qt.LeftButton:
            # If in pen/manual-pen mode, do not let hovered_area clicks block pen selection
            if (
                self.hovered_area
                and not self.trash_icon_rect.contains(event.pos())
                and not self.edit_icon_rect.contains(event.pos())
                and not (pen_mode or manual_polygon)
            ):
                if not self.main_window.is_in_confirmation_mode:
                    self.main_window.set_selected_area(self.hovered_area)
                self.update()
                return
            if not self.main_window.is_in_confirmation_mode and not self.hovered_area:
                self.main_window.clear_selected_area()

        if event.button() == Qt.LeftButton:
            mode = self.get_selection_mode()
            manual_rect = "Manual Text (Rect)" in mode
            manual_polygon = "Manual Text (Pen)" in mode
            if ("Bubble Finder" in mode or "Direct OCR" in mode or manual_rect) and not manual_polygon:
                self.clear_selection()
                self.selection_start = event.pos()
                self.selection_end = event.pos()
                self.dragging = True
            elif mode == "Pen Tool" or manual_polygon:
                if not self.polygon_points:
                    self.clear_selection()
                self.polygon_points.append(event.pos())
                # If debug flag enabled, log the added point (widget coords)
                if getattr(self, '_debug_draw_pen_points', False):
                    try:
                        print(f"[DEBUG] Added polygon point: {event.pos().x()},{event.pos().y()}")
                    except Exception:
                        pass
                self.main_window.update_pen_tool_buttons_visibility(True)
            self.update()

    def keyPressEvent(self, event):
        if self._is_inpaint_brush_mode() and event.text() in ("[", "]"):
            delta = -5 if event.text() == "[" else 5
            self.main_window.adjust_inpaint_brush_size(delta)
            event.accept()
            return
        super().keyPressEvent(event)

    def mouseMoveEvent(self, event):
        self.current_mouse_pos = event.pos()
        
        # Intercept panning action if active
        if getattr(self, 'panning', False):
            delta = event.globalPos() - self.pan_last_mouse_pos
            self.pan_last_mouse_pos = event.globalPos()
            scroll_area = getattr(self.main_window, 'image_scroll', None)
            if scroll_area:
                h_bar = scroll_area.horizontalScrollBar()
                v_bar = scroll_area.verticalScrollBar()
                h_bar.setValue(h_bar.value() - delta.x())
                v_bar.setValue(v_bar.value() - delta.y())
            event.accept()
            return

        mode = self.get_selection_mode()
        transform_mode = False

        # Cek hover di atas ikon tong sampah untuk item yang menunggu
        if self.pending_bubble_polygon:
            new_hover_state = self.pending_trash_icon_rect.contains(self.current_mouse_pos)
            if self.hovering_pending_trash != new_hover_state:
                self.hovering_pending_trash = new_hover_state
                self.update() # Perbarui untuk mengubah warna ikon

        if self.main_window.is_in_confirmation_mode:
            unzoomed_pos = self.main_window.unzoom_coords(self.current_mouse_pos, as_point=True)
            new_hover_index = -1
            if unzoomed_pos:
                # Iterasi terbalik agar item di atas terdeteksi dulu
                for i in range(len(self.detected_items) - 1, -1, -1):
                    item = self.detected_items[i]
                    if item['polygon'].containsPoint(unzoomed_pos, Qt.OddEvenFill):
                        new_hover_index = i
                        break
            if self.hovered_item_index != new_hover_index:
                self.hovered_item_index = new_hover_index
                self.update()
        else:
            transform_mode = (mode == "Transform (Hand)")
            if transform_mode and self._handle_transform_mouse_move(event):
                return
            manual_polygon = "Manual Text (Pen)" in mode
            pen_mode = (mode == "Pen Tool")

            if pen_mode or manual_polygon or self._is_inpaint_brush_mode(mode):
                # In pen/brush drawing modes we avoid changing hovered_area to prevent interference
                new_hover_area = self.hovered_area
            else:
                unzoomed_pos = self.main_window.unzoom_coords(self.current_mouse_pos, as_point=True)
                new_hover_area = None
                if unzoomed_pos:
                    posf = QPointF(unzoomed_pos) if isinstance(unzoomed_pos, QPoint) else unzoomed_pos
                    for area in reversed(list(self.main_window.typeset_areas)):
                        if not getattr(area, 'visible', True):
                            continue
                        if self._point_in_area(area, posf):
                            new_hover_area = area
                            break

            if self.hovered_area != new_hover_area:
                self.hovered_area = new_hover_area
                self.update()

        edit_hover_state = (
            bool(self.hovered_area)
            and not self.main_window.is_in_confirmation_mode
            and not transform_mode
            and not self.edit_icon_rect.isNull()
            and self.edit_icon_rect.contains(event.pos())
        )
        if edit_hover_state != self.hovering_edit_icon:
            self.hovering_edit_icon = edit_hover_state
            self.update()

        manual_rect = "Manual Text (Rect)" in mode
        manual_polygon = "Manual Text (Pen)" in mode
        if ("Bubble Finder" in mode or "Direct OCR" in mode or manual_rect) and not manual_polygon:
            if self.dragging:
                self.selection_end = self.current_mouse_pos
                self.update()
        elif mode == "Pen Tool" or manual_polygon:
            if self.polygon_points:
                # detect nearby handles for hover feedback
                self.hovered_handle_index = -1
                if self.current_mouse_pos:
                    for i, p in enumerate(self.polygon_points):
                        if QPointF(p).toPoint().manhattanLength() is not None:
                            dist = (p - self.current_mouse_pos).manhattanLength()
                            if dist <= 10:
                                self.hovered_handle_index = i
                                break
                self.update()
        elif self._is_inpaint_brush_mode(mode):
            img_pt = self._widget_point_to_image(event.pos())
            prev_cursor = getattr(self, '_prev_brush_cursor_pos', None)
            stroke_rect = QRect()
            if getattr(self, 'painting_mask', False):
                if img_pt and self._last_paint_pos:
                    curr_pos = img_pt.toPoint()
                    self._paint_mask_stroke(self._last_paint_pos, curr_pos)
                    stroke_rect = self._brush_widget_dirty_rect(self._last_paint_pos, curr_pos)
                    self._last_paint_pos = curr_pos
                    if not hasattr(self, '_brush_stroke_points'):
                        self._brush_stroke_points = []
                    self._brush_stroke_points.append(curr_pos)
            cursor_rect = self._brush_widget_dirty_rect(img_pt, prev_cursor)
            self._prev_brush_cursor_pos = img_pt
            dirty = stroke_rect.united(cursor_rect)
            if not dirty.isEmpty():
                self.update(dirty)
            else:
                self.update()
    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MiddleButton and getattr(self, 'panning', False):
            self.panning = False
            self.restore_active_cursor()
            event.accept()
            return

        mode = self.get_selection_mode()
        # Allow app-level mouse shortcuts to intercept release events
        try:
            if getattr(self.main_window, 'dispatch_mouse_shortcut', None):
                if self.main_window.dispatch_mouse_shortcut('release', event.button()):
                    return
        except Exception:
            pass
        manual_polygon = "Manual Text (Pen)" in mode
        manual_rect = "Manual Text (Rect)" in mode

        if mode == "Transform (Hand)" and self._handle_transform_mouse_release(event):
            return

        if event.button() == Qt.RightButton and (mode == "Pen Tool" or manual_polygon):
            if len(self.polygon_points) >= 3:
                self.main_window.confirm_pen_selection()
            else:
                self.main_window.cancel_pen_selection()
            return

        if event.button() == Qt.LeftButton:
            if getattr(self, 'painting_mask', False):
                if self._auto_fill_enclosed_inpaint_loops():
                    self._invalidate_inpaint_overlay()
                self.painting_mask = False
                self._last_paint_pos = None
                self._brush_stroke_points = []
                self.update()
                return

            if ("Bubble Finder" in mode or "Direct OCR" in mode or manual_rect) and not manual_polygon:
                if self.dragging:
                    self.dragging = False
                    self.selection_rect = QRect(self.selection_start, self.selection_end).normalized()
                    
                    if self.selection_rect.width() > 10 and self.selection_rect.height() > 10:
                        unzoomed_rect = self.main_window.unzoom_coords(self.selection_rect)
                        if unzoomed_rect:
                            if "Bubble Finder" in mode:
                                self.main_window.find_bubble_in_rect(unzoomed_rect)
                            elif mode == "Direct OCR (Rect)":
                                self.main_window.process_rect_area(self.selection_rect)
                            elif mode == "Direct OCR (Oval)":
                                path = QPainterPath()
                                path.addEllipse(QRectF(self.selection_rect))
                                polygon = path.toFillPolygon().toPolygon()
                                self.main_window.process_polygon_area(list(polygon))
                            elif manual_rect:
                                self.main_window.process_rect_area(self.selection_rect)
                        else:
                            self.clear_selection()
                    
                    if "Bubble Finder" not in mode:
                        self.clear_selection()

                    self.update()
    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.main_window or not getattr(self.main_window, 'original_pixmap', None): return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        # Draw detected panels if checkbox is checked
        if (
            getattr(self.main_window, 'show_panels_checkbox', None) is not None
            and self.main_window.show_panels_checkbox.isChecked()
            and getattr(self.main_window, 'detected_panels', None)
        ):
            painter.save()
            scale = self.main_window.zoom_factor
            pixmap = self.pixmap()
            if pixmap and not pixmap.isNull():
                label_size = self.size()
                pixmap_size = pixmap.size()
                offset_x = max(0, (label_size.width() - pixmap_size.width()) // 2)
                offset_y = max(0, (label_size.height() - pixmap_size.height()) // 2)
                painter.translate(offset_x, offset_y)
                painter.scale(scale, scale)

            panel_pen = QPen(QColor(147, 51, 234, 200), 2 / scale, Qt.DashLine) # Purple dash line
            painter.setPen(panel_pen)
            painter.setBrush(QColor(147, 51, 234, 30)) # Translucent purple
            for panel_rect in self.main_window.detected_panels:
                painter.drawRect(panel_rect)
            painter.restore()

        if self.main_window.is_in_confirmation_mode and self.detected_items:
            painter.save()
            scale = self.main_window.zoom_factor
            pixmap = self.pixmap()
            if pixmap and not pixmap.isNull():
                label_size = self.size()
                pixmap_size = pixmap.size()
                offset_x = max(0, (label_size.width() - pixmap_size.width()) // 2)
                offset_y = max(0, (label_size.height() - pixmap_size.height()) // 2)
                painter.translate(offset_x, offset_y)
                painter.scale(scale, scale)

            for i, item in enumerate(self.detected_items):
                path = QPainterPath()
                path.addPolygon(QPolygonF(item['polygon']))

                if i == self.hovered_item_index:
                    painter.fillPath(path, QColor(255, 80, 80, 150))
                    painter.setPen(QPen(QColor(255, 100, 100), 3 / scale))
                else:
                    # Biru untuk bubble, Hijau untuk teks
                    fill_color = QColor(0, 120, 215, 100) if item['text'] is None else QColor(0, 180, 100, 100)
                    pen_color = QColor(90, 180, 255) if item['text'] is None else QColor(90, 220, 150)
                    painter.fillPath(path, fill_color)
                    painter.setPen(QPen(pen_color, 2 / scale))

                painter.drawPath(path)
            painter.restore()

        mode = self.get_selection_mode()
        if "Bubble Finder" in mode or "Direct OCR" in mode:
            if self.dragging:
                rect = QRect(self.selection_start, self.selection_end).normalized()
                # Glow effect: draw a soft semi-transparent larger rect behind
                glow_pen = QPen(QColor(30, 150, 240, 40), 10)
                glow_pen.setStyle(Qt.SolidLine)
                painter.setPen(glow_pen)
                if "Oval" in mode:
                    painter.drawEllipse(rect.adjusted(-4, -4, 4, 4))
                else:
                    painter.drawRoundedRect(rect.adjusted(-4, -4, 4, 4), 6, 6)

                # Main outline dashed
                outline_pen = QPen(QColor(0, 140, 255), 2, Qt.DashLine)
                painter.setPen(outline_pen)
                painter.setBrush(QColor(0, 140, 255, 55))
                if "Oval" in mode:
                    painter.drawEllipse(rect)
                else:
                    painter.drawRoundedRect(rect, 6, 6)
        elif (mode == "Pen Tool" or "Manual Text (Pen)" in mode) and self.polygon_points:
            base_pen = QPen(QColor(90, 220, 130), 2, Qt.SolidLine)
            base_pen.setCapStyle(Qt.RoundCap)
            painter.setPen(base_pen)
            # draw filled translucent polygon if more than 2 points
            if len(self.polygon_points) > 2:
                poly = QPolygon(self.polygon_points)
                painter.setBrush(QColor(80, 200, 120, 50))
                painter.drawPolygon(poly)
            # draw polyline
            painter.setBrush(Qt.NoBrush)
            painter.drawPolyline(QPolygon(self.polygon_points))

            # draw handles (stronger with hover) and small index labels
            handle_pen = QPen(QColor(20, 20, 20), 1)
            painter.setPen(handle_pen)
            for idx, pt in enumerate(self.polygon_points):
                hover = (idx == getattr(self, 'hovered_handle_index', -1))
                size = 14 if hover else 12
                handle_rect = QRect(pt.x() - size//2, pt.y() - size//2, size, size)
                # draw outline for high contrast
                painter.setPen(QPen(QColor(10, 10, 10), 2))
                painter.setBrush(QColor(255, 255, 255) if not hover else QColor(255, 200, 120))
                painter.drawEllipse(handle_rect)
                painter.setPen(QPen(QColor(30, 30, 30), 1))
                painter.drawText(handle_rect, Qt.AlignCenter, str(idx + 1))
                painter.setPen(handle_pen)

            # rubber-band to current mouse
            if self.current_mouse_pos:
                rubber_pen = QPen(QColor(160, 255, 180), 1, Qt.DashLine)
                painter.setPen(rubber_pen)
                painter.drawLine(self.polygon_points[-1], self.current_mouse_pos)

            # Debug overlay: draw big red markers on each polygon point when enabled
            if getattr(self, '_debug_draw_pen_points', False):
                dbg_pen = QPen(QColor(200, 20, 20), 2)
                dbg_brush = QBrush(QColor(200, 20, 20, 180))
                painter.setPen(dbg_pen)
                painter.setBrush(dbg_brush)
                for pt in self.polygon_points:
                    r = QRect(pt.x() - 8, pt.y() - 8, 16, 16)
                    painter.drawEllipse(r)
        
        # --- Gambar item yang menunggu konfirmasi ---
        if self.pending_bubble_polygon:
            painter.save()
            scale = self.main_window.zoom_factor
            pixmap = self.pixmap()
            if pixmap and not pixmap.isNull():
                label_size = self.size()
                pixmap_size = pixmap.size()
                offset_x = max(0, (label_size.width() - pixmap_size.width()) // 2)
                offset_y = max(0, (label_size.height() - pixmap_size.height()) // 2)
                painter.translate(offset_x, offset_y)
                painter.scale(scale, scale)

            path = QPainterPath()
            path.addPolygon(QPolygonF(self.pending_bubble_polygon))
            
            # Gambar outline
            painter.setPen(QPen(QColor(255, 200, 0), 3 / scale, Qt.DashLine))
            painter.fillPath(path, QColor(255, 215, 120, 120))
            painter.drawPath(path)
            painter.restore()
            
            # Gambar ikon di atasnya
            zoomed_rect = self.main_window.zoom_coords(self.pending_bubble_rect)
            icon_size = 24; margin = 5
            self.pending_trash_icon_rect = QRect(zoomed_rect.topRight().x() - icon_size - margin, zoomed_rect.topRight().y() + margin, icon_size, icon_size)
            
            # Ikon Tong Sampah
            trash_color = QColor(255, 100, 100, 220) if self.hovering_pending_trash else QColor(255, 80, 80, 200)
            painter.setBrush(trash_color); painter.setPen(Qt.NoPen)
            painter.drawEllipse(self.pending_trash_icon_rect)
            pen = QPen(Qt.white, 2); painter.setPen(pen)
            painter.drawLine(self.pending_trash_icon_rect.topLeft() + QPoint(6,6), self.pending_trash_icon_rect.bottomRight() - QPoint(6,6))
            painter.drawLine(self.pending_trash_icon_rect.topRight() - QPoint(6,-6), self.pending_trash_icon_rect.bottomLeft() + QPoint(6,-6))

            # Draw small hint text near pending polygon
            hint = "Right-click to confirm • Middle-click to cancel"
            hint_rect = QRect(self.pending_trash_icon_rect.left() - 8 - 200, self.pending_trash_icon_rect.top() - 28, 200, 20)
            painter.setPen(QPen(QColor(240, 240, 240, 220)))
            painter.setBrush(QColor(0, 0, 0, 120))
            painter.drawRoundedRect(hint_rect, 6, 6)
            painter.drawText(hint_rect, Qt.AlignCenter, hint)


        # Draw override or lock badges for areas that are locked
        try:
            for area in list(self.main_window.typeset_areas or []):
                if not getattr(area, 'visible', True):
                    continue
                is_locked = getattr(area, 'locked', False)
                overrides = []
                default_inpaint = self.main_window._default_cleanup_value('use_inpaint')
                default_box = self.main_window._default_cleanup_value('use_background_box')
                override_inpaint = area.get_override('use_inpaint', None)
                override_box = area.get_override('use_background_box', None)
                if override_inpaint is not None and bool(override_inpaint) != bool(default_inpaint):
                    overrides.append('inpaint')
                if override_box is not None and bool(override_box) != bool(default_box):
                    overrides.append('background box')
                
                if overrides or is_locked:
                    try:
                        zoomed = self.main_window.zoom_coords(area.rect)
                        if is_locked:
                            badge_rect = QRect(zoomed.left() + 4, zoomed.top() + 4, 16, 16)
                            painter.setBrush(QColor(239, 68, 68, 230))
                            painter.setPen(Qt.NoPen)
                            painter.drawEllipse(badge_rect)
                            # Draw simple lock outline inside badge
                            painter.setPen(QPen(Qt.white, 1))
                            painter.drawRect(badge_rect.left() + 5, badge_rect.top() + 8, 6, 4)
                            painter.drawArc(badge_rect.left() + 6, badge_rect.top() + 5, 4, 6, 0, 180 * 16)
                        
                        if overrides:
                            left_offset = 22 if is_locked else 4
                            badge_rect = QRect(zoomed.left() + left_offset, zoomed.top() + 4, 14, 14)
                            painter.setBrush(QColor(255, 200, 60, 230))
                            painter.setPen(Qt.NoPen)
                            painter.drawEllipse(badge_rect)
                    except Exception:
                        pass
        except Exception:
            pass

        selected_area = getattr(self.main_window, 'selected_typeset_area', None)
        if selected_area and selected_area in list(getattr(self.main_window, 'typeset_areas', [])) and getattr(selected_area, 'visible', True):
            try:
                polygon_points = self._area_polygon_widget(selected_area)
                if polygon_points:
                    path = QPainterPath()
                    path.moveTo(polygon_points[0])
                    for pt in polygon_points[1:]:
                        path.lineTo(pt)
                    path.closeSubpath()
                    painter.setPen(QPen(QColor(90, 180, 255, 200), 2, Qt.DashLine))
                    painter.setBrush(Qt.NoBrush)
                    painter.drawPath(path)
                    if self.transform_mode:
                        self._refresh_transform_handles()
                        rotation_line = self.transform_handles.get('_rotation_line')
                        if rotation_line:
                            painter.setPen(QPen(QColor(160, 160, 160, 200), 1, Qt.SolidLine))
                            painter.drawLine(rotation_line[0], rotation_line[1])
                        for key, rect in self.transform_handles.items():
                            if key.startswith('_'):
                                continue
                            is_hover = (self.transform_hover_handle == key)
                            is_active = False
                            if self.active_transform:
                                t_type = self.active_transform.get('type')
                                if key == 'rotate' and t_type == 'rotate':
                                    is_active = True
                                elif key in ('nw', 'ne', 'se', 'sw') and t_type == 'scale' and self.active_transform.get('handle') == key:
                                    is_active = True
                            if key == 'rotate':
                                base_color = QColor(255, 200, 80)
                                if is_hover or is_active:
                                    base_color = QColor(255, 230, 120)
                                painter.setPen(QPen(QColor(120, 120, 120), 1))
                                painter.setBrush(base_color)
                            else:
                                base_color = QColor(245, 245, 245)
                                if is_hover or is_active:
                                    base_color = QColor(120, 200, 255)
                                painter.setPen(QPen(QColor(30, 30, 30), 1))
                                painter.setBrush(base_color)
                            painter.drawEllipse(rect)
            except Exception:
                pass

        if self.hovered_area and not self.main_window.is_in_confirmation_mode and mode != "Transform (Hand)":
            zoomed_rect = self.main_window.zoom_coords(self.hovered_area.rect)
            icon_size = 32
            margin = 6

            # Trash Icon
            self.trash_icon_rect = QRect(zoomed_rect.topRight().x() - icon_size - margin, zoomed_rect.topRight().y() + margin, icon_size, icon_size)
            painter.setBrush(QColor(255, 80, 80, 200)); painter.setPen(Qt.NoPen)
            painter.drawEllipse(self.trash_icon_rect)
            pen = QPen(Qt.white, 2); painter.setPen(pen)
            painter.drawLine(self.trash_icon_rect.topLeft() + QPoint(6,6), self.trash_icon_rect.bottomRight() - QPoint(6,6))
            painter.drawLine(self.trash_icon_rect.topRight() - QPoint(6,-6), self.trash_icon_rect.bottomLeft() + QPoint(6,-6))

            # Edit Icon
            self.edit_icon_rect = QRect(self.trash_icon_rect.left() - icon_size - margin, self.trash_icon_rect.top(), icon_size, icon_size)
            edit_color = QColor(80, 150, 255, 200)
            if self.hovering_edit_icon:
                edit_color = QColor(110, 180, 255, 230)
            painter.setBrush(edit_color); painter.setPen(Qt.NoPen)
            painter.drawEllipse(self.edit_icon_rect)
            painter.setPen(pen)
            # Draw a simple pencil
            poly = QPolygon([
                QPoint(10, 26), QPoint(10, 20), QPoint(20, 10),
                QPoint(24, 14), QPoint(14, 26), QPoint(10, 26)
            ])
            painter.drawPolyline(poly.translated(self.edit_icon_rect.topLeft()))
            painter.drawLine(QPoint(19,11)+self.edit_icon_rect.topLeft(), QPoint(22,14)+self.edit_icon_rect.topLeft())

            # If hovered area has overrides, show tooltip text near icons
            try:
                override_list = []
                default_inpaint = self.main_window._default_cleanup_value('use_inpaint')
                default_box = self.main_window._default_cleanup_value('use_background_box')
                override_inpaint = self.hovered_area.get_override('use_inpaint', None)
                override_box = self.hovered_area.get_override('use_background_box', None)
                if override_inpaint is not None and bool(override_inpaint) != bool(default_inpaint):
                    override_list.append(f"Inpaint: {override_inpaint}")
                if override_box is not None and bool(override_box) != bool(default_box):
                    override_list.append(f"Background box: {override_box}")
                if override_list:
                    hint = "Overrides: " + ", ".join(override_list)
                    hint_rect = QRect(zoomed_rect.left(), zoomed_rect.top() - 22, min(300, zoomed_rect.width()), 18)
                    painter.setPen(QPen(QColor(240, 240, 240, 220)))
                    painter.setBrush(QColor(0, 0, 0, 160))
                    painter.drawRoundedRect(hint_rect, 6, 6)
                    painter.drawText(hint_rect, Qt.AlignCenter, hint)
            except Exception:
                pass

        if self._is_inpaint_brush_mode():
            if getattr(self, 'inpaint_mask', None) is not None and not self.inpaint_mask.isNull():
                overlay_img = self._get_inpaint_overlay_image()
                if overlay_img is not None and not overlay_img.isNull():
                    painter.save()
                    scale = getattr(self.main_window, 'zoom_factor', 1.0) or 1.0
                    pixmap = self.pixmap()
                    offset_x = 0
                    offset_y = 0
                    if pixmap and not pixmap.isNull():
                        label_size = self.size()
                        pixmap_size = pixmap.size()
                        offset_x = max(0, (label_size.width() - pixmap_size.width()) // 2)
                        offset_y = max(0, (label_size.height() - pixmap_size.height()) // 2)
                        painter.translate(offset_x, offset_y)
                        painter.scale(scale, scale)

                    img_dirty = self._paint_event_image_dirty_rect(
                        event.rect(), offset_x, offset_y, scale, overlay_img.size()
                    )
                    if not img_dirty.isEmpty():
                        painter.drawImage(QRectF(img_dirty), overlay_img, QRectF(img_dirty))
                    painter.restore()

            if self.current_mouse_pos:
                painter.save()
                painter.setPen(QPen(QColor(56, 189, 248), 1.5, Qt.SolidLine))
                painter.setBrush(Qt.NoBrush)
                scale = getattr(self.main_window, 'zoom_factor', 1.0)
                radius = (getattr(self, 'inpaint_brush_size', 25) * scale) / 2.0
                painter.drawEllipse(QPointF(self.current_mouse_pos), radius, radius)
                painter.restore()


    def clear_selection(self):
        self.selection_start = None
        self.selection_end = None
        self.selection_rect = QRect()
        self.dragging = False
        self.polygon_points = []
        self.current_mouse_pos = None
        # Jangan hapus item yang menunggu konfirmasi saat seleksi dibersihkan
        if self.main_window:
            self.main_window.update_pen_tool_buttons_visibility(False)
        self.update()

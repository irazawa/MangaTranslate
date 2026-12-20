"""Route disjoint mask regions using only the surrounding, unmasked pixels."""

from collections import defaultdict

import cv2
import numpy as np


def _route(ring, *, prefer_lama_large: bool = False):
    lama_id = "lama_large" if prefer_lama_large else "big_lama"
    if len(ring) < 16:
        return lama_id, None
    color = np.median(ring, axis=0)
    # JPEG ringing around white balloons often differs by 10–25 levels.
    # Limit both the overall spread and the worst pixel so dark edges still veto a fill.
    if ((color.min() >= 235 or color.max() <= 20)
            and ring.std(axis=0).max() <= 4 and np.max(np.abs(ring - color)) <= 32):
        return "plain_fill", color.round().astype(np.uint8)
    if np.mean(np.ptp(ring, axis=1) > 12) > 0.10:
        if prefer_lama_large and ring.std(axis=0).max() >= 28:
            return "lama_large", None
        return "migan", None
    if ring[:, 1].std() >= 10:
        return "manga_inpaintor", None
    return lama_id, None


def _repeat_tone(rgb, active, roi, inside, ring):
    """Extend a verified dot screen across a dense text mask, preserving gradients."""
    dx, dy, width, height = cv2.boundingRect(inside.astype(np.uint8))
    if min(width, height) < 24 or inside.sum() < 0.78 * width * height:
        return None
    x, y = roi[1].start + dx, roi[0].start + dy
    vertical = height > width
    if vertical:
        rgb, active = rgb.swapaxes(0, 1), active.T
        x, y, width, height = y, x, height, width
    best = None
    for start in (y - 24, y + height):
        if start < 0 or start + 24 > len(rgb):
            continue
        window = np.s_[start:start+24, x:x+width]
        if active[window].any():
            continue
        strip = rgb[window]
        gray = strip[:, :, 1].astype(np.float32)
        if abs(gray.mean() - ring[:, 1].mean()) > 25:
            continue
        # Require a distinct period on both axes; reject lines, borders and flat fills.
        if min(np.abs(np.diff(gray, axis=ax)).mean() for ax in (0, 1)) < 35:
            continue
        error, period = min(
            (max(np.abs(gray[n:] - gray[:-n]).mean(),
                 np.abs(gray[:, n:] - gray[:, :-n]).mean()), n) for n in range(3, 19))
        if error > 18 or (best and error >= best[0]):
            continue
        rows = (np.arange(y, y + height) - start) % period
        # Sample a full cycle away from the text boundary.
        rows += ((12 - period // 2 - rows + period - 1) // period) * period
        best = error, strip[rows]
    if best is None:
        return None
    patch = best[1].swapaxes(0, 1) if vertical else best[1]
    yy, xx = np.nonzero(inside)
    return patch[yy - dy, xx - dx]


def _risk(before, after, ring):
    if np.array_equal(before, after):
        return "unchanged"
    if len(ring):
        center = ring.mean(axis=0)
        if np.max(np.abs(after.mean(axis=0) - center)) > 60:
            return "color_shift"
        # High-contrast glyph pixels that survived on an otherwise smooth field.
        if ring.std(axis=0).max() < 25:
            ink = np.max(np.abs(before - center), axis=1) > 75
            if ink.any() and np.mean(np.max(np.abs(after[ink] - center), axis=1) > 75) > .25:
                return "residual"
    return None


def smart_inpaint(
    rgb,
    mask,
    run,
    check_cancel=None,
    progress_cb=None,
    audit=None,
    *,
    prefer_lama_large: bool = False,
    fallback_lama: str = "big_lama",
):
    """Run one batch per selected engine, then one retry for suspect regions."""
    lama_id = "lama_large" if prefer_lama_large else "big_lama"

    def check():
        if check_cancel and check_cancel():
            raise RuntimeError("Inpainting dibatalkan oleh pengguna.")

    check()
    result = rgb.copy()
    active = mask != 0
    # Join nearby glyphs and form a four-pixel sampling ring in one pass.
    expanded = cv2.dilate(active.astype(np.uint8), np.ones((9, 9), np.uint8))
    _, labels, stats, _ = cv2.connectedComponentsWithStats(expanded)
    groups = defaultdict(list)
    for label, (x, y, w, h, _) in enumerate(stats[1:], 1):
        check()
        roi = np.s_[y:y+h, x:x+w]
        region = labels[roi] == label
        inside = region & active[roi]
        ring = rgb[roi][region & ~active[roi]]
        engine, fill = _route(ring, prefer_lama_large=prefer_lama_large)
        # Uniform midtone caption boxes with light lettering. Require a
        # matching majority inside the mask as well as a tight exterior ring.
        if engine == lama_id and len(ring) >= 32:
            median = np.median(ring, axis=0)
            original = rgb[roi][inside]
            if (median.max() < 210 and np.ptp(median) <= 8
                    and np.percentile(np.abs(ring - median), 98) <= 16
                    and np.mean(np.max(np.abs(original - median), axis=1) < 15) >= .60
                    and np.mean(original[:, 1] > median[1] + 32) >= .05):
                engine, fill = "plain_fill", median.round().astype(np.uint8)
        if engine == "manga_inpaintor":
            fill = _repeat_tone(rgb, active, roi, inside, ring)
            if fill is not None:
                engine = "screentone"
            elif prefer_lama_large and len(ring) and ring[:, 1].std() > 45:
                engine = "lama_large"
        record = dict(bbox=tuple(map(int, (x, y, w, h))), engine=engine,
                      fallback=None, reason=None, qc=None)
        if audit is not None:
            audit.append(record)
        if fill is not None:
            result[roi][inside] = fill
        else:
            groups[engine].append((roi, inside, ring, record))

    for attempt in range(2):
        retries = defaultdict(list)
        for engine, items in groups.items():
            check()
            subset = np.zeros(active.shape, np.uint8)
            for roi, inside, _, _ in items:
                subset[roi][inside] = 255
            if progress_cb:
                progress_cb(75 if attempt else 25, f"Smart Auto · {engine}")
            error = None
            try:
                output = run(engine, rgb, subset)
                if (not isinstance(output, np.ndarray) or output.shape != rgb.shape
                        or output.dtype != np.uint8):
                    raise ValueError("Invalid inpaint output")
            except (RuntimeError, OSError, ValueError, ImportError, cv2.error) as exc:
                check()
                if any(word in str(exc).lower() for word in ("batal", "cancel")):
                    raise
                if attempt and engine == "opencv_telea":
                    raise
                output = None
                error = type(exc).__name__
            check()
            for item in items:
                roi, inside, ring, record = item
                if output is None:
                    if attempt:
                        # Retain the working primary if the QC retry is unavailable.
                        record["fallback_error"] = error
                        continue
                    risk = error
                else:
                    pixels = output[roi][inside]
                    risk = _risk(rgb[roi][inside], pixels, ring)
                    if attempt and risk and record["qc"] in ("residual", "color_shift"):
                        record["fallback_qc"] = risk
                        continue
                    result[roi][inside] = pixels
                record["qc"] = risk
                if not risk and len(ring) and ring[:, 1].std() > 45:
                    record["qc"] = "review_artwork"
                if risk and not attempt:
                    if prefer_lama_large:
                        if engine == "lama_large":
                            alt = fallback_lama if error else "opencv_telea"
                        else:
                            alt = "opencv_telea" if error else "lama_large"
                    else:
                        alt = "opencv_telea" if error or engine == "big_lama" else "big_lama"
                    record.update(fallback=alt, reason=risk)
                    retries[alt].append(item)
        groups = retries
    check()
    if progress_cb:
        progress_cb(100, "Smart Auto")
    return result

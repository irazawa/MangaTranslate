"""Optional Rust project patch helpers with automatic Python fallback."""
from __future__ import annotations

from typing import Any

import numpy as np
from PIL import Image

from src.core.rust_bridge import get_rust_module


def _py_build_cleaned_patch_rgba(
    a_clean: np.ndarray,
    a_orig: np.ndarray,
    patch_area_threshold: float = 0.85,
) -> tuple[str, tuple[int, int, int, int, np.ndarray] | None]:
    diff_mask = np.any(a_clean != a_orig, axis=2)
    if not np.any(diff_mask):
        return "unchanged", None
    ys = np.where(np.any(diff_mask, axis=1))[0]
    xs = np.where(np.any(diff_mask, axis=0))[0]
    y1, y2 = int(ys[0]), int(ys[-1]) + 1
    x1, x2 = int(xs[0]), int(xs[-1]) + 1
    pw, ph = x2 - x1, y2 - y1
    total_area = int(a_clean.shape[0]) * int(a_clean.shape[1])
    if total_area > 0 and (pw * ph) <= total_area * patch_area_threshold:
        rgba = np.empty((ph, pw, 4), dtype=np.uint8)
        crop_mask = diff_mask[y1:y2, x1:x2]
        rgba[..., :3] = np.where(crop_mask[..., None], a_clean[y1:y2, x1:x2], 0)
        rgba[..., 3] = np.where(crop_mask, 255, 0)
        return "patch", (x1, y1, pw, ph, rgba)
    return "full", None


def build_cleaned_patch_rgba(
    a_clean: np.ndarray,
    a_orig: np.ndarray,
    patch_area_threshold: float = 0.85,
) -> tuple[str, tuple[int, int, int, int, np.ndarray] | None]:
    """Return ('unchanged', None), ('patch', (x, y, w, h, rgba)), or ('full', None)."""
    clean_c = np.ascontiguousarray(a_clean, dtype=np.uint8)
    orig_c = np.ascontiguousarray(a_orig, dtype=np.uint8)
    m = get_rust_module("project")
    if m is not None:
        try:
            bbox = m.diff_cleaned_bbox(clean_c, orig_c)
            if bbox is None:
                return "unchanged", None
            x1, y1, pw, ph = bbox
            total_area = int(clean_c.shape[0]) * int(clean_c.shape[1])
            if total_area > 0 and (pw * ph) <= total_area * patch_area_threshold:
                rgba = np.empty((ph, pw, 4), dtype=np.uint8)
                m.extract_cleaned_rgba_patch_into(
                    clean_c, orig_c, int(x1), int(y1), int(pw), int(ph), rgba
                )
                return "patch", (int(x1), int(y1), int(pw), int(ph), rgba)
            return "full", None
        except Exception:
            pass
    return _py_build_cleaned_patch_rgba(clean_c, orig_c, patch_area_threshold)


def _py_apply_cleaned_patch(
    base_rgb: Image.Image,
    patch_rgba: Image.Image,
    x: int,
    y: int,
) -> Image.Image:
    pw, ph = patch_rgba.size
    bx0 = max(0, x)
    by0 = max(0, y)
    bx1 = min(base_rgb.width, x + pw)
    by1 = min(base_rgb.height, y + ph)
    if bx1 <= bx0 or by1 <= by0:
        return base_rgb
    sx0 = bx0 - x
    sy0 = by0 - y
    sx1 = sx0 + (bx1 - bx0)
    sy1 = sy0 + (by1 - by0)
    base_arr = np.array(base_rgb, dtype=np.uint8, copy=True)
    patch_arr = np.asarray(patch_rgba, dtype=np.uint8)[sy0:sy1, sx0:sx1]
    alpha = patch_arr[..., 3]
    opaque = alpha == 255
    if np.any(opaque):
        base_arr[by0:by1, bx0:bx1][opaque] = patch_arr[opaque, :3]
    semi = (alpha > 0) & ~opaque
    if np.any(semi):
        dst_region = base_arr[by0:by1, bx0:bx1]
        a = (alpha[semi].astype(np.float32) / 255.0)[..., None]
        dst_region[semi] = np.clip(
            patch_arr[semi, :3].astype(np.float32) * a
            + dst_region[semi].astype(np.float32) * (1.0 - a),
            0,
            255,
        ).astype(np.uint8)
    return Image.fromarray(base_arr, "RGB")


def apply_cleaned_patch(
    base_rgb: Image.Image,
    patch_rgba: Image.Image,
    x: int,
    y: int,
) -> Image.Image:
    """Composite an RGBA cleaned patch onto an RGB base image without mutating inputs."""
    pw, ph = patch_rgba.size
    bx0 = max(0, x)
    by0 = max(0, y)
    bx1 = min(base_rgb.width, x + pw)
    by1 = min(base_rgb.height, y + ph)
    if bx1 <= bx0 or by1 <= by0:
        return base_rgb
    sx0 = bx0 - x
    sy0 = by0 - y
    copy_w = bx1 - bx0
    copy_h = by1 - by0
    m = get_rust_module("project")
    if m is not None:
        try:
            base_arr = np.array(base_rgb, dtype=np.uint8, copy=True)
            patch_full = np.ascontiguousarray(np.asarray(patch_rgba, dtype=np.uint8))
            m.apply_cleaned_patch_into(
                base_arr, patch_full, bx0, by0, sx0, sy0, copy_w, copy_h
            )
            return Image.fromarray(base_arr, "RGB")
        except Exception:
            pass
    return _py_apply_cleaned_patch(base_rgb, patch_rgba, x, y)


def project_rust_active() -> bool:
    """Return True when the native project module is active."""
    return get_rust_module("project") is not None


def _ensure_rgb_array(img: Any) -> np.ndarray:
    return np.ascontiguousarray(np.asarray(img, dtype=np.uint8))

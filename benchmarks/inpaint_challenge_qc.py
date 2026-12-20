"""Batch 5.2 challenge QC: real QC_auto zoom crops + ground-truth B/W & color manhwa SFX suite."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
from time import perf_counter

os.environ.update(QT_QPA_PLATFORM="offscreen", HF_HUB_OFFLINE="1")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import torch  # Windows DLL order
import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from src.core.config import SETTINGS
from src.core.inpaint import InpaintEngineManager


def _load_label_font(size: int = 16):
    for cand in (
        r"C:\Windows\Fonts\segoeui.ttf",
        r"C:\Windows\Fonts\arial.ttf",
        "src/fonts/CC Wild Words Roman.ttf",
    ):
        if os.path.isfile(cand):
            try:
                return ImageFont.truetype(cand, size)
            except Exception:
                continue
    return ImageFont.load_default()


def _masked_metrics(gt: np.ndarray, pred: np.ndarray, mask_bool: np.ndarray) -> tuple[float, float]:
    diff = gt[mask_bool].astype(np.float64) - pred[mask_bool].astype(np.float64)
    mae = float(np.mean(np.abs(diff)))
    mse = float(np.mean(diff * diff))
    psnr = 99.99 if mse <= 1e-12 else float(20.0 * np.log10(255.0 / np.sqrt(mse)))
    return round(psnr, 2), round(mae, 2)


def _overlay_mask(rgb: np.ndarray, mask_u8: np.ndarray) -> np.ndarray:
    out = rgb.copy().astype(np.float32)
    m = mask_u8 > 127
    out[m] = out[m] * 0.45 + np.array([255.0, 50.0, 50.0]) * 0.55
    return out.clip(0, 255).astype(np.uint8)


def _make_grid(tiles: list[tuple[str, np.ndarray]], cols: int = 4, scale: int = 1) -> Image.Image:
    font = _load_label_font(15)
    header_h = 28
    pad = 8
    th, tw = tiles[0][1].shape[:2]
    tw *= scale
    th *= scale
    rows = (len(tiles) + cols - 1) // cols
    canvas_w = cols * tw + (cols + 1) * pad
    canvas_h = rows * (th + header_h) + (rows + 1) * pad
    canvas = Image.new("RGB", (canvas_w, canvas_h), (14, 17, 26))
    draw = ImageDraw.Draw(canvas)
    for idx, (label, arr) in enumerate(tiles):
        r, c = divmod(idx, cols)
        x0 = pad + c * (tw + pad)
        y0 = pad + r * (th + header_h + pad)
        draw.rectangle([x0, y0, x0 + tw, y0 + header_h], fill=(24, 30, 44))
        draw.text((x0 + 6, y0 + 5), label, fill=(220, 232, 245), font=font)
        im = Image.fromarray(arr)
        if scale != 1:
            im = im.resize((tw, th), Image.Resampling.NEAREST)
        canvas.paste(im, (x0, y0 + header_h))
    return canvas


def _find_clean_bw_artwork_crop(qc_dir: Path, size: int = 320) -> np.ndarray:
    """Pick a high-texture unmasked crop from real manga page 001 (hair/clothing/lineart)."""
    img = np.asarray(Image.open(qc_dir / "001.png").convert("RGB"))
    msk = np.asarray(Image.open(qc_dir / "001-mask.png").convert("L")) > 127
    gray = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)
    h, w = gray.shape
    best_score = -1.0
    best_crop = None
    for y in range(0, h - size + 1, 32):
        for x in range(0, w - size + 1, 32):
            if msk[y:y + size, x:x + size].any():
                continue
            patch_g = gray[y:y + size, x:x + size]
            edges = cv2.Canny(patch_g, 80, 180)
            std = float(patch_g.std())
            score = float(edges.mean()) * 0.6 + std * 0.4
            if score > best_score:
                best_score = score
                best_crop = img[y:y + size, x:x + size].copy()
    if best_crop is None:
        best_crop = img[200:200 + size, 200:200 + size].copy()
    return best_crop


def _build_color_manhwa_panel(size: int = 512) -> np.ndarray:
    """Deterministic richly lit color manhwa panel: sunset/cool rim gradient, hair strands, fabric."""
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float32)
    u = xx / float(size - 1)
    v = yy / float(size - 1)

    # Warm dusk sky -> cool violet shadow gradient
    bg = np.zeros((size, size, 3), dtype=np.float32)
    bg[..., 0] = 35.0 + 205.0 * (1.0 - v) ** 1.2 + 30.0 * np.sin(u * 4.0)
    bg[..., 1] = 28.0 + 115.0 * (1.0 - v) ** 1.5 + 35.0 * (1.0 - np.abs(u - 0.72))
    bg[..., 2] = 65.0 + 145.0 * v ** 0.8 + 40.0 * np.exp(-((u - 0.78) ** 2 + (v - 0.25) ** 2) / 0.08)

    # Soft bokeh/rim light glow
    glow = np.exp(-((u - 0.75) ** 2 + (v - 0.28) ** 2) / 0.05)
    bg[..., 0] += 85.0 * glow
    bg[..., 1] += 60.0 * glow
    bg[..., 2] += 25.0 * glow

    # Diagonal comic lighting rays
    ray = np.clip(np.sin((u * 0.9 - v * 0.55) * 18.0) * 0.5 + 0.5, 0.0, 1.0) ** 4
    bg += ray[..., None] * np.array([28.0, 18.0, 10.0])

    canvas = np.clip(bg, 0, 255).astype(np.uint8)
    bgr = cv2.cvtColor(canvas, cv2.COLOR_RGB2BGR)

    # Shaded dark indigo cloak/jacket folds (lower half)
    cloak_pts = np.array([[40, size], [95, 290], [210, 245], [335, 255], [435, 330], [495, size]], np.int32)
    cv2.fillPoly(bgr, [cloak_pts], (56, 36, 44))
    for fx in range(110, 440, 48):
        cv2.line(bgr, (fx, 275), (fx - 30, size), (92, 62, 74), 5, cv2.LINE_AA)
        cv2.line(bgr, (fx + 4, 275), (fx - 26, size), (28, 16, 22), 3, cv2.LINE_AA)
    # Warm golden rim light along right shoulder edge
    cv2.polylines(bgr, [cloak_pts[2:5]], False, (125, 195, 255), 5, cv2.LINE_AA)

    # Stylized head + crimson-auburn hair strands with cool shadow & warm highlight
    cv2.ellipse(bgr, (255, 200), (88, 108), -5, 0, 360, (195, 210, 238), -1, cv2.LINE_AA)
    cv2.ellipse(bgr, (255, 178), (112, 118), -4, 155, 395, (48, 34, 96), -1, cv2.LINE_AA)
    for k in range(-6, 7):
        x_top = 250 + k * 14
        x_bot = 248 + k * 24
        col = (95, 145, 235) if k >= 2 else (65, 42, 128)
        cv2.line(bgr, (x_top, 92), (x_bot, 265), col, 4, cv2.LINE_AA)
        cv2.line(bgr, (x_top + 2, 95), (x_bot + 2, 265), (25, 16, 48), 1, cv2.LINE_AA)
    # Hair highlight halo
    cv2.ellipse(bgr, (275, 142), (62, 16), -12, 190, 355, (140, 205, 255), 4, cv2.LINE_AA)
    # Lineart contour
    cv2.ellipse(bgr, (255, 200), (88, 108), -5, 0, 180, (24, 18, 34), 3, cv2.LINE_AA)
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)


def _stamp_text_sfx(gt_rgb: np.ndarray, *, large_sfx: bool = False) -> tuple[np.ndarray, np.ndarray]:
    """Stamp bold outlined text / SFX onto ground truth and return (corrupted_rgb, mask_u8)."""
    img = Image.fromarray(gt_rgb.copy())
    h, w = gt_rgb.shape[:2]
    mask = Image.new("L", (w, h), 0)
    draw_img = ImageDraw.Draw(img)
    draw_msk = ImageDraw.Draw(mask)
    font_lg = _load_label_font(56 if large_sfx else 36)
    font_sm = _load_label_font(30 if large_sfx else 26)

    if large_sfx:
        # Large diagonal SFX across rim-lit hair & cloak
        layer_txt = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        layer_msk = Image.new("L", (w, h), 0)
        dt = ImageDraw.Draw(layer_txt)
        dm = ImageDraw.Draw(layer_msk)
        dt.text((82, 150), "WHOOSH!", fill=(255, 255, 255, 255), font=font_lg, stroke_width=6, stroke_fill=(15, 10, 20, 255))
        dm.text((82, 150), "WHOOSH!", fill=255, font=font_lg, stroke_width=9, stroke_fill=255)
        dt.text((135, 315), "KRA-KOOM", fill=(250, 240, 220, 255), font=font_sm, stroke_width=5, stroke_fill=(15, 10, 20, 255))
        dm.text((135, 315), "KRA-KOOM", fill=255, font=font_sm, stroke_width=8, stroke_fill=255)
        layer_txt = layer_txt.rotate(14, resample=Image.Resampling.BICUBIC, expand=False)
        layer_msk = layer_msk.rotate(14, resample=Image.Resampling.NEAREST, expand=False)
        img.paste(layer_txt.convert("RGB"), (0, 0), layer_txt.split()[3])
        mask_arr = np.maximum(np.asarray(mask), np.asarray(layer_msk))
    else:
        draw_img.text((34, 72), "STOP!", fill=(15, 15, 15), font=font_lg, stroke_width=5, stroke_fill=(255, 255, 255))
        draw_msk.text((34, 72), "STOP!", fill=255, font=font_lg, stroke_width=8, stroke_fill=255)
        draw_img.text((38, 172), "Wait here...", fill=(15, 15, 15), font=font_sm, stroke_width=4, stroke_fill=(255, 255, 255))
        draw_msk.text((38, 172), "Wait here...", fill=255, font=font_sm, stroke_width=7, stroke_fill=255)
        mask_arr = np.asarray(mask)

    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    mask_arr = cv2.dilate((mask_arr > 127).astype(np.uint8) * 255, kernel, iterations=1)
    return np.asarray(img, dtype=np.uint8), mask_arr


def _build_real_zoom_comparisons(qc_dir: Path, out_dir: Path) -> None:
    engines = [
        ("Big-LaMa CPU", "big_lama-cpu"),
        ("LaMa Large DML", "lama_large-directml"),
        ("AOT DML", "aot-directml"),
        ("Manga Inp DML", "manga_inpaintor-directml"),
        ("MI-GAN DML", "migan-directml"),
        ("Smart Auto DML", "smart_auto-directml"),
    ]
    cases = [
        ("case_001_area4_lineart.png", "001", (76, 650, 199, 81), 28, 2),
        ("case_001_area1_artwork.png", "001", (96, 115, 211, 117), 28, 2),
        ("case_009_area1_screentone.png", "009", (696, 79, 73, 208), 28, 2),
    ]
    for filename, page, (bx, by, bw, bh), pad, scale in cases:
        src = np.asarray(Image.open(qc_dir / f"{page}.png").convert("RGB"))
        msk = np.asarray(Image.open(qc_dir / f"{page}-mask.png").convert("L"))
        h, w = src.shape[:2]
        x1, y1 = max(0, bx - pad), max(0, by - pad)
        x2, y2 = min(w, bx + bw + pad), min(h, by + bh + pad)
        tiles = [
            ("Original", src[y1:y2, x1:x2]),
            ("Mask Overlay", _overlay_mask(src[y1:y2, x1:x2], msk[y1:y2, x1:x2])),
        ]
        for label, folder in engines:
            cand = qc_dir / folder / f"{page}.png"
            if cand.is_file():
                out_rgb = np.asarray(Image.open(cand).convert("RGB"))
                tiles.append((label, out_rgb[y1:y2, x1:x2]))
        grid = _make_grid(tiles, cols=4, scale=scale)
        grid.save(out_dir / filename)
        print(f"Saved {out_dir / filename}")


def _run_gt_suite(qc_dir: Path, out_dir: Path) -> dict:
    engines = [
        ("Big-LaMa", "big_lama", "cpu"),
        ("LaMa Large", "lama_large", "directml"),
        ("AOT", "aot", "directml"),
        ("Manga Inp", "manga_inpaintor", "directml"),
        ("MI-GAN", "migan", "directml"),
        ("Smart Auto", "smart_auto", "directml"),
    ]
    cases = [
        ("bw_hair_gt", "case_bw_hair_gt.png", *_build_bw_case(qc_dir)),
        ("manhwa_lighting_sfx", "case_manhwa_lighting_sfx.png", *_build_manhwa_case()),
    ]
    metrics: dict[str, dict] = {}
    mgr = InpaintEngineManager()

    for case_key, png_name, gt_rgb, corrupted, mask_u8 in cases:
        mask_bool = mask_u8 > 127
        tiles = [
            ("Ground Truth", gt_rgb),
            ("Input + Mask", _overlay_mask(corrupted, mask_u8)),
        ]
        metrics[case_key] = {}
        for label, eid, dev in engines:
            SETTINGS["performance"] = {"compute_device": dev}
            audit = []
            t0 = perf_counter()
            kwargs = {"audit": audit} if eid == "smart_auto" else {}
            pred = np.asarray(
                mgr.inpaint(
                    Image.fromarray(corrupted),
                    Image.fromarray(mask_u8).convert("L"),
                    eid,
                    device=dev,
                    auto_download=False,
                    **kwargs,
                ),
                dtype=np.uint8,
            )
            dt = perf_counter() - t0
            outside_diff = int(np.count_nonzero(np.any(pred != corrupted, axis=2) & ~mask_bool))
            assert outside_diff == 0, f"{case_key}/{eid} changed {outside_diff} pixels outside mask"
            if eid != "smart_auto":
                assert mgr.loaded_engine_key[-1] == dev, f"Unexpected device {mgr.loaded_engine_key}"
            psnr, mae = _masked_metrics(gt_rgb, pred, mask_bool)
            metrics[case_key][f"{eid}-{dev}"] = {
                "psnr_db": psnr,
                "mae": mae,
                "seconds": round(dt, 4),
                "outside": outside_diff,
                "audit_engines": [r["engine"] for r in audit] if audit else None,
            }
            tile_label = f"{label} ({dev.upper()}) {psnr:.1f}dB MAE {mae:.1f}"
            tiles.append((tile_label, pred))
            print(f"[GT] {case_key} | {eid}-{dev}: PSNR={psnr:.2f} dB, MAE={mae:.2f}, {dt*1000:.1f} ms")
        _make_grid(tiles, cols=4, scale=1).save(out_dir / png_name)
        print(f"Saved {out_dir / png_name}")

    mgr.unload_loaded_model()
    (out_dir / "challenge_metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    return metrics


def _build_bw_case(qc_dir: Path):
    gt = _find_clean_bw_artwork_crop(qc_dir, size=320)
    corrupted, mask_u8 = _stamp_text_sfx(gt, large_sfx=False)
    return gt, corrupted, mask_u8


def _build_manhwa_case():
    gt = _build_color_manhwa_panel(size=512)
    corrupted, mask_u8 = _stamp_text_sfx(gt, large_sfx=True)
    return gt, corrupted, mask_u8


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("qc_dir", type=Path)
    parser.add_argument("out_dir", type=Path)
    args = parser.parse_args()
    args.out_dir.mkdir(parents=True, exist_ok=True)
    _build_real_zoom_comparisons(args.qc_dir, args.out_dir)
    _run_gt_suite(args.qc_dir, args.out_dir)


if __name__ == "__main__":
    main()

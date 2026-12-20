"""Benchmark Python vs Rust Hybrid on Batch 4 project patch & export workloads."""
from __future__ import annotations

import os
from pathlib import Path
import statistics
import sys
import tempfile
import time
import zipfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np
from PIL import Image
from PyQt5.QtGui import QColor, QFontDatabase, QImage, QPainter
from PyQt5.QtWidgets import QApplication

from src.core import project_archive, rust_project
from src.core.project_archive import (
    _decode_image_blob,
    _encode_webp_bytes,
    read_project_archive,
    write_typeset_cbz,
)
from src.core.rust_bridge import get_rust_backend_status, get_rust_module
from src.core.workers import BatchSaveWorker
from src.ui.main_window import TypesetArea


QC_ARCHIVE = Path(__file__).resolve().parents[1] / "Manga" / "QC_auto" / "QC_auto.manga_proj"


def _bench(fn, warmup: int = 1, repeats: int = 5):
    for _ in range(warmup):
        fn()
    samples = []
    for _ in range(repeats):
        t0 = time.perf_counter()
        fn()
        samples.append((time.perf_counter() - t0) * 1000.0)
    return statistics.median(samples), min(samples), max(samples)


def _fmt_row(name: str, py_stat, rs_stat):
    pm, pmin, pmax = py_stat
    rm, rmin, rmax = rs_stat
    speedup = pm / rm if rm > 0 else float("inf")
    print(
        f"{name:34s} | Py {pm:8.3f} ({pmin:7.3f}-{pmax:7.3f}) ms "
        f"| Rs {rm:8.3f} ({rmin:7.3f}-{rmax:7.3f}) ms | {speedup:5.2f}x"
    )


def main():
    status = get_rust_backend_status()
    print("Rust status:", status)
    if get_rust_module("project") is None:
        raise RuntimeError("mangatranslate_rs project module is not active")
    if not QC_ARCHIVE.is_file():
        raise FileNotFoundError(QC_ARCHIVE)

    app = QApplication.instance() or QApplication([])
    font_path = Path(__file__).resolve().parents[1] / "src" / "fonts" / "CC Wild Words Roman.ttf"
    if font_path.is_file():
        QFontDatabase.addApplicationFont(str(font_path))

    data, _ = read_project_archive(str(QC_ARCHIVE))
    pages = []
    for name, rec in sorted(data["typeset_data"].items()):
        orig_path = QC_ARCHIVE.parent / name
        with Image.open(orig_path) as im:
            orig_rgb = im.convert("RGB")
        patch_meta = rec.get("cleaned_patch")
        if not isinstance(patch_meta, dict):
            continue
        patch_img = _decode_image_blob(patch_meta, mode="RGBA")
        if patch_img is None:
            continue
        x, y = int(patch_meta.get("x", 0)), int(patch_meta.get("y", 0))
        cleaned_rgb = rust_project._py_apply_cleaned_patch(orig_rgb, patch_img, x, y)
        pages.append(
            {
                "name": name,
                "path": str(orig_path),
                "rec": rec,
                "orig_rgb": orig_rgb,
                "orig_arr": np.ascontiguousarray(np.asarray(orig_rgb, dtype=np.uint8)),
                "cleaned_rgb": cleaned_rgb,
                "cleaned_arr": np.ascontiguousarray(np.asarray(cleaned_rgb, dtype=np.uint8)),
                "patch_img": patch_img,
                "x": x,
                "y": y,
                "areas": [TypesetArea.from_payload(a) for a in rec.get("areas", [])],
            }
        )

    print(f"Loaded {len(pages)} QC pages with cleaned_patch.")

    # Verify parity before timing
    for pg in pages:
        rk, rv = rust_project.build_cleaned_patch_rgba(pg["cleaned_arr"], pg["orig_arr"])
        pk, pv = rust_project._py_build_cleaned_patch_rgba(pg["cleaned_arr"], pg["orig_arr"])
        assert rk == pk
        if rk == "patch":
            assert rv[:4] == pv[:4] and np.array_equal(rv[4], pv[4])
        r_img = rust_project.apply_cleaned_patch(pg["orig_rgb"], pg["patch_img"], pg["x"], pg["y"])
        p_img = rust_project._py_apply_cleaned_patch(pg["orig_rgb"], pg["patch_img"], pg["x"], pg["y"])
        assert np.array_equal(np.asarray(r_img), np.asarray(p_img))
    print("Parity check passed on all QC pages.")

    def py_diff_all():
        for pg in pages:
            rust_project._py_build_cleaned_patch_rgba(pg["cleaned_arr"], pg["orig_arr"])

    def rs_diff_all():
        for pg in pages:
            rust_project.build_cleaned_patch_rgba(pg["cleaned_arr"], pg["orig_arr"])

    def py_encode_all():
        for pg in pages:
            kind, info = rust_project._py_build_cleaned_patch_rgba(pg["cleaned_arr"], pg["orig_arr"])
            if kind == "patch" and info is not None:
                _encode_webp_bytes(Image.fromarray(info[4], "RGBA"))

    def rs_encode_all():
        for pg in pages:
            kind, info = rust_project.build_cleaned_patch_rgba(pg["cleaned_arr"], pg["orig_arr"])
            if kind == "patch" and info is not None:
                _encode_webp_bytes(Image.fromarray(info[4], "RGBA"))

    def py_apply_all():
        for pg in pages:
            rust_project._py_apply_cleaned_patch(pg["orig_rgb"], pg["patch_img"], pg["x"], pg["y"])

    def rs_apply_all():
        for pg in pages:
            rust_project.apply_cleaned_patch(pg["orig_rgb"], pg["patch_img"], pg["x"], pg["y"])

    def py_decode_all():
        for pg in pages:
            pm = pg["rec"]["cleaned_patch"]
            pi = _decode_image_blob(pm, mode="RGBA")
            rust_project._py_apply_cleaned_patch(pg["orig_rgb"], pi, int(pm["x"]), int(pm["y"]))

    def rs_decode_all():
        for pg in pages:
            pm = pg["rec"]["cleaned_patch"]
            pi = _decode_image_blob(pm, mode="RGBA")
            rust_project.apply_cleaned_patch(pg["orig_rgb"], pi, int(pm["x"]), int(pm["y"]))

    print("\n--- Batch 4A: cleaned_patch (10 QC pages, 1 warmup + 5 repeats) ---")
    _fmt_row("build_cleaned_patch_rgba", _bench(py_diff_all), _bench(rs_diff_all))
    _fmt_row("encode_cleaned_state (+WebP)", _bench(py_encode_all), _bench(rs_encode_all))
    _fmt_row("apply_cleaned_patch", _bench(py_apply_all), _bench(rs_apply_all))
    _fmt_row("decode_cleaned_image (+WebP)", _bench(py_decode_all), _bench(rs_decode_all))

    # Batch 4B: BatchSaveWorker serial vs 4-worker parallel export
    class BenchApp:
        @staticmethod
        def get_current_data_key(path=None, page=-1):
            return path

        @staticmethod
        def draw_single_area(painter: QPainter, area_obj, pil_img, for_saving=False, settings=None):
            painter.setPen(QColor("#000000"))
            painter.drawText(area_obj.get_text_rect(), 0, area_obj.text)

    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        ser_dir = td_path / "ser"
        par_dir = td_path / "par"
        ser_dir.mkdir()
        par_dir.mkdir()

        def setup_dir(target_dir: Path):
            paths = []
            tdata = {}
            for pg in pages:
                p = target_dir / pg["name"]
                if not p.exists():
                    pg["orig_rgb"].save(p, format="JPEG", quality=95)
                paths.append(str(p))
                tdata[str(p)] = {
                    "areas": pg["areas"],
                    "cleaned_patch": pg["rec"]["cleaned_patch"],
                }
            return paths, tdata

        s_paths, s_td = setup_dir(ser_dir)
        p_paths, p_td = setup_dir(par_dir)

        print("\n--- Batch 4B: BatchSaveWorker & CBZ (10 QC pages, 1 warmup + 5 repeats) ---")
        for fmt, quality, ext in (("WEBP", 100, ".webp"), ("PNG", -1, ".png")):
            def run_ser():
                BatchSaveWorker(BenchApp(), s_paths, fmt=fmt, quality=quality, typeset_data=s_td, max_workers=1).run()

            def run_par():
                BatchSaveWorker(BenchApp(), p_paths, fmt=fmt, quality=quality, typeset_data=p_td, max_workers=4).run()

            st = _bench(run_ser)
            pt = _bench(run_par)
            for pg in pages:
                stem = Path(pg["name"]).stem
                b1 = (ser_dir / f"{stem}_typeset{ext}").read_bytes()
                b2 = (par_dir / f"{stem}_typeset{ext}").read_bytes()
                assert b1 == b2, f"Byte mismatch on {stem}{ext}"
            _fmt_row(f"BatchSave {fmt} (1w vs 4w)", st, pt)

        webp_files = [str(par_dir / f"{Path(pg['name']).stem}_typeset.webp") for pg in pages]
        cbz_def = td_path / "def.cbz"
        cbz_sto = td_path / "sto.cbz"
        st_def = _bench(lambda: write_typeset_cbz(webp_files, str(cbz_def), compress_type=zipfile.ZIP_DEFLATED))
        st_sto = _bench(lambda: write_typeset_cbz(webp_files, str(cbz_sto), compress_type=zipfile.ZIP_STORED))
        _fmt_row("write_typeset_cbz (DEF vs STORED)", st_def, st_sto)
        print(f"CBZ size: DEFLATED={cbz_def.stat().st_size:,} B, STORED={cbz_sto.stat().st_size:,} B")


if __name__ == "__main__":
    main()

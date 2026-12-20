"""Batch 6 memory-leak test (20 cycles) and 100-page large-chapter stress test."""

from __future__ import annotations

import argparse
import gc
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from time import perf_counter
import zipfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("HF_HUB_OFFLINE", "1")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import torch  # Windows DLL order
import cv2
import numpy as np
from PIL import Image
import psutil
from PyQt5.QtGui import QColor, QFontDatabase, QPainter, QPolygon
from PyQt5.QtWidgets import QApplication

from src.core import rust_geometry as rg
from src.core import rust_imaging as ri
from src.core.page_pipeline import prefetch_pages
from src.core.project_archive import (
    decode_cleaned_image,
    encode_cleaned_state,
    read_project_archive,
    write_project_archive,
    write_typeset_cbz,
)
from src.core.rust_bridge import get_rust_backend_status
from src.core.workers import BatchSaveWorker
from src.ui.main_window import FullPageTranslateWorker, TypesetArea


REPO_ROOT = Path(__file__).resolve().parents[1]
QC_ARCHIVE = REPO_ROOT / "Manga" / "QC_auto" / "QC_auto.manga_proj"


def _load_qc_pages():
    data, _ = read_project_archive(str(QC_ARCHIVE))
    pages = []
    for name, rec in sorted(data["typeset_data"].items()):
        path = QC_ARCHIVE.parent / name
        bgr = cv2.imread(str(path))
        orig_rgb = Image.fromarray(bgr[:, :, ::-1], "RGB")
        cleaned_rgb = decode_cleaned_image(rec, orig_pil=orig_rgb)
        areas = [TypesetArea.from_payload(a) for a in rec["areas"]]
        polygons = [a.get_cleanup_polygon() or QPolygon(a.get_cleanup_rect()) for a in areas]
        rects = [a.get_text_rect() for a in areas]
        rect_tuples = [r.getRect() for r in rects]
        pages.append(
            {
                "name": name,
                "path": path,
                "bgr": bgr,
                "orig_rgb": orig_rgb,
                "cleaned_rgb": cleaned_rgb,
                "rec": rec,
                "areas": areas,
                "polygons": polygons,
                "rects": rects,
                "rect_tuples": rect_tuples,
            }
        )
    return data, pages


def run_memory_leak_test(data: dict, pages: list[dict], cycles: int = 20) -> dict:
    proc = psutil.Process()
    rss_by_cycle: dict[int, float] = {}
    with tempfile.TemporaryDirectory(prefix="mt-leak-") as td:
        tmp_proj = Path(td) / "leak.manga_proj"
        for cycle in range(1, cycles + 1):
            snap_td = {}
            for pg in pages:
                worker = FullPageTranslateWorker(None, str(pg["path"]), data["settings"], False)
                mask = worker._build_text_pixel_mask(
                    pg["bgr"], pg["polygons"], expanded_rects=pg["rects"]
                )
                _ = ri.extract_page_inpaint_rois(mask, 24)
                _ = ri.merge_boxes_into_rois(mask, margin=80, min_size=160)
                _ = ri.composite_unmasked(pg["bgr"], mask, pg["bgr"])
                state = encode_cleaned_state(pg["cleaned_rgb"], orig_pil=pg["orig_rgb"])
                rebuilt = decode_cleaned_image(state, orig_pil=pg["orig_rgb"])
                assert rebuilt is not None
                snap_td[str(pg["path"])] = {"areas": pg["rec"]["areas"], **state}
                del worker, mask, state, rebuilt
            snap = dict(data)
            snap["project_dir"] = str(QC_ARCHIVE.parent)
            snap["current_image_path"] = str(pages[0]["path"])
            snap["typeset_data"] = snap_td
            write_project_archive(str(tmp_proj), snap, convert_legacy=False)
            loaded, fmt = read_project_archive(str(tmp_proj))
            assert fmt == "zip" and len(loaded["typeset_data"]) == len(pages)
            del snap_td, snap, loaded
            gc.collect()
            if cycle in (1, 3, 10, 15, cycles):
                rss_mib = round(proc.memory_info().rss / (1024 * 1024), 2)
                rss_by_cycle[cycle] = rss_mib
                print(f"[LEAK] cycle={cycle:2d}/{cycles} rss={rss_mib:.2f} MiB", flush=True)

    drift_mib = round(rss_by_cycle[cycles] - rss_by_cycle[3], 2)
    slope = round(drift_mib / max(1, cycles - 3), 3)
    print(f"[LEAK] drift(c3->c{cycles})={drift_mib:+.2f} MiB ({slope:+.3f} MiB/cycle)", flush=True)
    return {
        "cycles": cycles,
        "rss_mib_by_cycle": rss_by_cycle,
        "drift_c3_to_end_mib": drift_mib,
        "slope_mib_per_cycle": slope,
        "passed": drift_mib < 15.0 and slope < 0.5,
    }


def run_100_page_stress_test(data: dict, pages: list[dict]) -> dict:
    proc = psutil.Process()
    timings: dict[str, float] = {}
    with tempfile.TemporaryDirectory(prefix="mt-stress100-") as td:
        root = Path(td)
        img_paths: list[Path] = []
        typeset_data: dict[str, dict] = {}
        all_rects = []
        for idx in range(100):
            src = pages[idx % len(pages)]
            dest = root / f"{idx + 1:03d}.jpg"
            shutil.copy2(src["path"], dest)
            img_paths.append(dest)
            typeset_data[str(dest)] = {
                "areas": src["areas"],
                "cleaned_patch": src["rec"]["cleaned_patch"],
            }
            all_rects.extend(src["rect_tuples"])

        # 1. Geometry + Mask (100 pages, 720 areas)
        t0 = perf_counter()
        _ = rg.cluster_text_boxes(all_rects[:400], 836, 1200)
        _ = rg.dedupe_region_indices(all_rects[:400])
        _ = rg.partition_bubble_rects(all_rects[:400], all_rects[:400], [(0, 0, 836, 1200)] * 20)
        _ = rg.check_rect_collisions(all_rects[:400])
        for idx in range(100):
            src = pages[idx % len(pages)]
            worker = FullPageTranslateWorker(None, str(img_paths[idx]), data["settings"], False)
            mask = worker._build_text_pixel_mask(
                src["bgr"], src["polygons"], expanded_rects=src["rects"]
            )
            assert mask.shape[:2] == src["bgr"].shape[:2]
        timings["geometry_and_mask_100p_s"] = round(perf_counter() - t0, 3)

        # 2. Archive write + read-back integrity (100 pages)
        proj_path = root / "chapter_100.manga_proj"
        snap = dict(data)
        snap["project_dir"] = str(root)
        snap["current_image_path"] = str(img_paths[0])
        snap["typeset_data"] = typeset_data
        t1 = perf_counter()
        write_project_archive(str(proj_path), snap, convert_legacy=False)
        loaded, fmt = read_project_archive(str(proj_path))
        timings["archive_save_load_100p_s"] = round(perf_counter() - t1, 3)
        assert fmt == "zip" and len(loaded["typeset_data"]) == 100
        # Spot-decode first, middle, last page
        for key in ("001.jpg", "050.jpg", "100.jpg"):
            img_dec = decode_cleaned_image(loaded["typeset_data"][key], orig_path=str(root / key))
            assert img_dec is not None and img_dec.size == (836, 1200)

        # 3. Parallel BatchSaveWorker WEBP export (100 pages, max_workers=4)
        class BenchApp:
            @staticmethod
            def get_current_data_key(path=None, page=-1):
                return path

            @staticmethod
            def draw_single_area(painter: QPainter, area_obj, pil_img, for_saving=False, settings=None):
                painter.setPen(QColor("#000000"))
                painter.drawText(area_obj.get_text_rect(), 0, area_obj.text)

        saved_files: list[str] = []
        errors: list[str] = []
        worker_bs = BatchSaveWorker(
            BenchApp(),
            [str(p) for p in img_paths],
            fmt="WEBP",
            quality=100,
            typeset_data=typeset_data,
            max_workers=4,
        )
        worker_bs.signals.file_saved.connect(saved_files.append)
        worker_bs.signals.error.connect(errors.append)
        t2 = perf_counter()
        worker_bs.run()
        timings["batch_export_webp_100p_4w_s"] = round(perf_counter() - t2, 3)
        assert errors == [], errors[:5]
        assert len(saved_files) == 100
        assert list(root.glob("*.tmp")) == []

        # 4. 100-page CBZ export (ZIP_STORED)
        webp_paths = [str(root / f"{idx + 1:03d}_typeset.webp") for idx in range(100)]
        cbz_path = root / "chapter_100.cbz"
        t3 = perf_counter()
        assert write_typeset_cbz(webp_paths, str(cbz_path)) == 100
        timings["cbz_stored_100p_s"] = round(perf_counter() - t3, 3)
        with zipfile.ZipFile(cbz_path, "r") as zf:
            names = zf.namelist()
            assert len(names) == 100 and names[0].startswith("0001_") and names[-1].startswith("0100_")

        # 5. 100-page bounded prefetch ordering & cancellation check
        t4 = perf_counter()
        seen_order = []
        for idx, decoded_fut, _ in prefetch_pages(
            [str(p) for p in img_paths],
            {"performance_mode": "performance"},
            cancelled=lambda: False,
        ):
            img = decoded_fut.result()
            assert img.size == (836, 1200)
            seen_order.append(idx)
        timings["prefetch_decode_100p_s"] = round(perf_counter() - t4, 3)
        assert seen_order == list(range(100))

        # Cancellation stops cleanly
        cancel_at = {"n": 0}
        for _ in prefetch_pages(
            [str(p) for p in img_paths],
            {"performance_mode": "performance"},
            cancelled=lambda: cancel_at["n"] >= 5,
        ):
            cancel_at["n"] += 1
        assert cancel_at["n"] == 5

        mem = proc.memory_info()
        result = {
            "pages": 100,
            "areas": len(all_rects),
            "timings_s": timings,
            "proj_size_bytes": proj_path.stat().st_size,
            "cbz_size_bytes": cbz_path.stat().st_size,
            "rss_end_mib": round(mem.rss / (1024 * 1024), 1),
            "peak_wset_mib": round(getattr(mem, "peak_wset", mem.rss) / (1024 * 1024), 1),
            "passed": True,
        }
        print("[STRESS-100]", json.dumps(result), flush=True)
        return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    app = QApplication.instance() or QApplication([])
    font_path = REPO_ROOT / "src" / "fonts" / "CC Wild Words Roman.ttf"
    if font_path.is_file():
        QFontDatabase.addApplicationFont(str(font_path))

    status = get_rust_backend_status()
    assert status == {"state": "ready", "version": "0.4.0"}, status
    data, pages = _load_qc_pages()
    leak = run_memory_leak_test(data, pages, cycles=20)
    stress = run_100_page_stress_test(data, pages)
    payload = {"rust_status": status, "memory_leak": leak, "stress_100_pages": stress}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    assert leak["passed"], f"Memory leak check failed: {leak}"
    assert stress["passed"]
    print(f"Saved stress report to {args.out}")


if __name__ == "__main__":
    main()

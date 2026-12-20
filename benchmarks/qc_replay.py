"""Replay a trusted local QC archive in a disposable worktree, without OCR/TL calls."""
from time import perf_counter

started = perf_counter()
import hashlib
import json
import os
from pathlib import Path
import sys
from collections import Counter

os.environ.update(QT_QPA_PLATFORM="offscreen", HF_HUB_OFFLINE="1")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import torch  # Load Windows DLLs before Qt.
import cv2
import psutil
from PyQt5.QtGui import QColor, QFontDatabase, QImage, QPainter, QPolygon
from PyQt5.QtWidgets import QApplication
from src.core.rust_bridge import get_rust_backend_status
from src.core.project_archive import read_project_archive, write_project_archive, decode_cleaned_image
from src.ui.main_window import MangaOCRApp, FullPageTranslateWorker, TypesetArea


def digest(data):
    return hashlib.sha256(data).hexdigest()


def replay(window, project, output):
    begin = perf_counter()
    times = Counter()
    signatures = {}
    data, _ = read_project_archive(str(project))
    records = data["typeset_data"]
    config = dict(data["settings"], font=TypesetArea.font_from_dict(data["typeset_font"]),
                  color=QColor(data["typeset_color"]))
    times["read"] = perf_counter() - begin
    snapshot = {}
    for name, record in sorted(records.items()):
        path = project.parent / name
        if path.resolve().parent != project.parent:
            raise ValueError(name)
        snapshot[str(path)] = record
        bg = decode_cleaned_image(record, orig_path=str(path))
        source = [TypesetArea.from_payload(item) for item in record["areas"]]
        polygons = [a.get_cleanup_polygon() or QPolygon(a.get_cleanup_rect()) for a in source]
        rects = [a.get_text_rect() for a in source]
        worker = FullPageTranslateWorker(window, str(path), config, False)
        orig = cv2.imread(str(path))
        t = perf_counter()
        mask = worker._build_text_pixel_mask(orig, polygons, expanded_rects=rects)
        times["mask"] += perf_counter() - t
        t = perf_counter()
        areas = [window._build_full_page_area(dict(
            polygon=poly, rect=rect, text=a.text, original_text=a.original_text,
            settings=config, page_width=bg.width), page_cleaned=True)
            for a, poly, rect in zip(source, polygons, rects)]
        img = QImage(bg.tobytes(), *bg.size, bg.width * 3, QImage.Format_RGB888).copy()
        painter = QPainter(img)
        try:
            for area in areas:
                window._draw_single_area_impl(painter, area, bg, True, config)
        finally:
            painter.end()
        times["layout_draw"] += perf_counter() - t
        dest = output / (path.stem + "_typeset.webp")
        t = perf_counter()
        if not img.save(str(dest), "WEBP", 100):
            raise IOError(dest)
        times["export"] += perf_counter() - t
        geometry = [(a.get_text_rect().getRect(), a.get_font().toString(), a.text) for a in areas]
        signatures[name] = dict(count=len(areas), mask=digest(mask.tobytes()),
                                layout=digest(json.dumps(geometry).encode()), webp=digest(dest.read_bytes()))
    target = output / "test.manga_proj"
    data.update(project_dir=str(project.parent), image_order=list(snapshot),
                current_image_path=next(iter(snapshot)), typeset_data=snapshot)
    t = perf_counter()
    write_project_archive(str(target), data)
    times["save"] = perf_counter() - t
    check, _ = read_project_archive(str(target))
    for name, record in records.items():
        restored = check["typeset_data"][name]
        if restored["areas"] != record["areas"] or restored.get("cleaned_patch") != record.get("cleaned_patch"):
            raise ValueError(f"Archive mismatch: {name}")
    times["total"] = perf_counter() - begin
    return signatures, {k: round(v * 1000, 2) for k, v in times.items()}


def main(project, output):
    output.mkdir(parents=True, exist_ok=False)
    app = QApplication([])
    if QFontDatabase.addApplicationFont("src/fonts/CC Wild Words Roman.ttf") < 0:
        raise RuntimeError("Missing QC font")
    extension = get_rust_backend_status()
    window = MangaOCRApp()
    window.autosave_timer.stop()
    window.autosave_enabled = False
    window.show()
    app.processEvents()
    process = psutil.Process()
    result = dict(extension=extension, startup_s=perf_counter() - started, dpi=window.logicalDpiX(),
                  idle_mib=process.memory_info().rss / 2**20, runs_ms=[])
    result["pages"], _ = replay(window, project, output)
    for _ in range(5):
        pages, times = replay(window, project, output)
        if pages != result["pages"]:
            raise ValueError("Replay changed after warmup")
        result["runs_ms"].append(times)
    result["peak_mib"] = process.memory_info().peak_wset / 2**20
    (output / "results.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    window.close()


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())

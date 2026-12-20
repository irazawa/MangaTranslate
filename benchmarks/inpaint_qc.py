"""Freeze full-page cleanup masks and benchmark local inpainting in fresh processes."""
import argparse
import hashlib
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
from PIL import Image
import psutil

from src.core.inpaint import InpaintEngineManager


def prepare(root, project):
    from PyQt5.QtWidgets import QApplication
    from PyQt5.QtGui import QPolygon
    from src.core.project_archive import read_project_archive
    from src.ui.main_window import FullPageTranslateWorker, TypesetArea
    app = QApplication.instance() or QApplication([])
    data, _ = read_project_archive(str(project))
    root.mkdir(parents=True)
    pages = []
    for name, record in sorted(data["typeset_data"].items()):
        path = project.parent / name
        if path.resolve().parent != project.parent or not path.stem.isdigit():
            raise ValueError(name)
        areas = [TypesetArea.from_payload(a) for a in record["areas"]]
        worker = FullPageTranslateWorker(None, str(path), data["settings"], False)
        bgr = cv2.imread(str(path))
        mask = worker._build_text_pixel_mask(
            bgr, [a.get_cleanup_polygon() or QPolygon(a.get_cleanup_rect()) for a in areas],
            expanded_rects=[a.get_text_rect() for a in areas])
        # Include pixels normally handled by direct fill so every method sees the same original.
        direct = getattr(worker, "_direct_bubble_cleaned_bgr", None)
        mask = mask.copy()
        if direct is not None:
            mask[np.any(direct != bgr, axis=2)] = 255
        mask = (mask > 127).astype(np.uint8) * 255
        if not mask.any():
            raise ValueError(f"Empty mask: {name}")
        Image.fromarray(bgr[:, :, ::-1]).save(root / (path.stem + ".png"))
        Image.fromarray(mask).save(root / (path.stem + "-mask.png"))
        pages.append(dict(page=path.stem, areas=[a.get_cleanup_rect().getRect() for a in areas],
                          pixels=int(np.count_nonzero(mask)), sha256=hashlib.sha256(mask).hexdigest()))
        print(name, pages[-1]["pixels"], flush=True)
    (root / "pages.json").write_text(json.dumps(pages, indent=2))


def measure(root, engine, device):
    from src.core.config import SETTINGS
    SETTINGS["performance"] = {"compute_device": device}
    mgr = InpaintEngineManager()
    out = root / (engine + "-" + device)
    out.mkdir()
    results = []
    for item in json.loads((root / "pages.json").read_text()):
        page = item["page"]
        source = Image.open(root / (page + ".png")).convert("RGB")
        mask = Image.open(root / (page + "-mask.png")).convert("L")
        if hashlib.sha256(mask.tobytes()).hexdigest() != item["sha256"]:
            raise ValueError("Mask changed")
        audit = []
        start = perf_counter()
        kwargs = {"audit": audit} if engine == "smart_auto" else {}
        result = mgr.inpaint(source, mask, engine, device=device, auto_download=False, **kwargs)
        elapsed = perf_counter() - start
        if engine != "smart_auto" and mgr.loaded_engine_key[-1] != device:
            raise RuntimeError(f"Unexpected backend: {mgr.loaded_engine_key}")
        changed = np.any(np.asarray(source) != np.asarray(result), axis=2)
        outside = int(np.count_nonzero(changed & (np.asarray(mask) == 0)))
        if outside:
            raise ValueError(f"{outside} pixels outside mask on {page}")
        result.save(out / (page + ".png"))
        mem = psutil.Process().memory_info()
        results.append(dict(page=page, seconds=round(elapsed, 4), outside=outside,
                            changed=int(changed.sum()), audit=audit,
                            peak_mib=round(getattr(mem, "peak_wset", mem.rss) / 2**20, 1)))
        print(engine, page, round(elapsed, 3), flush=True)
        (out / "results.json").write_text(json.dumps(results, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("engine", choices=["prepare", "big_lama", "lama_large", "aot", "manga_inpaintor", "migan", "smart_auto"])
    parser.add_argument("--device", choices=["cpu", "directml", "cuda"], default="cpu")
    args = parser.parse_args()
    if args.engine == "prepare":
        prepare(args.root, Path("Manga/QC_auto/QC_auto.manga_proj").resolve())
    else:
        measure(args.root, args.engine, args.device)

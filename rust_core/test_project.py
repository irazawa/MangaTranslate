"""Tests for Batch 4 (Project & Export Engine): Rust/Python parity, safety, and export."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import zipfile

import numpy as np
from PIL import Image
import pytest
from PyQt5.QtCore import QRect
from PyQt5.QtGui import QColor, QFont, QImage, QPainter
from PyQt5.QtWidgets import QApplication

from src.core import project_archive, rust_project, workers
from src.core.project_archive import (
    PROJECT_SCHEMA_VERSION,
    ProjectWriteBusyError,
    ProjectWriteCancelledError,
    collect_typeset_export_files,
    decode_cleaned_image,
    encode_cleaned_state,
    is_project_write_active,
    read_project_archive,
    write_project_archive,
    write_typeset_cbz,
    write_typeset_pdf,
)
from src.core.rust_bridge import rust_enabled
from src.core.workers import ArchiveExportWorker, BatchSaveWorker, ProjectSaveWorker
from src.ui.main_window import TypesetArea


REPO_ROOT = Path(__file__).resolve().parents[1]
QC_ARCHIVE = REPO_ROOT / "Manga" / "QC_auto" / "QC_auto.manga_proj"


@pytest.fixture(scope="module")
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _make_rgb(width: int = 120, height: int = 100, seed: int = 7) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return rng.integers(0, 256, size=(height, width, 3), dtype=np.uint8)


def _make_snapshot(project_dir: Path, img_path: Path, cleaned_pil: Image.Image, orig_pil: Image.Image) -> dict:
    area = TypesetArea(
        QRect(12, 16, 60, 32),
        "Halo dunia",
        QFont("Arial", 13),
        QColor("#112233"),
    )
    area.original_text = "こんにちは"
    area.text_orientation = "horizontal"
    redo_area = TypesetArea(
        QRect(20, 48, 50, 28),
        "Cadangan",
        QFont("Arial", 11),
        QColor("#334455"),
    )
    state = encode_cleaned_state(cleaned_pil, orig_pil=orig_pil)
    return {
        "project_dir": str(project_dir),
        "current_image_path": str(img_path),
        "current_pdf_page": -1,
        "typeset_data": {
            str(img_path): {
                "areas": [area],
                "redo": [redo_area],
                **state,
            }
        },
        "history_entries": [{"id": 1, "original": "こんにちは", "translated": "Halo dunia"}],
        "proofreader_entries": [{"page": img_path.name, "note": "OK"}],
        "quality_entries": [{"page": img_path.name, "score": 1.0}],
        "history_counter": 1,
        "typeset_font": TypesetArea.font_to_dict(QFont("Arial", 12)),
        "typeset_color": "#112233",
        "settings": {"general": {"save_format": "WEBP"}},
        "app_version": "14.9.9.15",
    }


def test_patch_build_and_apply_parity_edge_cases(monkeypatch):
    if not rust_enabled("project"):
        pytest.skip("Rust project module disabled or unavailable")

    orig = _make_rgb(160, 120, seed=1)
    # 1. Identical -> unchanged
    assert rust_project.build_cleaned_patch_rgba(orig, orig) == ("unchanged", None)
    assert rust_project._py_build_cleaned_patch_rgba(orig, orig) == ("unchanged", None)

    # 2. Single pixel & sparse multi-box
    for mode_name in ("single", "multi", "near_limit"):
        clean = orig.copy()
        if mode_name == "single":
            clean[45, 77] = [255, 0, 128]
        elif mode_name == "multi":
            clean[10:30, 15:40] = 250
            clean[60:82, 90:130] = [5, 100, 200]
        else:
            # >85% area changed -> full fallback
            clean[2:118, 2:158] = (clean[2:118, 2:158].astype(np.int16) ^ 0x1F).astype(np.uint8)

        rs_kind, rs_val = rust_project.build_cleaned_patch_rgba(clean, orig)
        py_kind, py_val = rust_project._py_build_cleaned_patch_rgba(clean, orig)
        assert rs_kind == py_kind
        if rs_kind == "patch":
            assert rs_val[:4] == py_val[:4]
            assert np.array_equal(rs_val[4], py_val[4])
            # Round-trip composite parity
            x1, y1, _pw, _ph, rgba = rs_val
            base_img = Image.fromarray(orig, "RGB")
            patch_img = Image.fromarray(rgba, "RGBA")
            rs_out = rust_project.apply_cleaned_patch(base_img, patch_img, x1, y1)
            py_out = rust_project._py_apply_cleaned_patch(base_img, patch_img, x1, y1)
            assert np.array_equal(np.asarray(rs_out), np.asarray(clean))
            assert np.array_equal(np.asarray(rs_out), np.asarray(py_out))
        else:
            assert rs_val is None and py_val is None

    # 3. Strided non-contiguous input views
    big_clean = _make_rgb(320, 240, seed=2)
    big_orig = big_clean.copy()
    big_clean[20:60:2, 30:100:2] = [10, 220, 30]
    s_clean = big_clean[::2, ::2]
    s_orig = big_orig[::2, ::2]
    assert not s_clean.flags["C_CONTIGUOUS"]
    rs_kind, rs_val = rust_project.build_cleaned_patch_rgba(s_clean, s_orig)
    py_kind, py_val = rust_project._py_build_cleaned_patch_rgba(s_clean, s_orig)
    assert rs_kind == py_kind == "patch"
    assert rs_val[:4] == py_val[:4]
    assert np.array_equal(rs_val[4], py_val[4])

    # 4. Negative/clipped offsets + semi-transparent alpha blending (0, 1..254, 255)
    base_img = Image.fromarray(_make_rgb(64, 48, seed=4), "RGB")
    rng = np.random.default_rng(9)
    patch_arr = rng.integers(0, 256, size=(30, 40, 4), dtype=np.uint8)
    patch_arr[0, :, 3] = 0
    patch_arr[1, :, 3] = 255
    patch_arr[2, :, 3] = np.arange(1, 41, dtype=np.uint8)
    patch_img = Image.fromarray(patch_arr, "RGBA")
    for ox, oy in ((-10, -5), (45, 30), (-5, 25), (100, 100), (0, 0)):
        rs_out = rust_project.apply_cleaned_patch(base_img, patch_img, ox, oy)
        py_out = rust_project._py_apply_cleaned_patch(base_img, patch_img, ox, oy)
        assert np.array_equal(np.asarray(rs_out), np.asarray(py_out))


def test_patch_parity_on_qc_archive():
    if not rust_enabled("project") or not QC_ARCHIVE.is_file():
        pytest.skip("Rust project module or QC archive unavailable")
    data, _ = read_project_archive(str(QC_ARCHIVE))
    checked = 0
    for name, rec in sorted(data["typeset_data"].items()):
        orig_path = QC_ARCHIVE.parent / name
        if not orig_path.is_file():
            continue
        with Image.open(orig_path) as im:
            orig_rgb = im.convert("RGB")
        cleaned_rgb = decode_cleaned_image(rec, orig_pil=orig_rgb)
        if cleaned_rgb is None:
            continue
        a_clean = np.asarray(cleaned_rgb, dtype=np.uint8)
        a_orig = np.asarray(orig_rgb, dtype=np.uint8)
        rs_kind, rs_val = rust_project.build_cleaned_patch_rgba(a_clean, a_orig)
        py_kind, py_val = rust_project._py_build_cleaned_patch_rgba(a_clean, a_orig)
        assert rs_kind == py_kind
        if rs_kind == "patch":
            assert rs_val[:4] == py_val[:4]
            assert np.array_equal(rs_val[4], py_val[4])
            x, y, _pw, _ph, rgba = rs_val
            p_img = Image.fromarray(rgba, "RGBA")
            assert np.array_equal(
                np.asarray(rust_project.apply_cleaned_patch(orig_rgb, p_img, x, y)),
                np.asarray(rust_project._py_apply_cleaned_patch(orig_rgb, p_img, x, y)),
            )
        checked += 1
    assert checked >= 1


def test_cross_read_v5_rust_and_python(tmp_path):
    img_path = tmp_path / "page1.png"
    orig_arr = _make_rgb(160, 200, seed=12)
    Image.fromarray(orig_arr, "RGB").save(img_path, format="PNG")
    with Image.open(img_path) as im:
        disk_orig = im.convert("RGB")
    cleaned_arr = np.array(disk_orig, copy=True)
    cleaned_arr[20:70, 30:110] = 255
    cleaned_pil = Image.fromarray(cleaned_arr, "RGB")

    rs_proj = tmp_path / "rs_saved.manga_proj"
    py_proj = tmp_path / "py_saved.manga_proj"

    snap = _make_snapshot(tmp_path, img_path, cleaned_pil, disk_orig)
    write_project_archive(str(rs_proj), snap, convert_legacy=True)

    # Read Rust-saved archive in a clean subprocess with Rust disabled, and write py_proj there
    code = r"""
import json, os, sys
from pathlib import Path
import numpy as np
from PIL import Image
sys.path.insert(0, os.getcwd())
from src.core.rust_bridge import rust_enabled
from src.core.project_archive import PROJECT_SCHEMA_VERSION, read_project_archive, decode_cleaned_image, write_project_archive
assert not rust_enabled("project")
rs_proj, py_proj, img_path = sys.argv[1], sys.argv[2], sys.argv[3]
data, fmt = read_project_archive(rs_proj)
assert fmt == "zip"
assert data["schema_version"] == PROJECT_SCHEMA_VERSION == 5
rec = data["typeset_data"]["page1.png"]
rebuilt = decode_cleaned_image(rec, orig_path=img_path)
assert rebuilt is not None
assert rec["areas"][0]["text"] == "Halo dunia"
assert rec["areas"][0]["original_text"] == "こんにちは"
assert rec["redo"][0]["text"] == "Cadangan"
assert data["history_counter"] == 1
# Re-save under Python-only mode
snap = dict(data)
snap["project_dir"] = str(Path(img_path).parent)
snap["current_image_path"] = img_path
snap["typeset_data"] = {img_path: rec}
write_project_archive(py_proj, snap, convert_legacy=True)
print(json.dumps({"shape": list(np.asarray(rebuilt).shape), "sum": int(np.asarray(rebuilt).sum())}))
"""
    env = os.environ.copy()
    env["MANGATRANSLATE_DISABLE_RUST"] = "1"
    env["QT_QPA_PLATFORM"] = "offscreen"
    proc = subprocess.run(
        [sys.executable, "-c", code, str(rs_proj), str(py_proj), str(img_path)],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    info = json.loads(proc.stdout.strip())
    assert info["sum"] == int(cleaned_arr.sum())

    # Now read Python-saved archive back with Rust active
    rs_loaded, fmt2 = read_project_archive(str(py_proj))
    assert fmt2 == "zip"
    assert rs_loaded["schema_version"] == PROJECT_SCHEMA_VERSION == 5
    rec2 = rs_loaded["typeset_data"]["page1.png"]
    rebuilt2 = decode_cleaned_image(rec2, orig_path=str(img_path))
    assert np.array_equal(np.asarray(rebuilt2), cleaned_arr)
    assert rec2["areas"][0]["text"] == "Halo dunia"
    assert rec2["redo"][0]["text"] == "Cadangan"
    assert rs_loaded["history_entries"][0]["translated"] == "Halo dunia"


def test_single_writer_cancel_and_write_failure_safety(qapp, tmp_path, monkeypatch):
    img_path = tmp_path / "p1.png"
    orig = Image.fromarray(_make_rgb(80, 100, seed=5), "RGB")
    orig.save(img_path)
    cleaned_arr = np.array(orig, copy=True)
    cleaned_arr[10:30, 10:40] = 240
    cleaned = Image.fromarray(cleaned_arr, "RGB")

    target = tmp_path / "project.manga_proj"
    other = tmp_path / "other.manga_proj"
    snap = _make_snapshot(tmp_path, img_path, cleaned, orig)
    write_project_archive(str(target), snap)
    original_bytes = target.read_bytes()

    # 1. Single active writer lock on same path; different path succeeds concurrently
    entered = threading.Event()
    release = threading.Event()
    writer_errors: list[BaseException] = []

    def blocking_cancel():
        if not entered.is_set():
            entered.set()
            release.wait(timeout=5)
        return False

    def first_writer():
        try:
            write_project_archive(str(target), snap, check_cancel=blocking_cancel)
        except BaseException as exc:
            writer_errors.append(exc)

    t = threading.Thread(target=first_writer)
    t.start()
    assert entered.wait(timeout=5)
    assert is_project_write_active(str(target))
    with pytest.raises(ProjectWriteBusyError):
        write_project_archive(str(target), snap)
    # Different path must not be blocked
    write_project_archive(str(other), snap)
    assert other.is_file()
    release.set()
    t.join(timeout=5)
    assert writer_errors == []
    assert not is_project_write_active(str(target))
    original_bytes = target.read_bytes()

    # 2. Cancellation before commit keeps original intact and cleans up .tmp
    hits = {"n": 0}

    def cancel_late():
        hits["n"] += 1
        return hits["n"] >= 3

    with pytest.raises(ProjectWriteCancelledError):
        write_project_archive(str(target), snap, check_cancel=cancel_late)
    assert target.read_bytes() == original_bytes
    assert list(tmp_path.glob("*.tmp")) == []
    assert not is_project_write_active(str(target))

    # 3. ProjectSaveWorker.cancel() emits finished(False, "Project save cancelled.") without error
    worker = ProjectSaveWorker(str(target), snap)
    worker.cancel()
    finished_events = []
    error_events = []
    worker.finished.connect(lambda ok, msg: finished_events.append((ok, msg)))
    worker.error.connect(error_events.append)
    worker.run()
    assert finished_events == [(False, "Project save cancelled.")]
    assert error_events == []
    assert target.read_bytes() == original_bytes
    assert list(tmp_path.glob("*.tmp")) == []

    # 4. Simulated ZipFile write error leaves target intact, removes .tmp, and releases lock
    orig_writestr = zipfile.ZipFile.writestr

    def failing_writestr(self, *args, **kwargs):
        if args and str(args[0]).startswith("assets/"):
            raise OSError("disk full simulation")
        return orig_writestr(self, *args, **kwargs)

    monkeypatch.setattr(zipfile.ZipFile, "writestr", failing_writestr)
    with pytest.raises(OSError, match="disk full simulation"):
        write_project_archive(str(target), snap)
    monkeypatch.setattr(zipfile.ZipFile, "writestr", orig_writestr)

    assert target.read_bytes() == original_bytes
    assert list(tmp_path.glob("*.tmp")) == []
    assert not is_project_write_active(str(target))
    # Retry succeeds cleanly
    write_project_archive(str(target), snap)
    assert zipfile.is_zipfile(target)


def test_batch_save_worker_parallel_parity_error_and_cancel(qapp, tmp_path):
    serial_dir = tmp_path / "serial"
    parallel_dir = tmp_path / "parallel"
    serial_dir.mkdir()
    parallel_dir.mkdir()

    def build_pages(folder: Path):
        paths = []
        td = {}
        for idx in range(5):
            p = folder / f"p{idx + 1}.png"
            arr = _make_rgb(140, 180, seed=100 + idx)
            Image.fromarray(arr, "RGB").save(p)
            paths.append(str(p))
            if idx == 2:
                # A selected page with no overlays must still be exported.
                td[str(p)] = {"areas": []}
            else:
                area = TypesetArea(QRect(15, 20, 90, 40), f"Teks {idx}", QFont("Arial", 12), QColor("#000000"))
                td[str(p)] = {"areas": [area]}
        return paths, td

    class DummyApp:
        @staticmethod
        def get_current_data_key(path=None, page=-1):
            return path

        @staticmethod
        def draw_single_area(painter: QPainter, area_obj, pil_img, for_saving=False, settings=None):
            painter.fillRect(area_obj.get_text_rect(), QColor("#ffffff"))
            painter.setPen(QColor("#000000"))
            painter.drawText(area_obj.get_text_rect(), 0, area_obj.text)

    for fmt, quality, ext in (("WEBP", 100, ".webp"), ("PNG", -1, ".png"), ("JPG", 90, ".jpg")):
        s_paths, s_td = build_pages(serial_dir)
        p_paths, p_td = build_pages(parallel_dir)
        s_saved, s_err = [], []
        p_saved, p_err = [], []

        w_ser = BatchSaveWorker(DummyApp(), s_paths, fmt=fmt, quality=quality, typeset_data=s_td, max_workers=1)
        w_ser.signals.file_saved.connect(s_saved.append)
        w_ser.signals.error.connect(s_err.append)
        w_ser.run()

        w_par = BatchSaveWorker(DummyApp(), p_paths, fmt=fmt, quality=quality, typeset_data=p_td, max_workers=4)
        w_par.signals.file_saved.connect(p_saved.append)
        w_par.signals.error.connect(p_err.append)
        w_par.run()

        assert s_err == [] and p_err == []
        assert s_saved == s_paths
        assert p_saved == p_paths
        for idx in range(1, 6):
            assert (serial_dir / f"p{idx}_typeset{ext}").read_bytes() == (parallel_dir / f"p{idx}_typeset{ext}").read_bytes()
        if fmt == "PNG":
            with Image.open(s_paths[2]) as original, Image.open(serial_dir / "p3_typeset.png") as exported:
                assert original.size == exported.size
                assert original.convert("RGB").tobytes() == exported.convert("RGB").tobytes()
        assert list(parallel_dir.glob("*.tmp")) == []

    # Per-file error isolation
    bad_dir = tmp_path / "bad"
    bad_dir.mkdir()
    good = bad_dir / "good.png"
    Image.fromarray(_make_rgb(80, 80, seed=7), "RGB").save(good)
    missing = bad_dir / "missing.png"
    area = TypesetArea(QRect(5, 5, 40, 20), "Hi", QFont("Arial", 10), QColor("#000000"))
    b_saved, b_err = [], []
    w_bad = BatchSaveWorker(
        DummyApp(),
        [str(missing), str(good)],
        fmt="PNG",
        typeset_data={str(missing): {"areas": [area]}, str(good): {"areas": [area]}},
        max_workers=2,
    )
    w_bad.signals.file_saved.connect(b_saved.append)
    w_bad.signals.error.connect(b_err.append)
    w_bad.run()
    assert len(b_err) == 1
    assert b_saved == [str(good)]

    # Cancellation leaves no .tmp and skips remaining files
    c_saved = []
    w_cancel = BatchSaveWorker(DummyApp(), p_paths, fmt="PNG", typeset_data=p_td, max_workers=2)
    w_cancel.cancel()
    w_cancel.signals.file_saved.connect(c_saved.append)
    w_cancel.run()
    assert c_saved == []
    assert list(parallel_dir.glob("*.tmp")) == []


def test_collect_and_archive_exports_pdf_cbz(qapp, tmp_path):
    pages = []
    for name, suffix in (
        ("page10.png", "_typeset.webp"),
        ("page2.png", "_typeset.jpg"),
        ("page1.png", "_typeset.png"),
        ("page3.png", "_typeset.jpeg"),
    ):
        src = tmp_path / name
        src.write_bytes(b"placeholder")
        pages.append(str(src))
        out = tmp_path / f"{Path(name).stem}{suffix}"
        img = Image.fromarray(_make_rgb(60, 80, seed=len(name)), "RGB")
        fmt = "JPEG" if suffix in ("_typeset.jpg", "_typeset.jpeg") else suffix.split(".")[-1].upper()
        img.save(out, format=fmt)
    pages.append(str(tmp_path / "page1_typeset.png"))  # must be skipped

    collected = collect_typeset_export_files(pages)
    assert [Path(p).name for p in collected] == [
        "page1_typeset.png",
        "page2_typeset.jpg",
        "page3_typeset.jpeg",
        "page10_typeset.webp",
    ]

    pdf_out = tmp_path / "chapter.pdf"
    cbz_out = tmp_path / "chapter.cbz"
    assert write_typeset_pdf(collected, str(pdf_out)) == 4
    assert pdf_out.read_bytes().startswith(b"%PDF-")

    assert write_typeset_cbz(collected, str(cbz_out)) == 4
    with zipfile.ZipFile(cbz_out, "r") as zf:
        assert zf.namelist() == [
            "0001_page1_typeset.png",
            "0002_page2_typeset.jpg",
            "0003_page3_typeset.jpeg",
            "0004_page10_typeset.webp",
        ]
        assert all(info.compress_type == zipfile.ZIP_STORED for info in zf.infolist())

    # Cancel must preserve pre-existing PDF/CBZ and leave zero .tmp files
    orig_pdf = pdf_out.read_bytes()
    orig_cbz = cbz_out.read_bytes()
    w_pdf = ArchiveExportWorker("PDF", collected, str(pdf_out))
    w_pdf.cancel()
    pdf_events = []
    w_pdf.finished.connect(lambda *args: pdf_events.append(args))
    w_pdf.run()
    assert pdf_events == [(False, "PDF", "Export cancelled.", 0)]
    assert pdf_out.read_bytes() == orig_pdf

    w_cbz = ArchiveExportWorker("CBZ", collected, str(cbz_out))
    w_cbz.cancel()
    cbz_events = []
    w_cbz.finished.connect(lambda *args: cbz_events.append(args))
    w_cbz.run()
    assert cbz_events == [(False, "CBZ", "Export cancelled.", 0)]
    assert cbz_out.read_bytes() == orig_cbz
    assert list(tmp_path.glob("*.tmp")) == []


def test_project_fallback_switches_and_runtime_error(monkeypatch):
    orig = _make_rgb(40, 30, seed=1)
    clean = orig.copy()
    clean[5:12, 8:20] = 200

    # Per-module disable
    monkeypatch.setenv("MANGATRANSLATE_DISABLE_RUST_PROJECT", "1")
    assert not rust_enabled("project")
    kind, val = rust_project.build_cleaned_patch_rgba(clean, orig)
    assert kind == "patch"
    assert np.array_equal(
        np.asarray(rust_project.apply_cleaned_patch(Image.fromarray(orig, "RGB"), Image.fromarray(val[4], "RGBA"), val[0], val[1])),
        clean,
    )
    monkeypatch.delenv("MANGATRANSLATE_DISABLE_RUST_PROJECT")

    # Global disable
    monkeypatch.setenv("MANGATRANSLATE_DISABLE_RUST", "1")
    assert not rust_enabled("project")
    assert rust_project.build_cleaned_patch_rgba(clean, orig)[0] == "patch"
    monkeypatch.delenv("MANGATRANSLATE_DISABLE_RUST")

    # Mocked runtime error falls back cleanly
    class BrokenProjectMod:
        @staticmethod
        def diff_cleaned_bbox(*_a, **_kw):
            raise RuntimeError("boom")

        @staticmethod
        def apply_cleaned_patch_into(*_a, **_kw):
            raise RuntimeError("boom")

    monkeypatch.setattr(rust_project, "get_rust_module", lambda _name: BrokenProjectMod())
    b_kind, b_val = rust_project.build_cleaned_patch_rgba(clean, orig)
    py_kind, py_val = rust_project._py_build_cleaned_patch_rgba(clean, orig)
    assert b_kind == py_kind == "patch"
    assert b_val[:4] == py_val[:4]
    assert np.array_equal(b_val[4], py_val[4])
    res = rust_project.apply_cleaned_patch(
        Image.fromarray(orig, "RGB"), Image.fromarray(b_val[4], "RGBA"), b_val[0], b_val[1]
    )
    assert np.array_equal(np.asarray(res), clean)

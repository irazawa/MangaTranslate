"""Offline Batch 5D scheduler checks. Model and network stages are stubbed."""
from pathlib import Path
from threading import Event, get_ident

from PIL import Image
import pytest

from src.core import page_pipeline as pipeline
from src.ui import main_window
from src.ui.main_window import BatchFullPageWorker, FullPageTranslateWorker


@pytest.mark.parametrize("mode,requested,expected", [
    ("eco", 8, 1), ("balanced", 8, 2), ("performance", 0, 4),
    ("custom", 0, 4), ("custom", 9, 8), ("custom", 3, 3),
])
def test_limits(monkeypatch, mode, requested, expected):
    monkeypatch.setattr(pipeline.os, "cpu_count", lambda: 12)
    config = {"performance_mode": mode, "cpu_workers": requested}
    assert pipeline.worker_count(config, 15) == expected
    assert pipeline.worker_count(config, 1) == 1


def test_bounded_and_cancelled(monkeypatch):
    monkeypatch.setattr(pipeline.os, "cpu_count", lambda: 8)
    started = []
    second = Event()
    stop = Event()

    def decode(index):
        started.append(index)
        if index == 1:
            second.set()
        else:
            assert second.wait(5)
        return index

    monkeypatch.setattr(pipeline, "_decode", decode)
    pages = pipeline.prefetch_pages(range(1000), {}, stop.is_set)
    assert next(pages)[1].result() == 0
    stop.set()
    assert list(pages) == []
    assert sorted(started) == [0, 1]


def test_real_batch_order_and_context(monkeypatch, tmp_path):
    root = Path(__file__).resolve().parents[1] / "Manga" / "QC_auto"
    first, last = [str(root / name) for name in ("005.jpg", "008.jpg")]
    if not all(Path(p).exists() for p in (first, last)):
        pytest.skip("Local QC pages unavailable")
    calls, results, totals = [], [], []
    paths = [first, str(tmp_path / "missing.jpg"), last]
    batch = BatchFullPageWorker(object(), paths, {}, False)
    batch.page_finished.connect(lambda path, *_: results.append(path))
    batch.batch_finished.connect(lambda *counts: totals.append(counts))
    monkeypatch.setattr(main_window, "detect_layout_regions", lambda image: [])
    owner = get_ident()

    def infer(worker):
        assert get_ident() == owner
        with Image.open(worker.image_path) as image:
            assert worker._page_pil.tobytes() == image.convert("RGB").tobytes()
        idx = worker._chapter_index
        calls.append((idx, worker._chapter._previous_dialogue(idx)))
        worker._chapter._finish_dialogue(idx, ["src"], ["tr"])
        worker.last_created_areas = [{"text": "tr"}]

    monkeypatch.setattr(FullPageTranslateWorker, "run", infer)
    batch.run()
    assert calls == [(0, []), (2, [("src", "tr")])]
    assert results == [first, last]
    assert totals == [(2, 0, 1)]


def test_cancel_during_inference(monkeypatch):
    calls, totals, layouts = [], [], []
    monkeypatch.setattr(main_window, "detect_layout_regions", layouts.append)
    monkeypatch.setattr(pipeline, "_decode", lambda path: Image.new("RGB", (1, 1)))
    batch = BatchFullPageWorker(object(), ["a", "b", "c"], {}, True)
    batch.batch_finished.connect(lambda *counts: totals.append(counts))

    def infer(worker):
        batch.cancel()
        calls.append((worker.image_path, worker._is_cancelled))

    monkeypatch.setattr(FullPageTranslateWorker, "run", infer)
    batch.run()
    assert not layouts
    assert calls == [("a", True)]
    assert totals == [(0, 0, 0)]


def test_skip_before_decode(monkeypatch):
    class Project:
        def _is_page_already_typeset(self, path):
            return True

    calls, totals = [], []
    monkeypatch.setattr(pipeline, "_decode", calls.append)
    batch = BatchFullPageWorker(Project(), ["done"], {}, False)
    batch.batch_finished.connect(lambda *counts: totals.append(counts))
    batch.run()
    assert not calls
    assert totals == [(0, 1, 0)]


def test_local_detection_overlaps_ordered_ocr(monkeypatch):
    monkeypatch.setattr(pipeline.os, "cpu_count", lambda: 2)
    monkeypatch.setattr(pipeline, "_decode", lambda p: Image.new("RGB", (64, 64), (int(p), 0, 0)))
    active, detected = Event(), Event()
    calls, totals = [], []

    def detect(bgr):
        page = int(bgr[0, 0, 2])
        calls.append(("detect", page))
        if page == 2:
            assert active.wait(4)
            detected.set()
        return [{"class": "text", "xyxy": (8, 8, 40, 40), "score": 0.95}]

    def ocr(worker, *args, **kwargs):
        calls.append(("ocr", int(worker.image_path)))
        if worker.image_path == "1":
            active.set()
            assert detected.wait(4)

    monkeypatch.setattr(main_window, "detect_layout_regions", detect)
    monkeypatch.setattr(FullPageTranslateWorker, "_ocr_polygons_parallel", ocr)
    batch = BatchFullPageWorker(object(), ["1", "2"], {}, False)
    batch._performance = {"performance_mode": "balanced"}
    batch.batch_finished.connect(lambda *counts: totals.append(counts))
    batch.run()
    assert detected.is_set()
    assert [page for kind, page in calls if kind == "detect"] == [1, 2]
    assert [page for kind, page in calls if kind == "ocr"] == [1, 2]
    assert totals == [(0, 2, 0)]


def test_prefetched_detector_error_uses_normal_fallback(monkeypatch):
    monkeypatch.setattr(pipeline, "_decode", lambda p: Image.new("RGB", (16, 16)))
    calls, totals = [], []

    def unavailable(image):
        raise RuntimeError("model unavailable")

    monkeypatch.setattr(main_window, "detect_layout_regions", unavailable)
    monkeypatch.setattr(FullPageTranslateWorker, "_ocr_blocks_morphological",
                        lambda worker, *_: calls.append(worker.image_path))
    batch = BatchFullPageWorker(object(), ["a", "b"], {"ocr_engine": "AI_OCR"}, False)
    batch.batch_finished.connect(lambda *counts: totals.append(counts))
    batch.run()
    assert calls == ["a", "b"]
    assert totals == [(0, 2, 0)]

def test_failed_first_decode_does_not_block_following_pages(monkeypatch):
    ready = Event()
    overlapped, order, totals = [], [], []

    def decode(path):
        if path == "a":
            overlapped.append(ready.wait(3))
            raise OSError("bad page")
        ready.set()
        return Image.new("RGB", (8, 8))

    monkeypatch.setattr(pipeline.os, "cpu_count", lambda: 2)
    monkeypatch.setattr(pipeline, "_decode", decode)
    monkeypatch.setattr(main_window, "detect_layout_regions", lambda image: [])
    monkeypatch.setattr(FullPageTranslateWorker, "run", lambda w: order.append(w._chapter_index))
    batch = BatchFullPageWorker(None, ["a", "b", "c"], {}, False)
    batch._performance = {"performance_mode": "balanced"}
    batch.batch_finished.connect(lambda *args: totals.append(args))
    batch.run()
    assert overlapped == [True]
    assert order == [1, 2]
    assert totals == [(0, 2, 1)]


@pytest.mark.parametrize("mode", ["eco", "balanced", "performance", "custom"])
def test_ordered_stress(mode, monkeypatch):
    monkeypatch.setattr(pipeline, "_decode", lambda path: path)
    cfg = {"performance_mode": mode, "cpu_workers": 8}
    skip = set(range(0, 1000, 11))
    seen = []
    for index, decoded, regions in pipeline.prefetch_pages(
            range(1000), cfg, lambda: False, skip, lambda page: page + 1):
        if index in skip:
            assert decoded is None and regions is None
        else:
            assert decoded.result() == index
            assert regions.result() == index + 1
        seen.append(index)
    assert seen == list(range(1000))

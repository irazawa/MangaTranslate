"""Ordered full-page prefetch. Parallel decoding, one local layout pass at a time."""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
import os

from PIL import Image


def worker_count(performance: dict, total: int) -> int:
    mode = performance.get("performance_mode", "balanced")
    limit = {"eco": 1, "balanced": 2, "performance": 4, "auto": 4}.get(mode, 2)
    if mode == "custom":
        requested = performance.get("cpu_workers")
        limit = min(requested, 8) if isinstance(requested, int) and requested > 0 else 4
    return max(1, min(limit, total, os.cpu_count() or 1))


def _decode(path):
    with Image.open(path) as source:
        return source.convert("RGB")


def prefetch_pages(paths, performance, cancelled, skip=(), detect=None):
    """Yield ordered futures. Detector errors reach the usual OCR fallback."""
    # The current page counts toward the cap. Eco does no lookahead.
    width = min(4, worker_count(performance, len(paths)))
    pending = deque()

    def detect_page(decoded):
        image = decoded.result()
        if not cancelled():
            return detect(image)

    with ThreadPoolExecutor(width, thread_name_prefix="page-decode") as pool, \
            ThreadPoolExecutor(1, thread_name_prefix="page-layout") as layout:
        try:
            next_index = 0
            for _ in paths:
                while next_index < len(paths) and len(pending) < width and not cancelled():
                    decoded = regions = None
                    if next_index not in skip:
                        decoded = pool.submit(_decode, paths[next_index])
                        if detect is not None:
                            regions = layout.submit(detect_page, decoded)
                    pending.append((next_index, decoded, regions))
                    next_index += 1
                if cancelled():
                    break
                yield pending.popleft()
        finally:
            for _, decoded, regions in pending:
                if regions is not None:
                    regions.cancel()
                if decoded is not None:
                    decoded.cancel()

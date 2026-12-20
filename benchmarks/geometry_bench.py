"""Offline benchmark comparing Python vs Rust Hybrid geometry & layout engine."""
import json
from pathlib import Path
import random
import statistics
import sys
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.core import rust_bridge as bridge
from src.core import rust_geometry as rg
from src.core.project_archive import read_project_archive


def _measure(fn, repeats=5):
    fn()  # warmup
    samples = []
    for _ in range(repeats):
        t0 = perf_counter()
        fn()
        samples.append((perf_counter() - t0) * 1000.0)
    return round(statistics.median(samples), 3), round(min(samples), 3), round(max(samples), 3)


def _synthetic_workload():
    rng = random.Random(42)
    text_boxes = [
        (rng.randint(0, 760), rng.randint(0, 1120), rng.randint(18, 90), rng.randint(18, 120))
        for _ in range(400)
    ]
    scores = [rng.random() for _ in range(len(text_boxes))]
    bubbles = [
        (rng.randint(0, 680), rng.randint(0, 1020), rng.randint(90, 220), rng.randint(90, 220))
        for _ in range(500)
    ]
    panels = [
        (rng.randint(0, 400), rng.randint(0, 700), rng.randint(250, 450), rng.randint(250, 500))
        for _ in range(80)
    ]
    return text_boxes, scores, bubbles, panels


def _run_suite(mod, text_boxes, scores, bubbles, panels, qc_pages):
    def call(name, *args):
        return getattr(mod, name)(*args)

    out = {}
    out["cluster"] = call("cluster_text_boxes", text_boxes, 836, 1200, False)
    out["dedupe_area"] = call("dedupe_region_indices", text_boxes, None, 0.6)
    out["dedupe_conf"] = call("dedupe_region_indices", text_boxes, scores, 0.6)
    out["sort"] = call("sort_reading_order_indices", text_boxes, 80)
    out["partition"] = call("partition_bubble_rects", text_boxes, bubbles, panels)
    out["anchor"] = [call("anchor_bubble_rect", b, t) for b, t in zip(bubbles[:400], text_boxes)]
    out["collisions"] = call("check_rect_collisions", text_boxes, 4)
    out["usable"] = [
        call("compute_usable_text_box", tuple(float(v) for v in b), (6.0, 6.0, 6.0, 6.0), 0.84, 24)
        for b in bubbles
    ]
    qc_out = []
    for rects, polys, tlens in qc_pages:
        qc_out.append((
            call("sort_reading_order_indices", rects, 80),
            call("dedupe_region_indices", rects, None, 0.6),
            call("check_rect_collisions", rects, 0),
            [call("anchor_bubble_rect", r, call("polygon_bounding_rect", p)) for r, p in zip(rects, polys)],
            [call("compute_usable_text_box", tuple(float(v) for v in r), (0.0, 0.0, 0.0, 0.0), 0.84, tl) for r, tl in zip(rects, tlens)],
        ))
    out["qc"] = qc_out
    return out


def _py_ns():
    class PyNS:
        pass
    ns = PyNS()
    for name in (
        "cluster_text_boxes",
        "dedupe_region_indices",
        "sort_reading_order_indices",
        "partition_bubble_rects",
        "anchor_bubble_rect",
        "check_rect_collisions",
        "compute_usable_text_box",
        "polygon_bounding_rect",
    ):
        setattr(ns, name, getattr(rg, "_py_" + name))
    return ns


def main():
    rust_mod = bridge.get_rust_module("geometry")
    if rust_mod is None:
        raise SystemExit(f"Rust geometry unavailable: {bridge.get_rust_backend_status()}")

    qc_pages = []
    qc_path = ROOT / "Manga" / "QC_auto" / "QC_auto.manga_proj"
    if qc_path.exists():
        data, _ = read_project_archive(str(qc_path))
        for _name, rec in sorted(data["typeset_data"].items()):
            areas = rec["areas"]
            rects = [(a["rect"]["x"], a["rect"]["y"], a["rect"]["width"], a["rect"]["height"]) for a in areas]
            polys = [[(int(p[0]), int(p[1])) for p in a.get("polygon", [])] for a in areas]
            tlens = [len("".join((a.get("text") or "").split())) for a in areas]
            qc_pages.append((rects, polys, tlens))

    text_boxes, scores, bubbles, panels = _synthetic_workload()
    py_ns = _py_ns()

    py_out = _run_suite(py_ns, text_boxes, scores, bubbles, panels, qc_pages)
    rs_out = _run_suite(rust_mod, text_boxes, scores, bubbles, panels, qc_pages)
    assert py_out == rs_out, "Output mismatch between Python and Rust!"

    ops = [
        ("cluster_text_boxes (400)", lambda m: m.cluster_text_boxes(text_boxes, 836, 1200, False)),
        ("dedupe_region_indices area (400)", lambda m: m.dedupe_region_indices(text_boxes, None, 0.6)),
        ("dedupe_region_indices conf (400)", lambda m: m.dedupe_region_indices(text_boxes, scores, 0.6)),
        ("partition_bubble_rects (400x500x80)", lambda m: m.partition_bubble_rects(text_boxes, bubbles, panels)),
        ("check_rect_collisions (400)", lambda m: m.check_rect_collisions(text_boxes, 4)),
        ("full_suite (incl. 10 QC pages)", lambda m: _run_suite(m, text_boxes, scores, bubbles, panels, qc_pages)),
    ]

    report = []
    for label, fn in ops:
        py_med, py_min, py_max = _measure(lambda: fn(py_ns))
        rs_med, rs_min, rs_max = _measure(lambda: fn(rust_mod))
        speedup = round(py_med / rs_med, 2) if rs_med > 0 else None
        row = dict(
            op=label,
            python_ms=dict(median=py_med, min=py_min, max=py_max),
            rust_ms=dict(median=rs_med, min=rs_min, max=rs_max),
            speedup_x=speedup,
        )
        report.append(row)
        print(f"{label}: Python {py_med:.3f} ms [{py_min:.3f}-{py_max:.3f}] | Rust {rs_med:.3f} ms [{rs_min:.3f}-{rs_max:.3f}] | {speedup}x")

    if len(sys.argv) > 1:
        Path(sys.argv[1]).write_text(json.dumps(report, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()

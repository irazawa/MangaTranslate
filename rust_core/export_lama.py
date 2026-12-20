"""Offline export of `lama_large_512px.ckpt` to fixed 512x512 DirectML ONNX (MatMul-FFT).

Usage:
    venv\\Scripts\\python.exe -m rust_core.export_lama --verify-dml
"""

from __future__ import annotations

import argparse
from collections import Counter
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

import numpy as np
import torch


def verify_directml(onnx_path: Path, model: torch.nn.Module, max_diff_limit: float = 1.0) -> None:
    import onnxruntime as ort
    from src.core.acceleration import _dml_adapter

    adapter = _dml_adapter()
    if adapter is None:
        raise RuntimeError("DirectML adapter unavailable")

    torch.manual_seed(0)
    img = torch.rand(1, 3, 512, 512, dtype=torch.float32)
    msk = torch.zeros(1, 1, 512, 512, dtype=torch.float32)
    msk[:, :, 180:320, 160:350] = 1.0

    with torch.inference_mode():
        t0 = perf_counter()
        ref = model(img, msk).numpy()
        cpu_ms = (perf_counter() - t0) * 1000.0

    opts = ort.SessionOptions()
    opts.enable_mem_pattern = False
    opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    opts.enable_profiling = True
    providers = [
        ("DmlExecutionProvider", {"device_id": int(adapter["DxgiAdapterNumber"])}),
        "CPUExecutionProvider",
    ]
    sess = ort.InferenceSession(str(onnx_path), sess_options=opts, providers=providers)
    if sess.get_providers()[0] != "DmlExecutionProvider":
        raise RuntimeError(f"Expected DmlExecutionProvider, got {sess.get_providers()}")
    sess.disable_fallback()

    inp = {"image": img.numpy(), "mask": msk.numpy()}
    _ = sess.run(None, inp)  # warmup
    samples = []
    dml_out = None
    for _ in range(3):
        t1 = perf_counter()
        dml_out = sess.run(None, inp)[0]
        samples.append((perf_counter() - t1) * 1000.0)

    prof_path = sess.end_profiling()
    try:
        prof = json.loads(Path(prof_path).read_text(encoding="utf-8"))
    finally:
        try:
            os.remove(prof_path)
        except OSError:
            pass

    ep_counts = Counter(e.get("args", {}).get("provider") for e in prof if e.get("cat") == "Node")
    max_diff_255 = float(np.max(np.abs(dml_out - ref)) * 255.0)
    print(f"LaMa Large DML providers: {dict(ep_counts)}")
    print(
        f"LaMa Large 512x512 | CPU={cpu_ms:.1f} ms | DML median={np.median(samples):.1f} ms "
        f"({[round(s, 1) for s in samples]}) | max diff={max_diff_255:.4f}/255"
    )
    cpu_nodes = ep_counts.get("CPUExecutionProvider", 0)
    if cpu_nodes:
        raise RuntimeError(f"Unexpected CPUExecutionProvider fallback nodes: {dict(ep_counts)}")
    if ep_counts.get("DmlExecutionProvider", 0) == 0:
        raise RuntimeError("No DmlExecutionProvider nodes executed")
    if max_diff_255 >= max_diff_limit:
        raise RuntimeError(f"LaMa Large DML max diff {max_diff_255:.4f} >= {max_diff_limit}")


def export_lama(verify_dml: bool = False) -> Path:
    from src.core.inpaint import resolve_engine_model_paths
    from src.core.inpaint_models import load_lama_large_checkpoint

    source = resolve_engine_model_paths("lama_large").get("lama_large_512px.ckpt")
    if not source:
        raise FileNotFoundError("Install LaMa Large 512px (lama_large_512px.ckpt) first")
    target = Path(source).with_suffix(".onnx")
    model = load_lama_large_checkpoint(source, device="cpu", fixed_hw=(512, 512))
    img = torch.zeros(1, 3, 512, 512, dtype=torch.float32)
    msk = torch.zeros(1, 1, 512, 512, dtype=torch.float32)
    with TemporaryDirectory(dir=target.parent) as tmp:
        candidate = Path(tmp) / target.name
        torch.onnx.export(
            model,
            (img, msk),
            str(candidate),
            opset_version=17,
            dynamo=False,
            input_names=["image", "mask"],
            output_names=["output"],
        )
        candidate.replace(target)
    print(f"Exported: {target} ({target.stat().st_size:,} bytes)")
    if verify_dml:
        verify_directml(target, model)
    return target


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--verify-dml", action="store_true")
    args = parser.parse_args()
    export_lama(verify_dml=args.verify_dml)


if __name__ == "__main__":
    main()

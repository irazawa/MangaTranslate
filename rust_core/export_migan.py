"""Offline, opt-in export of the installed MI-GAN checkpoint for DirectML."""
from pathlib import Path
from tempfile import TemporaryDirectory

import torch


def main():
    from src.core.inpaint import resolve_engine_model_paths
    source = resolve_engine_model_paths("migan").get("migan_traced.pt")
    if not source:
        raise FileNotFoundError("Install MI-GAN in MangaTranslate first")
    target = Path(source).with_suffix(".onnx")
    model = torch.jit.load(source, map_location="cpu").eval()
    example = torch.zeros(1, 4, 512, 512)
    with TemporaryDirectory(dir=target.parent) as tmp:
        candidate = Path(tmp) / target.name
        torch.onnx.export(model, example, str(candidate), input_names=["input"],
                          opset_version=17, dynamo=False)
        candidate.replace(target)
    print(target)


if __name__ == "__main__":
    main()

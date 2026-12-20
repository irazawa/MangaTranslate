"""Export the local Koharu box detector offline via python -m rust_core.export_rfdetr."""
import os
from pathlib import Path

os.environ["HF_HUB_OFFLINE"] = "1"

import torch

from src.core.rfdetr_detector import MODEL_ONNX, MODEL_RESOLUTION, _get_model


def main():
    target = Path(MODEL_ONNX)
    temp = target.with_suffix(f".{os.getpid()}.tmp.onnx")
    model = _get_model().model.inference_model.cpu()
    try:
        with torch.no_grad():
            torch.onnx.export(
                model, (torch.zeros(1, 3, MODEL_RESOLUTION, MODEL_RESOLUTION),),
                str(temp), input_names=["images"], output_names=["boxes", "logits"],
                opset_version=18, dynamo=False,
            )
        temp.replace(target)
        print(target)
    finally:
        temp.unlink(missing_ok=True)


if __name__ == "__main__":
    main()

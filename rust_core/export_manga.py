"""Offline export of the local five-input Manga Inpaintor and Erika JITs.

Run in a separate process. The legacy TorchScript exporter needs two
model-specific translations for dynamic spatial dimensions (PyTorch 2.12).
"""
from pathlib import Path
from tempfile import TemporaryDirectory

import torch
from torch.onnx import symbolic_helper as sh, symbolic_opset9


def _layer_norm(g, x, shape, weight, bias, eps, cudnn):
    if not (sh._is_none(weight) and sh._is_none(bias)):
        raise ValueError("Only the unweighted ScreenVAE normalization is supported")
    axes = list(range(-len(sh._unpack_list(shape)), 0))

    def mean(t):
        return g.op("ReduceMean", t, axes_i=axes, keepdims_i=1)

    delta = g.op("Sub", x, mean(x))
    variance = mean(g.op("Mul", delta, delta))
    epsilon = g.op("Constant", value_t=torch.tensor(sh._get_const(eps, "f", "eps")))
    return g.op("Div", delta, g.op("Sqrt", g.op("Add", variance, epsilon)))


def _convolution(g, x, weight, bias, stride, padding, dilation, transposed, output_pad, groups, *flags):
    shape = sh._get_tensor_sizes(weight)
    if shape is not None and all(shape[2:]):
        return symbolic_opset9._convolution(g, x, weight, bias, stride, padding, dilation,
                                            transposed, output_pad, groups, *flags)
    # Attention kernels depend on the crop. ONNX infers kernel_shape from W.
    if not sh._is_none(bias) or any(sh._get_const(output_pad, "is", "output_padding")):
        raise ValueError("Unexpected attention convolution")
    pads = sh._get_const(padding, "is", "padding")
    op = "ConvTranspose" if sh._get_const(transposed, "b", "transposed") else "Conv"
    return g.op(op, x, weight, strides_i=sh._get_const(stride, "is", "stride"),
                pads_i=pads + pads, dilations_i=sh._get_const(dilation, "is", "dilation"),
                group_i=sh._get_const(groups, "i", "groups"))


def main():
    from src.core.inpaint import resolve_engine_model_paths
    paths = resolve_engine_model_paths("manga_inpaintor")
    if len(paths) != 2:
        raise FileNotFoundError("Install both Manga Inpaintor models first")
    torch.onnx.register_custom_op_symbolic("aten::layer_norm", _layer_norm, 17)
    torch.onnx.register_custom_op_symbolic("aten::_convolution", _convolution, 17)
    example = torch.zeros(1, 1, 256, 256)
    for name, names in [("erika", ["gray"]), ("manga_inpaintor", ["gray", "lines", "mask", "noise", "ones"])]:
        source = Path(paths[name + ".jit"])
        target = source.with_suffix(".onnx")
        model = torch.jit.load(str(source), map_location="cpu").eval()
        with TemporaryDirectory(dir=source.parent) as tmp:
            candidate = Path(tmp) / target.name
            inputs = tuple(example.clone() for _ in names)
            torch.onnx.export(model, inputs, str(candidate), dynamo=False, opset_version=17,
                              input_names=names, output_names=["output"],
                              dynamic_axes={key: {2: "h", 3: "w"} for key in names + ["output"]})
            candidate.replace(target)
        print(target)


if __name__ == "__main__":
    main()

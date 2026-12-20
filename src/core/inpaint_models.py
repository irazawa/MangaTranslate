"""Self-contained PyTorch architectures for LaMa Large 512px and AOT inpainting.

Supports both dynamic PyTorch inference (CPU/CUDA) and DirectML-friendly ONNX export:
- LaMa Large replaces `torch.fft.rfftn` / `irfftn` with orthogonal 2D MatMul DFT matrices
  (`MatMulFourier2D`) when `fixed_hw=(512, 512)` is passed.
- AOT folds Scaled Weight Standardization at load time and computes variance without `aten::std`.
"""

from __future__ import annotations

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F


# ---------------------------------------------------------------------------
# LaMa Large 512px (18-block FFC-ResNet, dreMaz/AnimeMangaInpainting)
# ---------------------------------------------------------------------------

class MatMulFourier2D(nn.Module):
    """Exact orthogonal 2D RFFT/IRFFT expressed purely as MatMul for DirectML ONNX."""

    def __init__(self, h: int = 64, w: int = 64) -> None:
        super().__init__()
        wf = w // 2 + 1
        n_w = torch.arange(w, dtype=torch.float32)[:, None]
        k_w = torch.arange(wf, dtype=torch.float32)[None, :]
        ang_w = -2.0 * np.pi * n_w * k_w / w
        s_w = 1.0 / np.sqrt(w)
        self.register_buffer("wr_cos", (torch.cos(ang_w) * s_w).contiguous(), persistent=False)
        self.register_buffer("wr_sin", (torch.sin(ang_w) * s_w).contiguous(), persistent=False)

        n_h = torch.arange(h, dtype=torch.float32)[None, :]
        k_h = torch.arange(h, dtype=torch.float32)[:, None]
        ang_h = -2.0 * np.pi * k_h * n_h / h
        s_h = 1.0 / np.sqrt(h)
        self.register_buffer("hf_cos", (torch.cos(ang_h) * s_h).contiguous(), persistent=False)
        self.register_buffer("hf_sin", (torch.sin(ang_h) * s_h).contiguous(), persistent=False)
        self.register_buffer("hi_cos", (torch.cos(-ang_h.T) * s_h).contiguous(), persistent=False)
        self.register_buffer("hi_sin", (torch.sin(-ang_h.T) * s_h).contiguous(), persistent=False)

        weights = torch.full((wf, 1), 2.0, dtype=torch.float32)
        weights[0, 0] = 1.0
        if w % 2 == 0:
            weights[-1, 0] = 1.0
        ang_wi = 2.0 * np.pi * k_w.T * n_w.T / w
        self.register_buffer(
            "wi_cos", (weights * torch.cos(ang_wi) * s_w).contiguous(), persistent=False
        )
        self.register_buffer(
            "wi_sin", (-weights * torch.sin(ang_wi) * s_w).contiguous(), persistent=False
        )

    def rfft2(self, x: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        xr = torch.matmul(x, self.wr_cos)
        xi = torch.matmul(x, self.wr_sin)
        return (
            torch.matmul(self.hf_cos, xr) - torch.matmul(self.hf_sin, xi),
            torch.matmul(self.hf_sin, xr) + torch.matmul(self.hf_cos, xi),
        )

    def irfft2(self, yr: torch.Tensor, yi: torch.Tensor) -> torch.Tensor:
        xr = torch.matmul(self.hi_cos, yr) - torch.matmul(self.hi_sin, yi)
        xi = torch.matmul(self.hi_sin, yr) + torch.matmul(self.hi_cos, yi)
        return torch.matmul(xr, self.wi_cos) + torch.matmul(xi, self.wi_sin)


class _FourierUnit(nn.Module):
    def __init__(self, in_channels: int, out_channels: int, fft2d: MatMulFourier2D | None = None):
        super().__init__()
        self.conv_layer = nn.Conv2d(
            in_channels * 2, out_channels * 2, kernel_size=1, stride=1, padding=0, bias=False
        )
        self.bn = nn.BatchNorm2d(out_channels * 2)
        self.relu = nn.ReLU(inplace=True)
        self.fft2d = fft2d

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        b, c, h, w = x.shape
        if self.fft2d is None:
            ffted = torch.fft.rfftn(x.float(), dim=(-2, -1), norm="ortho")
            yr, yi = ffted.real, ffted.imag
        else:
            yr, yi = self.fft2d.rfft2(x)
        wf = yr.shape[-1]
        stacked = torch.stack((yr, yi), dim=2).reshape(b, c * 2, h, wf)
        y = self.relu(self.bn(self.conv_layer(stacked)))
        y = y.reshape(b, c, 2, h, wf)
        yr2, yi2 = y[:, :, 0], y[:, :, 1]
        if self.fft2d is None:
            return torch.fft.irfftn(
                torch.complex(yr2.float(), yi2.float()), s=(h, w), dim=(-2, -1), norm="ortho"
            ).to(x.dtype)
        return self.fft2d.irfft2(yr2, yi2)


class _SpectralTransform(nn.Module):
    def __init__(self, in_channels: int, out_channels: int, fft2d: MatMulFourier2D | None = None):
        super().__init__()
        self.downsample = nn.Identity()
        self.conv1 = nn.Sequential(
            nn.Conv2d(in_channels, out_channels // 2, kernel_size=1, bias=False),
            nn.BatchNorm2d(out_channels // 2),
            nn.ReLU(inplace=True),
        )
        self.fu = _FourierUnit(out_channels // 2, out_channels // 2, fft2d=fft2d)
        self.conv2 = nn.Conv2d(out_channels // 2, out_channels, kernel_size=1, bias=False)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x = self.conv1(self.downsample(x))
        return self.conv2(x + self.fu(x))


class _FFC(nn.Module):
    def __init__(
        self,
        in_channels: int,
        out_channels: int,
        kernel_size: int,
        ratio_gin: float,
        ratio_gout: float,
        stride: int = 1,
        padding: int = 0,
        fft2d: MatMulFourier2D | None = None,
    ):
        super().__init__()
        in_cg = int(in_channels * ratio_gin)
        in_cl = in_channels - in_cg
        out_cg = int(out_channels * ratio_gout)
        out_cl = out_channels - out_cg
        self.ratio_gin = ratio_gin
        self.ratio_gout = ratio_gout
        self.convl2l = (
            nn.Identity()
            if (in_cl == 0 or out_cl == 0)
            else nn.Conv2d(
                in_cl, out_cl, kernel_size, stride, padding, bias=False, padding_mode="reflect"
            )
        )
        self.convl2g = (
            nn.Identity()
            if (in_cl == 0 or out_cg == 0)
            else nn.Conv2d(
                in_cl, out_cg, kernel_size, stride, padding, bias=False, padding_mode="reflect"
            )
        )
        self.convg2l = (
            nn.Identity()
            if (in_cg == 0 or out_cl == 0)
            else nn.Conv2d(
                in_cg, out_cl, kernel_size, stride, padding, bias=False, padding_mode="reflect"
            )
        )
        self.convg2g = (
            nn.Identity()
            if (in_cg == 0 or out_cg == 0)
            else _SpectralTransform(in_cg, out_cg, fft2d=fft2d)
        )
        self.gate = nn.Identity()

    def forward(self, x):
        x_l, x_g = x if isinstance(x, tuple) else (x, 0)
        out_xl = 0
        out_xg = 0
        if self.ratio_gout != 1:
            out_xl = self.convl2l(x_l) + (0 if isinstance(x_g, int) else self.convg2l(x_g))
        if self.ratio_gout != 0:
            out_xg = self.convl2g(x_l) + (0 if isinstance(x_g, int) else self.convg2g(x_g))
        return out_xl, out_xg


class _FFC_BN_ACT(nn.Module):
    def __init__(
        self,
        in_c: int,
        out_c: int,
        ks: int,
        r_gin: float,
        r_gout: float,
        stride: int = 1,
        padding: int = 0,
        fft2d: MatMulFourier2D | None = None,
    ):
        super().__init__()
        self.ffc = _FFC(in_c, out_c, ks, r_gin, r_gout, stride, padding, fft2d=fft2d)
        gc = int(out_c * r_gout)
        self.bn_l = nn.Identity() if r_gout == 1 else nn.BatchNorm2d(out_c - gc)
        self.bn_g = nn.Identity() if r_gout == 0 else nn.BatchNorm2d(gc)
        self.act_l = nn.Identity() if r_gout == 1 else nn.ReLU(inplace=True)
        self.act_g = nn.Identity() if r_gout == 0 else nn.ReLU(inplace=True)

    def forward(self, x):
        xl, xg = self.ffc(x)
        xl = self.act_l(self.bn_l(xl))
        xg = 0 if isinstance(xg, int) else self.act_g(self.bn_g(xg))
        return xl, xg


class _FFCResnetBlock(nn.Module):
    def __init__(self, dim: int, r_g: float = 0.75, fft2d: MatMulFourier2D | None = None):
        super().__init__()
        self.conv1 = _FFC_BN_ACT(dim, dim, 3, r_g, r_g, padding=1, fft2d=fft2d)
        self.conv2 = _FFC_BN_ACT(dim, dim, 3, r_g, r_g, padding=1, fft2d=fft2d)

    def forward(self, x):
        xl, xg = x
        ol, og = self.conv1((xl, xg))
        ol, og = self.conv2((ol, og))
        return xl + ol, xg + og


class _ConcatTuple(nn.Module):
    def forward(self, x):
        return torch.cat(x, dim=1)


class LamaLargeGenerator(nn.Module):
    """18-block FFC-ResNet matching `lama_large_512px.ckpt` (`gen_state_dict`)."""

    def __init__(self, n_blocks: int = 18, fixed_hw: tuple[int, int] | None = None):
        super().__init__()
        fft2d = None
        if fixed_hw is not None:
            fh, fw = int(fixed_hw[0]), int(fixed_hw[1])
            if fh % 8 != 0 or fw % 8 != 0:
                raise ValueError(f"fixed_hw must be divisible by 8, got {fixed_hw}")
            fft2d = MatMulFourier2D(fh // 8, fw // 8)
        layers: list[nn.Module] = [
            nn.ReflectionPad2d(3),
            _FFC_BN_ACT(4, 64, 7, 0.0, 0.0, padding=0),
            _FFC_BN_ACT(64, 128, 3, 0.0, 0.0, stride=2, padding=1),
            _FFC_BN_ACT(128, 256, 3, 0.0, 0.0, stride=2, padding=1),
            _FFC_BN_ACT(256, 512, 3, 0.0, 0.75, stride=2, padding=1),
        ]
        for _ in range(n_blocks):
            layers.append(_FFCResnetBlock(512, 0.75, fft2d=fft2d))
        layers.append(_ConcatTuple())
        for c_in, c_out in ((512, 256), (256, 128), (128, 64)):
            layers += [
                nn.ConvTranspose2d(c_in, c_out, 3, stride=2, padding=1, output_padding=1),
                nn.BatchNorm2d(c_out),
                nn.ReLU(True),
            ]
        layers += [nn.ReflectionPad2d(3), nn.Conv2d(64, 3, 7, padding=0), nn.Sigmoid()]
        self.model = nn.Sequential(*layers)

    def forward(self, image: torch.Tensor, mask: torch.Tensor) -> torch.Tensor:
        erased = image * (1.0 - mask)
        pred = self.model(torch.cat([erased, mask], dim=1))
        return pred * mask + image * (1.0 - mask)


def _extract_lama_state_dict(raw: object) -> dict[str, torch.Tensor]:
    if not isinstance(raw, dict):
        raise ValueError(f"Unsupported LaMa checkpoint format: {type(raw).__name__}")
    if "gen_state_dict" in raw and isinstance(raw["gen_state_dict"], dict):
        sd = raw["gen_state_dict"]
    elif "state_dict" in raw and isinstance(raw["state_dict"], dict):
        sd = raw["state_dict"]
    else:
        sd = raw
    cleaned: dict[str, torch.Tensor] = {}
    for k, v in sd.items():
        if k.startswith("generator."):
            cleaned[k[len("generator."):]] = v
        elif k.startswith("model.") or k.startswith("generator"):
            cleaned[k] = v
        else:
            cleaned[k] = v
    return cleaned


def load_lama_large_checkpoint(
    path: str,
    device: str = "cpu",
    fixed_hw: tuple[int, int] | None = None,
) -> nn.Module:
    """Load `lama_large_512px.ckpt` (or TorchScript fixture for unit tests)."""
    try:
        raw = torch.load(path, map_location="cpu", weights_only=False)
    except Exception:
        return torch.jit.load(path, map_location=device).eval()
    if isinstance(raw, torch.jit.ScriptModule):
        return raw.to(device).eval()
    sd = _extract_lama_state_dict(raw)
    net = LamaLargeGenerator(n_blocks=18, fixed_hw=fixed_hw)
    net.load_state_dict(sd, strict=True)
    return net.to(device).eval()


# ---------------------------------------------------------------------------
# AOT-GAN Inpainter (zyddnys/manga-image-translator beta-0.3/inpainting.ckpt)
# ---------------------------------------------------------------------------

def _relu_nf(x: torch.Tensor) -> torch.Tensor:
    return F.relu(x) * 1.7139588594436646


class _LambdaLayer(nn.Module):
    def __init__(self, fn):
        super().__init__()
        self.f = fn

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.f(x)


class _ScaledWSConv2d(nn.Conv2d):
    def __init__(
        self,
        in_channels: int,
        out_channels: int,
        kernel_size: int,
        stride: int = 1,
        padding: int = 0,
        dilation: int = 1,
        groups: int = 1,
        bias: bool = True,
        gain: bool = True,
        eps: float = 1e-4,
    ):
        super().__init__(
            in_channels, out_channels, kernel_size, stride, padding, dilation, groups, bias
        )
        self.gain = nn.Parameter(torch.ones(self.out_channels, 1, 1, 1)) if gain else None
        self.eps = eps
        self._ws_folded = False

    def get_weight(self) -> torch.Tensor:
        fan_in = float(np.prod(self.weight.shape[1:]))
        var, mean = torch.var_mean(self.weight, dim=(1, 2, 3), keepdim=True)
        eps_t = torch.tensor(self.eps, dtype=var.dtype, device=var.device)
        scale = torch.rsqrt(torch.max(var * fan_in, eps_t))
        if self.gain is not None:
            scale = scale * self.gain.view_as(var).to(var.device)
        shift = mean * scale
        return self.weight * scale - shift

    def fold_ws_weights(self) -> None:
        if self._ws_folded:
            return
        with torch.no_grad():
            self.weight.copy_(self.get_weight())
        self._ws_folded = True

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        w = self.weight if self._ws_folded else self.get_weight()
        return F.conv2d(x, w, self.bias, self.stride, self.padding, self.dilation, self.groups)


class _ScaledWSTransposeConv2d(nn.ConvTranspose2d):
    def __init__(
        self,
        in_channels: int,
        out_channels: int,
        kernel_size: int,
        stride: int = 1,
        padding: int = 0,
        output_padding: int = 0,
        groups: int = 1,
        bias: bool = True,
        dilation: int = 1,
        gain: bool = True,
        eps: float = 1e-4,
    ):
        super().__init__(
            in_channels,
            out_channels,
            kernel_size,
            stride,
            padding,
            output_padding,
            groups,
            bias,
            dilation,
            "zeros",
        )
        self.gain = nn.Parameter(torch.ones(self.in_channels, 1, 1, 1)) if gain else None
        self.eps = eps
        self._ws_folded = False

    def get_weight(self) -> torch.Tensor:
        fan_in = float(np.prod(self.weight.shape[1:]))
        var, mean = torch.var_mean(self.weight, dim=(1, 2, 3), keepdim=True)
        eps_t = torch.tensor(self.eps, dtype=var.dtype, device=var.device)
        scale = torch.rsqrt(torch.max(var * fan_in, eps_t))
        if self.gain is not None:
            scale = scale * self.gain.view_as(var).to(var.device)
        shift = mean * scale
        return self.weight * scale - shift

    def fold_ws_weights(self) -> None:
        if self._ws_folded:
            return
        with torch.no_grad():
            self.weight.copy_(self.get_weight())
        self._ws_folded = True

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        w = self.weight if self._ws_folded else self.get_weight()
        return F.conv_transpose2d(
            x,
            w,
            self.bias,
            self.stride,
            self.padding,
            self.output_padding,
            self.groups,
            self.dilation,
        )


class _GatedWSConvPadded(nn.Module):
    def __init__(self, in_ch: int, out_ch: int, ks: int, stride: int = 1, dilation: int = 1):
        super().__init__()
        self.padding = nn.ReflectionPad2d(((ks - 1) * dilation) // 2)
        self.conv = _ScaledWSConv2d(in_ch, out_ch, kernel_size=ks, stride=stride, dilation=dilation)
        self.conv_gate = _ScaledWSConv2d(
            in_ch, out_ch, kernel_size=ks, stride=stride, dilation=dilation
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x = self.padding(x)
        return self.conv(x) * torch.sigmoid(self.conv_gate(x)) * 1.8


class _GatedWSTransposeConvPadded(nn.Module):
    def __init__(self, in_ch: int, out_ch: int, ks: int, stride: int = 1):
        super().__init__()
        self.conv = _ScaledWSTransposeConv2d(
            in_ch, out_ch, kernel_size=ks, stride=stride, padding=(ks - 1) // 2
        )
        self.conv_gate = _ScaledWSTransposeConv2d(
            in_ch, out_ch, kernel_size=ks, stride=stride, padding=(ks - 1) // 2
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.conv(x) * torch.sigmoid(self.conv_gate(x)) * 1.8


def _my_layer_norm(feat: torch.Tensor) -> torch.Tensor:
    mean = feat.mean((2, 3), keepdim=True)
    diff = feat - mean
    # Match PyTorch unbiased std (N - 1 denominator) without aten::std for DirectML ONNX.
    hw = feat.shape[2] * feat.shape[3]
    denom = float(max(1, int(hw) - 1)) if isinstance(hw, int) else (hw.to(feat.dtype) - 1.0).clamp(min=1.0)
    var = (diff * diff).sum((2, 3), keepdim=True) / denom
    std = torch.sqrt(var) + 1e-9
    return 5.0 * (2.0 * diff / std - 1.0)


class _AOTBlock(nn.Module):
    def __init__(self, dim: int, rates: tuple[int, ...] = (2, 4, 8, 16)):
        super().__init__()
        self.rates = rates
        for i, rate in enumerate(rates):
            setattr(
                self,
                f"block{i:02d}",
                nn.Sequential(
                    nn.ReflectionPad2d(rate),
                    nn.Conv2d(dim, dim // 4, 3, padding=0, dilation=rate),
                    nn.ReLU(True),
                ),
            )
        self.fuse = nn.Sequential(
            nn.ReflectionPad2d(1),
            nn.Conv2d(dim, dim, 3, padding=0, dilation=1),
        )
        self.gate = nn.Sequential(
            nn.ReflectionPad2d(1),
            nn.Conv2d(dim, dim, 3, padding=0, dilation=1),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        out = [getattr(self, f"block{i:02d}")(x) for i in range(len(self.rates))]
        fused = self.fuse(torch.cat(out, 1))
        mask = torch.sigmoid(_my_layer_norm(self.gate(x)))
        return x * (1.0 - mask) + fused * mask


class AOTGenerator(nn.Module):
    """Exact AOTGenerator architecture matching `beta-0.3/inpainting.ckpt`."""

    def __init__(self, in_ch: int = 4, out_ch: int = 3, ch: int = 32):
        super().__init__()
        self.head = nn.Sequential(
            _GatedWSConvPadded(in_ch, ch, 3, stride=1),
            _LambdaLayer(_relu_nf),
            _GatedWSConvPadded(ch, ch * 2, 4, stride=2),
            _LambdaLayer(_relu_nf),
            _GatedWSConvPadded(ch * 2, ch * 4, 4, stride=2),
        )
        self.body_conv = nn.Sequential(*[_AOTBlock(ch * 4) for _ in range(10)])
        self.tail = nn.Sequential(
            _GatedWSConvPadded(ch * 4, ch * 4, 3, 1),
            _LambdaLayer(_relu_nf),
            _GatedWSConvPadded(ch * 4, ch * 4, 3, 1),
            _LambdaLayer(_relu_nf),
            _GatedWSTransposeConvPadded(ch * 4, ch * 2, 4, 2),
            _LambdaLayer(_relu_nf),
            _GatedWSTransposeConvPadded(ch * 2, ch, 4, 2),
            _LambdaLayer(_relu_nf),
            _GatedWSConvPadded(ch, out_ch, 3, stride=1),
        )

    def fold_ws_weights(self) -> None:
        for mod in self.modules():
            if isinstance(mod, (_ScaledWSConv2d, _ScaledWSTransposeConv2d)):
                mod.fold_ws_weights()

    def forward(self, img: torch.Tensor, mask: torch.Tensor) -> torch.Tensor:
        x = torch.cat([mask, img], dim=1)
        x = self.head(x)
        x = self.body_conv(x)
        x = self.tail(x)
        return torch.clamp(x, -1.0, 1.0)


class AOTInpaintNet(nn.Module):
    """Unified [0, 1] RGB + {0, 1} mask wrapper matching LaMa/DirectML IO contract."""

    def __init__(self, gen: AOTGenerator | None = None):
        super().__init__()
        self.gen = gen if gen is not None else AOTGenerator()

    def fold_ws_weights(self) -> None:
        self.gen.fold_ws_weights()

    def forward(self, image: torch.Tensor, mask: torch.Tensor) -> torch.Tensor:
        # Upstream zeros masked pixels AFTER mapping RGB to [-1, 1] (0.0 mid-gray, NOT -1.0 black).
        img_norm = (image * 2.0 - 1.0) * (1.0 - mask)
        raw = self.gen(img_norm, mask)
        pred_01 = raw * 0.5 + 0.5
        return pred_01 * mask + image * (1.0 - mask)


def load_aot_checkpoint(path: str, device: str = "cpu", fold_ws: bool = True) -> nn.Module:
    """Load `aot_inpainting.ckpt` (or TorchScript fixture for unit tests)."""
    try:
        raw = torch.load(path, map_location="cpu", weights_only=False)
    except Exception:
        return torch.jit.load(path, map_location=device).eval()
    if isinstance(raw, torch.jit.ScriptModule):
        return raw.to(device).eval()
    sd = raw["model"] if isinstance(raw, dict) and "model" in raw else raw
    gen = AOTGenerator()
    gen.load_state_dict(sd, strict=True)
    gen.eval()
    if fold_ws:
        gen.fold_ws_weights()
    return AOTInpaintNet(gen).to(device).eval()

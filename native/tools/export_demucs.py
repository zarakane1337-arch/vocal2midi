# RealGraph adapts HTDemucs.forward from Demucs 4.1.0.
# Copyright (c) Meta Platforms, Inc. and affiliates. All rights reserved.
# Original HTDemucs author: Simon Rouard.
"""Offline export of the default HTDemucs vocals network (no complex DSP)."""
import argparse
from hashlib import sha256
from pathlib import Path

import torch
from demucs.states import load_model as _load_checkpoint
from demucs.transformer import MyGroupNorm
from einops import rearrange


CHECKPOINT = Path.home() / ".cache/torch/hub/checkpoints/04573f0d-f3cf25b2.th"
SHA256 = "f3cf25b222c4eed7cd49dd8b2c9597d50c18bd154090f7b919cfa5f93cf22c49"
WAVE_SHAPE = (1, 2, 343980)
SPEC_SHAPE = (1, 4, 2048, 336)
INPUTS = ("wave", "spec")
OUTPUTS = ("vocals_wave", "vocals_spec")


def load_model(path=CHECKPOINT):
    path = Path(path)
    with path.open("rb") as fp:
        digest = sha256()
        for chunk in iter(lambda: fp.read(1024 * 1024), b""):
            digest.update(chunk)
    if digest.hexdigest() != SHA256:
        raise ValueError(f"Unexpected SHA-256 for {path}")
    model = _load_checkpoint(path).eval()
    if (
        model.sources != ["drums", "bass", "other", "vocals"]
        or model.samplerate != 44100
        or model.audio_channels != 2
        or model.nfft != 4096
        or model.valid_length(1) != WAVE_SHAPE[-1]
        or not model.cac
    ):
        raise ValueError("Checkpoint does not match the export contract")
    return model


def _stats(x, dims):
    # Large reductions over almost-constant inputs lose accuracy in ORT FP32.
    x64 = x.to(torch.float64)
    mean = x64.mean(dim=dims, keepdim=True)
    n = 1
    for d in dims:
        n *= x.shape[d]
    centered = x64 - mean
    std = (centered.square().sum(dim=dims, keepdim=True) / (n - 1)).sqrt()
    return mean.to(x.dtype), std.to(x.dtype)


class _ExportGroupNorm(torch.nn.Module):
    def __init__(self, source):
        super().__init__()
        self.groups = source.num_groups
        self.transpose = isinstance(source, MyGroupNorm)
        self.eps = source.eps
        self.weight = source.weight
        self.bias = source.bias

    def forward(self, x):
        if self.transpose:
            x = x.transpose(1, 2)
        flat = x.reshape(x.shape[0], self.groups, -1).to(torch.float64)
        centered = flat - flat.mean(dim=-1, keepdim=True)
        var = centered.square().mean(dim=-1, keepdim=True)
        y = (centered * torch.rsqrt(var + self.eps)).to(x.dtype).reshape_as(x)
        if self.weight is not None:
            tail = [1] * (x.ndim - 2)
            # A GroupNorm applies affine parameters even when used by a wrapper
            # that first transposes dimensions.
            y = y * self.weight.reshape(1, -1, *tail)
            y = y + self.bias.reshape(1, -1, *tail)
        return y.transpose(1, 2) if self.transpose else y


def _install_export_norms(model):
    for name, child in list(model.named_children()):
        if isinstance(child, torch.nn.GroupNorm):
            model.add_module(name, _ExportGroupNorm(child))
        else:
            _install_export_norms(child)



class RealGraph(torch.nn.Module):
    """Demucs 4.1.0 HTDemucs.forward with STFT and iSTFT split out."""

    def __init__(self, model):
        super().__init__()
        self.model = model

    def forward(self, wave, spec):
        m = self.model
        b, _, freq, frames = spec.shape
        mean, std = _stats(spec, (1, 2, 3)) if torch.onnx.is_in_onnx_export() else (spec.mean(dim=(1, 2, 3), keepdim=True), spec.std(dim=(1, 2, 3), keepdim=True))
        x = (spec - mean) / (1e-5 + std)
        meant, stdt = _stats(wave, (1, 2)) if torch.onnx.is_in_onnx_export() else (wave.mean(dim=(1, 2), keepdim=True), wave.std(dim=(1, 2), keepdim=True))
        xt = (wave - meant) / (1e-5 + stdt)

        saved = []
        saved_t = []
        lengths = []
        lengths_t = []
        for idx, encode in enumerate(m.encoder):
            lengths.append(x.shape[-1])
            inject = None
            if idx < len(m.tencoder):
                lengths_t.append(xt.shape[-1])
                tenc = m.tencoder[idx]
                xt = tenc(xt)
                if tenc.empty:
                    inject = xt
                else:
                    saved_t.append(xt)
            x = encode(x, inject)
            if idx == 0 and m.freq_emb is not None:
                frs = torch.arange(x.shape[-2], device=x.device)
                emb = m.freq_emb(frs).t()[None, :, :, None].expand_as(x)
                x = x + m.freq_emb_scale * emb
            saved.append(x)

        if m.crosstransformer is not None:
            if m.bottom_channels:
                f = x.shape[-2]
                x = rearrange(x, "b c f t -> b c (f t)")
                x = m.channel_upsampler(x)
                x = rearrange(x, "b c (f t) -> b c f t", f=f)
                xt = m.channel_upsampler_t(xt)
            x, xt = m.crosstransformer(x, xt)
            if m.bottom_channels:
                x = rearrange(x, "b c f t -> b c (f t)")
                x = m.channel_downsampler(x)
                x = rearrange(x, "b c (f t) -> b c f t", f=f)
                xt = m.channel_downsampler_t(xt)

        for idx, decode in enumerate(m.decoder):
            x, pre = decode(x, saved.pop(), lengths.pop())
            offset = m.depth - len(m.tdecoder)
            if idx >= offset:
                tdec = m.tdecoder[idx - offset]
                length_t = lengths_t.pop()
                if tdec.empty:
                    xt, _ = tdec(pre[:, :, 0], None, length_t)
                else:
                    xt, _ = tdec(xt, saved_t.pop(), length_t)

        vocals_spec = x.reshape(b, 4, 4, freq, frames)[:, 3] * std + mean
        vocals_wave = xt.reshape(b, 4, 2, wave.shape[-1])[:, 3] * stdt + meant
        return vocals_wave, vocals_spec


def export(path, checkpoint=CHECKPOINT):
    import onnx

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    staged = path.with_name(path.stem + ".part.onnx")
    model = RealGraph(load_model(checkpoint)).eval()
    _install_export_norms(model)
    # The fused native MHA operator is not supported by the legacy exporter.
    previous_fastpath = torch.backends.mha.get_fastpath_enabled()
    torch.backends.mha.set_fastpath_enabled(False)
    try:
        with torch.no_grad():
            torch.onnx.export(
                model,
                (torch.zeros(WAVE_SHAPE), torch.zeros(SPEC_SHAPE)),
                str(staged),
                input_names=INPUTS,
                output_names=OUTPUTS,
                opset_version=18,
                dynamo=False,
            )
        onnx.checker.check_model(str(staged), full_check=True)
        staged.replace(path)
    finally:
        torch.backends.mha.set_fastpath_enabled(previous_fastpath)
        staged.unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkpoint", type=Path, default=CHECKPOINT)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    torch.set_num_threads(min(4, torch.get_num_threads()))
    export(args.output, args.checkpoint)

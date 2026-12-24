"""Numerical regression only: deterministic tensors, no music or input files."""
import argparse
from pathlib import Path
import subprocess
import tempfile
import numpy as np
import onnxruntime as ort
import torch
from export_demucs import load_model, RealGraph, WAVE_SHAPE


def compare(label, reference, actual, tolerance):
    ref = np.asarray(reference, dtype=np.float64)
    out = np.asarray(actual, dtype=np.float64)
    if ref.shape != out.shape or not np.isfinite(out).all():
        raise ValueError((label, ref.shape, out.shape))
    delta = ref - out
    rms = np.sqrt(np.mean(delta**2))
    level = np.sqrt(np.mean(ref**2))
    rel = rms / max(level, 1e-20)
    ok = rms <= 1e-5 if level < 1e-5 else rel <= tolerance
    print(f"{label} rms={rms:.6g} rel={rel:.6g} peak={np.max(np.abs(delta)):.6g} pass={ok}", flush=True)
    return bool(ok)


@torch.no_grad()
def check(args):
    torch.set_num_threads(4)
    torch.manual_seed(312)
    model = load_model()
    graph = RealGraph(model).eval()
    opt = ort.SessionOptions()
    opt.intra_op_num_threads = 4
    session = ort.InferenceSession(str(args.model), opt, providers=["CPUExecutionProvider"])
    passed = True
    for name in ("zero", "impulse", "random"):
        wave = torch.zeros(WAVE_SHAPE)
        if name == "impulse":
            wave[0, 0, 0] = 1
            wave[0, 1, -1] = -1
        if name == "random":
            wave.normal_()
        z = model._spec(wave)
        spec = model._magnitude(z)
        base = model(wave)[:, 3]
        wt, st = graph(wave, spec)
        def restore(w, s):
            return w + model._ispec(model._mask(z, s[:, None]), wave.shape[-1])[:, 0]
        passed &= compare(name + "/wrapper", base, restore(wt, st), 1e-4)
        wo, so = session.run(["vocals_wave", "vocals_spec"],
                             {"wave": wave.numpy(), "spec": spec.numpy()})
        passed &= compare(name + "/ort_wave", wt, wo, 1e-4)
        passed &= compare(name + "/ort_spec", st, so, 1e-4)
        passed &= compare(name + "/ort_full", base, restore(torch.from_numpy(wo), torch.from_numpy(so)), 1e-3)
        if args.native:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                wave.numpy().tofile(root / "input.bin")
                subprocess.run([args.native, args.model, root], check=True)
                for key, ref, tol in (("spec", spec, 1e-4), ("inverse", model._ispec(z, wave.shape[-1]), 1e-4),
                                      ("out", base, 1e-3)):
                    result = np.fromfile(root / (key + ".bin"), np.float32).reshape(ref.shape)
                    passed &= compare(name + "/cpp_" + key, ref, result, tol)
    return passed


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("model", type=Path)
    parser.add_argument("--native", type=Path)
    raise SystemExit(0 if check(parser.parse_args()) else 1)

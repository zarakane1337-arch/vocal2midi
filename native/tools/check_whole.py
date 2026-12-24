"""Compare whole tensors via v2m::separate and Demucs CPU; no media I/O."""

import argparse
from dataclasses import dataclass
from hashlib import file_digest
from pathlib import Path
import subprocess
import tempfile
from unittest.mock import patch

import numpy as np
import torch
from demucs.apply import apply_model

from export_demucs import SHA256, WAVE_SHAPE, load_model


RATE = 44100
OVERLAP = 0.25
WINDOW = WAVE_SHAPE[-1]
STRIDE = 257985
MAX_SHIFT = RATE // 2
REL_TOL = 1e-3
NEAR_ZERO = ABS_TOL = 1e-5


@dataclass(frozen=True)
class Case:
    name: str
    samples: int
    windows: int
    seed: int | None = None
    shift: int = -1  # Native -1 == Python shifts=0; otherwise force one offset.


CASES = (
    Case("short", 16385, 1, seed=701),
    # With 25% overlap, a full-length input still visits the overlapping tail.
    Case("exact_window", WINDOW, 2, seed=702),
    Case("cross_tail", WINDOW + STRIDE + 1234, 3, seed=703),
    # The 13859-sample shift lead crosses the stride, adding a model invocation.
    Case("fixed_shift", STRIDE - 4097, 2, seed=704, shift=8191),
    Case("silence", 4097, 1),
)


def fixture(case):
    shape = (2, case.samples)
    if case.seed is None:
        return np.zeros(shape, dtype=np.float32)
    wave = np.random.default_rng(case.seed).standard_normal(shape, dtype=np.float32)
    # Distinct levels and DC offsets exercise whole-track normalization.
    wave[0] = wave[0] * np.float32(0.075) + np.float32(0.012)
    wave[1] = wave[1] * np.float32(0.125) - np.float32(0.008)
    return wave


def reference(model, wave, case):
    # Match .venv Demucs api.Separator.separate_tensor; no resampling is
    # needed, and apply_model operates on the verified vocals checkpoint.
    wav = torch.from_numpy(wave)
    ref = wav.mean(0)
    mean = ref.mean()
    std = ref.std() + 1e-8
    starts = []

    def track_windows(event):
        if event["state"] == "start":
            starts.append(event["segment_offset"])

    with patch("demucs.apply.random.randint", return_value=case.shift) as randint:
        out = apply_model(
            model, ((wav - mean) / std)[None], device="cpu", split=True,
            shifts=int(case.shift >= 0), overlap=OVERLAP, num_workers=0,
            progress=False, callback=track_windows,
        )
        if case.shift >= 0:
            randint.assert_called_once_with(0, MAX_SHIFT)
        else:
            randint.assert_not_called()
    return (out[0, model.sources.index("vocals")] * std + mean).numpy(), starts


def compare(case, ref, actual, rate, channels, samples, windows, starts):
    expected_shape = (2, case.samples)
    expected_offsets = list(range(0, case.windows * STRIDE, STRIDE))
    shape_ok = rate == RATE and (channels, samples) == ref.shape == actual.shape == expected_shape
    windows_ok = windows == case.windows and starts == expected_offsets
    finite = bool(np.isfinite(ref).all() and np.isfinite(actual).all())
    label = (
        f"{case.name} seed={case.seed} shift={case.shift} rate={rate} "
        f"ref_shape={ref.shape} native_shape={actual.shape} shape_ok={shape_ok} finite={finite} "
        f"native_windows={windows} ref_offsets={starts} windows_ok={windows_ok}"
    )
    if not shape_ok or not finite:
        print(f"{label} rms=n/a rel=n/a peak=n/a pass=False", flush=True)
        return False

    expected = ref.astype(np.float64)
    delta = actual.astype(np.float64) - expected
    level = np.sqrt(np.mean(expected**2))
    rms = np.sqrt(np.mean(delta**2))
    rel = rms / max(level, 1e-20)
    peak_at = np.unravel_index(np.argmax(np.abs(delta)), delta.shape)
    peak = abs(delta[peak_at])
    metric = "abs_rms" if level < NEAR_ZERO else "rel_l2"
    passed = bool(windows_ok and (rms <= ABS_TOL if level < NEAR_ZERO else rel <= REL_TOL))
    print(
        f"{label} ref_rms={level:.9g} rms={rms:.9g} rel={rel:.9g} peak={peak:.9g} "
        f"peak_channel={peak_at[0]} peak_sample={peak_at[1]} metric={metric} pass={passed}",
        flush=True,
    )
    return passed


def run_native(model, probe, root):
    command = [str(probe.resolve(strict=True)), str(model.resolve(strict=True))]
    outputs = []
    for case in CASES:
        raw_input = root / (case.name + ".input.f32")
        output = root / (case.name + ".output.f32")
        fixture(case).astype("<f4", copy=False).tofile(raw_input)
        command.extend((str(raw_input), str(output), str(case.shift)))
        outputs.append(output)

    print(f"native_command={subprocess.list2cmdline(command)}", flush=True)
    proc = subprocess.run(command, text=True, stdout=subprocess.PIPE)
    print(proc.stdout, end="", flush=True)
    print(f"native_exit={proc.returncode}", flush=True)
    proc.check_returncode()
    rows = [dict(token.split("=", 1) for token in line.split()) for line in proc.stdout.splitlines()]
    if len(rows) != len(CASES):
        raise ValueError("Native probe did not return metadata for every case")

    result = []
    for i, (case, row, path) in enumerate(zip(CASES, rows, outputs)):
        if int(row["case"]) != i or int(row["shift"]) != case.shift:
            raise ValueError(f"Native probe metadata does not identify case {case.name}")
        rate, channels, samples, windows = (int(row[k]) for k in ("rate", "channels", "samples", "windows"))
        raw = np.fromfile(path, dtype="<f4")
        if channels > 0 and samples > 0 and path.stat().st_size == channels * samples * raw.itemsize:
            raw = raw.reshape(channels, samples)
        result.append((raw, rate, channels, samples, windows))
    return result


@torch.no_grad()
def check(args):
    torch.set_num_threads(4)
    with args.model.open("rb") as fp:
        model_hash = file_digest(fp, "sha256").hexdigest()
    print(f"onnx_sha256={model_hash} checkpoint_sha256={SHA256}", flush=True)
    print(f"thresholds: rel_l2<={REL_TOL:g}; ref_rms<{NEAR_ZERO:g} uses abs_rms<={ABS_TOL:g}", flush=True)
    with tempfile.TemporaryDirectory(prefix="whole-", dir=args.work_dir) as tmp:
        results = run_native(args.model, args.native, Path(tmp))

    model = load_model()
    if model.samplerate != RATE or int(model.segment * RATE) != WINDOW:
        raise ValueError("Unexpected reference samplerate or segment size")
    passed = True
    for case, result in zip(CASES, results):
        print(f"reference_start={case.name}", flush=True)
        ref, offsets = reference(model, fixture(case), case)
        passed &= compare(case, ref, *result, offsets)
    print(f"whole_parity_pass={passed}", flush=True)
    return passed


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", type=Path, help="local vocals-only ONNX graph")
    parser.add_argument("--native", required=True, type=Path, help="path to whole_probe.exe")
    parser.add_argument("--work-dir", type=Path, help="existing parent for ephemeral float32 fixtures")
    raise SystemExit(0 if check(parser.parse_args()) else 1)

"""Compare native stereo PCM16 bytes with the project's Python writer."""

import io
from pathlib import Path
import subprocess
import sys
import tempfile
import wave

try:
    import numpy as np
    import soundfile as sf
except ImportError as exc:
    print(f"Skipping PCM16 reference check: {exc}")
    sys.exit(77)


def samples():
    rng = np.random.default_rng(591183)
    edges = np.arange(-32768, 32769, dtype=np.float32) * np.float32(2**-15)
    word_ties = np.arange(-16, 17, dtype=np.float32) * np.float32(2**-32)
    bits = rng.integers(0, 2**32, size=100_000, dtype=np.uint32).view(np.float32)
    values = np.concatenate((
        np.array([-np.finfo(np.float32).max, -2, -1, -0.0, 0, 1, 2,
                  np.finfo(np.float32).max], dtype=np.float32),
        edges, np.nextafter(edges, -np.inf), np.nextafter(edges, np.inf),
        word_ties, np.nextafter(word_ties, -np.inf), np.nextafter(word_ties, np.inf),
        rng.uniform(-1.2, 1.2, 100_000).astype(np.float32),
        bits[np.isfinite(bits)],
    ))
    values = np.append(values, np.float32(0)) if values.size % 2 else values
    return values.reshape(2, -1)


def read_pcm(source, frames):
    with wave.open(source, "rb") as f:
        if (f.getnchannels(), f.getsampwidth(), f.getframerate(), f.getnframes()) != (
            2, 2, 44100, frames
        ):
            raise AssertionError(f"unexpected PCM16 WAV parameters: {f.getparams()}")
        return f.readframes(frames)


def main(exe):
    print(f"soundfile {sf.__version__}; libsndfile {sf.__libsndfile_version__}", flush=True)
    planar = samples()
    reference = io.BytesIO()
    sf.write(reference, np.ascontiguousarray(planar.T), 44100, "PCM_16", format="WAV")
    reference.seek(0)
    expected = read_pcm(reference, planar.shape[1])
    with tempfile.TemporaryDirectory(prefix="v2m-pcm-", dir=Path.cwd()) as tmp:
        source = Path(tmp) / "input.f32"
        output = Path(tmp) / "native.wav"
        source.write_bytes(planar.astype("<f4", copy=False).tobytes())
        subprocess.run([exe, str(source), str(output)], check=True)
        actual = read_pcm(str(output), planar.shape[1])
    if expected != actual:
        a, b = np.frombuffer(actual, "<i2"), np.frombuffer(expected, "<i2")
        mismatch = np.flatnonzero(a != b)
        details = "\n".join(
            f"  index {i}: input {planar[i % 2, i // 2]:.12g}, native {a[i]}, soundfile {b[i]}"
            for i in mismatch[:10]
        )
        raise AssertionError(f"{mismatch.size}/{planar.size} PCM16 samples differ:\n{details}")
    print(f"{planar.size} PCM16 samples byte-identical to soundfile")


if __name__ == "__main__":
    main(str(Path(sys.argv[1]).resolve()))

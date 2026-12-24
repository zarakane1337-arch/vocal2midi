"""CLI regression checks. Uses only zero-valued PCM and malformed bytes."""
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

exe, model = sys.argv[1:]


def check(code, *args):
    p = subprocess.run([exe, *args], capture_output=True, timeout=50)
    if p.returncode != code:
        raise RuntimeError((args, p.returncode, p.stdout, p.stderr))
    return p.stdout


with tempfile.TemporaryDirectory() as tmp:
    source = Path(tmp) / "人声 测试.wav"
    output = Path(tmp) / "新输出"
    check(2)
    for rate, channels in [(16000, 1), (44100, 2), (48000, 2)]:
        with wave.open(str(source), "wb") as wav:
            wav.setparams((channels, 2, rate, 0, "NONE", ""))
            wav.writeframes(bytes(rate * channels * 2))
        log = check(3, model, source, output)
        if b"frames=62 notes=0" not in log or output.exists():
            raise RuntimeError(log)
    check(1, Path(tmp) / "missing.onnx", source, output)
    source.write_bytes(source.read_bytes()[:-17])
    check(1, model, source, output)
    source.write_bytes(b"not a wave")
    check(1, model, source, output)
    if output.exists():
        raise RuntimeError("Failed conversion produced output")

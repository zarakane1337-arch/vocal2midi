import urllib.request, shutil, os, sys
from pathlib import Path

base = Path(r"C:\Users\zarak\Desktop\vocal2midi\presentation")
docs = Path(r"C:\Users\zarak\Desktop\vocal2midi\docs")

pairs = [
    ("https://aka.doubaocdn.com/s/Pxo5ovGen4", base / "cover.png"),
    ("https://aka.doubaocdn.com/s/keUBcjLq0w", base / "studio.png"),
]
for url, out in pairs:
    if not out.exists():
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=60) as r, open(out, "wb") as f:
            f.write(r.read())
    print(out.name, out.stat().st_size)

for name in ["swiftf0_vs_basicpitch_metrics.png", "swiftf0_vs_basicpitch_pitch.png"]:
    dst = base / name.replace("swiftf0_vs_basicpitch_", "")
    if not dst.exists():
        shutil.copyfile(docs / name, dst)
    print(dst.name, dst.stat().st_size)

try:
    from PIL import Image
    for p in ["cover.png", "studio.png", "metrics.png", "pitch.png"]:
        with Image.open(base / p) as im:
            print(p, im.size, round(im.size[0] / im.size[1], 3))
except Exception as e:
    print("PIL unavailable:", e)

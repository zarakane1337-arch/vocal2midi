import json, subprocess, sys, os

CWD = r"C:\Users\zarak\Desktop\vocal2midi\presentation"
PID = "A9HGsH6k4lK5KudvWV9cZOQ06jg"
files = ["cover.png", "studio.png", "metrics.png", "pitch.png"]

for f in files:
    p = subprocess.run(
        ["lark-cli", "slides", "+media-upload", "--file", f"./{f}", "--presentation", PID],
        cwd=CWD, capture_output=True, text=True, encoding="utf-8",
    )
    try:
        out = json.loads(p.stdout.strip().splitlines()[-1] if p.stdout.strip() else "{}")
    except Exception:
        out = {"raw": p.stdout[:300]}
    tok = out.get("data", {}).get("file_token") if isinstance(out, dict) else None
    print(f, "->", tok, "| ok:", out.get("ok") if isinstance(out, dict) else None)
    if not tok:
        print("STDOUT:", p.stdout[:500])
        print("STDERR:", p.stderr[:500])

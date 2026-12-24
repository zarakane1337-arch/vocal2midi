"""Opt-in Windows packaged desktop regression. Supply only audio you are authorized to use.
No network, no downloads, no fixtures copied from a user's computer into the repository.
"""
import argparse
import csv
import hashlib
import os
from pathlib import Path
import subprocess
import time


def hash_file(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream,"sha256").hexdigest()


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for key in ("package","input","baseline","output"):
        p.add_argument("--"+key,type=Path,required=True)
    p.add_argument("--expected-notes",type=int)
    p.add_argument("--backend",choices=("umxl","demucs"),default="umxl")
    p.add_argument("--model",type=Path,help="Explicit local separation model; required for Demucs in current package")
    a=p.parse_args()
    pack,source,base,outroot=(x.resolve(strict=True) for x in (a.package,a.input,a.baseline,a.output))
    if any(outroot.iterdir()): p.error("Output must be an existing empty directory.")
    if a.backend=="demucs" and a.model is None:p.error("Demucs requires --model with a lawful local path")
    model=(a.model or (pack/"models"/"umxl-vocals-core.onnx")).resolve(strict=True)
    before=hash_file(source)
    env=dict(os.environ)
    win=Path(os.environ["SystemRoot"])
    env.update(PATH=str(win/"System32")+";"+str(win),QT_QPA_PLATFORM="offscreen",QT_PLUGIN_PATH="",PYTHONPATH="",PYTHONHOME="")
    start=time.monotonic()
    subprocess.run([pack/"VOCAL2MIDI.exe","--batch-check",pack/"ffmpeg.exe",pack/"models"/"swiftf0.onnx",
                    model,source,outroot,"run","--backend",a.backend],check=True,env=env,timeout=1800)
    entries=list(outroot.iterdir())
    if len(entries)!=1 or not entries[0].is_dir(): raise RuntimeError("Unexpected output structure")
    for name in ("vocals.mid","vocals_notes.csv","vocals.wav"):
        expected,actual=hash_file(base/name),hash_file(entries[0]/name)
        if actual!=expected: raise RuntimeError(name+": baseline mismatch")
        print(name,actual)
    with (entries[0]/"vocals_notes.csv").open("r",encoding="utf-8-sig",newline="") as f:
        count=sum(1 for _ in csv.DictReader(f))
    if a.expected_notes is not None and count!=a.expected_notes: raise RuntimeError("Unexpected note count")
    if hash_file(source)!=before: raise RuntimeError("Input hash changed")
    print("notes=%d seconds=%.2f; input unchanged"%(count,time.monotonic()-start))

if __name__=="__main__": main()

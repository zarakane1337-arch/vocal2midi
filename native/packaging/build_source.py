"""Create an allowlisted native source-only candidate; never include binaries, models, media or private paths."""
import argparse
import hashlib
from pathlib import Path
import zipfile

ROOT=Path(__file__).resolve().parents[2]
TOP=("CMakeLists.txt","README.md","CHANGELOG.md","LICENSE")
DIRECTORIES={
    "native/src":{".cpp",".hpp",".h"},
    "native/gui":{".cpp",".hpp",".h"},
    "native/cmake":{".cmake"},
    "native/tests":{".cpp",".hpp",".py"},
    "native/tools":{".py"},
    "native/docs":{".md"},
    "native/packaging":{".py",".md",".iss",".sh",".txt"},
}
def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("output",type=Path,help="New zip file path")
    a=p.parse_args()
    dest=a.output.resolve()
    if dest.exists() or dest.with_suffix(".sha256").exists():p.error("Choose a new output path")
    files=[ROOT/n for n in (*TOP,"native/CMakeLists.txt")]
    for rel,extensions in DIRECTORIES.items():
        for f in (ROOT/rel).iterdir():
            if f.is_file() and f.suffix in extensions: files.append(f)
    files += [ROOT/"docs"/"legacy-v3.1-desktop.md",
              ROOT/"docs"/"release-notes"/"v3.2.0-redistribution-audit.md",
              ROOT/"docs"/"release-notes"/"v3.2.0-umxl.md",
              ROOT/"docs"/"release-notes"/"v3.2.0-third-party-sources.md",
              ROOT/"docs"/"release-notes"/"v3.2.0.md",
              ROOT/"docs"/"pull-requests"/"native-onnx.md",ROOT/"docs"/"pull-requests"/"native-onnx-title.txt"]
    files=sorted(set(files))
    for f in files:
        if not f.is_file() or f.is_symlink() or not f.resolve().is_relative_to(ROOT):
            raise RuntimeError("Unexpected file type or location: "+str(f))
    with zipfile.ZipFile(dest,"x",compression=zipfile.ZIP_DEFLATED,compresslevel=6) as z:
        for f in files:
            z.write(f,"VOCAL2MIDI-3.2.0-source/"+f.relative_to(ROOT).as_posix())
    with zipfile.ZipFile(dest) as z:
        assert z.testzip() is None
        assert len(z.namelist())==len(files)
    with dest.open("rb") as f: h=hashlib.file_digest(f,"sha256").hexdigest()
    dest.with_suffix(".sha256").write_text(h+"  "+dest.name+"\n",encoding="ascii")
    print(f"{len(files)} source entries; SHA-256 {h}")
if __name__=="__main__": main()

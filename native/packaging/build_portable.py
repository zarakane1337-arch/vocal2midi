"""Developer-only: assemble a Windows x64 directory from verified local inputs. Never downloads files."""
import argparse
import hashlib
from pathlib import Path
import os
import re
import shutil
import subprocess
import sys


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for key in ("bin","qt","toolchain","ffmpeg","swift","umxl","output","ort-notices","swift-license"):
        p.add_argument("--"+key, type=Path, required=True)
    p.add_argument("--private-local-models", action="store_true",
                   help="Explicit acknowledgement that local bundled models are only for private acceptance")
    a = p.parse_args()
    if not a.private_local_models:
        p.error("This packager creates private local acceptance builds only. Use build_source.py for a source-only release.")
    del a.private_local_models

    for key, value in vars(a).items():
        setattr(a,key,value.resolve())
    if a.output.exists():
        p.error("Output directory exists; use a new directory.")
    verified_hash="9f260589163b2417225fd02d56610a35851d3f99b30ddf8af007e475f18969b6"
    with a.umxl.open("rb") as stream:
        if hashlib.file_digest(stream,"sha256").hexdigest()!=verified_hash:
            p.error("UMX-L model hash differs from the validated export; prepare a fresh provenance and acceptance review.")
    dest = a.output
    dest.mkdir(parents=True)
    licenses = dest/"licenses"
    licenses.mkdir()
    shutil.copyfile(Path(__file__).resolve().parents[2]/"LICENSE",dest/"LICENSE.txt")
    (dest/"READ-ME-FIRST.txt").write_text(
        "PRIVATE LOCAL ACCEPTANCE BUILD. Do not redistribute bundled model or runtime binaries.\n"
        "Requirements: Windows x64, current Microsoft Visual C++ v14 x64 Redistributable.\n"
        "Obtain the VC runtime from Microsoft if absent: https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist\n"
        "Start VOCAL2MIDI.exe in this directory. Keep the adjacent files together.\n"
        "Default UMX-L model: CC BY-NC-SA 4.0, separately licensed from MIT application code. See licenses/umxl-model.md.\n"
        "Demucs research backend requires a lawful local model. No Demucs weight is included.\n"
        "Source-only release excludes all weights and binaries.\n",
        encoding="utf-8")
    def cp(src, out):
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, out)
        return out
    bins=[a.qt/"bin",a.toolchain/"bin",a.bin]
    system=Path(os.environ["SystemRoot"])/"System32"
    inspect=a.toolchain/"bin"/"objdump.exe"
    todo=[cp(a.bin/n,dest/n) for n in ("VOCAL2MIDI.exe","vocal2midi_native.exe","onnxruntime.dll")]
    todo.append(cp(a.ffmpeg,dest/"ffmpeg.exe"))
    plug = a.qt/"share"/"qt6"/"plugins"/"platforms"
    for name in ("qwindows.dll","qoffscreen.dll"):
        todo.append(cp(plug/name,dest/"plugins"/"platforms"/name))
    seen=set()
    redist=set()
    while todo:
        exe = todo.pop()
        if exe.name.lower() in seen:
            continue
        seen.add(exe.name.lower())
        raw=subprocess.check_output([inspect,"-p",exe],stderr=subprocess.STDOUT).decode(errors="replace")
        for dep in re.findall(r'\bDLL Name:\s*(\S+)',raw,re.I):
            if re.fullmatch(r"(?:msvcp|vcruntime|concrt)140(?:_[a-z0-9]+)?\.dll",dep,re.I):
                redist.add(dep.upper());continue
            if dep.lower() in seen:
                continue
            path=next((b/dep for b in bins if (b/dep).is_file()),None)
            if path:
                if not (dest/dep).exists(): cp(path,dest/dep)
                todo.append(dest/dep)
            elif not (system/dep).exists() and not dep.lower().startswith(("api-ms-","ext-ms-")):
                raise SystemExit("Unresolved runtime dependency: "+dep+" from "+exe.name)
    (licenses/"msvc-host-prerequisite.txt").write_text(
        "Microsoft Visual C++ v14 x64 Redistributable must already be installed.\n"
        "Detected imports: "+", ".join(sorted(redist))+"\n"
        "No files copied from the system VC runtime. Download only from Microsoft: "
        "https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist\n",encoding="utf-8")
    cp(a.swift,dest/"models"/"swiftf0.onnx")
    cp(a.umxl,dest/"models"/"umxl-vocals-core.onnx")
    (dest/"qt.conf").write_text("[Paths]\nPlugins=plugins\n",encoding="ascii")
    for n in ("LICENSE","ThirdPartyNotices.txt"):
        cp(a.ort_notices/n,licenses/"onnxruntime"/n)
    cp(a.swift_license,licenses/"swiftf0-LICENSE.txt")
    docs=Path(__file__).resolve().parents[1]/"docs"
    cp(docs/"umxl-model.md",licenses/"umxl-model.md")
    cp(docs/"umxl-code-license.md",licenses/"openunmix-code-LICENSE.txt")
    shutil.copytree(a.qt/"share"/"licenses",licenses/"qt-sdk",dirs_exist_ok=True)
    for name in ("gcc-libs","zlib","zstd","xz","libiconv","icu","libwinpthread","winpthreads"):
        src=a.toolchain/"share"/"licenses"/name
        if src.is_dir(): shutil.copytree(src,licenses/"toolchain"/name,dirs_exist_ok=True)
    licence=subprocess.check_output([a.ffmpeg,"-L"],stderr=subprocess.STDOUT)
    (licenses/"ffmpeg-build-and-license.txt").write_bytes(licence)
    (licenses/"upstream.txt").write_text(
        "Private acceptance build. Review source redistribution obligations and model rights before publishing.\n"
        "Qt: https://www.qt.io/licensing/  MSYS2 sources: https://github.com/msys2/MINGW-packages\n"
        "FFmpeg: https://ffmpeg.org/legal.html  Build: https://www.gyan.dev/ffmpeg/builds/\n"
        "ONNX Runtime: https://github.com/microsoft/onnxruntime\nSwiftF0: https://github.com/lars76/swift-f0\n"
        "UMX-L model: https://doi.org/10.5281/zenodo.5069601 CC BY-NC-SA 4.0; separate licence.\n"
        "Demucs: optional local research path; no bundled weight.\n",
        encoding="utf-8")
    with (dest/"SHA256SUMS.txt").open("w", encoding="utf-8", newline="\n") as checks:
        for f in sorted(dest.rglob("*")):
            if f.is_file() and f.name!="SHA256SUMS.txt":
                with f.open("rb") as io: digest=hashlib.file_digest(io,"sha256").hexdigest()
                checks.write(digest+"  "+f.relative_to(dest).as_posix()+"\n")
    print(dest)

if __name__=="__main__":
    main()

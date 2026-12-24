"""Assemble a paired redistribution-review portable bundle and corresponding-source archive.

Requires an audited prior payload (all Qt/ancillary DLL hashes verified against
their exact historic MSYS2 packages) and the matching signed source archives.
Never copy a Gyan/full-build FFmpeg from the prior payload. Either use an
explicitly verified local minimal LGPL FFmpeg build or leave FFmpeg external.
Does not publish or fetch anything.
"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import zipfile

ROOT=Path(__file__).resolve().parents[2]
VERSION="3.2.0"
SOURCE_NAME="VOCAL2MIDI-v3.2.0-UMXL-third-party-sources.zip"
APP_SOURCE_NAME="VOCAL2MIDI-v3.2.0-UMXL-source.zip"
FFMPEG_TAR_SHA="ca9648b3add91f598ae8fecdddc18d8e58adc210efff22fd14a3ed39664aa7da"
def sha(p):
    with p.open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()
def checksums(folder,filename="SHA256SUMS.txt"):
    manifest=folder/filename
    with manifest.open("w",encoding="utf8",newline="\n") as out:
        for f in sorted(folder.rglob("*")):
            if f.is_file() and f!=manifest:out.write(sha(f)+"  "+f.relative_to(folder).as_posix()+"\n")
def main():
    p=argparse.ArgumentParser(description=__doc__)
    for key in ("prior-payload","bin","audit","output"):
        p.add_argument("--"+key,type=Path,required=True)
    choice=p.add_mutually_exclusive_group(required=True)
    choice.add_argument("--ffmpeg-build",type=Path,help="verified official minimal LGPL build directory")
    choice.add_argument("--external-ffmpeg",action="store_true",help="do not include any FFmpeg binary")
    a=p.parse_args()
    prior,bins,audit,dst=[x.resolve(strict=(x!=a.output)) for x in (a.prior_payload,a.bin,a.audit,a.output)]
    if dst.exists():p.error("output exists")
    inv=json.loads((audit/"inventory-with-notices.json").read_text())
    sources=json.loads((audit/"source-results.json").read_text())
    if len(sources)!=19 or any(s["status"]!="verified-archive" or not s["signature_valid"] or not s["pkgbuild_matches_all_binary_buildinfo"] for s in sources):
        p.error("complete signed exact MSYS2 corresponding sources not verified")
    source_dir=audit/"corresponding-msys2-source"
    for s in sources:
        path=source_dir/s["source_archive"]
        if sha(path)!=s["sha256"] or sha(path.with_name(path.name+".sig"))!=s["signature_sha256"]:
            raise RuntimeError("source digest mismatch "+path.name)
    for comp in inv["components"]:
        for obj in comp["binaries"]:
            if sha(prior/obj["payload"])!=obj["sha256"]:
                raise RuntimeError("prior binary hash mismatch "+obj["payload"])
    source_names={s["source_archive"] for s in sources}
    if source_names!={c["source_archive"] for c in inv["components"]}:
        raise RuntimeError("source inventory incomplete")
    for f in (audit/"CC-BY-NC-SA-4.0-legalcode.txt",):
        if not f.is_file() or not f.read_text(encoding="utf8").startswith("Attribution-NonCommercial-ShareAlike 4.0 International"):
            raise RuntimeError("Missing complete official model licence")
    ff=None
    if a.ffmpeg_build:
        ff=a.ffmpeg_build.resolve(strict=True)
        source=audit/"ffmpeg-source"
        if sha(source/"ffmpeg-9.0.3.tar.xz")!=FFMPEG_TAR_SHA:
            raise RuntimeError("FFmpeg source hash differs")
        if "VALIDSIG FCF986EA15E6E293A5644F10B4322F04D67658D8" not in (source/"PGP-verification.txt").read_text(encoding="utf-8-sig"):
            raise RuntimeError("Missing verified official release signature")
        lic=(ff/"license.txt").read_text(encoding="utf8",errors="replace")
        conf=(ff/"buildconf.txt").read_text(encoding="utf8",errors="replace")
        if "Lesser General Public License" not in lic or any(x in conf for x in ("--enable-gpl","--enable-nonfree")):
            raise RuntimeError("FFmpeg is not verified LGPL")
        for flag in ("--disable-network","--disable-autodetect","--disable-everything","--disable-gpl","--disable-nonfree"):
            if flag not in conf:raise RuntimeError("Missing FFmpeg constraint "+flag)
    # All verification above precedes the first write.
    dst.mkdir(parents=True)
    portable=dst/"portable"
    portable.mkdir()
    def cp(src,out):
        out.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(src,out)
    # Allowlist actual binary files; do not copy a prior full ffmpeg or stale documentation.
    for c in inv["components"]:
        for obj in c["binaries"]:cp(prior/obj["payload"],portable/obj["payload"])
    for f in ("VOCAL2MIDI.exe","vocal2midi_native.exe","onnxruntime.dll"):
        cp(bins/f,portable/f)
    if sha(bins/"onnxruntime.dll")!=sha(prior/"onnxruntime.dll"):
        raise RuntimeError("ORT changed, re-review its license and dependencies")
    for f in ("swiftf0.onnx","umxl-vocals-core.onnx"):
        cp(prior/"models"/f,portable/"models"/f)
    cp(ROOT/"LICENSE",portable/"LICENSE.txt")
    cp(prior/"qt.conf",portable/"qt.conf")
    for name in ("onnxruntime","msvc-host-prerequisite.txt","openunmix-code-LICENSE.txt","swiftf0-LICENSE.txt"):
        src=prior/"licenses"/name;dest=portable/"licenses"/name
        if src.is_dir():shutil.copytree(src,dest)
        else:cp(src,dest)
    model_notice=(ROOT/"native"/"docs"/"umxl-model.md").read_text(encoding="utf8").replace("[umxl-code-license.md](umxl-code-license.md)","[openunmix-code-LICENSE.txt](openunmix-code-LICENSE.txt)")
    (portable/"licenses"/"umxl-model.md").write_text(model_notice,encoding="utf8")
    cp(audit/"CC-BY-NC-SA-4.0-legalcode.txt",portable/"licenses"/"CC-BY-NC-SA-4.0-legalcode.txt")
    shutil.copytree(audit/"exact-msys2-notices",portable/"licenses"/"msys2-exact")
    # Runtime manifest includes only actual redistributed components.
    manifest={"application_version":VERSION,"components":inv["components"],
              "bundled_ffmpeg":bool(ff),"ffmpeg":None,
              "models":[{"file":f,"sha256":sha(portable/"models"/f)} for f in ("swiftf0.onnx","umxl-vocals-core.onnx")],
              "onnxruntime":{"version":"1.31.0 CPU","sha256":sha(portable/"onnxruntime.dll"),
                             "upstream":"https://github.com/microsoft/onnxruntime/tree/v1.31.0"},
              "application_binaries":{n:sha(portable/n) for n in ("VOCAL2MIDI.exe","vocal2midi_native.exe")}}
    if ff:
        cp(ff/"ffmpeg.exe",portable/"ffmpeg.exe")
        source=audit/"ffmpeg-source"
        orig=source/"ffmpeg-9.0.3"
        for n in ("COPYING.LGPLv2.1","COPYING.LGPLv3","COPYING.GPLv2","COPYING.GPLv3","LICENSE.md"):
            if (orig/n).is_file():cp(orig/n,portable/"licenses"/"ffmpeg"/n)
        for n in ("license.txt","buildconf.txt","demuxers.txt","decoders.txt","encoders.txt","filters.txt","protocols.txt"):
            cp(ff/n,portable/"licenses"/"ffmpeg"/n)
        cp(ROOT/"native"/"packaging"/"build_ffmpeg_audio.sh",portable/"licenses"/"ffmpeg"/"build_ffmpeg_audio.sh")
        manifest["ffmpeg"]={"version":"9.0.3", "sha256":sha(portable/"ffmpeg.exe"),"source_sha256":FFMPEG_TAR_SHA,
                            "source_url":"https://ffmpeg.org/releases/ffmpeg-9.0.3.tar.xz","licence":"LGPL 2.1 or later"}
    (portable/"THIRD-PARTY-INVENTORY.json").write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding="utf8")
    notice=(ROOT/"native"/"packaging"/"THIRD-PARTY-NOTICES.txt").read_text(encoding="utf8")
    selection=("This CPU release bundle includes the separately executable minimal FFmpeg 9.0.3 LGPL build; users may replace it."
               if ff else "This review bundle includes NO FFmpeg executable or library. Install/select your own trusted FFmpeg.")
    (portable/"THIRD-PARTY-NOTICES.txt").write_text(selection+"\n\n"+notice,encoding="utf8")
    (portable/"READ-ME-FIRST.txt").write_text(
        "VOCAL2MIDI 3.2.0. Windows x64 CPU edition. Current VC v14 x64 runtime required; install it from Microsoft.\n"
        "GPU provider is not shipped; GPU edition is planned for v3.2.1, subject to testing. A separate clean Windows test was not performed (maintainer accepted this limitation).\nOpen VOCAL2MIDI.exe. "+selection+"\n"
        "UMX-L model licence is CC BY-NC-SA 4.0, separately from MIT application code. Demucs model is not included.\n"
        "Read THIRD-PARTY-NOTICES.txt. When publishing, make all corresponding source and application source assets available together.\n",
        encoding="utf8")
    checksums(portable)
    # Exact source archives, signatures, binary-package provenance, complete notices and build recipe.
    # Stored rather than recompressed: the source archives are already zstd/xz.
    source_zip=dst/SOURCE_NAME
    with zipfile.ZipFile(source_zip,"x",compression=zipfile.ZIP_STORED,allowZip64=True) as z:
        for s in sources:
            n=s["source_archive"]
            for suffix in ("",".sig",".PKGBUILD",".members.txt",".signature-verification.txt"):
                f=source_dir/(n+suffix)
                z.write(f,"msys2-sources/"+f.name)
        for d in (audit/"build-metadata",audit/"exact-msys2-notices"):
            for f in sorted(d.rglob("*")):
                if f.is_file():z.write(f,d.name+"/"+f.relative_to(d).as_posix())
        z.write(audit/"source-results.json","msys2-source-verification.json")
        z.write(audit/"public-key-verification"/"msys2-public.gpg","msys2-sources/msys2-public.gpg")
        z.writestr("msys2-sources/KEYRING-PROVENANCE.txt","Public MSYS2 keyring, dearmored from the official installed MSYS2 share/pacman/keyrings/msys2.gpg; independently obtain and trust the official keyring from https://github.com/msys2/MSYS2-keyring before verifying source signatures. No private keys included.\n")
        z.write(portable/"THIRD-PARTY-INVENTORY.json","THIRD-PARTY-INVENTORY.json")
        z.write(portable/"THIRD-PARTY-NOTICES.txt","THIRD-PARTY-NOTICES.txt")
        if ff:
            for n in ("ffmpeg-9.0.3.tar.xz","ffmpeg-9.0.3.tar.xz.asc","ffmpeg-devel.asc","PGP-verification.txt"):
                z.write(audit/"ffmpeg-source"/n,"ffmpeg-source/"+n)
            for f in (portable/"licenses"/"ffmpeg").iterdir():
                if f.is_file():z.write(f,"ffmpeg-source/"+f.name)
            z.writestr("ffmpeg-source/changes.diff","") # unmodified official upstream source
    with zipfile.ZipFile(source_zip) as z:
        if z.testzip() is not None:raise RuntimeError("source zip CRC failure")
    binary=dst/("VOCAL2MIDI-v3.2.0-UMXL-Windows-x64-"+("audio" if ff else "external-ffmpeg")+"-portable.zip")
    with zipfile.ZipFile(binary,"x",compression=zipfile.ZIP_DEFLATED,compresslevel=6,allowZip64=True) as z:
        for f in sorted(portable.rglob("*")):
            if f.is_file():z.write(f,"VOCAL2MIDI-3.2.0-UMXL/"+f.relative_to(portable).as_posix())
    with zipfile.ZipFile(binary) as z:
        if z.testzip() is not None:raise RuntimeError("binary zip CRC failure")
    (dst/"RELEASE-ASSET-SHA256.txt").write_text("".join(sha(f)+"  "+f.name+"\n" for f in (source_zip,binary)),encoding="ascii")
    for f in (source_zip,binary):print(f.name,f.stat().st_size,sha(f),flush=True)

if __name__=="__main__":main()

"""Silent structural fixtures; no audio/music generated other than digital zero."""
import struct
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

exe,model,swift=map(Path,sys.argv[1:4])
def run(code,args,out=None,message=None):
    p=subprocess.run([str(exe),*map(str,args)],capture_output=True,timeout=120)
    assert p.returncode==code,(args,p.returncode,p.stdout,p.stderr)
    if out is not None:assert not out.exists(),out
    if message:assert message in p.stderr,(p.stdout,p.stderr)
with tempfile.TemporaryDirectory() as t:
    d=Path(t)
    for n in (44100,48017):
        source=d/f"原生静音-{n}.wav";out=d/f"res-{n}"
        with wave.open(str(source),"wb") as w:
            w.setparams((2,2,44100,0,"NONE",""));w.writeframes(bytes(n*4))
        run(3,["--umxl",model,swift,source,out,"--device","cpu","--umxl-threads","4"],out,b"No notes")
        run(3,["--mix",model,swift,source,out,"--backend","umxl","--umxl-threads","4"],out,b"No notes")
        run(1,["--umxl",swift,swift,source,out],out,b"UMX-L") # reject wrong graph, no fallback
        run(1,["--umxl",d/"absent.onnx",swift,source,out],out,b"missing")
        run(1,["--umxl",model,swift,source,out,"--backend","demucs"],out,b"backend")
    too_short=d/"short.wav"
    with wave.open(str(too_short),"wb") as w:
        w.setparams((2,2,44100,0,"NONE",""));w.writeframes(bytes(2048*4))
    run(1,["--umxl",model,swift,too_short,d/"short-out"],d/"short-out",b"2048")
    over=d/"over-limit.wav";num=44100*600+1;nb=num*4
    with over.open("wb") as f:
        f.write(struct.pack("<4sI4s4sIHHIIHH4sI",b"RIFF",36+nb,b"WAVE",b"fmt ",16,1,2,44100,176400,4,16,b"data",nb))
        f.seek(44+nb-1);f.write(b"\x00")
    run(1,["--umxl",model,swift,over,d/"too-long-out"],d/"too-long-out",b"limit")

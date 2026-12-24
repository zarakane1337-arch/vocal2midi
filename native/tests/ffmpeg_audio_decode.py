"""Verify the purpose-limited FFmpeg and GUI using only developer-generated silence.
The optional full fixture encoder is a development tool, not part of the distribution.
"""
from pathlib import Path
import os, sys, subprocess, tempfile, wave
mini, fixture, gui, swift = (str(Path(p).resolve()) for p in sys.argv[1:5])
env={**os.environ,"QT_QPA_PLATFORM":"offscreen"}
def run(args, **kw):
    return subprocess.run(args, capture_output=True, timeout=60, **kw)
with tempfile.TemporaryDirectory() as t:
    root=Path(t); wav=root/"静音.wav"
    with wave.open(str(wav),"wb") as w:
        w.setparams((2,2,44100,0,"NONE","not compressed"));w.writeframes(bytes(44100*4))
    formats={"wav":None,"mp3":"libmp3lame","flac":"flac","m4a":"aac","aac":"aac","ogg":"libvorbis","opus":"libopus","wma":"wmav2"}
    for ext,codec in formats.items():
        src=wav.with_suffix("."+ext)
        if codec:
            p=run([fixture,"-nostdin","-loglevel","error","-i",str(wav),"-c:a",codec,str(src)])
            assert p.returncode==0,(ext,p.stderr)
        pcm=root/("decoded-"+ext+".wav")
        p=run([mini,"-nostdin","-hide_banner","-loglevel","error","-xerror","-protocol_whitelist","file","-format_whitelist","wav,mp3,flac,aac,ogg,asf,mov,matroska,webm","-i",str(src),"-map","0:a:0","-vn","-sn","-dn","-ar","44100","-ac","2","-c:a","pcm_s16le",str(pcm)])
        assert p.returncode==0,(ext,p.stderr)
        with wave.open(str(pcm),"rb") as w:
            assert w.getnchannels()==2 and w.getframerate()==44100 and w.getsampwidth()==2
            assert w.getnframes()>35000
            data=w.readframes(w.getnframes())
            # Lossy audio can introduce a few LSBs; no musically meaningful sound.
            assert max(abs(int.from_bytes(data[i:i+2],"little",signed=True)) for i in range(0,len(data),2))<=8,ext
        out=root/("gui-"+ext);out.mkdir()
        p=run([gui,"--batch-check",mini,swift,"-",str(src),str(out),"run"],env=env)
        assert p.returncode==1 and b"result=no-notes" in p.stderr and not list(out.iterdir()),(ext,p.returncode,p.stderr)
        print(ext, "decode + GUI no-notes OK",flush=True)
    for name,data in (("broken.mp3",b"not audio"),("playlist.mp3",b"ffconcat version 1.0\nfile 'silence.wav'\n"),("truncated.wav",wav.read_bytes()[:-800])):
        src=root/name;src.write_bytes(data)
        out=root/("gui-"+src.stem);out.mkdir()
        p=run([gui,"--batch-check",mini,swift,"-",str(src),str(out),"run"],env=env)
        assert p.returncode==1 and b"result=failure" in p.stderr and not list(out.iterdir()),(name,p.stderr)
        print(name,"safely rejected",flush=True)
    out=root/"cancel";out.mkdir()
    p=run([gui,"--batch-check",mini,swift,"-",str(wav),str(out),"cancel"],env=env)
    assert p.returncode==1 and b"result=cancelled" in p.stderr and not list(out.iterdir()),p.stderr
    print("cancel OK",flush=True)

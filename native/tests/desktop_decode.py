"""Exercise the real Qt decoder -> native worker -> unpublished failure/cancellation path using only silence."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import wave

gui,ffmpeg,swift = map(lambda x: str(Path(x).resolve()),sys.argv[1:4])
env={**os.environ,"QT_QPA_PLATFORM":"offscreen"}
with tempfile.TemporaryDirectory() as tmp:
    base=Path(tmp)
    wav=base/"静音 (1).wav"
    with wave.open(str(wav),"wb") as f:
        f.setparams((1,2,16000,0,"NONE","not compressed"));f.writeframes(bytes(16000*2))
    for ext in ("wav","flac","mp3"):
        src=wav.with_suffix("."+ext)
        if ext!="wav":
            subprocess.run([ffmpeg,"-nostdin","-loglevel","error","-i",str(wav),str(src)],check=True)
        for action in ("run","cancel"):
            out=base/("out-"+ext+"-"+action);out.mkdir()
            proc=subprocess.run([gui,"--batch-check",ffmpeg,swift,"-",str(src),str(out),action],
                                env=env,capture_output=True,timeout=60)
            assert proc.returncode==1,(ext,action,proc.returncode,proc.stderr)
            # Exit 1 alone could also indicate startup or decoder failure; require semantic marker.
            marker=b"result=no-notes" if action=="run" else b"result=cancelled"
            assert marker in proc.stderr,(ext,action,proc.stderr)
            assert not list(out.iterdir()),(ext,action,list(out.iterdir()))
    broken=base/"broken.mp3";broken.write_bytes(b"this is not an audio container")
    empty=base/"invalid-out";empty.mkdir()
    proc=subprocess.run([gui,"--batch-check",ffmpeg,swift,"-",str(broken),str(empty),"run"],env=env,capture_output=True,timeout=20)
    assert proc.returncode==1 and b"result=failure" in proc.stderr and not list(empty.iterdir()),proc.stderr

    # Relative model paths must be resolved before changing the child CWD.
    out=base/"relative-out";out.mkdir()
    # Use a relative path from the test process cwd, even if the model is in another directory.
    relative_model=os.path.relpath(swift)
    proc=subprocess.run([gui,"--batch-check",ffmpeg,relative_model,"-",str(wav),str(out),"run"],
                        env=env,capture_output=True,timeout=30)
    assert proc.returncode==1 and b"result=no-notes" in proc.stderr and not list(out.iterdir()),proc.stderr
    # Whitelisting file protocol alone would permit an ffconcat playlist to read another local file.
    (base/"fixture.wav").write_bytes(wav.read_bytes())
    playlist=base/"list.mp3"
    playlist.write_text("ffconcat version 1.0\nfile 'fixture.wav'\n", encoding="utf-8")
    truncated=base/"truncated.wav";truncated.write_bytes(wav.read_bytes()[:-800])
    for src in (playlist,truncated):
        out=base/(src.stem+"-out");out.mkdir()
        proc=subprocess.run([gui,"--batch-check",ffmpeg,swift,"-",str(src),str(out),"run"],env=env,capture_output=True,timeout=30)
        assert proc.returncode==1 and b"result=failure" in proc.stderr and not list(out.iterdir()),(src,proc.stderr)

    if len(sys.argv)>4:
        widgets=str(Path(sys.argv[4]).resolve())
        for action in ("no-notes","close"):
            out=base/("window-"+action);out.mkdir()
            proc=subprocess.run([widgets,ffmpeg,swift,"-",str(wav),str(out),action],env=env,capture_output=True,timeout=30)
            assert proc.returncode==0,(action,proc.returncode,proc.stderr)
            assert not list(out.iterdir())

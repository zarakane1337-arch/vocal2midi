"""GUI-to-worker UMX-L default/explicit routes, using only silent WAV fixtures."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import wave
gui,ff,swift,model,widgets=map(Path,sys.argv[1:6])
env={**os.environ,"QT_QPA_PLATFORM":"offscreen"}
with tempfile.TemporaryDirectory() as tmp:
    d=Path(tmp);wav=d/"原生混音静音.wav"
    with wave.open(str(wav),"wb") as f:
        f.setparams((2,2,44100,0,"NONE",""));f.writeframes(bytes(44100*4))
    for action,marker in (("run",b"result=no-notes"),("cancel",b"result=cancelled")):
        out=d/action;out.mkdir()
        p=subprocess.run([str(x) for x in (gui,"--batch-check",ff,swift,model,wav,out,action,"--backend","umxl","--device","cpu","--umxl-threads","4")],
                         env=env,capture_output=True,timeout=60)
        assert p.returncode==1 and marker in p.stderr and not list(out.iterdir()),p.stderr
    # Model mismatch is a failure, never a Demucs/CPU/pure-vocal substitution.
    out=d/"wrong";out.mkdir()
    p=subprocess.run([str(x) for x in (gui,"--batch-check",ff,swift,swift,wav,out,"run","--backend","umxl")],
                     env=env,capture_output=True,timeout=60)
    assert p.returncode==1 and b"result=failure" in p.stderr and not list(out.iterdir()),p.stderr
    # Real widget button exercise; UMX-L selection with correct independent model path.
    for action in ("no-notes","close"):
        out=d/("window-"+action);out.mkdir()
        p=subprocess.run([str(x) for x in (widgets,ff,swift,model,wav,out,action,"umxl")],env=env,capture_output=True,timeout=60)
        assert p.returncode==0 and not list(out.iterdir()),p.stderr

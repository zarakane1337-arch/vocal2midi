"""Developer-only, offline export of the official UMX-L vocals weights.
The resulting model retains CC BY-NC-SA 4.0; VOCAL2MIDI app code is MIT.
"""
import argparse
import hashlib
from pathlib import Path
import torch
import onnx
import openunmix

CHECKPOINT_SHA="bccbd9aa5414a5a1c869277dd9e44f1522beca0b2b2639a84fe4eeb911382fe6"

def sha(path):
    with path.open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()

class ExportableCore(torch.nn.Module):
    def __init__(self,model):
        super().__init__();self.m=model
    def forward(self,mag):
        m=self.m
        x=mag.permute(3,0,1,2)
        frames=x.size(0)
        mix=x.detach().clone()
        x=x[...,:m.nb_bins]
        x=(x+m.input_mean)*m.input_scale
        x=m.fc1(x.reshape(-1,2*m.nb_bins))
        x=m.bn1(x)
        x=torch.tanh(x.reshape(frames,1,m.hidden_size))
        lstm=m.lstm(x)[0]
        x=m.fc2(torch.cat([x,lstm],-1).reshape(-1,2*m.hidden_size))
        x=torch.relu(m.bn2(x))
        x=m.bn3(m.fc3(x)).reshape(frames,1,2,m.nb_output_bins)
        x=torch.relu(x*m.output_scale+m.output_mean)*mix
        return x.permute(1,2,3,0)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("checkpoint",type=Path);p.add_argument("output",type=Path)
    a=p.parse_args()
    if a.output.exists():p.error("output exists")
    if sha(a.checkpoint)!=CHECKPOINT_SHA:p.error("not the expected official UMX-L vocals checkpoint")
    model=openunmix.umxl_spec(["vocals"],"cpu",False)["vocals"]
    state=torch.load(a.checkpoint,map_location="cpu",weights_only=True)
    keys=model.load_state_dict(state,strict=False)
    if keys.missing_keys or set(keys.unexpected_keys)-{"sample_rate","stft.window","transform.0.window"}:
        raise RuntimeError(keys)
    model.freeze();wrapper=ExportableCore(model).eval()
    sample=torch.zeros((1,2,2049,31),dtype=torch.float32)
    with torch.inference_mode():
        probe=torch.zeros((1,2,2049,113),dtype=torch.float32)
        if not torch.equal(model(probe),wrapper(probe)):raise RuntimeError("shape-safe wrapper mismatch")
    torch.onnx.export(wrapper,sample,str(a.output),input_names=["mix_magnitude"],output_names=["vocals_magnitude"],
                      dynamic_axes={"mix_magnitude":{3:"frames"},"vocals_magnitude":{3:"frames"}},
                      opset_version=17,dynamo=False,do_constant_folding=True)
    graph=onnx.load(a.output)
    onnx.helper.set_model_props(graph,{"original_model":"Open-Unmix-Pytorch UMX-L vocals",
        "authors":"Fabian-Robert Stoter, Antoine Liutkus","original_source":"https://zenodo.org/records/5069601",
        "original_sha256":CHECKPOINT_SHA,"license":"CC BY-NC-SA 4.0",
        "license_url":"https://creativecommons.org/licenses/by-nc-sa/4.0/",
        "adaptation":"Exported FP32 spectrum mask core to ONNX opset 17; preserved weights and forward with dynamic frame shapes for non-commercial local research; requires external STFT and Wiener DSP.",
        "upstream_code":"openunmix 1.3.0 (MIT) https://github.com/sigsep/open-unmix-pytorch"})
    onnx.save(graph,a.output)
    onnx.checker.check_model(str(a.output))
    print("UMX-L model SHA256:",sha(a.output))
if __name__=="__main__":main()

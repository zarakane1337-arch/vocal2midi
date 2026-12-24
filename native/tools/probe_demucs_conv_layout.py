"""Compare mathematically equivalent convolution layouts on identical activations."""
import argparse
import numpy as np
import onnx
from onnx import TensorProto, helper
import onnxruntime as ort
import torch
from check_demucs import compare
from export_demucs import RealGraph, WAVE_SHAPE, load_model


def conv_schedule(cin, taps, layout):
    order = np.arange(cin * taps).reshape(cin, taps)
    if layout == "channel":
        return order.ravel()
    if layout == "tap":
        return order.T.ravel()
    block = int(layout.removeprefix("block"))
    return np.concatenate([order[i:i + block].T.ravel() for i in range(0, cin, block)])


def session(mat_in, mat_out):
    nodes = [helper.make_node("MatMul", ["X", "W"], ["dot"]),
             helper.make_node("Add", ["dot", "B"], ["Y"])]
    f = lambda name, dims: helper.make_tensor_value_info(name, TensorProto.FLOAT, dims)
    graph = helper.make_graph(nodes, "matmul", [f("X", ["T", mat_in]), f("W", [mat_in, mat_out]),
                                                 f("B", [mat_out])], [f("Y", ["T", mat_out])])
    ops = [helper.make_opsetid("", 18)]
    options = ort.SessionOptions()
    options.intra_op_num_threads = 4
    return ort.InferenceSession(helper.make_model(graph, opset_imports=ops, ir_version=9).SerializeToString(),
                                options, providers=["CPUExecutionProvider"])


def compare_rounding(name, frames, weight, bias, ref, cin, taps):
    # Use the same fixed sample selection for both signal families. Float64
    # arithmetic followed by a float32 cast preserves the single FP32 rounding
    # for these finite float32 values.
    seq = np.random.default_rng(886).integers(0, len(frames), size=32)
    seq = np.r_[np.arange(8), seq, np.arange(len(frames) - 8, len(frames))]
    frames, ref = frames[seq], ref[seq]
    scores = []
    for layout in ("channel", "tap", "block8", "block16", "block32"):
        idx = conv_schedule(cin, taps, layout)
        product = frames[:, idx, None].astype(np.float64) * weight[None, idx].astype(np.float64)
        for count in set((len(idx), 8 * taps, 16 * taps, 32 * taps)):
            for bias_first in (True, False):
                total = np.broadcast_to(bias, ref.shape).copy() if bias_first else np.zeros_like(ref)
                for start in range(0, len(idx), count):
                    acc = total if count >= len(idx) else np.zeros_like(ref)
                    for p in product[:, start:start + count].transpose(1, 0, 2):
                        acc = (acc + p).astype(np.float32)
                    total = acc if count >= len(idx) else total + acc
                if not bias_first:
                    total += bias
                exact = np.mean(ref == total)
                rms = np.sqrt(np.mean((ref.astype(np.float64) - total) ** 2))
                scores.append((float(exact), float(rms), layout, count, bias_first))
    for exact, rms, layout, count, bias_first in sorted(scores, key=lambda x: (-x[0], x[1]))[:5]:
        print(f"{name}/{layout} count={count} bias_first={bias_first} exact={exact:.8f} rms={rms:.8g}", flush=True)


@torch.inference_mode()
def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--signal", choices=("edge", "random"), default="edge")
    parser.add_argument("--rounding", action="store_true", help="Probe sampled FP32 FMA ordering instead of ORT MatMul.")
    args = parser.parse_args()
    torch.set_num_threads(4)
    torch.manual_seed(312)
    model = load_model()
    g = RealGraph(model)
    wave = torch.zeros(WAVE_SHAPE)
    if args.signal == "edge":
        wave[0, 0, 0] = 1
        wave[0, 1, -1] = -1
    else:
        wave.normal_()
    spec = model._magnitude(model._spec(wave))
    convs = {}

    def hook(m, args, out, name):
        convs[name] = (m, args[0], out)
    handles = [m.register_forward_hook(lambda m, a, y, name=n: hook(m, a, y, name))
               for n, m in model.named_modules() if n.startswith("tencoder.") and isinstance(m, torch.nn.Conv1d)]
    g(wave, spec)
    for handle in handles:
        handle.remove()
    for name, (m, x, y) in convs.items():
        cout, cin, taps = m.weight.shape
        stride, dilation, pad = m.stride[0], m.dilation[0], m.padding[0]
        frames = torch.nn.functional.pad(x, (pad, pad)).unfold(-1, (taps - 1) * dilation + 1, stride)
        frames = frames[0, :, :, ::dilation].permute(1, 0, 2).reshape(-1, cin * taps).numpy()
        weight = m.weight.numpy().reshape(cout, cin * taps).T
        ref = y.numpy()[0].T
        if args.rounding:
            compare_rounding(name, frames, weight, m.bias.numpy(), ref, cin, taps)
            continue
        ort_session = session(cin * taps, cout)
        for layout in ("channel", "tap", "block8", "block16", "block32"):
            perm = conv_schedule(cin, taps, layout)
            args = {"X": np.ascontiguousarray(frames[:, perm]), "W": np.ascontiguousarray(weight[perm]),
                    "B": m.bias.numpy()}
            pred, = ort_session.run(None, args)
            compare(name + "/" + layout, ref, pred, 1e-4)
            print(f"{name}/{layout} exact={np.mean(ref == pred):.8f}", flush=True)


if __name__ == "__main__":
    main()

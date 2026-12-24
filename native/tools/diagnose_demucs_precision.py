"""Diagnose the fixed-window graph on numerical tensors, without changing it."""
import argparse
from pathlib import Path
import time

import numpy as np
import onnx
from onnx import helper
import onnxruntime as ort
import torch

from export_demucs import RealGraph, WAVE_SHAPE, _install_export_norms, load_model
from check_demucs import compare


@torch.inference_mode()
def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", type=Path)
    parser.add_argument("--eager", action="store_true", help="Compare Torch normalization and kernel variants.")
    parser.add_argument("--nodes", action="store_true", help="Expose the outputs of time-branch modules.")
    parser.add_argument("--graft", nargs="+", default=[],
                        help="Diagnostic only: substitute selected time-path tensors from the Torch run.")
    parser.add_argument("--middle", action="store_true", help="Use a single interior impulse.")
    parser.add_argument("--opt", nargs="+", default=["all"], choices=["none", "basic", "extended", "all"])
    args = parser.parse_args()
    torch.set_num_threads(4)
    m = load_model()
    g = RealGraph(m).eval()
    wave = torch.zeros(WAVE_SHAPE)
    if args.middle:
        wave[0, 0, wave.shape[-1] // 2] = 1
    else:
        wave[0, 0, 0] = 1
        wave[0, 1, -1] = -1
    spec = m._magnitude(m._spec(wave))
    opt_table = dict(none=ort.GraphOptimizationLevel.ORT_DISABLE_ALL,
                     basic=ort.GraphOptimizationLevel.ORT_ENABLE_BASIC,
                     extended=ort.GraphOptimizationLevel.ORT_ENABLE_EXTENDED,
                     all=ort.GraphOptimizationLevel.ORT_ENABLE_ALL)
    output_names = ["vocals_wave", "vocals_spec"]
    tracked = []
    checkpoint = {}
    handles = []
    if args.nodes or args.graft:
        graph = onnx.load(args.model)
        nodes = list(graph.graph.node)
        for name, child in m.named_modules():
            name_parts = name.split(".")
            if not name.startswith(("tencoder.", "tdecoder.")):
                continue
            prefix = "/" + ".".join(name_parts[:2])
            if len(name_parts) > 2:
                if name_parts[2] == "dconv" and len(name_parts) > 3:
                    if len(name_parts) != 6:
                        continue
                    prefix += "/dconv/layers." + name_parts[4] + "/layers." + ".".join(name_parts[4:6])
                elif len(name_parts) == 3:
                    prefix += "/" + name_parts[2]
                else:
                    continue
            local_nodes = [n for n in nodes if n.name.startswith(prefix + "/")]
            if not local_nodes:
                continue
            key = name
            if len(name_parts) == 2 and name.startswith("tdecoder."):
                index = 0
            else:
                index = None
            output = local_nodes[-1].output[0]
            if output not in output_names:
                graph.graph.output.append(helper.make_tensor_value_info(output, onnx.TensorProto.FLOAT, None))
                output_names.append(output)
            def hook(_child, _args, actual, key=key, index=index):
                checkpoint[key] = (actual if index is None else actual[index]).numpy()
            handles.append(child.register_forward_hook(hook))
            tracked.append((key, output))
        print(f"Inspecting {len(tracked)} modules", flush=True)
        model = graph.SerializeToString()
        del graph, nodes
    else:
        model = str(args.model)
    ref = g(wave, spec)
    for handle in handles:
        handle.remove()
    for level in args.opt:
        start = time.perf_counter()
        opt = ort.SessionOptions()
        opt.intra_op_num_threads = 4
        opt.graph_optimization_level = opt_table[level]
        session = ort.InferenceSession(model, opt, providers=["CPUExecutionProvider"])
        result = session.run(output_names, {"wave": wave.numpy(), "spec": spec.numpy()})
        del session
        compare(level + "/wave", ref[0], result[0], 1e-4)
        compare(level + "/spec", ref[1], result[1], 1e-4)
        print(f"{level}/session time={time.perf_counter()-start:.3f}s", flush=True)
        out = dict(zip(output_names, result))
        for key, node in tracked if args.nodes else []:
            if out[node].shape == checkpoint[key].shape:
                compare(f"{level}/{key}", checkpoint[key], out[node], 1e-4)
            else:
                print(f"{level}/{key} shape {out[node].shape} != {checkpoint[key].shape}")
        del result, out
    if args.graft:
        mapped = dict(tracked)
        for target in args.graft:
            names = target.split("+")
            graph = onnx.load(args.model)
            data = {"wave": wave.numpy(), "spec": spec.numpy()}
            used = {mapped[name]: checkpoint[name] for name in names}
            for node in graph.graph.node:
                for i, key in enumerate(node.output):
                    if key in used:
                        node.output[i] += "_unused_for_graft"
            for key, value in used.items():
                graph.graph.input.append(helper.make_tensor_value_info(key, onnx.TensorProto.FLOAT, value.shape))
                data[key] = value
            options = ort.SessionOptions()
            options.intra_op_num_threads = 4
            session = ort.InferenceSession(graph.SerializeToString(), options, providers=["CPUExecutionProvider"])
            y, = session.run(["vocals_wave"], data)
            compare("graft/" + target, ref[0], y, 1e-4)
            del session, graph
    if args.eager:
        for name, fn in (("native_no_mkldnn", lambda: torch.backends.mkldnn.flags(enabled=False)),
                         ("export_norms_only", lambda: torch.backends.mkldnn.flags(enabled=True)),
                         ("export_norms_no_mkldnn", lambda: torch.backends.mkldnn.flags(enabled=False))):
            if name == "export_norms_only":
                _install_export_norms(m)
            with fn():
                result = g(wave, spec)
            for suffix, expected, observed in zip(("wave", "spec"), ref, result):
                compare(name + "/" + suffix, expected, observed, 1e-4)


if __name__ == "__main__":
    main()

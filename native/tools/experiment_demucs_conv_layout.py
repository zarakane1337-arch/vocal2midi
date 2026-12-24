"""Experimental ONNX rewrite of the strided time convolutions as blocked MatMul.

The numerical order is parameterized by the channel block, independently of
sample values. This does not change the model weights or its input contract.
"""
import argparse
from hashlib import file_digest
from pathlib import Path

import numpy as np
import onnx
from onnx import helper, numpy_helper

from probe_demucs_conv_layout import conv_schedule

ALT2_SHA256 = "024cdca7829778cf3566807f4fb5fb6917d7c377ca466a6d208f3e18adc36eb4"
LENGTHS = (343980, 85996, 21500, 5376)


def rewrite(source, output, all_time_encoder, match_rounding):
    if source.resolve() == output.resolve() or output.exists():
        raise FileExistsError(output)
    with source.open("rb") as f:
        if file_digest(f, "sha256").hexdigest() != ALT2_SHA256:
            raise ValueError("The source must be the unmodified alt2 graph")
    model = onnx.load(source)
    graph = model.graph
    inits = {x.name: x for x in graph.initializer}
    nodes = []
    count = 0
    for old in graph.node:
        prefix = old.name.partition("/")[2].partition("/")[0]
        if old.op_type != "Conv" or not prefix.startswith("tencoder.") or not (
            all_time_encoder or old.name.endswith("/conv/Conv")
        ):
            nodes.append(old)
            continue
        name = old.name + "/blocked"
        stage = int(prefix.rsplit(".", 1)[-1])
        attrs = {a.name: helper.get_attribute_value(a) for a in old.attribute}
        w = numpy_helper.to_array(inits[old.input[1]])
        cout, cin, taps = w.shape
        assert attrs["group"] == 1
        pl, pr = attrs["pads"]
        d, = attrs["dilations"]
        s, = attrs["strides"]
        n = LENGTHS[stage] if old.name.endswith("/conv/Conv") else LENGTHS[stage] // 4
        frames = 1 + (n + pl + pr - 1 - (taps - 1) * d) // s
        perm = conv_schedule(cin, taps, "block16")
        # The Gather takes one time window per output sample, with independent
        # channel and tap axes, then applies the same permutation to weights.
        def const(label, value):
            key = name + "/" + label
            graph.initializer.append(numpy_helper.from_array(np.asarray(value), key))
            return key

        def emit(op, label, *inputs, output=None, **kw):
            key = output or name + "/" + label
            nodes.append(helper.make_node(op, inputs, [key], name=name + "/" + label, **kw))
            return key

        x = old.input[0]
        if pl or pr:
            x = emit("Pad", "pad", x, const("padding", [0, 0, pl, 0, 0, pr]))
        if taps != 1 or s != 1:
            positions = np.arange(frames)[:, None] * s + np.arange(taps)[None, :] * d
            x = emit("Gather", "windows", x, const("positions", positions), axis=2)
            x = emit("Transpose", "patches", x, perm=[0, 2, 1, 3])
        else:
            x = emit("Transpose", "patches", x, perm=[0, 2, 1])
        x = emit("Reshape", "rows", x, const("shape", [frames, cin * taps]))
        if not np.array_equal(perm, np.arange(cin * taps)):
            x = emit("Gather", "order", x, const("perm", perm), axis=1)
        v = w.reshape(cout, cin * taps).T[perm]
        if match_rounding and taps > 1 and cin >= 16:
            # Each block has its own +0-initialized FMA accumulator. The
            # existing bias initializes a separate sum of complete blocks.
            assert cin % 16 == 0
            nblocks = cin // 16
            rounded_cout = (cout + 15) // 16 * 16
            v = np.pad(v, ((0, 0), (0, rounded_cout - cout))).reshape(nblocks, 16 * taps, rounded_cout)
            x = emit("Reshape", "block_rows", x, const("block_shape", [frames, nblocks, 16 * taps]))
            x = emit("Transpose", "batch_first", x, perm=[1, 0, 2])
            products = emit("MatMul", "dot", x, const("weights", v))
            if rounded_cout != cout:
                products = emit("Gather", "unpad_cout", products, const("out_indices", np.arange(cout)), axis=2)
            y = old.input[2]
            for block in range(nblocks):
                part = emit("Gather", f"part_{block}", products, const(f"part_index_{block}", block), axis=0)
                y = emit("Add", f"total_{block}", y, part)
        elif match_rounding and taps == 1:
            # Include bias as the first term of the dot, preserving single
            # FP32 rounding before the following multiply-add terms.
            bias = numpy_helper.to_array(inits[old.input[2]])
            ones = const("ones", np.ones((frames, 1), dtype=np.float32))
            x = emit("Concat", "bias_col", ones, x, axis=1)
            y = emit("MatMul", "dot", x, const("weights", np.vstack((bias, v))))
        else:
            y = emit("MatMul", "dot", x, const("weights", v))
            y = emit("Add", "bias", y, old.input[2])
        y = emit("Transpose", "channels_first", y, perm=[1, 0])
        emit("Unsqueeze", "batch", y, const("batch_axis", [0]), output=old.output[0])
        count += 1
    assert count == (24 if all_time_encoder else 4)
    used = {x for node in nodes for x in node.input}
    keep = [x for x in graph.initializer if x.name in used]
    del graph.initializer[:]
    graph.initializer.extend(keep)
    del graph.node[:]
    graph.node.extend(nodes)
    output.parent.mkdir(parents=True, exist_ok=True)
    stage = output.with_suffix(".part.onnx")
    if stage.exists():
        raise FileExistsError(stage)
    try:
        onnx.save(model, stage)
        onnx.checker.check_model(str(stage), full_check=True)
        stage.rename(output)
    finally:
        stage.unlink(missing_ok=True)
    print(f"rewritten_conv_count={count} output={output}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--all-time-encoder", action="store_true")
    parser.add_argument("--match-rounding", action="store_true")
    args = parser.parse_args()
    rewrite(args.source, args.output, args.all_time_encoder, args.match_rounding)

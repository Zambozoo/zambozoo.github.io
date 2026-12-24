"""Re-save an ONNX model with its weights split across size-capped external data files."""

import argparse
import json
import os

import numpy as np
import onnx
from onnx import TensorProto, helper, numpy_helper
from onnx.external_data_helper import set_external_data


def to_fp16_storage(model: onnx.ModelProto) -> None:
    """Store float32 initializers as float16, casting back to float32 at load time."""
    graph = model.graph
    casts: list[onnx.NodeProto] = []
    for i, tensor in enumerate(graph.initializer):
        if tensor.data_type != TensorProto.FLOAT or len(tensor.raw_data) < 1024:
            continue
        name = tensor.name
        half = numpy_helper.from_array(numpy_helper.to_array(tensor).astype(np.float16), f"{name}__fp16")
        graph.initializer[i].CopyFrom(half)
        casts.append(helper.make_node("Cast", [half.name], [name], to=TensorProto.FLOAT))
    nodes = casts + list(graph.node)
    del graph.node[:]
    graph.node.extend(nodes)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("src")
    parser.add_argument("dst")
    parser.add_argument("--chunk-mb", type=int, default=45)
    parser.add_argument("--fp16", action="store_true", help="store weights as float16")
    args = parser.parse_args()

    model = onnx.load(args.src)
    if args.fp16:
        to_fp16_storage(model)
    limit = args.chunk_mb * 1024 * 1024
    stem = os.path.splitext(os.path.basename(args.dst))[0]

    chunks: list[str] = []
    size = limit
    for tensor in model.graph.initializer:
        n = len(tensor.raw_data)
        if n < 1024:
            continue
        if size + n > limit:
            chunks.append(f"{stem}.{len(chunks)}.data")
            size = 0
        set_external_data(tensor, chunks[-1])
        size += n

    out_dir = os.path.dirname(os.path.abspath(args.dst))
    for name in chunks:
        path = os.path.join(out_dir, name)
        if os.path.exists(path):
            os.remove(path)
    onnx.save_model(model, args.dst)

    print(json.dumps([{"path": c, "data": c} for c in chunks], indent=2))


if __name__ == "__main__":
    main()

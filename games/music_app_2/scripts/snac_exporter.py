"""Export the SNAC decoder to ONNX.

The model takes one int64 input per SNAC level, codes_0 (coarsest) through
codes_{L-1}, each shaped [1, n * vq_strides[0] / vq_strides[i]], and returns pcm.
"""

import argparse
import math

from audio_codes import import_torch

torch = import_torch()

from snac import SNAC  # noqa: E402

from encode_snac import MODEL  # noqa: E402


_sdpa = torch.nn.functional.scaled_dot_product_attention


def sdpa_4d(q: torch.Tensor, k: torch.Tensor, v: torch.Tensor, *args, **kwargs) -> torch.Tensor:
    """Run attention over [b, h, w, n, d] inputs by folding windows into heads, as ONNX requires 4D."""
    if q.dim() <= 4:
        return _sdpa(q, k, v, *args, **kwargs)
    out = _sdpa(q.flatten(1, 2), k.flatten(1, 2), v.flatten(1, 2), *args, **kwargs)
    return out.unflatten(1, (q.shape[1], -1))


class SNACDecoder(torch.nn.Module):
    def __init__(self, model: SNAC):
        super().__init__()
        self.model = model

    def forward(self, *codes: torch.Tensor) -> torch.Tensor:
        return self.model.decode(list(codes))[0, 0]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", nargs="?", default="snac_decoder.onnx")
    parser.add_argument("--model", default=MODEL)
    args = parser.parse_args()

    model = SNAC.from_pretrained(args.model).eval()
    strides = model.vq_strides
    ratios = [strides[0] // s for s in strides]
    step = math.lcm(strides[0], model.attn_window_size or 1) // strides[0]
    coarse_per_second = model.sampling_rate / (model.hop_length * strides[0])
    m = math.ceil(10 * coarse_per_second / step)

    frames = torch.export.Dim("frames", min=2)
    example = tuple(torch.zeros((1, m * step * r), dtype=torch.int64) for r in ratios)
    shapes = tuple({1: frames * (step * r)} if step * r > 1 else {1: frames} for r in ratios)

    torch.nn.functional.scaled_dot_product_attention = sdpa_4d
    torch.onnx.export(
        SNACDecoder(model).eval(),
        example,
        args.out,
        input_names=[f"codes_{i}" for i in range(len(ratios))],
        output_names=["pcm"],
        dynamic_shapes={"codes": shapes},
        dynamo=True,
    )
    print(f"level ratios {ratios}, coarse frames in multiples of {step}")


if __name__ == "__main__":
    main()

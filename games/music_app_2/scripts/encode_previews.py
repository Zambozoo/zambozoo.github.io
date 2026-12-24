"""Encode audio previews into packed DAC codes for dac_decoder.onnx.

Each output file holds an [n_codebooks, n_frames] code matrix in row-major order,
packed at 10 bits per code, least significant bit first. The frame count is
floor(8 * file_size / (10 * n_codebooks)).
"""

import argparse
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

from audio_codes import AUDIO_SUFFIXES, import_torch, load_audio, pack, unpack

SAMPLE_RATE = 24000
HOP_LENGTH = 320
BITS = 10


def load_model():
    import_torch()
    import dac

    return dac.DAC.load(dac.utils.download(model_type="24khz")).eval()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("src", type=Path, help="directory of audio previews")
    parser.add_argument("dst", type=Path, help="directory to write packed codes to")
    parser.add_argument("--start", type=float, default=0.0, help="window start in seconds")
    parser.add_argument("--seconds", type=float, default=15.0, help="window length in seconds")
    parser.add_argument("--codebooks", type=int, default=12)
    parser.add_argument("--wav-dir", type=Path, help="also write DAC reconstructions here")
    args = parser.parse_args()

    import torch

    model = load_model()
    args.dst.mkdir(parents=True, exist_ok=True)
    if args.wav_dir:
        args.wav_dir.mkdir(parents=True, exist_ok=True)

    failures = 0
    for src in sorted(p for p in args.src.iterdir() if p.suffix.lower() in AUDIO_SUFFIXES):
        dst = args.dst / f"{src.stem}.bin"
        if dst.exists():
            continue
        try:
            audio = load_audio(src, SAMPLE_RATE, args.start, args.seconds)
            if audio.size < HOP_LENGTH:
                raise ValueError("preview shorter than the window start")
            with torch.inference_mode():
                x = model.preprocess(torch.from_numpy(audio)[None, None], SAMPLE_RATE)
                _, codes, *_ = model.encode(x, n_quantizers=args.codebooks)
                codes = codes[:, : args.codebooks]
                matrix = codes[0].numpy()
                packed = pack(matrix, BITS)
                if not np.array_equal(unpack(packed, BITS)[: matrix.size].reshape(matrix.shape), matrix):
                    raise AssertionError("pack round trip mismatch")
                dst.write_bytes(packed)
                if args.wav_dir:
                    z, _, _ = model.quantizer.from_codes(codes)
                    pcm = model.decoder(z)[0, 0].numpy()
                    sf.write(args.wav_dir / f"{src.stem}.wav", pcm, SAMPLE_RATE)
            print(f"ok   {src.name} {codes.shape[-1]} frames {len(packed)} bytes")
        except Exception as e:
            failures += 1
            print(f"FAIL {src.name}: {e}", file=sys.stderr)

    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())

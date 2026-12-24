"""Encode audio previews into packed SNAC codes for snac_decoder.onnx.

Each output file holds the codes of every SNAC level concatenated coarsest first,
packed at log2(codebook_size) bits per code, least significant bit first. Level i
holds n * vq_strides[0] / vq_strides[i] codes, where n is the largest coarse frame
count whose codes fit in the file.
"""

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

from audio_codes import AUDIO_SUFFIXES, import_torch, load_audio, pack, unpack

MODEL = "hubertsiuzdak/snac_32khz"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("src", type=Path, help="directory of audio previews")
    parser.add_argument("dst", type=Path, help="directory to write packed codes to")
    parser.add_argument("--start", type=float, default=0.0, help="window start in seconds")
    parser.add_argument("--starts", type=Path, help="JSON of per-file window starts from pick_windows.py, overriding --start")
    parser.add_argument("--seconds", type=float, default=15.0, help="window length in seconds")
    parser.add_argument("--model", default=MODEL)
    parser.add_argument("--wav-dir", type=Path, help="also write SNAC reconstructions here")
    args = parser.parse_args()

    torch = import_torch()
    from snac import SNAC

    model = SNAC.from_pretrained(args.model).eval()
    bits = int(math.log2(model.codebook_size))
    block = int(model.hop_length) * math.lcm(model.vq_strides[0], model.attn_window_size or 1)
    print(f"{args.model}: {model.sampling_rate} Hz, strides {model.vq_strides}, {bits} bits per code")

    args.dst.mkdir(parents=True, exist_ok=True)
    if args.wav_dir:
        args.wav_dir.mkdir(parents=True, exist_ok=True)

    starts = json.loads(args.starts.read_text()) if args.starts else {}
    failures = 0
    sizes: list[int] = []
    for src in sorted(p for p in args.src.iterdir() if p.suffix.lower() in AUDIO_SUFFIXES):
        dst = args.dst / f"{src.stem}.bin"
        if dst.exists():
            continue
        try:
            audio = load_audio(src, model.sampling_rate, starts.get(src.stem, args.start), args.seconds)
            if audio.size < block:
                raise ValueError("preview shorter than one SNAC block")
            audio = audio[: audio.size // block * block]
            with torch.inference_mode():
                codes = model.encode(torch.from_numpy(audio)[None, None])
                flat = np.concatenate([c[0].numpy() for c in codes])
                packed = pack(flat, bits)
                if not np.array_equal(unpack(packed, bits)[: flat.size], flat):
                    raise AssertionError("pack round trip mismatch")
                dst.write_bytes(packed)
                if args.wav_dir:
                    pcm = model.decode(codes)[0, 0, : audio.size].numpy()
                    sf.write(args.wav_dir / f"{src.stem}.wav", pcm, model.sampling_rate)
            sizes.append(len(packed))
            print(f"ok   {src.name} {[c.shape[-1] for c in codes]} codes {len(packed)} bytes")
        except Exception as e:
            failures += 1
            print(f"FAIL {src.name}: {e}", file=sys.stderr)

    if sizes:
        print(f"{len(sizes)} encoded, {min(sizes)}-{max(sizes)} bytes")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())

"""Render previews with only the coarsest SNAC levels to compare quality against size.

SNAC's levels are residual: each adds detail to the sum of the coarser ones, so
decoding the first k levels gives a lower-bitrate version of the same clip.
"""

import argparse
import math
import subprocess
import sys
from pathlib import Path

import soundfile as sf

import cqr
from audio_codes import AUDIO_SUFFIXES, import_torch, load_audio
from encode_snac import MODEL


def decode_levels(model, codes, k: int):
    """Decode audio from the coarsest k levels of codes."""
    z_q = 0
    for quantizer, level in zip(model.quantizer.quantizers[:k], codes[:k]):
        z = quantizer.out_proj(quantizer.decode_code(level))
        z_q = z_q + z.repeat_interleave(quantizer.stride, dim=-1)
    return model.decoder(z_q)[0, 0]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("src", type=Path, nargs="+", help="preview files or directories")
    parser.add_argument("--start", type=float, default=0.0, help="clip start in seconds")
    parser.add_argument("--seconds", type=float, default=10.0, help="clip length in seconds")
    parser.add_argument("--out", type=Path, default=Path("levels"))
    parser.add_argument("--play", action="store_true", help="play each card's renders in turn")
    args = parser.parse_args()

    torch = import_torch()
    from snac import SNAC

    model = SNAC.from_pretrained(MODEL).eval()
    sr = model.sampling_rate
    bits = int(math.log2(model.codebook_size))
    lcm = math.lcm(model.vq_strides[0], model.attn_window_size or 1)
    block = int(model.hop_length) * lcm
    levels = len(model.vq_strides)
    seconds = int(args.seconds * sr) // block * block / sr

    print(f"{seconds:.2f} s clips")
    for k in range(levels, 0, -1):
        codes = int(seconds * sr) // block * sum(lcm // s for s in model.vq_strides[:k])
        size = math.ceil(codes * bits / 8)
        print(f"  {k} levels: {size} bytes, {"x".join(map(str, cqr.shape_for(size)[::-1]))} CQR")

    files = [f for p in args.src for f in (sorted(p.iterdir()) if p.is_dir() else [p])]
    args.out.mkdir(parents=True, exist_ok=True)
    for src in (f for f in files if f.suffix.lower() in AUDIO_SUFFIXES):
        audio = load_audio(src, sr, args.start, seconds)
        audio = audio[: audio.size // block * block]
        if audio.size == 0:
            print(f"FAIL {src.name}: preview shorter than one block", file=sys.stderr)
            continue
        renders = [(args.out / f"{src.stem}.original.wav", audio)]
        with torch.inference_mode():
            codes = model.encode(torch.from_numpy(audio)[None, None])
            for k in range(levels, 1, -1):
                renders.append((args.out / f"{src.stem}.L{k}.wav", decode_levels(model, codes, k).numpy()))
        for path, pcm in renders:
            sf.write(path, pcm, sr)
        print(f"{src.stem}: written")
        if args.play:
            for path, _ in renders:
                print(f"  playing {path.name}")
                subprocess.run(["afplay", str(path)], check=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

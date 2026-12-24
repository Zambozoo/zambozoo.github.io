"""Play previews as they would sound from a single QR code.

Each preview is encoded with SNAC at the longest length whose base45 text fits
the QR capacity, round-tripped through pack and base45, decoded with the
exported ONNX decoder, and played after the original clip.
"""

import argparse
import math
import subprocess
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

from audio_codes import AUDIO_SUFFIXES, base45_decode, base45_encode, import_torch, load_audio, pack, unpack
from encode_snac import MODEL

QR_V40_L_ALPHANUMERIC = 4296


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("src", type=Path, nargs="+", help="preview files or directories")
    parser.add_argument("--start", type=float, default=0.0, help="clip start in seconds")
    parser.add_argument("--max-chars", type=int, default=QR_V40_L_ALPHANUMERIC)
    parser.add_argument("--decoder", type=Path, default=Path("models/snac_decoder.onnx"))
    parser.add_argument("--out", type=Path, default=Path("listen"))
    parser.add_argument("--no-play", action="store_true")
    args = parser.parse_args()

    torch = import_torch()
    import onnxruntime as ort
    from snac import SNAC

    model = SNAC.from_pretrained(MODEL).eval()
    session = ort.InferenceSession(str(args.decoder), providers=["CPUExecutionProvider"])
    sr = model.sampling_rate
    bits = int(math.log2(model.codebook_size))
    lcm = math.lcm(model.vq_strides[0], model.attn_window_size or 1)
    block = int(model.hop_length) * lcm
    ratios = [model.vq_strides[0] // s for s in model.vq_strides]
    codes_per_block = sum(lcm // s for s in model.vq_strides)

    blocks = 1
    while len(base45_encode(bytes(math.ceil((blocks + 1) * codes_per_block * bits / 8)))) <= args.max_chars:
        blocks += 1
    print(f"{blocks} blocks = {blocks * block / sr:.2f} s per card")

    files = [f for p in args.src for f in (sorted(p.iterdir()) if p.is_dir() else [p])]
    args.out.mkdir(parents=True, exist_ok=True)
    for src in (f for f in files if f.suffix.lower() in AUDIO_SUFFIXES):
        audio = load_audio(src, sr, args.start, blocks * block / sr)
        audio = audio[: audio.size // block * block]
        if audio.size == 0:
            print(f"FAIL {src.name}: preview shorter than one block", file=sys.stderr)
            continue
        with torch.inference_mode():
            codes = model.encode(torch.from_numpy(audio)[None, None])
        text = base45_encode(pack(np.concatenate([c[0].numpy() for c in codes]), bits))
        if len(text) > args.max_chars:
            raise AssertionError(f"{len(text)} chars exceeds {args.max_chars}")

        flat = unpack(base45_decode(text), bits)
        n = flat.size // sum(ratios)
        offsets = np.cumsum([0] + [n * r for r in ratios])
        feeds = {f"codes_{i}": flat[offsets[i] : offsets[i + 1]][None] for i in range(len(ratios))}
        pcm = session.run(None, feeds)[0][: audio.size]

        original = args.out / f"{src.stem}.original.wav"
        decoded = args.out / f"{src.stem}.qr.wav"
        sf.write(original, audio, sr)
        sf.write(decoded, pcm, sr)
        print(f"{src.stem}: {len(text)} chars, {audio.size / sr:.2f} s")
        if not args.no_play:
            for label, path in (("original", original), ("from QR", decoded)):
                print(f"  playing {label}")
                subprocess.run(["afplay", str(path)], check=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

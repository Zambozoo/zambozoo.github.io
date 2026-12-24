"""Pick the most recognisable window of each audio preview.

Candidate windows start on a beat. Each is scored by how loud it is and how much
of its harmony recurs elsewhere in the preview, since choruses tend to be both the
loudest and the most repeated part. The chosen starts are written as JSON mapping
file stem to seconds, which can be edited by hand and passed to encode_snac.py.
Existing entries are kept, so hand edits survive re-runs.
"""

import argparse
import json
import sys
from pathlib import Path

import librosa
import numpy as np
import soundfile as sf

from audio_codes import AUDIO_SUFFIXES, load_audio

SAMPLE_RATE = 22050
HOP = 512
MIN_LAG_SECONDS = 4.0


def zscore(x: np.ndarray) -> np.ndarray:
    return (x - x.mean()) / (x.std() or 1.0)


def pick_start(audio: np.ndarray, seconds: float) -> float:
    """Return the start in seconds of the best window of audio."""
    duration = audio.size / SAMPLE_RATE
    if duration <= seconds:
        return 0.0
    loudness = librosa.amplitude_to_db(librosa.feature.rms(y=audio, hop_length=HOP)[0])
    chroma = librosa.feature.chroma_cqt(y=audio, sr=SAMPLE_RATE, hop_length=HOP)
    chroma /= np.linalg.norm(chroma, axis=0, keepdims=True) + 1e-9
    similarity = chroma.T @ chroma
    frames = similarity.shape[0]
    lag = int(MIN_LAG_SECONDS * SAMPLE_RATE / HOP)
    idx = np.arange(frames)
    similarity[np.abs(idx[:, None] - idx[None, :]) < lag] = 0
    recurrence = similarity.max(axis=1)

    _, beats = librosa.beat.beat_track(y=audio, sr=SAMPLE_RATE, hop_length=HOP)
    width = int(seconds * SAMPLE_RATE / HOP)
    starts = [b for b in beats if b + width <= frames]
    if len(starts) < 2:
        starts = list(range(0, frames - width + 1, max(1, SAMPLE_RATE // (2 * HOP))))
    n = min(frames, loudness.size, recurrence.size)
    loud = np.array([loudness[s : min(s + width, n)].mean() for s in starts])
    recur = np.array([recurrence[s : min(s + width, n)].mean() for s in starts])
    best = starts[int(np.argmax(zscore(loud) + zscore(recur)))]
    return round(float(librosa.frames_to_time(best, sr=SAMPLE_RATE, hop_length=HOP)), 2)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("src", type=Path, help="directory of audio previews")
    parser.add_argument("out", type=Path, help="JSON file of window starts to create or extend")
    parser.add_argument("--seconds", type=float, default=15.0, help="window length in seconds")
    parser.add_argument("--wav-dir", type=Path, help="also write each chosen window here to audition")
    args = parser.parse_args()

    starts = json.loads(args.out.read_text()) if args.out.exists() else {}
    if args.wav_dir:
        args.wav_dir.mkdir(parents=True, exist_ok=True)
    failures = 0
    for src in sorted(p for p in args.src.iterdir() if p.suffix.lower() in AUDIO_SUFFIXES):
        try:
            audio = load_audio(src, SAMPLE_RATE, 0.0, None)
            if src.stem not in starts:
                starts[src.stem] = pick_start(audio, args.seconds)
                print(f"{starts[src.stem]:6.2f}s  {src.name}")
            if args.wav_dir:
                first = int(starts[src.stem] * SAMPLE_RATE)
                clip = audio[first : first + int(args.seconds * SAMPLE_RATE)]
                sf.write(args.wav_dir / f"{src.stem}.wav", clip, SAMPLE_RATE)
        except Exception as e:
            failures += 1
            print(f"FAIL {src.name}: {e}", file=sys.stderr)
    args.out.write_text(json.dumps(dict(sorted(starts.items())), indent=2) + "\n")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())

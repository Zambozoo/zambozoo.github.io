"""Shared helpers for loading previews and bit-packing codec codes."""

import subprocess
import tempfile
from pathlib import Path

import numpy as np
import soundfile as sf

AUDIO_SUFFIXES = {".m4a", ".mp3", ".wav", ".aac", ".flac"}
BASE45 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ $%*+-./:"


def base45_encode(data: bytes) -> str:
    """Encode data per RFC 9285 for QR alphanumeric mode."""
    out = []
    for i in range(0, len(data), 2):
        chunk = data[i : i + 2]
        n = int.from_bytes(chunk, "big")
        for _ in range(3 if len(chunk) == 2 else 2):
            n, r = divmod(n, 45)
            out.append(BASE45[r])
    return "".join(out)


def base45_decode(text: str) -> bytes:
    out = bytearray()
    for i in range(0, len(text), 3):
        chunk = text[i : i + 3]
        n = sum(BASE45.index(c) * 45**j for j, c in enumerate(chunk))
        out += n.to_bytes(2 if len(chunk) == 3 else 1, "big")
    return bytes(out)


def import_torch():
    """Import torch with torch.jit.script restored as a no-op and oneDNN disabled.

    oneDNN's JIT convolution kernels crash on some SNAC layers on Apple silicon.
    """
    import torch

    if not hasattr(torch.jit, "script"):
        torch.jit.script = lambda fn: fn
    torch.backends.mkldnn.enabled = False
    return torch


def pack(codes: np.ndarray, bits: int) -> bytes:
    """Pack non-negative codes at the given width, least significant bit first."""
    shifts = np.arange(bits, dtype=np.uint32)
    flat = (codes.reshape(-1, 1).astype(np.uint32) >> shifts) & 1
    return np.packbits(flat.astype(np.uint8).reshape(-1), bitorder="little").tobytes()


def unpack(data: bytes, bits: int) -> np.ndarray:
    """Return every whole code in data as a flat int64 array."""
    flat = np.unpackbits(np.frombuffer(data, dtype=np.uint8), bitorder="little")
    n = flat.size // bits
    return (flat[: n * bits].reshape(n, bits).astype(np.int64) << np.arange(bits)).sum(axis=1)


def load_audio(path: Path, sample_rate: int, start: float, seconds: float | None) -> np.ndarray:
    """Decode path to mono float32 at sample_rate and return the requested window,
    running to the end when seconds is None."""
    with tempfile.TemporaryDirectory() as tmp:
        wav = Path(tmp) / "audio.wav"
        subprocess.run(
            ["afconvert", "-f", "WAVE", "-d", f"LEF32@{sample_rate}", "-c", "1", str(path), str(wav)],
            check=True,
            capture_output=True,
        )
        audio, sr = sf.read(wav, dtype="float32")
    if sr != sample_rate:
        raise ValueError(f"afconvert produced {sr} Hz")
    first = int(start * sample_rate)
    return audio[first : None if seconds is None else first + int(seconds * sample_rate)]

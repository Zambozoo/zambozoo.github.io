"""Build the song bundle the app downloads.

Every preview is transcoded to HE-AAC and the results are concatenated into
snippets.<hash>.bin, with snippets.json mapping each card id to the byte offset
and length of its clip. Card ids come from ids.json, which gives each preview a
permanent id: new previews get the next free one and existing ids never change,
so printed cards stay valid as songs are added. The manifest holds no song names.
"""

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
AUDIO_SUFFIXES = {".m4a", ".mp3", ".aac", ".wav"}


def assign_ids(stems: list[str], path: Path) -> dict[str, int]:
    """Return ids for stems, extending and saving the mapping at path."""
    ids = json.loads(path.read_text()) if path.exists() else {}
    next_id = max(ids.values(), default=0) + 1
    for stem in stems:
        if stem not in ids:
            ids[stem] = next_id
            next_id += 1
    path.write_text(json.dumps(dict(sorted(ids.items(), key=lambda kv: kv[1])), indent=2, ensure_ascii=False) + "\n")
    return ids


def transcode(src: Path, dst: Path, bitrate: int) -> None:
    if dst.exists() and dst.stat().st_mtime >= src.stat().st_mtime:
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["afconvert", "-f", "m4af", "-d", "aach", "-b", str(bitrate), str(src), str(dst)],
        check=True,
        capture_output=True,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("src", type=Path, help="directory of audio previews")
    parser.add_argument("--ids", type=Path, default=Path(__file__).with_name("ids.json"))
    parser.add_argument("--work", type=Path, default=APP_DIR / "transcoded", help="cache of transcoded clips")
    parser.add_argument("--bitrate", type=int, default=48000, help="HE-AAC bits per second")
    args = parser.parse_args()

    previews = {p.stem: p for p in sorted(args.src.iterdir()) if p.suffix.lower() in AUDIO_SUFFIXES}
    ids = assign_ids(list(previews), args.ids)

    data = bytearray()
    clips: dict[str, list[int]] = {}
    failures = 0
    for stem, card in sorted(ids.items(), key=lambda kv: kv[1]):
        if stem not in previews:
            print(f"skip {card}: no preview for {stem}", file=sys.stderr)
            continue
        out = args.work / f"{card}.m4a"
        try:
            transcode(previews[stem], out, args.bitrate)
        except subprocess.CalledProcessError as e:
            failures += 1
            print(f"FAIL {stem}: {e.stderr.decode().strip()}", file=sys.stderr)
            continue
        clip = out.read_bytes()
        clips[str(card)] = [len(data), len(clip)]
        data += clip

    for old in APP_DIR.glob("snippets.*.bin"):
        old.unlink()
    name = f"snippets.{hashlib.sha256(data).hexdigest()[:12]}.bin"
    (APP_DIR / name).write_bytes(data)
    (APP_DIR / "snippets.json").write_text(json.dumps({"bin": name, "clips": clips}) + "\n")
    print(f"{len(clips)} clips, {len(data) / 1e6:.1f} MB -> {name}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())

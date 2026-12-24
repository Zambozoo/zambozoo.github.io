"""Download the audio preview for every QR-coded card back in a directory.

Each QR code holds either a compact code (s<spotify id> or a<apple id>) or a full
Spotify or Apple Music track URL. Previews are saved as <card name>.<ext>.
"""

import argparse
import glob
import json
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path

import cv2

USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg"}


def get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=30) as res:
        return res.read()


def decode_qr(path: Path) -> str | None:
    img = cv2.imread(str(path))
    if img is None:
        return None
    for detector in (cv2.QRCodeDetector(), cv2.QRCodeDetectorAruco()):
        text, _, _ = detector.detectAndDecode(img)
        if text:
            return text.strip()
    return None


def expand_code(text: str) -> str:
    if m := re.fullmatch(r"s([a-zA-Z0-9]{22})", text):
        return f"https://open.spotify.com/track/{m[1]}"
    if m := re.fullmatch(r"a(\d+)", text):
        return f"https://music.apple.com/us/song/{m[1]}"
    return text


def find_key(node: object, key: str) -> object:
    if isinstance(node, dict):
        if key in node:
            return node[key]
        node = list(node.values())
    if isinstance(node, list):
        for child in node:
            if (found := find_key(child, key)) is not None:
                return found
    return None


def spotify_preview(track_id: str) -> str | None:
    html = get(f"https://open.spotify.com/embed/track/{track_id}").decode()
    m = re.search(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', html, re.S)
    if not m:
        return None
    preview = find_key(json.loads(m[1]), "audioPreview")
    return preview.get("url") if isinstance(preview, dict) else None


def apple_preview(track_id: str, country: str) -> str | None:
    for c in dict.fromkeys([country, "us", "jp", "ca"]):
        query = urllib.parse.urlencode({"id": track_id, "country": c, "entity": "song"})
        results = json.loads(get(f"https://itunes.apple.com/lookup?{query}")).get("results", [])
        track = next((r for r in results if r.get("kind") == "song"), results[0] if results else None)
        if track and track.get("previewUrl"):
            return track["previewUrl"]
    return None


def preview_url(link: str) -> str | None:
    if m := re.search(r"open\.spotify\.com/(?:intl-[a-z]+/)?track/([a-zA-Z0-9]+)", link):
        return spotify_preview(m[1])
    m = re.search(r"music\.apple\.com/\S*[?&]i=(\d+)", link) or re.search(
        r"music\.apple\.com/[^/\s]+/song/(?:[^/\s]+/)?(\d+)", link
    )
    if m:
        country = (re.search(r"music\.apple\.com/([a-z]{2})/", link) or [None, "us"])[1]
        return apple_preview(m[1], country)
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cards", type=Path, help="directory of card back images")
    parser.add_argument("out", type=Path, help="directory to write previews to")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    failures = 0
    for card in sorted(p for p in args.cards.iterdir() if p.suffix.lower() in IMAGE_SUFFIXES):
        if any(args.out.glob(f"{glob.escape(card.stem)}.*")):
            continue
        try:
            text = decode_qr(card)
            if not text:
                raise ValueError("no QR code found")
            link = expand_code(text)
            url = preview_url(link)
            if not url:
                raise ValueError(f"no preview for {link}")
            ext = Path(urllib.parse.urlparse(url).path).suffix or ".mp3"
            (args.out / f"{card.stem}{ext}").write_bytes(get(url))
            print(f"ok   {card.name}")
        except Exception as e:
            failures += 1
            print(f"FAIL {card.name}: {e}", file=sys.stderr)

    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())

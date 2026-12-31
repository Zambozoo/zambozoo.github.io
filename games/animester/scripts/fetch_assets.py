"""Download the fonts and MyAnimeList cover images the generators need.

Files that already exist are left alone, so reruns only fetch what is missing.
"""

import argparse
import sys
import time
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

import symbols
from aztec_cards import FONT
from card_fronts import COVERS, EMOJI_FONT, ENTRIES, TEXT_FONT, read_entries

USER_AGENT = "Mozilla/5.0 (compatible; animester)"
FONTS = {
    FONT: "https://github.com/google/fonts/raw/main/ofl/lobster/Lobster-Regular.ttf",
    TEXT_FONT: "https://github.com/google/fonts/raw/main/ofl/roboto/Roboto%5Bwdth,wght%5D.ttf",
    symbols.FONT: "https://github.com/google/fonts/raw/main/ofl/notosansjp/NotoSansJP%5Bwght%5D.ttf",
    EMOJI_FONT: "https://github.com/google/fonts/raw/main/ofl/notoemoji/NotoEmoji%5Bwght%5D.ttf",
}
PAGE_DELAY_S = 0.4


class CoverParser(HTMLParser):
    """Find the first img with itemprop="image", falling back to og:image."""

    def __init__(self) -> None:
        super().__init__()
        self.cover = ""
        self.og = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        if tag == "img" and not self.cover and a.get("itemprop") == "image":
            self.cover = a.get("data-src") or a.get("src", "")
        elif tag == "meta" and not self.og and a.get("property") == "og:image":
            self.og = a.get("content", "")

    def src(self) -> str:
        return self.cover or self.og


def cover_url(page_url: str, html: str) -> str:
    """Return the absolute cover image URL in a MyAnimeList anime page."""
    parser = CoverParser()
    parser.feed(html)
    if not parser.src():
        raise ValueError(f"no cover image found on {page_url}")
    return urllib.parse.urljoin(page_url, parser.src())


def get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=15) as resp:
        return resp.read()


def save(url: str, dst: Path) -> None:
    data = get(url)
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(data)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--entries", type=Path, default=ENTRIES)
    parser.add_argument("--covers", type=Path, default=COVERS)
    args = parser.parse_args()

    failures = 0
    for dst, url in FONTS.items():
        if dst.exists():
            continue
        try:
            save(url, dst)
            print(f"font  {dst.name}")
        except OSError as e:
            failures += 1
            print(f"FAIL {dst.name}: {e}", file=sys.stderr)

    for entry in read_entries(args.entries):
        dst = args.covers / f"{entry.anime_id}.jpg"
        if dst.exists():
            continue
        time.sleep(PAGE_DELAY_S)
        try:
            save(cover_url(entry.anime_url, get(entry.anime_url).decode()), dst)
            print(f"cover {entry.anime_id}  {entry.stem}")
        except (OSError, ValueError) as e:
            failures += 1
            print(f"FAIL {entry.stem}: {e}", file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())

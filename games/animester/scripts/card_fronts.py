"""Render a mini card front PNG for every entry in anime.tsv, sized to match the backs.

Each front shows the year, the anime's cover art, and the anime and song
titles, marked 💿 and ♫, on a flat background whose colour is stable across
reruns. Fonts and covers come from fetch_assets.py.
"""

import argparse
import colorsys
import hashlib
import re
import sys
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

from aztec_cards import BLEED_IN, DPI, FONT, MARGIN_IN, MINI_IN, card_file

SCRIPTS = Path(__file__).resolve().parent
ENTRIES = SCRIPTS / "anime.tsv"
COVERS = SCRIPTS / "covers"
TEXT_FONT = SCRIPTS / "fonts" / "Roboto.ttf"
JP_FONT = SCRIPTS / "fonts" / "NotoSansJP.ttf"
EMOJI_FONT = SCRIPTS / "fonts" / "NotoEmoji.ttf"

TEXT_SCALE = 0.06
YEAR_SCALE = 3.5
LINE_SPACING = 1.1
MIN_FONT_SCALE = 0.5
BORDER_IN = 0.06
RADIUS_IN = 0.125
SUPERSAMPLE = 4
BLANK = (255, 255, 255)
MISSING = "\U0010fffd"

MAL_ANIME_ID = re.compile(r"/anime/(\d+)")


@dataclass(frozen=True)
class Icon:
    """A glyph drawn before a title, in the title's colour, from a monochrome font."""

    glyph: str
    font: Path


SHOW_ICON = Icon("💿", EMOJI_FONT)
SONG_ICON = Icon("♫", JP_FONT)


@dataclass(frozen=True)
class Entry:
    stem: str
    year: int
    anime_title: str
    anime_url: str
    song_title: str

    @property
    def anime_id(self) -> str:
        return MAL_ANIME_ID.search(self.anime_url).group(1)


def parse_entry(line: str) -> Entry:
    """Return the entry for a STEM, YEAR, ANIME_TITLE, ANIME_URL, SONG_TITLE line."""
    fields = [f.strip() for f in line.split("\t")]
    if len(fields) != 5:
        raise ValueError(f"expected 5 tab-separated fields, got {len(fields)}")
    stem, year, anime_title, anime_url, song_title = fields
    if not MAL_ANIME_ID.search(anime_url):
        raise ValueError(f"invalid myanimelist url {anime_url!r}")
    return Entry(stem, int(year), anime_title, anime_url, song_title)


def read_entries(path: Path) -> list[Entry]:
    """Return the entries in path, skipping blank and # comment lines."""
    entries = []
    for n, line in enumerate(path.read_text().splitlines(), 1):
        if not line.strip() or line.startswith("#"):
            continue
        try:
            entries.append(parse_entry(line))
        except ValueError as e:
            raise ValueError(f"{path}:{n}: {e}") from e
    return entries


def palette(entry: Entry) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
    """Return a dark background and light accent with a hue derived from entry."""
    key = "\t".join([str(entry.year), entry.anime_title, entry.anime_id, entry.song_title])
    hue = int.from_bytes(hashlib.sha256(key.encode()).digest()[:8]) / 2**64
    return hls(hue, 0.30, 0.55), hls(hue, 0.85, 0.80)


def hls(h: float, l: float, s: float) -> tuple[int, int, int]:
    return tuple(round(c * 255) for c in colorsys.hls_to_rgb(h, l, s))


def rounded_mask(size: tuple[int, int], radius: float) -> Image.Image:
    """Return an antialiased rounded rectangle mask filling size."""
    big = Image.new("L", (size[0] * SUPERSAMPLE, size[1] * SUPERSAMPLE), 0)
    ImageDraw.Draw(big).rounded_rectangle((0, 0, big.width - 1, big.height - 1), radius * SUPERSAMPLE, fill=255)
    return big.resize(size, Image.Resampling.LANCZOS)


def load_font(path: Path, size: float, weight: str = "Regular") -> ImageFont.FreeTypeFont:
    """Return the font at path at size pixels, set to the named weight if it is a variable font."""
    font = ImageFont.truetype(str(path), round(size))
    try:
        font.set_variation_by_name(weight)
    except (OSError, ValueError):
        pass
    return font


def has_glyph(font_path: Path, glyph: str) -> bool:
    """Report whether the font at font_path draws glyph rather than its missing glyph box."""
    font = ImageFont.truetype(str(font_path), 64)

    def ink(text: str) -> bytes:
        img = Image.new("L", (192, 192), 0)
        ImageDraw.Draw(img).text((96, 96), text, font=font, fill=255, anchor="mm")
        return img.tobytes()

    drawn = ink(glyph)
    return drawn != ink(MISSING) and any(drawn)


def wrap(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, width: float, indent: float = 0) -> list[str]:
    """Return text greedily split into lines no wider than width where possible,
    the first line also leaving room for indent."""
    lines: list[str] = []
    for word in text.split():
        limit = width - indent if len(lines) == 1 else width
        if lines and draw.textlength(f"{lines[-1]} {word}", font=font) <= limit:
            lines[-1] += f" {word}"
        else:
            lines.append(word)
    return lines


def draw_centered(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, size: float, x: float, y: float,
                  fill: tuple[int, int, int]) -> None:
    """Draw text horizontally centred on x with its optical middle at y."""
    draw.text((x, y + 0.275 * size), text, font=font, fill=fill, anchor="ms")


def draw_footer(draw: ImageDraw.ImageDraw, font_path: Path, size: float, width: float, max_h: float, center: tuple[float, float],
                fill: tuple[int, int, int], *titles: tuple[Icon, str]) -> None:
    """Stack titles, each led by its icon, centred on center, shrinking the font
    until they fit in max_h."""
    floor = size * MIN_FONT_SCALE
    while True:
        font = ImageFont.truetype(str(font_path), round(size))
        icon_fonts = [load_font(icon.font, size) for icon, _ in titles]
        indents = [draw.textlength(icon.glyph, font=f) + draw.textlength(" ", font=font)
                   for (icon, _), f in zip(titles, icon_fonts)]
        blocks = [wrap(draw, t, font, width, indent) for (_, t), indent in zip(titles, indents)]
        heights = [len(lines) * size * LINE_SPACING for lines in blocks]
        gap = size * 0.5
        total = sum(heights) + gap * (len(titles) - 1)
        if total <= max_h or size <= floor:
            break
        size *= 0.95

    line_h = size * LINE_SPACING
    x, y = center[0], center[1] - total / 2
    for (icon, _), icon_font, indent, lines, h in zip(titles, icon_fonts, indents, blocks, heights):
        for j, line in enumerate(lines):
            mid = y + j * line_h + line_h / 2
            if j:
                draw_centered(draw, line, font, size, x, mid, fill)
                continue
            left = x - (indent + draw.textlength(line, font=font)) / 2
            baseline = mid + 0.275 * size
            draw.text((left, baseline), icon.glyph, font=icon_font, fill=fill, anchor="ls")
            draw.text((left + indent, baseline), line, font=font, fill=fill, anchor="ls")
        y += h + gap


def layout() -> tuple[float, float, int]:
    """Return the text size, year size and art frame side in pixels for a card front."""
    text_size = TEXT_SCALE * MINI_IN[0] * DPI
    year_size = text_size * YEAR_SCALE
    safe_w = (MINI_IN[0] - 2 * MARGIN_IN) * DPI
    safe_h = (MINI_IN[1] - 2 * MARGIN_IN) * DPI
    return text_size, year_size, int(max(0, min(safe_w, safe_h - (year_size * 1.5 + text_size * 3.5))))


def render_art(art: Image.Image | None, frame: tuple[int, int, int], background: tuple[int, int, int],
               greyscale: bool = False) -> Image.Image:
    """Return the square art frame of a card front: art cropped to fill a rounded
    frame of colour frame on background, or a blank white frame if art is None."""
    side = layout()[2]
    out = Image.new("RGB", (side, side), background)
    if not side:
        return out
    radius = RADIUS_IN * DPI
    border = round(BORDER_IN * DPI)
    out.paste(frame, (0, 0), rounded_mask((side, side), radius))
    inner = side - 2 * border
    if inner > 0:
        if art is None:
            cover = Image.new("RGB", (inner, inner), BLANK)
        else:
            art = ImageOps.grayscale(art) if greyscale else art
            cover = ImageOps.fit(art.convert("RGB"), (inner, inner), Image.Resampling.BICUBIC)
        out.paste(cover, (border, border), rounded_mask((inner, inner), max(0, radius - BORDER_IN * DPI)))
    return out


def render_front(entry: Entry, art: Image.Image | None, year_font: Path, text_font: Path, printable: bool = False,
                 icons: tuple[Icon, Icon] = (SHOW_ICON, SONG_ICON)) -> Image.Image:
    """Return the mini card front for entry with art as its cover image, or a
    blank white frame if art is None, and icons before the anime and song titles."""
    width, height = (round((side + 2 * BLEED_IN) * DPI) for side in MINI_IN)
    dark, light = ((255, 255, 255), (0, 0, 0)) if printable else palette(entry)
    out = Image.new("RGB", (width, height), dark)
    draw = ImageDraw.Draw(out)

    text_size, year_size, art_size = layout()
    safe_y = (BLEED_IN + MARGIN_IN) * DPI
    safe_w = (MINI_IN[0] - 2 * MARGIN_IN) * DPI
    safe_bottom = safe_y + (MINI_IN[1] - 2 * MARGIN_IN) * DPI
    art_x = (width - art_size) // 2
    art_top = (height - art_size) // 2
    art_bottom = art_top + art_size
    out.paste(render_art(art, light, dark, printable), (art_x, art_top))

    year = ImageFont.truetype(str(year_font), round(year_size))
    draw_centered(draw, str(entry.year), year, year_size, width / 2, (safe_y + art_top) / 2 - year_size * 0.1, light)
    draw_footer(draw, text_font, text_size, safe_w, safe_bottom - art_bottom, (width / 2, (art_bottom + safe_bottom) / 2), light,
                (icons[0], entry.anime_title), (icons[1], entry.song_title))
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dst", type=Path, help="directory to write PNGs to")
    parser.add_argument("--entries", type=Path, default=ENTRIES)
    parser.add_argument("--covers", type=Path, default=COVERS, help="directory of <myanimelist id>.jpg covers")
    parser.add_argument("--year-font", type=Path, default=FONT)
    parser.add_argument("--text-font", type=Path, default=TEXT_FONT)
    parser.add_argument("--print", dest="printable", action="store_true", help="greyscale art, black on white")
    parser.add_argument("--blank-art", action="store_true", help="leave the art frame empty instead of using covers")
    parser.add_argument("--show-icon-font", type=Path, default=SHOW_ICON.font, help=f"font for {SHOW_ICON.glyph}")
    parser.add_argument("--song-icon-font", type=Path, default=SONG_ICON.font, help=f"font for {SONG_ICON.glyph}")
    args = parser.parse_args()

    icons = (Icon(SHOW_ICON.glyph, args.show_icon_font), Icon(SONG_ICON.glyph, args.song_icon_font))
    for font in (args.year_font, args.text_font, *(icon.font for icon in icons)):
        if not font.exists():
            print(f"missing {font}; run fetch_assets.py", file=sys.stderr)
            return 1
    for icon in icons:
        if not has_glyph(icon.font, icon.glyph):
            print(f"{icon.font} has no glyph for {icon.glyph}", file=sys.stderr)
            return 1

    args.dst.mkdir(parents=True, exist_ok=True)
    failures = 0
    for entry in read_entries(args.entries):
        dst = args.dst / card_file(entry.stem, "face")
        if args.blank_art:
            render_front(entry, None, args.year_font, args.text_font, args.printable, icons).save(dst)
            print(entry.stem)
            continue
        cover = args.covers / f"{entry.anime_id}.jpg"
        if not cover.exists():
            failures += 1
            print(f"FAIL {entry.stem}: missing {cover}; run fetch_assets.py", file=sys.stderr)
            continue
        with Image.open(cover) as art:
            render_front(entry, art, args.year_font, args.text_font, args.printable, icons).save(dst)
        print(entry.stem)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())

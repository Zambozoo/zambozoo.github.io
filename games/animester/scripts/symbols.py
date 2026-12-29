"""Render black on white PNGs of centred music symbols: 歌 and ♪ at 225x225 px,
♫♪ and a triangle of 歌 at 300x300 px. Each symbol stays clear of the bleed and
margin used for the cards."""

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from aztec_cards import BLEED_IN, DPI, MARGIN_IN

INSET_PX = round((BLEED_IN + MARGIN_IN) * DPI)
WEIGHT = "Bold"
RENDER_PX = 1000
FONT = Path(__file__).resolve().parent / "fonts" / "NotoSansJP.ttf"
TRIANGLE_DX = 0.55
TRIANGLE_DY = 0.55


@dataclass(frozen=True)
class Symbol:
    """Texts drawn at (dx, dy) offsets in font sizes, fitted to a side x side image."""

    side: int
    glyphs: tuple[tuple[str, float, float], ...]


SYMBOLS = {
    "uta": Symbol(225, (("歌", 0, 0),)),
    "note": Symbol(225, (("♪", 0, 0),)),
    "notes": Symbol(300, (("♫♪", 0, 0),)),
    "uta_triangle": Symbol(300, (
        ("歌", 0, -TRIANGLE_DY),
        ("歌", -TRIANGLE_DX, TRIANGLE_DY),
        ("歌", TRIANGLE_DX, TRIANGLE_DY),
    )),
}
MISSING = "\U0010fffd"


def load_font(path: Path, size: int) -> ImageFont.FreeTypeFont:
    font = ImageFont.truetype(str(path), size)
    try:
        font.set_variation_by_name(WEIGHT)
    except OSError:
        pass
    return font


def draw(glyphs: tuple[tuple[str, float, float], ...], font: ImageFont.FreeTypeFont) -> Image.Image:
    """Return glyphs drawn white on black around the centre of a canvas four times the font size."""
    out = Image.new("L", (4 * RENDER_PX, 4 * RENDER_PX), 0)
    canvas = ImageDraw.Draw(out)
    for text, dx, dy in glyphs:
        canvas.text((2 * RENDER_PX + dx * RENDER_PX, 2 * RENDER_PX + dy * RENDER_PX), text, font=font, fill=255, anchor="mm")
    return out


def render_symbol(symbol: Symbol, font_path: Path) -> Image.Image:
    """Return symbol scaled so its ink fills the image inside INSET_PX and centred on it."""
    font = load_font(font_path, RENDER_PX)
    missing = draw(((MISSING, 0, 0),), font).tobytes()
    for char in {c for text, _, _ in symbol.glyphs for c in text}:
        if draw(((char, 0, 0),), font).tobytes() == missing:
            raise ValueError(f"{font_path} has no glyph for {char}")
    big = draw(symbol.glyphs, font)
    ink = big.crop(big.getbbox())
    side = symbol.side
    scale = (side - 2 * INSET_PX) / max(ink.size)
    ink = ink.resize((max(1, round(ink.width * scale)), max(1, round(ink.height * scale))), Image.Resampling.LANCZOS)
    out = Image.new("L", (side, side), 255)
    out.paste(0, ((side - ink.width) // 2, (side - ink.height) // 2), ink)
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dst", type=Path, help="directory to write PNGs to")
    parser.add_argument("--font", type=Path, default=FONT, help="font with every symbol")
    args = parser.parse_args()

    if not args.font.exists():
        print(f"missing {args.font}; run fetch_assets.py", file=sys.stderr)
        return 1
    args.dst.mkdir(parents=True, exist_ok=True)
    for name, symbol in SYMBOLS.items():
        render_symbol(symbol, args.font).save(args.dst / f"{name}.png")
        print(f"{name}.png")
    return 0


if __name__ == "__main__":
    sys.exit(main())

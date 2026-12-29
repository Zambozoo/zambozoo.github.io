"""Render a 600x825 px mini card back PNG with an Aztec code for every card id in ids.json.

Each code holds the text MC<id>, which the app looks up in the song bundle.
"""

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import zxingcpp
from PIL import Image, ImageDraw, ImageFont

CODE_PREFIX = "MC"
QUIET_MODULES = 2
DPI = 300
MINI_IN = (1.75, 2.5)
BLEED_IN = 0.125
MARGIN_IN = 0.125
TITLE_SCALE = 0.12
FONT = Path(__file__).with_name("fonts") / "Lobster-Regular.ttf"


def card_file(stem: str, face: str) -> str:
    """Return the PNG name for the given face ("front" or "back") of the card stem."""
    return f"{stem}[{face}].png"


def render(card: int, module_px: int) -> np.ndarray:
    """Return a greyscale image of the Aztec code for card with a white margin."""
    code = zxingcpp.create_barcode(f"{CODE_PREFIX}{card}", zxingcpp.BarcodeFormat.Aztec)
    grid = np.pad(np.array(code.to_image(add_quiet_zones=False)), QUIET_MODULES, constant_values=255)
    return np.kron(grid, np.ones((module_px, module_px), dtype=np.uint8))


def render_card(card: int, title: str, font: Path) -> Image.Image:
    """Return the mini card back for card: the code centred in the safe area
    with title above it and, upside down, below it, laid out like the
    temporalize card backs."""
    width, height = (round((side + 2 * BLEED_IN) * DPI) for side in MINI_IN)
    box = int(min(side - 2 * MARGIN_IN for side in MINI_IN) * DPI)
    modules = render(card, 1).shape[0] - 2 * QUIET_MODULES
    code = Image.fromarray(render(card, box // (modules + 2)))
    out = Image.new("L", (width, height), 255)
    top = (height - code.height) // 2
    out.paste(code, ((width - code.width) // 2, top))

    face = ImageFont.truetype(str(font), round(width * TITLE_SCALE))
    banner = Image.new("L", (width, top), 255)
    ImageDraw.Draw(banner).text((width / 2, top / 2), title, font=face, fill=0, anchor="mm")
    out.paste(banner, (0, 0))
    out.paste(banner.rotate(180), (0, height - top))
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dst", type=Path, help="directory to write PNGs to")
    parser.add_argument("--ids", type=Path, default=Path(__file__).with_name("ids.json"))
    parser.add_argument("--title", default="Anime-ster", help="printed above and below the code")
    parser.add_argument("--font", type=Path, default=FONT)
    args = parser.parse_args()

    args.dst.mkdir(parents=True, exist_ok=True)
    for stem, card in json.loads(args.ids.read_text()).items():
        render_card(card, args.title, args.font).save(args.dst / card_file(stem, "back"))
        print(f"{card:4d}  {stem}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

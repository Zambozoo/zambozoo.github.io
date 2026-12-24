"""Render a CQR image for every payload .bin file in a directory."""

import argparse
import sys
from pathlib import Path

from PIL import Image

import cqr

CARD_ASPECT = 88 / 63


def grid_shape(text: str) -> tuple[int, int]:
    cols, rows = (int(v) for v in text.lower().split("x"))
    return rows, cols


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("src", type=Path, help="directory of payload .bin files")
    parser.add_argument("dst", type=Path, help="directory to write PNGs to")
    parser.add_argument("--width-mm", type=float, help="printed width including the quiet zone")
    parser.add_argument("--dpi", type=int, default=300, help="print resolution recorded in the PNG")
    parser.add_argument("--module-px", type=int, default=6, help="pixels per module when --width-mm is not set")
    parser.add_argument("--aspect", type=float, default=CARD_ASPECT, help="printed height over width; defaults to a 63x88 mm card")
    parser.add_argument("--grid", type=grid_shape, help="modules WxH, each 4k + 1; defaults to the smallest of --aspect that fits")
    args = parser.parse_args()

    args.dst.mkdir(parents=True, exist_ok=True)
    for src in sorted(args.src.glob("*.bin")):
        payload = src.read_bytes()
        grid = cqr.encode(payload, args.grid, args.aspect)
        rows, cols = grid.shape
        modules = cols + 2 * cqr.QUIET
        module_px = args.module_px
        if args.width_mm:
            module_px = max(1, round(args.width_mm / 25.4 * args.dpi / modules))
        image = Image.fromarray(cqr.render(grid, module_px))
        image.save(args.dst / f"{src.stem}.png", dpi=(args.dpi, args.dpi))
        mm = module_px / args.dpi * 25.4
        print(
            f"{src.stem}: {len(payload)} bytes, {cols}x{rows}, {module_px} px/module, "
            f"{modules * mm:.1f}x{(rows + 2 * cqr.QUIET) * mm:.1f} mm at {args.dpi} dpi ({mm:.2f} mm/module)"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())

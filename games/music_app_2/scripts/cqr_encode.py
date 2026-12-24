"""Render a CQR image for every payload .bin file in a directory."""

import argparse
import sys
from pathlib import Path

from PIL import Image

import cqr

QUIET_MODULES = 3


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("src", type=Path, help="directory of payload .bin files")
    parser.add_argument("dst", type=Path, help="directory to write PNGs to")
    parser.add_argument("--width-mm", type=float, help="printed width including the quiet zone")
    parser.add_argument("--dpi", type=int, default=300, help="print resolution recorded in the PNG")
    parser.add_argument("--module-px", type=int, default=6, help="pixels per module when --width-mm is not set")
    parser.add_argument("--size", type=int, help="grid size, 4k + 1; defaults to the smallest that fits")
    args = parser.parse_args()

    args.dst.mkdir(parents=True, exist_ok=True)
    for src in sorted(args.src.glob("*.bin")):
        payload = src.read_bytes()
        grid = cqr.encode(payload, args.size)
        modules = grid.shape[0] + 2 * QUIET_MODULES
        module_px = args.module_px
        if args.width_mm:
            module_px = max(1, round(args.width_mm / 25.4 * args.dpi / modules))
        image = Image.fromarray(cqr.render(grid, module_px, QUIET_MODULES))
        image.save(args.dst / f"{src.stem}.png", dpi=(args.dpi, args.dpi))
        width_mm = modules * module_px / args.dpi * 25.4
        print(
            f"{src.stem}: {len(payload)} bytes, {grid.shape[0]}x{grid.shape[0]}, "
            f"{module_px} px/module, {width_mm:.1f} mm at {args.dpi} dpi ({width_mm / modules:.2f} mm/module)"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())

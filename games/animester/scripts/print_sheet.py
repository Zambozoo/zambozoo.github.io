"""Write a printable PDF of every card's cover art in its black frame, at the
size it has on the card fronts, in a grid on letter or A4 pages.

Cut along the outer edge of each frame and paste the art onto fronts made with
card_fronts.py --blank-art. Images are stored losslessly.
"""

import argparse
import sys
import zlib
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from aztec_cards import DPI
from card_fronts import COVERS, ENTRIES, read_entries, render_art

PT_PER_IN = 72
PAPERS = {"letter": (8.5, 11), "a4": (8.27, 11.69)}
MARGIN_IN = 0.25
FRAME = (0, 0, 0)
PAPER = (255, 255, 255)


@dataclass(frozen=True)
class Placement:
    """An image index and its lower left corner on a page, in points."""

    index: int
    x: float
    y: float


def layout(count: int, size: tuple[float, float], page: tuple[float, float], margin: float) -> list[list[Placement]]:
    """Return pages of placements for count images of the given point size, each
    page's images in order in a grid centred on the page."""
    w, h = size
    cols = int((page[0] - 2 * margin) // w)
    rows = int((page[1] - 2 * margin) // h)
    if not cols or not rows:
        raise ValueError(f"{w / PT_PER_IN:.2f}x{h / PT_PER_IN:.2f} in image does not fit on the page")
    per_page = cols * rows
    pages = []
    for first in range(0, count, per_page):
        n = min(per_page, count - first)
        left = (page[0] - min(cols, n) * w) / 2
        top = (page[1] + -(-n // cols) * h) / 2
        pages.append([Placement(first + i, left + (i % cols) * w, top - (i // cols + 1) * h) for i in range(n)])
    return pages


def image_object(img: Image.Image) -> bytes:
    """Return the body of a Flate-compressed PDF image XObject for img."""
    img = img.convert("RGB")
    data = zlib.compress(img.tobytes(), 9)
    head = (f"<< /Type /XObject /Subtype /Image /Width {img.width} /Height {img.height} /ColorSpace /DeviceRGB "
            f"/BitsPerComponent 8 /Filter /FlateDecode /Length {len(data)} >>\nstream\n")
    return head.encode() + data + b"\nendstream"


def write_pdf(path: Path, images: list[Image.Image], page: tuple[float, float], margin: float, dpi: float) -> int:
    """Write equally sized images to path in a grid on pages of the given point
    size; return the page count."""
    size = (images[0].width * PT_PER_IN / dpi, images[0].height * PT_PER_IN / dpi)
    if any(img.size != images[0].size for img in images):
        raise ValueError("images differ in size")
    pages = layout(len(images), size, page, margin)

    # Objects 1 and 2 are the catalog and page tree; each page then takes a page,
    # a content stream and one object per image.
    bodies: dict[int, bytes] = {1: b"<< /Type /Catalog /Pages 2 0 R >>"}
    kids = []
    num = 3
    for placements in pages:
        page_num, content_num = num, num + 1
        num += 2
        xobjects, ops = [], []
        for pl in placements:
            bodies[num] = image_object(images[pl.index])
            xobjects.append(f"/Im{num} {num} 0 R")
            ops.append(f"q {size[0]:.3f} 0 0 {size[1]:.3f} {pl.x:.3f} {pl.y:.3f} cm /Im{num} Do Q")
            num += 1
        content = "\n".join(ops).encode()
        bodies[content_num] = f"<< /Length {len(content)} >>\nstream\n".encode() + content + b"\nendstream"
        bodies[page_num] = (f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {page[0]:.2f} {page[1]:.2f}] "
                            f"/Resources << /XObject << {' '.join(xobjects)} >> >> /Contents {content_num} 0 R >>").encode()
        kids.append(f"{page_num} 0 R")
    bodies[2] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>".encode()

    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = {}
    for n in sorted(bodies):
        offsets[n] = len(out)
        out += f"{n} 0 obj\n".encode() + bodies[n] + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {num}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{offsets[n]:010d} 00000 n \n".encode() for n in range(1, num))
    out += f"trailer\n<< /Size {num} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    path.write_bytes(out)
    return len(pages)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dst", type=Path, help="PDF to write")
    parser.add_argument("--entries", type=Path, default=ENTRIES)
    parser.add_argument("--covers", type=Path, default=COVERS, help="directory of <myanimelist id>.jpg covers")
    parser.add_argument("--paper", choices=PAPERS, default="letter")
    parser.add_argument("--margin", type=float, default=MARGIN_IN, help="minimum page margin in inches")
    parser.add_argument("--grey", action="store_true", help="greyscale art")
    args = parser.parse_args()

    images = []
    for entry in read_entries(args.entries):
        cover = args.covers / f"{entry.anime_id}.jpg"
        if not cover.exists():
            print(f"missing {cover}; run fetch_assets.py", file=sys.stderr)
            return 1
        with Image.open(cover) as art:
            images.append(render_art(art, FRAME, PAPER, args.grey))

    page = tuple(side * PT_PER_IN for side in PAPERS[args.paper])
    try:
        pages = write_pdf(args.dst, images, page, args.margin * PT_PER_IN, DPI)
    except ValueError as e:
        print(e, file=sys.stderr)
        return 1
    print(f"{len(images)} covers on {pages} pages -> {args.dst}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

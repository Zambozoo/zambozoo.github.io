"""Tests for the bundle builder, Aztec card backs, card fronts, symbols, print sheets and asset fetcher.

Card codes are read back with zxing-wasm, the reader the app uses; pass its
installed package directory with --zxing.
"""

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

import cv2
import numpy as np

import aztec_cards
import build_bundle
import card_fronts
import fetch_assets
import print_sheet
import symbols
from PIL import Image

NODE_RUNNER = Path(__file__).with_name("aztec_node.mjs")


def test_ids(tmp: Path) -> None:
    path = tmp / "ids.json"
    first = build_bundle.assign_ids(["b", "a"], path)
    second = build_bundle.assign_ids(["c", "a", "b"], path)
    assert first == {"b": 1, "a": 2}, first
    assert second == {"b": 1, "a": 2, "c": 3}, second
    assert json.loads(path.read_text()) == second
    print("ids: stable and extended")


def test_bundle(tmp: Path) -> None:
    previews = tmp / "previews"
    previews.mkdir()
    rng = np.random.default_rng(0)
    sources = {}
    for name in ("x.m4a", "y.mp3", "z.m4a"):
        sources[Path(name).stem] = rng.integers(0, 256, int(rng.integers(100, 5000))).astype(np.uint8).tobytes()
        (previews / name).write_bytes(sources[Path(name).stem])
    (previews / "notes.txt").write_text("ignored")

    app = tmp / "app"
    app.mkdir()
    (app / "snippets.0123456789ab.bin").write_bytes(b"stale")
    build_bundle.APP_DIR = app
    build_bundle.transcode = lambda src, dst, bitrate: (dst.parent.mkdir(parents=True, exist_ok=True), shutil.copy(src, dst))
    ids = tmp / "ids.json"
    ids.write_text(json.dumps({"z": 7}))
    sys.argv = ["build_bundle.py", str(previews), "--ids", str(ids), "--work", str(tmp / "work")]
    assert build_bundle.main() == 0

    manifest = json.loads((app / "snippets.json").read_text())
    data = (app / manifest["bin"]).read_bytes()
    assert [p.name for p in app.glob("snippets.*.bin")] == [manifest["bin"]]
    mapping = json.loads(ids.read_text())
    assert mapping == {"z": 7, "x": 8, "y": 9}, mapping
    for stem, card in mapping.items():
        offset, length = manifest["clips"][str(card)]
        assert data[offset : offset + length] == sources[stem], stem
    assert "x" not in json.dumps(manifest["clips"])
    print(f"bundle: {len(manifest['clips'])} clips sliced back exactly, stale bundle removed")


def photo(image: np.ndarray, rng: np.random.Generator, side: int, angle: float = 0, tilt: float = 0,
          blur: float = 0, noise: float = 0, jpeg: int = 0) -> np.ndarray:
    """Place a greyscale image on a 1080x1080 table-coloured frame with its longer
    side spanning side pixels, then degrade it."""
    rgb = np.dstack([image] * 3)
    half = np.array([image.shape[1], image.shape[0]]) * side / (2 * max(image.shape))
    corners = np.array([[-1, -1], [1, -1], [1, 1], [-1, 1]], dtype=np.float64) * half
    theta = np.deg2rad(angle)
    rot = np.array([[np.cos(theta), -np.sin(theta)], [np.sin(theta), np.cos(theta)]])
    dst = corners @ rot.T + 540 + rng.uniform(-tilt, tilt, (4, 2)) * side
    src = np.array([[0, 0], [rgb.shape[1], 0], [rgb.shape[1], rgb.shape[0]], [0, rgb.shape[0]]], dtype=np.float32)
    warp = cv2.getPerspectiveTransform(src, dst.astype(np.float32))
    out = cv2.warpPerspective(rgb, warp, (1080, 1080), flags=cv2.INTER_AREA, borderValue=(120, 100, 80)).astype(np.float64)
    if blur:
        out = cv2.GaussianBlur(out, (0, 0), blur)
    out += rng.normal(0, noise, out.shape) if noise else 0
    out = np.clip(out, 0, 255).astype(np.uint8)
    if jpeg:
        out = cv2.imdecode(cv2.imencode(".jpg", out, [cv2.IMWRITE_JPEG_QUALITY, jpeg])[1], cv2.IMREAD_COLOR)
    return out


def read_codes(zxing: Path, images: list[np.ndarray], tmp: Path) -> list[str | None]:
    cases = []
    for i, rgb in enumerate(images):
        path = tmp / f"{i}.rgba"
        np.dstack([rgb, np.full(rgb.shape[:2], 255, np.uint8)]).tofile(path)
        cases.append({"path": str(path), "width": rgb.shape[1], "height": rgb.shape[0]})
    (tmp / "cases.json").write_text(json.dumps(cases))
    out = subprocess.run(["node", str(NODE_RUNNER), str(zxing), str(tmp / "cases.json")], check=True, capture_output=True, text=True)
    return json.loads(out.stdout)


def test_cards(zxing: Path, tmp: Path) -> None:
    rng = np.random.default_rng(1)
    conditions = {
        "clean": {},
        "small (6 px/module)": dict(side=200),
        "rotated": dict(angle=33),
        "perspective": dict(tilt=0.08),
        "blur": dict(blur=2.0),
        "noise + jpeg": dict(noise=8, jpeg=60),
        "combined": dict(angle=-12, tilt=0.05, blur=1.5, noise=5, jpeg=70),
    }
    for card in (1, 42, 999, 99999):
        back = np.array(aztec_cards.render_card(card, "Anime-ster", aztec_cards.FONT))
        assert back.shape == (825, 600), back.shape
        images = [photo(back, rng, **({"side": 900} | c)) for c in conditions.values()]
        texts = read_codes(zxing, images, tmp)
        bad = [name for name, text in zip(conditions, texts) if text != f"MC{card}"]
        assert not bad, f"card {card}: {bad} failed, read {texts}"
    print(f"cards: mini backs for ids 1-99999 read in all {len(conditions)} conditions")


def test_card_id() -> None:
    cases = [
        (None, None), ({}, None), ({"text": ""}, None), ({"text": "hello"}, None), ({"text": "MC"}, None),
        ({"text": "MC12a"}, None), ({"text": "MC-1"}, None), ({"text": "MC42"}, "42"), ({"text": "MC007"}, "7"),
    ]
    script = (
        "import { cardId } from './card.js';"
        "import { readFileSync } from 'node:fs';"
        "console.log(JSON.stringify(JSON.parse(readFileSync(0, 'utf8')).map((h) => cardId(h ?? undefined))));"
    )
    out = subprocess.run(["node", "--input-type=module", "-e", script], input=json.dumps([h for h, _ in cases]),
                         cwd=Path(__file__).resolve().parent.parent, capture_output=True, text=True, check=True)
    got = json.loads(out.stdout)
    bad = [(h, want, g) for (h, want), g in zip(cases, got) if g != want]
    assert not bad, bad
    print(f"card ids: {len(cases)} cases ok, including no code found")


def test_entries() -> None:
    entries = card_fronts.read_entries(card_fronts.ENTRIES)
    ids = json.loads(Path(__file__).with_name("ids.json").read_text())
    assert [e.stem for e in entries] == list(ids), "anime.tsv stems must match ids.json"
    for line in ("a\t1999\tA\thttps://myanimelist.net/anime/1\tS\textra", "a\t1999\tA\thttps://example.com/1\tS",
                 "a\tyear\tA\thttps://myanimelist.net/anime/1\tS"):
        try:
            card_fronts.parse_entry(line)
        except ValueError:
            continue
        raise AssertionError(f"accepted {line!r}")
    assert card_fronts.parse_entry("a\t1999\tA\thttps://myanimelist.net/anime/42/A\tS").anime_id == "42"
    print(f"entries: {len(entries)} match ids.json, bad lines rejected")


def test_fronts(icons: tuple[card_fronts.Icon, card_fronts.Icon]) -> None:
    entry = card_fronts.Entry("1999_A", 1999, "Anime With A Rather Long Title To Wrap", "https://myanimelist.net/anime/1", "Song")
    other = card_fronts.Entry("2000_B", 2000, "B", "https://myanimelist.net/anime/2", "Song B")
    art = Image.new("RGB", (300, 420), (10, 200, 30))
    font = aztec_cards.FONT
    front = np.array(card_fronts.render_front(entry, art, font, font, icons=icons))
    assert front.shape == (825, 600, 3), front.shape
    dark, _ = card_fronts.palette(entry)
    assert tuple(front[0, 0]) == dark, front[0, 0]
    assert tuple(front[412, 300]) == (10, 200, 30), front[412, 300]
    assert np.array_equal(front, np.array(card_fronts.render_front(entry, art, font, font, icons=icons))), "not deterministic"
    assert tuple(np.array(card_fronts.render_front(other, art, font, font, icons=icons))[0, 0]) != dark, "palette ignores entry"

    printable = np.array(card_fronts.render_front(entry, art, font, font, printable=True, icons=icons))
    assert tuple(printable[0, 0]) == (255, 255, 255), printable[0, 0]
    r, g, b = printable[412, 300]
    assert r == g == b, printable[412, 300]
    side = card_fronts.layout()[2]
    frame = np.array(card_fronts.render_art(art, (0, 0, 0), (255, 255, 255)))
    assert frame.shape == (side, side, 3), frame.shape
    assert tuple(frame[0, 0]) == (255, 255, 255) and tuple(frame[side // 2, 2]) == (0, 0, 0), "frame not drawn"
    top, left = (825 - side) // 2, (600 - side) // 2
    _, light = card_fronts.palette(entry)
    assert np.array_equal(front[top : top + side, left : left + side],
                          np.array(card_fronts.render_art(art, light, dark))), "front art differs from frame"
    blank = np.array(card_fronts.render_front(entry, None, font, font, icons=icons))
    assert tuple(blank[412, 300]) == card_fronts.BLANK, blank[412, 300]
    assert np.array_equal(blank[:200], front[:200]), "blank art changed the header"
    assert aztec_cards.card_file("1999_A", "front") == "1999_A[front].png"
    for icon in icons:
        assert card_fronts.has_glyph(icon.font, icon.glyph), icon
    assert not card_fronts.has_glyph(font, card_fronts.SHOW_ICON.glyph), "Lobster has no 💿"
    bare = (card_fronts.Icon(" ", icons[0].font), card_fronts.Icon(" ", icons[1].font))
    footer = slice((825 + card_fronts.layout()[2]) // 2, 825)
    assert not np.array_equal(printable[footer], np.array(card_fronts.render_front(entry, art, font, font, True, bare))[footer]), \
        "icons not drawn"
    assert (printable[footer].max(axis=2) == printable[footer].min(axis=2)).all(), "print footer not black and white"
    print("fronts: 600x825, art centred, stable per-entry palette, printable greyscale")


def test_cover_url() -> None:
    page = "https://myanimelist.net/anime/1/A"
    cases = [
        ('<img itemprop="image" data-src="/img/a.jpg" src="lazy.gif">', "https://myanimelist.net/img/a.jpg"),
        ('<img src="x.jpg"><img itemprop="image" src="https://cdn.example/b.jpg">', "https://cdn.example/b.jpg"),
        ('<meta property="og:image" content="https://cdn.example/og.jpg"><img src="x.jpg">', "https://cdn.example/og.jpg"),
    ]
    for html, want in cases:
        got = fetch_assets.cover_url(page, html)
        assert got == want, (html, got)
    try:
        fetch_assets.cover_url(page, "<img src='x.jpg'>")
    except ValueError:
        pass
    else:
        raise AssertionError("accepted page without cover")
    print(f"cover urls: {len(cases)} pages parsed, missing cover rejected")


def test_symbols(font: Path) -> None:
    for name, symbol in symbols.SYMBOLS.items():
        img = np.array(symbols.render_symbol(symbol, font))
        side = symbol.side
        assert img.shape == (side, side), (name, img.shape)
        assert img.min() == 0 and img[0, 0] == 255, name
        rows, cols = np.nonzero(img < 128)
        centre = ((rows.min() + rows.max()) / 2, (cols.min() + cols.max()) / 2)
        assert all(abs(c - (side - 1) / 2) <= 2 for c in centre), (name, centre)
        span = max(rows.max() - rows.min(), cols.max() - cols.min()) + 1
        assert abs(span - (side - 2 * symbols.INSET_PX)) <= 4, (name, span)
        assert min(rows.min(), cols.min(), side - 1 - rows.max(), side - 1 - cols.max()) >= symbols.INSET_PX - 1, name
    try:
        symbols.render_symbol(symbols.Symbol(225, (("歌", 0, 0), (symbols.MISSING, 1, 0))), font)
    except ValueError:
        pass
    else:
        raise AssertionError("rendered a missing glyph")
    print(f"symbols: {', '.join(symbols.SYMBOLS)} centred and sized, missing glyph rejected")


def test_layout() -> None:
    size, page, margin = (96.0, 96.0), (612.0, 792.0), 18.0
    pages = print_sheet.layout(50, size, page, margin)
    assert [len(p) for p in pages] == [42, 8], [len(p) for p in pages]
    assert [pl.index for p in pages for pl in p] == list(range(50))
    for p in pages:
        for pl in p:
            assert margin <= pl.x and pl.x + size[0] <= page[0] - margin, pl
            assert margin <= pl.y and pl.y + size[1] <= page[1] - margin, pl
        xs, ys = sorted({pl.x for pl in p}), sorted({pl.y for pl in p})
        assert all(b - a == size[0] for a, b in zip(xs, xs[1:])), xs
        assert all(b - a == size[1] for a, b in zip(ys, ys[1:])), ys
        assert abs((xs[0] + xs[-1] + size[0]) / 2 - page[0] / 2) < 1e-9, "grid not centred"
    try:
        print_sheet.layout(1, (700.0, 100.0), page, margin)
    except ValueError:
        pass
    else:
        raise AssertionError("laid out an image wider than the page")
    print("layout: 42 frames per letter page, grid centred within margins")


def test_pdf(tmp: Path) -> None:
    rng = np.random.default_rng(2)
    images = [Image.fromarray(rng.integers(0, 256, (399, 399, 3), dtype=np.uint8)) for _ in range(43)]
    pdf = tmp / "sheet.pdf"
    assert print_sheet.write_pdf(pdf, images, (612.0, 792.0), 18.0, 300) == 2
    data = pdf.read_bytes()
    assert data.count(b"/Type /Page ") == 2 and b"/Count 2" in data
    start = int(data[data.rindex(b"startxref") + 10:].split()[0])
    entries = data[start:].split(b"trailer")[0].splitlines()[3:]
    for n, entry in enumerate(entries, 1):
        offset = int(entry.split()[0])
        assert data[offset:].startswith(f"{n} 0 obj".encode()), n
    stored = [zlib.decompress(data[m.end() : m.end() + int(m[1])])
              for m in re.finditer(rb"/FlateDecode /Length (\d+) >>\nstream\n", data)]
    assert stored == [img.tobytes() for img in images], "pixels not stored losslessly in order"
    try:
        print_sheet.write_pdf(pdf, images + [Image.new("RGB", (10, 10))], (612.0, 792.0), 18.0, 300)
    except ValueError:
        pass
    else:
        raise AssertionError("accepted mixed sizes")
    print("pdf: 43 frames on 2 pages, valid xref, pixels stored losslessly")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--zxing", type=Path, required=True, help="installed zxing-wasm package directory")
    parser.add_argument("--symbol-font", type=Path, default=symbols.FONT, help="font with the 歌 and ♪ symbols")
    parser.add_argument("--show-icon-font", type=Path, default=card_fronts.SHOW_ICON.font)
    parser.add_argument("--song-icon-font", type=Path, default=card_fronts.SONG_ICON.font)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        for name, test in (("ids", test_ids), ("bundle", test_bundle), ("pdf", test_pdf)):
            (Path(tmp) / name).mkdir()
            test(Path(tmp) / name)
        test_card_id()
        test_entries()
        test_fronts((card_fronts.Icon(card_fronts.SHOW_ICON.glyph, args.show_icon_font),
                     card_fronts.Icon(card_fronts.SONG_ICON.glyph, args.song_icon_font)))
        test_cover_url()
        test_layout()
        test_symbols(args.symbol_font)
        test_cards(args.zxing, Path(tmp))


if __name__ == "__main__":
    main()

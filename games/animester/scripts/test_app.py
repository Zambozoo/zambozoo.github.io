"""Tests for the bundle builder, Aztec card backs, card fronts, symbols and asset fetcher.

Card codes are read back with zxing-wasm, the reader the app uses; pass its
installed package directory with --zxing.
"""

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import cv2
import numpy as np

import aztec_cards
import build_bundle
import card_fronts
import fetch_assets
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


def test_fronts() -> None:
    entry = card_fronts.Entry("1999_A", 1999, "Anime With A Rather Long Title To Wrap", "https://myanimelist.net/anime/1", "Song")
    other = card_fronts.Entry("2000_B", 2000, "B", "https://myanimelist.net/anime/2", "Song B")
    art = Image.new("RGB", (300, 420), (10, 200, 30))
    font = aztec_cards.FONT
    front = np.array(card_fronts.render_front(entry, art, font, font))
    assert front.shape == (825, 600, 3), front.shape
    dark, _ = card_fronts.palette(entry)
    assert tuple(front[0, 0]) == dark, front[0, 0]
    assert tuple(front[412, 300]) == (10, 200, 30), front[412, 300]
    assert np.array_equal(front, np.array(card_fronts.render_front(entry, art, font, font))), "not deterministic"
    assert tuple(np.array(card_fronts.render_front(other, art, font, font))[0, 0]) != dark, "palette ignores entry"

    printable = np.array(card_fronts.render_front(entry, art, font, font, printable=True))
    assert tuple(printable[0, 0]) == (255, 255, 255), printable[0, 0]
    r, g, b = printable[412, 300]
    assert r == g == b, printable[412, 300]
    assert aztec_cards.card_file("1999_A", "front") == "1999_A[front].png"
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


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--zxing", type=Path, required=True, help="installed zxing-wasm package directory")
    parser.add_argument("--symbol-font", type=Path, default=symbols.FONT, help="font with the 歌 and ♪ symbols")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        for name, test in (("ids", test_ids), ("bundle", test_bundle)):
            (Path(tmp) / name).mkdir()
            test(Path(tmp) / name)
        test_card_id()
        test_entries()
        test_fronts()
        test_cover_url()
        test_symbols(args.symbol_font)
        test_cards(args.zxing, Path(tmp))


if __name__ == "__main__":
    main()

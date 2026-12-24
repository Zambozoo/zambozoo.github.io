"""Round-trip tests for the CQR encoder (cqr.py) and browser decoder (cqr.js)."""

import json
import subprocess
from pathlib import Path

import cv2
import numpy as np

import cqr
from cqr_decode import decode_images

ROOT = Path(__file__).resolve().parent.parent
CARD = 88 / 63


def photo(
    image: np.ndarray,
    rng: np.random.Generator,
    angle: float = 0.0,
    tilt: float = 0.0,
    blur: float = 0.0,
    cast: tuple[float, float, float] = (1.0, 1.0, 1.0),
    gradient: float = 0.0,
    noise: float = 0.0,
    jpeg: int = 0,
    canvas: tuple[int, int] = (960, 1280),
    fill: float = 0.75,
) -> np.ndarray:
    """Simulate a phone photo of image: warp onto a background, then degrade it."""
    w, h = canvas
    scale = fill * min(w / image.shape[1], h / image.shape[0])
    half = np.array([image.shape[1], image.shape[0]]) * scale / 2
    centre = np.array([w / 2, h / 2])
    corners = np.array([[-1, -1], [1, -1], [1, 1], [-1, 1]], dtype=np.float64) * half
    theta = np.deg2rad(angle)
    rot = np.array([[np.cos(theta), -np.sin(theta)], [np.sin(theta), np.cos(theta)]])
    dst = corners @ rot.T + centre + rng.uniform(-tilt, tilt, (4, 2)) * half.min() * 2
    src = np.array([[0, 0], [image.shape[1], 0], [image.shape[1], image.shape[0]], [0, image.shape[0]]], dtype=np.float64)
    warp = cv2.getPerspectiveTransform(src.astype(np.float32), dst.astype(np.float32))
    out = cv2.warpPerspective(image, warp, (w, h), flags=cv2.INTER_AREA, borderValue=(120, 100, 80)).astype(np.float64)
    if blur:
        out = cv2.GaussianBlur(out, (0, 0), blur)
    out *= np.array(cast)
    if gradient:
        out *= np.linspace(1 - gradient, 1, w)[None, :, None]
    if noise:
        out += rng.normal(0, noise, out.shape)
    out = np.clip(out, 0, 255).astype(np.uint8)
    if jpeg:
        _, buf = cv2.imencode(".jpg", cv2.cvtColor(out, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, jpeg])
        out = cv2.cvtColor(cv2.imdecode(buf, cv2.IMREAD_COLOR), cv2.COLOR_BGR2RGB)
    return out


def test_reed_solomon() -> None:
    rng = np.random.default_rng(0)
    cases = []
    for nsym in (2, 10, 20, 40):
        for errors in range(nsym // 2 + 1):
            msg = rng.integers(0, 256, 200).astype(np.uint8).tobytes()
            cw = bytearray(cqr.rs_encode(msg, nsym))
            for pos in rng.choice(len(cw), errors, replace=False):
                cw[pos] ^= int(rng.integers(1, 256))
            cases.append({"cw": list(cw), "nsym": nsym, "msg": list(msg)})
    script = (
        "import { rsCorrect } from './cqr.js';"
        "import { readFileSync } from 'node:fs';"
        "const cases = JSON.parse(readFileSync(0, 'utf8'));"
        "console.log(JSON.stringify(cases.map(({ cw, nsym, msg }) =>"
        " rsCorrect(cw, nsym) && cw.slice(0, msg.length).every((v, i) => v === msg[i]))));"
    )
    out = subprocess.run(
        ["node", "--input-type=module", "-e", script], input=json.dumps(cases), cwd=ROOT, capture_output=True, text=True, check=True
    )
    results = json.loads(out.stdout)
    assert all(results), f"{results.count(False)} of {len(results)} RS cases failed"
    print(f"reed-solomon: {len(results)} cases ok")


def check(name: str, images: list[np.ndarray], payloads: list[bytes], shapes: list[tuple[int, int]] | None = None) -> None:
    results = decode_images(images)
    bad = [i for i, (r, p) in enumerate(zip(results, payloads)) if r["payload"] != p]
    if shapes:
        bad += [i for i, (r, s) in enumerate(zip(results, shapes)) if (r.get("rows"), r.get("cols")) != s and i not in bad]
    ms = max(r["ms"] for r in results)
    assert not bad, f"{name}: cases {bad} failed"
    print(f"{name}: {len(images)} ok, slowest {ms:.0f} ms")


def main() -> None:
    test_reed_solomon()

    rng = np.random.default_rng(1)
    payloads = [rng.integers(0, 256, n).astype(np.uint8).tobytes() for n in (1, 300, 1440, 2340, 2790, 3510)]
    for p in payloads:
        print(f"{len(p)} bytes -> square {cqr.shape_for(len(p))}, card {cqr.shape_for(len(p), CARD)}")
    renders = [cqr.render(cqr.encode(p), 8) for p in payloads]
    check("clean square", renders, payloads)

    shapes = [(25, 25), (45, 25), (25, 49), (29, 57), (113, 77)]
    grids = [cqr.encode(payloads[0], s) for s in shapes]
    check("clean shapes", [cqr.render(g, 6) for g in grids], [payloads[0]] * len(grids), shapes)
    cards = [cqr.encode(p, aspect=CARD) for p in payloads]
    check("clean card", [cqr.render(g, 8) for g in cards], payloads, [g.shape for g in cards])

    damaged = []
    for p in payloads[1:]:
        grid = cqr.encode(p, aspect=CARD)
        positions = cqr.data_positions(grid.shape)
        hit = positions[rng.choice(len(positions), len(positions) // 100, replace=False)]
        shift = rng.integers(1, cqr.COLOURS, len(hit))
        grid[hit[:, 0], hit[:, 1]] = (grid[hit[:, 0], hit[:, 1]] + shift) % cqr.COLOURS
        damaged.append(cqr.render(grid, 8))
    check("1% modules wrong", damaged, payloads[1:])

    rng = np.random.default_rng(2)
    p = payloads[3]
    conditions = {
        "rotated 90/180/270/17": [dict(angle=a) for a in (90, 180, 270, 17)],
        "perspective": [dict(tilt=0.04), dict(tilt=0.07, angle=-8)],
        "blur": [dict(blur=1.0), dict(blur=1.6)],
        "warm cast + gradient": [dict(cast=(1.0, 0.9, 0.7), gradient=0.4)],
        "noise + jpeg": [dict(noise=6, jpeg=70)],
        "combined": [dict(angle=7, tilt=0.03, blur=1.0, cast=(0.95, 0.9, 0.75), gradient=0.3, noise=4, jpeg=80)],
    }
    for shape, image in (("square", renders[3]), ("card", cqr.render(cards[3], 8))):
        for name, cases in conditions.items():
            check(f"{shape} {name}", [photo(image, rng, **c) for c in cases], [p] * len(cases))


if __name__ == "__main__":
    main()

"""Decode CQR images (renders or phone photos) with the browser decoder under Node."""

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import cv2
import numpy as np

NODE_RUNNER = Path(__file__).with_name("cqr_node.mjs")


def decode_images(images: list[np.ndarray]) -> list[dict]:
    """Decode RGB images with cqr.js, returning {payload: bytes | None, rows, cols, ms} per image."""
    with tempfile.TemporaryDirectory() as tmp:
        cases = []
        for i, rgb in enumerate(images):
            path = Path(tmp) / f"{i}.rgba"
            rgba = np.dstack([rgb, np.full(rgb.shape[:2], 255, dtype=np.uint8)])
            path.write_bytes(np.ascontiguousarray(rgba).tobytes())
            cases.append({"path": str(path), "width": rgb.shape[1], "height": rgb.shape[0]})
        manifest = Path(tmp) / "cases.json"
        manifest.write_text(json.dumps(cases))
        out = subprocess.run(["node", str(NODE_RUNNER), str(manifest)], check=True, capture_output=True, text=True)
    results = json.loads(out.stdout)
    for r in results:
        r["payload"] = bytes.fromhex(r["payload"]) if r["payload"] is not None else None
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("images", type=Path, nargs="+")
    parser.add_argument("--expect", type=Path, help="directory of payload .bin files named like the images")
    args = parser.parse_args()

    images = [cv2.cvtColor(cv2.imread(str(p)), cv2.COLOR_BGR2RGB) for p in args.images]
    failures = 0
    for path, result in zip(args.images, decode_images(images)):
        payload = result["payload"]
        if payload is None:
            failures += 1
            print(f"FAIL {path.name}: no code decoded ({result['ms']:.0f} ms)")
            continue
        status = "ok  "
        if args.expect:
            expected = (args.expect / f"{path.stem}.bin").read_bytes()
            if payload != expected:
                failures += 1
                status = "DIFF"
        print(f"{status} {path.name}: {len(payload)} bytes, {result['rows']}x{result['cols']} ({result['ms']:.0f} ms)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())

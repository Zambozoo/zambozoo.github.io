// Decodes raw RGBA images with cqr.js. Reads a JSON list of {path, width, height}
// from the file named by argv[2] and prints a JSON list of {payload (hex), size} or null.
import { readFileSync } from "node:fs";
import { decode } from "../cqr.js";

const cases = JSON.parse(readFileSync(process.argv[2], "utf8"));
const results = cases.map(({ path, width, height }) => {
  const data = new Uint8ClampedArray(readFileSync(path));
  const started = performance.now();
  const out = decode({ data, width, height });
  const ms = performance.now() - started;
  return out ? { payload: Buffer.from(out.payload).toString("hex"), size: out.size, ms } : { payload: null, ms };
});
console.log(JSON.stringify(results));

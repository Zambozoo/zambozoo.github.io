// Reads Aztec codes from raw RGBA images with zxing-wasm, as the app does.
// Usage: node aztec_node.mjs <zxing-wasm package dir> <cases.json>, where cases.json
// lists {path, width, height}. Prints a JSON list of the decoded text or null.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

const [pkg, manifest] = process.argv.slice(2);
const { readBarcodes, prepareZXingModule } = await import(pathToFileURL(join(pkg, "dist/es/reader/index.js")));
prepareZXingModule({
  overrides: { wasmBinary: readFileSync(join(pkg, "dist/reader/zxing_reader.wasm")).buffer },
  fireImmediately: true,
});
globalThis.ImageData ??= class {
  constructor(data, width, height) {
    Object.assign(this, { data, width, height });
  }
};

const out = [];
for (const { path, width, height } of JSON.parse(readFileSync(manifest, "utf8"))) {
  const image = new ImageData(new Uint8ClampedArray(readFileSync(path)), width, height);
  const [hit] = await readBarcodes(image, { formats: ["AztecCode"], tryHarder: true, maxNumberOfSymbols: 1 });
  out.push(hit ? hit.text : null);
}
console.log(JSON.stringify(out));

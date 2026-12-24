/**
 * Decoder for CQR, the eight-colour (white, cyan, magenta, yellow, red, green,
 * blue, black) 2D code produced by scripts/cqr.py.
 *
 * decode(image) takes an RGBA image ({data, width, height}, as from
 * CanvasRenderingContext2D.getImageData) and returns {payload, rows, cols} or null.
 */

const WHITE = 0;
const BLACK = 7;
const COLOURS = 8;
const BITS_PER_MODULE = 3;
const BLACK_VALUE = 0.75;
const BLACK_CHROMA = 0.25;
const ALIGNMENT_CONTRAST = 0.3;
const MIN_SIZE = 25;
const MAX_BLOCK = 255;
const MAX_ASPECT = 3;

const EXP = new Uint8Array(512);
const LOG = new Uint8Array(256);
for (let i = 0, x = 1; i < 255; i++) {
  EXP[i] = x;
  LOG[x] = i;
  x <<= 1;
  if (x & 0x100) x ^= 0x11d;
}
for (let i = 255; i < 512; i++) EXP[i] = EXP[i - 255];

const gfMul = (a, b) => (a === 0 || b === 0 ? 0 : EXP[LOG[a] + LOG[b]]);
const gfDiv = (a, b) => (a === 0 ? 0 : EXP[LOG[a] + 255 - LOG[b]]);
const gfPow = (e) => EXP[((e % 255) + 255) % 255];

/** Evaluates a low-order-first polynomial at x. */
function polyEval(p, x) {
  let y = 0;
  for (let i = p.length - 1; i >= 0; i--) y = gfMul(y, x) ^ p[i];
  return y;
}

/** Corrects a Reed-Solomon codeword in place, returning false if it cannot. */
export function rsCorrect(cw, nsym) {
  const n = cw.length;
  const synd = new Array(nsym);
  let clean = true;
  for (let i = 0; i < nsym; i++) {
    const x = EXP[i];
    let y = 0;
    for (let j = 0; j < n; j++) y = gfMul(y, x) ^ cw[j];
    synd[i] = y;
    if (y) clean = false;
  }
  if (clean) return true;

  let c = [1];
  let b = [1];
  let len = 0;
  let m = 1;
  let bScale = 1;
  for (let k = 0; k < nsym; k++) {
    let d = synd[k];
    for (let i = 1; i <= len; i++) d ^= gfMul(c[i] || 0, synd[k - i]);
    if (d === 0) {
      m++;
      continue;
    }
    const coef = gfDiv(d, bScale);
    const next = c.slice();
    while (next.length < b.length + m) next.push(0);
    for (let i = 0; i < b.length; i++) next[i + m] ^= gfMul(coef, b[i]);
    if (2 * len <= k) {
      b = c;
      len = k + 1 - len;
      bScale = d;
      m = 1;
    } else {
      m++;
    }
    c = next;
  }
  if (2 * len > nsym) return false;
  while (c.length < len + 1) c.push(0);
  c.length = len + 1;

  const omega = new Array(nsym).fill(0);
  for (let i = 0; i < nsym; i++) {
    for (let j = 0; j <= len && i + j < nsym; j++) omega[i + j] ^= gfMul(synd[i], c[j]);
  }
  const deriv = c.map((v, i) => (i % 2 === 1 ? v : 0)).slice(1);

  let found = 0;
  for (let j = 0; j < n; j++) {
    const xInv = gfPow(-(n - 1 - j));
    if (polyEval(c, xInv) !== 0) continue;
    const denom = polyEval(deriv, xInv);
    if (denom === 0) return false;
    cw[j] ^= gfMul(gfPow(n - 1 - j), gfDiv(polyEval(omega, xInv), denom));
    found++;
  }
  return found === len;
}

function isReserved(rows, cols, r, c) {
  if ((r < 8 && c < 8) || (r < 8 && c >= cols - 8) || (r >= rows - 8 && c < 8)) return true;
  if (r === 6 || c === 6) return true;
  return r >= rows - 9 && r < rows - 4 && c >= cols - 9 && c < cols - 4;
}

function dataPositions(rows, cols) {
  const out = [];
  for (let r = 0; r < rows; r++) for (let c = 0; c < cols; c++) if (!isReserved(rows, cols, r, c)) out.push([r, c]);
  return out;
}

function blockLayout(codewords) {
  const count = Math.ceil(codewords / MAX_BLOCK);
  const base = Math.floor(codewords / count);
  const extra = codewords % count;
  const sizes = Array.from({ length: count }, (_, i) => base + (i < extra ? 1 : 0));
  return { sizes, nsym: 2 * Math.floor((base + 5) / 10) };
}

function whitening(count) {
  const out = new Uint8Array(count);
  let x = 1;
  for (let i = 0; i < count; i++) {
    x = (Math.imul(x, 1103515245) + 12345) & 0x7fffffff;
    out[i] = (x >>> 16) & (COLOURS - 1);
  }
  return out;
}

/**
 * Measures each pixel's brightness (its brightest channel) and the local white
 * level, and marks dark, unsaturated pixels as black. Blur lifts thin black
 * features towards grey, so black is told apart from blue by its low saturation
 * rather than by brightness alone.
 */
function analyse({ data, width, height }) {
  const value = new Uint8Array(width * height);
  const chroma = new Uint8Array(width * height);
  for (let i = 0; i < value.length; i++) {
    const r = data[4 * i];
    const g = data[4 * i + 1];
    const b = data[4 * i + 2];
    value[i] = Math.max(r, g, b);
    chroma[i] = value[i] - Math.min(r, g, b);
  }
  const bs = Math.max(8, Math.round(Math.min(width, height) / 16));
  const bw = Math.ceil(width / bs);
  const bh = Math.ceil(height / bs);
  const blockMax = new Uint8Array(bw * bh);
  for (let y = 0; y < height; y++) {
    for (let x = 0; x < width; x++) {
      const k = Math.floor(y / bs) * bw + Math.floor(x / bs);
      if (value[y * width + x] > blockMax[k]) blockMax[k] = value[y * width + x];
    }
  }
  const white = new Uint8Array(bw * bh);
  for (let by = 0; by < bh; by++) {
    for (let bx = 0; bx < bw; bx++) {
      let w = 0;
      for (let dy = -1; dy <= 1; dy++) {
        for (let dx = -1; dx <= 1; dx++) {
          const x = bx + dx;
          const y = by + dy;
          if (x >= 0 && y >= 0 && x < bw && y < bh) w = Math.max(w, blockMax[y * bw + x]);
        }
      }
      white[by * bw + bx] = w;
    }
  }
  const mask = new Uint8Array(width * height);
  for (let y = 0; y < height; y++) {
    for (let x = 0; x < width; x++) {
      const w = white[Math.floor(y / bs) * bw + Math.floor(x / bs)];
      const i = y * width + x;
      mask[i] = value[i] < w * BLACK_VALUE && chroma[i] < w * BLACK_CHROMA ? 1 : 0;
    }
  }
  const whiteAt = (x, y) => {
    const bx = Math.min(bw - 1, Math.max(0, Math.floor(x / bs)));
    const by = Math.min(bh - 1, Math.max(0, Math.floor(y / bs)));
    return Math.max(1, white[by * bw + bx]);
  };
  return { mask, value, whiteAt };
}

function ratioOk(counts) {
  const total = counts.reduce((a, b) => a + b, 0);
  if (total < 7) return false;
  const unit = total / 7;
  const tol = unit * 0.7;
  return (
    Math.abs(counts[0] - unit) < tol &&
    Math.abs(counts[1] - unit) < tol &&
    Math.abs(counts[2] - 3 * unit) < 1.2 * unit &&
    Math.abs(counts[3] - unit) < tol &&
    Math.abs(counts[4] - unit) < tol
  );
}

/** Measures the 1:1:3:1:1 runs through (x0, y0) along (dx, dy), returning the core centre. */
function crossCheck(mask, width, height, x0, y0, dx, dy) {
  const dark = (x, y) => x >= 0 && y >= 0 && x < width && y < height && mask[y * width + x] === 1;
  const inside = (x, y) => x >= 0 && y >= 0 && x < width && y < height;
  if (!dark(x0, y0)) return null;
  const counts = [0, 0, 0, 0, 0];
  let back = 0;
  let x = x0;
  let y = y0;
  while (dark(x, y)) { back++; x -= dx; y -= dy; }
  while (inside(x, y) && !dark(x, y)) { counts[1]++; x -= dx; y -= dy; }
  while (dark(x, y)) { counts[0]++; x -= dx; y -= dy; }
  let fwd = 0;
  x = x0 + dx;
  y = y0 + dy;
  while (dark(x, y)) { fwd++; x += dx; y += dy; }
  while (inside(x, y) && !dark(x, y)) { counts[3]++; x += dx; y += dy; }
  while (dark(x, y)) { counts[4]++; x += dx; y += dy; }
  counts[2] = back + fwd;
  if (!ratioOk(counts)) return null;
  const offset = (fwd - back + 1) / 2;
  return { x: x0 + dx * offset, y: y0 + dy * offset, size: counts.reduce((a, b) => a + b, 0) / 7 };
}

function findFinders(mask, width, height) {
  const clusters = [];
  for (let y = 0; y < height; y++) {
    const runs = [];
    let start = 0;
    for (let x = 1; x <= width; x++) {
      if (x === width || mask[y * width + x] !== mask[y * width + start]) {
        runs.push([start, x - start, mask[y * width + start]]);
        start = x;
      }
    }
    for (let k = 4; k < runs.length; k++) {
      if (runs[k][2] !== 1) continue;
      const counts = [runs[k - 4][1], runs[k - 3][1], runs[k - 2][1], runs[k - 1][1], runs[k][1]];
      if (!ratioOk(counts)) continue;
      const cx = Math.round(runs[k - 2][0] + runs[k - 2][1] / 2);
      const v = crossCheck(mask, width, height, cx, y, 0, 1);
      if (!v) continue;
      const h = crossCheck(mask, width, height, cx, Math.round(v.y), 1, 0);
      if (!h) continue;
      const size = (v.size + h.size) / 2;
      const hit = clusters.find(
        (c) => Math.hypot(c.x - h.x, c.y - v.y) < 2 * size && c.size < 2 * size && size < 2 * c.size,
      );
      if (hit) {
        hit.x = (hit.x * hit.count + h.x) / (hit.count + 1);
        hit.y = (hit.y * hit.count + v.y) / (hit.count + 1);
        hit.size = (hit.size * hit.count + size) / (hit.count + 1);
        hit.count++;
      } else {
        clusters.push({ x: h.x, y: v.y, size, count: 1 });
      }
    }
  }
  const strongest = Math.max(0, ...clusters.map((c) => c.count));
  return clusters
    .filter((c) => c.count >= Math.max(2, strongest / 4))
    .sort((a, b) => b.count - a.count)
    .slice(0, 12);
}

/** Picks the three finders that best form a right triangle, as [TL, TR, BL]. */
function pickTriple(finders) {
  let best = null;
  for (let i = 0; i < finders.length; i++) {
    for (let j = i + 1; j < finders.length; j++) {
      for (let k = j + 1; k < finders.length; k++) {
        const pts = [finders[i], finders[j], finders[k]];
        const sizes = pts.map((p) => p.size);
        if (Math.max(...sizes) > 1.6 * Math.min(...sizes)) continue;
        const d = (a, b) => Math.hypot(a.x - b.x, a.y - b.y);
        const sides = [d(pts[1], pts[2]), d(pts[0], pts[2]), d(pts[0], pts[1])];
        const hyp = sides.indexOf(Math.max(...sides));
        const legs = sides.filter((_, idx) => idx !== hyp);
        const unit = sizes.reduce((a, b) => a + b, 0) / 3;
        if (Math.min(...legs) < 15 * unit || Math.max(...legs) > MAX_ASPECT * Math.min(...legs)) continue;
        const score = Math.abs(sides[hyp] ** 2 - legs[0] ** 2 - legs[1] ** 2) / (2 * legs[0] * legs[1]);
        if (!best || score < best.score) best = { score, pts, hyp };
      }
    }
  }
  if (!best || best.score > 0.5) return null;
  const tl = best.pts[best.hyp];
  let [p, q] = best.pts.filter((_, idx) => idx !== best.hyp);
  if ((p.x - tl.x) * (q.y - tl.y) - (p.y - tl.y) * (q.x - tl.x) < 0) [p, q] = [q, p];
  return [tl, p, q];
}

/** Solves for the homography mapping four source points onto four destination points. */
function homography(src, dst) {
  const a = [];
  for (let i = 0; i < 4; i++) {
    const [x, y] = src[i];
    const [u, v] = dst[i];
    a.push([x, y, 1, 0, 0, 0, -u * x, -u * y, u]);
    a.push([0, 0, 0, x, y, 1, -v * x, -v * y, v]);
  }
  for (let col = 0; col < 8; col++) {
    let pivot = col;
    for (let r = col + 1; r < 8; r++) if (Math.abs(a[r][col]) > Math.abs(a[pivot][col])) pivot = r;
    [a[col], a[pivot]] = [a[pivot], a[col]];
    if (Math.abs(a[col][col]) < 1e-12) return null;
    for (let r = 0; r < 8; r++) {
      if (r === col) continue;
      const f = a[r][col] / a[col][col];
      for (let k = col; k < 9; k++) a[r][k] -= f * a[col][k];
    }
  }
  const h = a.map((row, i) => row[8] / row[i]);
  return (x, y) => {
    const w = h[6] * x + h[7] * y + 1;
    return [(h[0] * x + h[1] * y + h[2]) / w, (h[3] * x + h[4] * y + h[5]) / w];
  };
}

/**
 * Locates the alignment pattern near its predicted position, or returns null.
 *
 * Candidates are scored by brightness contrast rather than the black mask, since
 * blur washes the one-module core out to nearly the brightness of the white ring:
 * the white ring must be brighter than the black ring around it, and the core
 * somewhat darker than the white ring.
 */
function findAlignment({ value, whiteAt }, width, height, map, rows, cols) {
  const gx = cols - 6.5;
  const gy = rows - 6.5;
  const [px, py] = map(gx, gy);
  const [ax, ay] = map(gx + 1, gy);
  const [bx, by] = map(gx, gy + 1);
  const ux = [ax - px, ay - py];
  const uy = [bx - px, by - py];
  const unit = Math.hypot(...ux);
  const ring = (r) => {
    const out = [];
    for (let i = -r; i <= r; i++) {
      for (let j = -r; j <= r; j++) if (Math.max(Math.abs(i), Math.abs(j)) === r) out.push([i, j]);
    }
    return out;
  };
  const probes = [[[0, 0]], ring(1), ring(2)];
  const mean = (ox, oy, points) => {
    let sum = 0;
    for (const [i, j] of points) {
      const x = Math.min(width - 1, Math.max(0, Math.round(px + ox + i * ux[0] + j * uy[0])));
      const y = Math.min(height - 1, Math.max(0, Math.round(py + oy + i * ux[1] + j * uy[1])));
      sum += value[y * width + x];
    }
    return sum / points.length;
  };
  const score = (ox, oy) => {
    const [core, light, dark] = probes.map((p) => mean(ox, oy, p));
    return (light - dark + 0.5 * (light - core)) / whiteAt(px + ox, py + oy);
  };
  const search = (offsets) => {
    const scores = offsets.map(([ox, oy]) => score(ox, oy));
    const best = Math.max(...scores);
    const ties = offsets.filter((_, i) => scores[i] >= best - 1e-9);
    const at = [0, 1].map((k) => ties.reduce((s, t) => s + t[k], 0) / ties.length);
    return { best, at };
  };

  const radius = Math.ceil(Math.max(10, 0.15 * Math.max(rows, cols)) * unit);
  const step = Math.max(1, Math.floor(unit / 2));
  const coarse = [];
  for (let oy = -radius; oy <= radius; oy += step) for (let ox = -radius; ox <= radius; ox += step) coarse.push([ox, oy]);
  const { at: [cx, cy] } = search(coarse);
  const fine = [];
  for (let oy = cy - step; oy <= cy + step; oy++) for (let ox = cx - step; ox <= cx + step; ox++) fine.push([ox, oy]);
  const { best, at } = search(fine);
  if (best < ALIGNMENT_CONTRAST) return null;
  return [px + at[0], py + at[1]];
}

function sampler({ data, width, height }, map, unit) {
  const s = Math.max(0, Math.floor(unit * 0.2));
  return (r, c) => {
    const [x0, y0] = map(c + 0.5, r + 0.5);
    const rgb = [0, 0, 0];
    let count = 0;
    for (let dy = -s; dy <= s; dy += Math.max(1, s)) {
      for (let dx = -s; dx <= s; dx += Math.max(1, s)) {
        const x = Math.round(x0 + dx);
        const y = Math.round(y0 + dy);
        if (x < 0 || y < 0 || x >= width || y >= height) continue;
        const i = 4 * (y * width + x);
        rgb[0] += data[i];
        rgb[1] += data[i + 1];
        rgb[2] += data[i + 2];
        count++;
      }
    }
    return count ? rgb.map((v) => v / count) : null;
  };
}

function nearest(refs, rgb) {
  let best = 0;
  let bestD = Infinity;
  for (let k = 0; k < COLOURS; k++) {
    const d = (refs[k][0] - rgb[0]) ** 2 + (refs[k][1] - rgb[1]) ** 2 + (refs[k][2] - rgb[2]) ** 2;
    if (d < bestD) {
      bestD = d;
      best = k;
    }
  }
  return best;
}

/** Samples the calibration lines, returning per-colour references and how consistent they are. */
function calibrate(sample, rows, cols) {
  const samples = [];
  for (let i = 8; i < cols - 8; i++) {
    const rgb = sample(6, i);
    if (rgb) samples.push([(i - 8) % COLOURS, rgb]);
  }
  for (let i = 8; i < rows - 8; i++) {
    const rgb = sample(i, 6);
    if (rgb) samples.push([(i - 8) % COLOURS, rgb]);
  }
  for (const [r, c, label] of [[3, 3, BLACK], [1, 3, WHITE], [3, cols - 4, BLACK], [1, cols - 4, WHITE], [rows - 4, 3, BLACK], [rows - 2, 3, WHITE]]) {
    const rgb = sample(r, c);
    if (rgb) samples.push([label, rgb]);
  }
  const sums = Array.from({ length: COLOURS }, () => [0, 0, 0, 0]);
  for (const [label, rgb] of samples) {
    for (let k = 0; k < 3; k++) sums[label][k] += rgb[k];
    sums[label][3]++;
  }
  if (sums.some((s) => s[3] === 0)) return null;
  const refs = sums.map((s) => [s[0] / s[3], s[1] / s[3], s[2] / s[3]]);
  const agree = samples.filter(([label, rgb]) => nearest(refs, rgb) === label).length;
  return { refs, score: agree / samples.length };
}

function readPayload(digits, info) {
  const white = whitening(digits.length);
  const stream = new Uint8Array(Math.floor((digits.length * BITS_PER_MODULE) / 8));
  let acc = 0;
  let accBits = 0;
  let k = 0;
  for (let i = 0; i < digits.length && k < stream.length; i++) {
    acc = (acc << BITS_PER_MODULE) | (digits[i] ^ white[i]);
    accBits += BITS_PER_MODULE;
    if (accBits >= 8) {
      accBits -= 8;
      stream[k++] = (acc >> accBits) & 0xff;
      acc &= (1 << accBits) - 1;
    }
  }

  const { sizes, nsym } = blockLayout(stream.length);
  const blocks = sizes.map((s) => new Array(s));
  let pos = 0;
  for (let i = 0; i < Math.max(...sizes); i++) {
    for (const block of blocks) if (i < block.length) block[i] = stream[pos++];
  }
  const message = [];
  let failed = 0;
  for (const block of blocks) {
    if (!rsCorrect(block, nsym)) failed++;
    message.push(...block.slice(0, block.length - nsym));
  }
  info.blocks = { failed, total: blocks.length };
  if (failed) return null;
  const length = (message[0] << 8) | message[1];
  if (length > message.length - 2) return null;
  return new Uint8Array(message.slice(2, 2 + length));
}

/** Returns the sides 4k + 1 >= MIN_SIZE within slack modules of estimate. */
function sidesNear(estimate, slack) {
  const out = [];
  const first = MIN_SIZE + 4 * Math.max(0, Math.ceil((estimate - slack - MIN_SIZE) / 4));
  for (let n = first; n <= estimate + slack; n += 4) out.push(n);
  return out;
}

/**
 * Decodes the CQR code in image, returning {payload, rows, cols} or null.
 *
 * If info is given, it receives what each stage found: finders, the chosen
 * triple, the module size in pixels, the estimated grid shape, each candidate
 * shape tried with its alignment and calibration result, and the Reed-Solomon
 * block failures of the last candidate read.
 */
export function decode(image, info = {}) {
  const { width, height } = image;
  const light = analyse(image);
  const finders = findFinders(light.mask, width, height);
  info.finders = finders;
  const triple = pickTriple(finders);
  info.triple = triple;
  if (!triple) return null;
  const [tl, tr, bl] = triple;
  const unit = (tl.size + tr.size + bl.size) / 3;
  // Each side is measured in the module size of its own finders, which corrects
  // for the foreshortening of a tilted code.
  const across = (2 * Math.hypot(tr.x - tl.x, tr.y - tl.y)) / (tl.size + tr.size);
  const down = (2 * Math.hypot(bl.x - tl.x, bl.y - tl.y)) / (tl.size + bl.size);
  const estimate = { cols: across + 7, rows: down + 7 };
  info.unit = unit;
  info.estimate = estimate;
  info.candidates = [];

  const shapes = [];
  for (const cols of sidesNear(estimate.cols, 8)) {
    for (const rows of sidesNear(estimate.rows, 8)) shapes.push([rows, cols]);
  }

  const candidates = [];
  for (const [rows, cols] of shapes) {
    const right = cols - 3.5;
    const bottom = rows - 3.5;
    const src = [[3.5, 3.5], [right, 3.5], [3.5, bottom], [right, bottom]];
    const affine = homography(src, [[tl.x, tl.y], [tr.x, tr.y], [bl.x, bl.y], [tr.x + bl.x - tl.x, tr.y + bl.y - tl.y]]);
    if (!affine) continue;
    let map = affine;
    const align = findAlignment(light, width, height, affine, rows, cols);
    if (align) {
      const g = [cols - 6.5, rows - 6.5];
      map = homography([[3.5, 3.5], [right, 3.5], [3.5, bottom], g], [[tl.x, tl.y], [tr.x, tr.y], [bl.x, bl.y], align]) || affine;
    }
    const sample = sampler(image, map, unit);
    const cal = calibrate(sample, rows, cols);
    info.candidates.push({ rows, cols, aligned: Boolean(align), calibration: cal ? cal.score : 0 });
    if (cal) candidates.push({ rows, cols, sample, cal });
  }
  candidates.sort((a, b) => b.cal.score - a.cal.score);

  for (const { rows, cols, sample, cal } of candidates) {
    const positions = dataPositions(rows, cols);
    const digits = new Uint8Array(positions.length);
    for (let i = 0; i < positions.length; i++) {
      const rgb = sample(positions[i][0], positions[i][1]);
      digits[i] = rgb ? nearest(cal.refs, rgb) : WHITE;
    }
    const payload = readPayload(digits, info);
    if (payload) return { payload, rows, cols };
  }
  return null;
}

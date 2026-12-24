/**
 * Helpers for turning a card payload into SNAC decoder inputs and the decoder
 * output into a playable WAV.
 */

export const SAMPLE_RATE = 32000;
export const BITS = 12;
export const LEVEL_RATIOS = [1, 2, 4, 8];
export const FRAME_MULTIPLE = 4;

/** Unpacks every whole code from bytes packed least significant bit first. */
export function unpackCodes(bytes, bits = BITS) {
  const count = Math.floor((bytes.length * 8) / bits);
  const out = new Int32Array(count);
  const mask = (1 << bits) - 1;
  let acc = 0;
  let accBits = 0;
  let k = 0;
  for (let i = 0; i < bytes.length && k < count; i++) {
    acc |= bytes[i] << accBits;
    accBits += 8;
    while (accBits >= bits && k < count) {
      out[k++] = acc & mask;
      acc >>>= bits;
      accBits -= bits;
    }
  }
  return out;
}

/** Splits a payload into per-level code arrays, coarsest first, or returns null if it is malformed. */
export function splitLevels(payload) {
  const codes = unpackCodes(payload);
  const total = LEVEL_RATIOS.reduce((a, b) => a + b, 0);
  const frames = Math.floor(codes.length / total);
  if (frames === 0 || frames % FRAME_MULTIPLE !== 0) return null;
  const levels = [];
  let offset = 0;
  for (const ratio of LEVEL_RATIOS) {
    levels.push(codes.subarray(offset, offset + frames * ratio));
    offset += frames * ratio;
  }
  return levels;
}

/** Encodes mono float samples as a 16-bit PCM WAV file. */
export function toWav(samples, sampleRate = SAMPLE_RATE) {
  const buffer = new ArrayBuffer(44 + samples.length * 2);
  const view = new DataView(buffer);
  const text = (offset, s) => {
    for (let i = 0; i < s.length; i++) view.setUint8(offset + i, s.charCodeAt(i));
  };
  text(0, "RIFF");
  view.setUint32(4, 36 + samples.length * 2, true);
  text(8, "WAVE");
  text(12, "fmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  text(36, "data");
  view.setUint32(40, samples.length * 2, true);
  for (let i = 0; i < samples.length; i++) {
    const s = Math.max(-1, Math.min(1, samples[i]));
    view.setInt16(44 + i * 2, Math.round(s * 32767), true);
  }
  return new Blob([buffer], { type: "audio/wav" });
}

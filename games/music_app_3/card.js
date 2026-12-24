/** Text prefix of every card code. */
export const CODE_PREFIX = "MC";

/** Returns the card id held by a scanned barcode, or null if hit is absent or not a card. */
export function cardId(hit) {
  if (!hit || typeof hit.text !== "string" || !hit.text.startsWith(CODE_PREFIX)) return null;
  const id = hit.text.slice(CODE_PREFIX.length);
  return /^\d+$/.test(id) ? String(Number(id)) : null;
}

/** Checks that a translation has every paragraph of the Burmese text, in order. Pure functions. */

const TIMESTAMP = /^\[\d{1,3}:\d{2}(?::\d{2})?\]/;

/**
 * Returns why `translated` does not match `source` one to one, or null when it does:
 * same number of paragraphs, same leading timestamp at each position, text after each one.
 */
export function paragraphMismatch(source: string[], translated: string[]): string | null {
  if (translated.length !== source.length) {
    return `expected ${source.length} paragraphs, got ${translated.length}`;
  }
  for (const [i, original] of source.entries()) {
    const expected = original.match(TIMESTAMP)?.[0] ?? "";
    const actual = translated[i].match(TIMESTAMP)?.[0] ?? "";
    if (actual !== expected) {
      return `paragraph ${i + 1} should start with ${expected || "no timestamp"}, got ${actual || "none"}`;
    }
    if (!/[\p{L}\p{N}]/u.test(translated[i].slice(actual.length))) {
      return `paragraph ${i + 1} has no text`;
    }
  }
  return null;
}

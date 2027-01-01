/** Paragraphs of a lesson file: blank lines separate them; the title is the first. */
export function splitParagraphs(raw: string): string[] {
  return raw
    .replace(/^\uFEFF/, "")
    .replace(/\r\n/g, "\n")
    .split(/\n\s*\n/)
    .map((p) => p.trim())
    .filter(Boolean);
}

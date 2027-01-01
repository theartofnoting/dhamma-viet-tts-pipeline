/**
 * Splits a Burmese/English/Vietnamese transcript into title line + ordered paragraph blocks.
 */
export function splitTranscriptBlocks(rawText: string): {
  titleLine: string;
  paragraphs: string[];
} {
  const lines = rawText
    .replace(/\r\n/g, "\n")
    .split(/\n+/)
    .map((l) => l.trim())
    .filter(Boolean);
  if (lines.length === 0) return { titleLine: "", paragraphs: [] };
  const firstIsTimestamp = /^\[\d{1,3}:\d{2}(?::\d{2})?\]/.test(lines[0]);
  if (firstIsTimestamp) {
    return { titleLine: "", paragraphs: lines };
  }
  return { titleLine: lines[0], paragraphs: lines.slice(1) };
}

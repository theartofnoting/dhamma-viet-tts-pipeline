/** Cuts a lesson into requests for Gemini and puts the answers back in order. */

export interface TranslatedParagraph {
  id: number;
  vi: string;
}

/** Splits a lesson file into its title line and paragraphs. */
export function splitBookText(raw: string): string[] {
  return raw
    .replace(/^\uFEFF/, "")
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);
}

/** Splits long lessons so one request never has to return too much text. */
export function chunkParagraphs(
  paragraphs: string[],
  maxParagraphs = 40,
  maxWords = 1200
): string[][] {
  const chunks: string[][] = [];
  let words = 0;
  for (const paragraph of paragraphs) {
    const count = paragraph.split(/\s+/).length;
    const current = chunks.at(-1);
    if (!current || current.length >= maxParagraphs || words + count > maxWords) {
      chunks.push([paragraph]);
      words = count;
    } else {
      current.push(paragraph);
      words += count;
    }
  }
  return chunks;
}

/** Orders the model's paragraphs, throwing if any is missing, extra or malformed. */
export function assembleTranslation(
  source: string[],
  translated: TranslatedParagraph[]
): string[] {
  if (!Array.isArray(translated) || translated.length !== source.length) {
    throw new Error(
      `Expected ${source.length} paragraphs, received ${Array.isArray(translated) ? translated.length : "none"}.`
    );
  }
  const byId = new Map(translated.map((p) => [p.id, p.vi]));
  return source.map((original, index) => {
    const id = index + 1;
    const vi = byId.get(id)?.replace(/\s+/g, " ").trim();
    if (!vi) throw new Error(`Paragraph ${id} is missing or empty.`);
    if (/[^\p{Script=Latin}\p{Script=Common}\p{Script=Inherited}]/u.test(vi)) {
      throw new Error(`Paragraph ${id} contains non-Latin script.`);
    }
    if (original.startsWith("A:") !== vi.startsWith("A:")) {
      throw new Error(`Paragraph ${id} does not keep the "A:" speaker label.`);
    }
    // Catches dropped sentences; Vietnamese normally runs near the English length.
    if (original.length >= 100 && vi.length < original.length * 0.5) {
      throw new Error(`Paragraph ${id} looks truncated.`);
    }
    return vi;
  });
}

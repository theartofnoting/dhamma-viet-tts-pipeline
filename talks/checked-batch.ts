/** One translation request whose answer is kept only if it passes paragraphMismatch. */
import fs from "node:fs";
import { paragraphMismatch } from "./transcript-check";

const toLines = (text: string) => text.split(/\n+/).map((l) => l.trim()).filter(Boolean);

export async function translateCheckedBatch(options: {
  label: string;
  source: string[];
  cacheFile: string;
  maxChars: number;
  attempts: number;
  generate: () => Promise<string>;
}): Promise<string> {
  const { label, source, cacheFile, maxChars, attempts, generate } = options;

  if (fs.existsSync(cacheFile)) {
    const cached = toLines(fs.readFileSync(cacheFile, "utf-8"));
    const problem = paragraphMismatch(source, cached);
    if (!problem) {
      console.log(`        [${label}] Resumed cached (${cached.length}/${source.length} paragraphs).`);
      return cached.join("\n");
    }
    console.log(`        [${label}] Discarding cached translation: ${problem}.`);
    fs.rmSync(cacheFile);
  }

  let problem = "";
  for (let attempt = 1; attempt <= attempts; attempt += 1) {
    const lines = toLines(await generate());
    const output = lines.join("\n");
    problem =
      output.length > maxChars
        ? `abnormal length (${output.length} > ${maxChars} characters)`
        : (paragraphMismatch(source, lines) ?? "");
    if (!problem) {
      fs.writeFileSync(cacheFile, `${output}\n`, "utf-8");
      console.log(`        [${label}] Translated ${lines.length}/${source.length} paragraphs (${output.length} chars).`);
      return output;
    }
    console.log(`        [${label}] Rejected attempt ${attempt}/${attempts}: ${problem}.`);
  }
  throw new Error(`${label}: translation rejected after ${attempts} attempts: ${problem}.`);
}

/**
 * Checks the text of every book with fixed rules; no AI and no cost.
 * Usage: npm run check-text [-- --book=<id>] [--report=<file.md>] [--content-repo=<folder>]
 * Exits 1 when a clear fault is found; "review" items never fail the run.
 */
import fs from "node:fs";
import path from "node:path";
import {
  auditBookText,
  type BookTermRule,
  type BookTextFinding,
} from "./text-rules";
import { BOOKS_ROOT, option, publishedBooksDir } from "../shared/locations";

const BOOKS_DIR = publishedBooksDir();

const books = fs
  .readdirSync(BOOKS_DIR, { withFileTypes: true })
  .filter((d) => d.isDirectory())
  .map((d) => d.name)
  .sort();
const only = option("book");
if (only && !books.includes(only)) {
  console.error(`No book "${only}". Books: ${books.join(", ")}`);
  process.exit(2);
}
const terms = JSON.parse(
  fs.readFileSync(path.join(BOOKS_ROOT, "check", "wrong-terms.json"), "utf8")
) as BookTermRule[];

type Located = BookTextFinding & { file: string };
const rows: Array<{ book: string; lessons: number; findings: Located[] }> = [];
const read = (file: string) => (fs.existsSync(file) ? fs.readFileSync(file, "utf8") : null);

for (const book of only ? [only] : books) {
  const chaptersDir = path.join(BOOKS_DIR, book, "chapters");
  const bases = new Set(
    fs.existsSync(chaptersDir)
      ? (fs.readdirSync(chaptersDir, { recursive: true }) as string[])
          .filter((f) => /_(eng|viet)\.txt$/.test(f))
          .map((f) => f.replace(/_(eng|viet)\.txt$/, ""))
      : []
  );
  const findings: Located[] = [];
  for (const base of [...bases].sort()) {
    const file = path.join(chaptersDir, base);
    for (const finding of auditBookText(read(`${file}_eng.txt`), read(`${file}_viet.txt`), terms)) {
      findings.push({
        ...finding,
        file: path.relative(BOOKS_DIR, `${file}_${finding.language}.txt`).split(path.sep).join("/"),
      });
    }
  }
  rows.push({ book, lessons: bases.size, findings });
}

const count = (list: Located[], level: string) => list.filter((f) => f.level === level).length;
const all = rows.flatMap((r) => r.findings);
const errors = count(all, "error");

const cell = (text: string) => text.replace(/[|<>`]/g, " ").replace(/\s+/g, " ");
const report = [
  "# Kiểm tra chữ trong sách",
  "",
  `**${errors} lỗi rõ ràng, ${count(all, "review")} chỗ nên xem lại** trong ${rows.length} quyển.`,
  "",
  "| Sách | Bài | Lỗi | Nên xem |",
  "|---|---:|---:|---:|",
  ...rows.map((r) => `| ${r.book} | ${r.lessons} | ${count(r.findings, "error")} | ${count(r.findings, "review")} |`),
  ...rows
    .filter((r) => r.findings.length)
    .flatMap((r) => [
      "",
      `## ${r.book}`,
      "",
      "| Mức | File | Đoạn | Vấn đề | Trích |",
      "|---|---|---:|---|---|",
      ...[...r.findings]
        .sort((a, b) => a.level.localeCompare(b.level))
        .map((f) => `| ${f.level === "error" ? "Lỗi" : "Xem lại"} | ${f.file.split("/chapters/")[1]} | ${f.paragraph ?? ""} | ${cell(f.message)} | ${cell(f.excerpt)} |`),
    ]),
  "",
].join("\n");

const reportFile = option("report");
if (reportFile) fs.writeFileSync(reportFile, report);
if (process.env.GITHUB_STEP_SUMMARY) {
  // GitHub drops a summary above 1 MiB; the full report is the run's artifact.
  const limit = 900_000;
  const bytes = Buffer.byteLength(report);
  fs.appendFileSync(
    process.env.GITHUB_STEP_SUMMARY,
    bytes > limit ? `${report.slice(0, Math.floor((limit / bytes) * report.length))}\n\n…` : report
  );
}

for (const f of all.filter((x) => x.level === "error")) {
  console.log(`LỖI ${f.file} đoạn ${f.paragraph ?? "-"} [${f.rule}] ${f.message} "${f.excerpt}"`);
}
for (const r of rows) {
  console.log(`${r.book}: ${r.lessons} bài, ${count(r.findings, "error")} lỗi, ${count(r.findings, "review")} nên xem`);
}
console.log(`Tổng: ${errors} lỗi, ${count(all, "review")} nên xem.`);
process.exitCode = errors > 0 ? 1 : 0;

/**
 * Lets an agent compare EN and VI without touching the books. See skills/book-translation-review/SKILL.md.
 *   npm run review:split  -- --book=<id>                          write the numbered parts to read
 *   npm run review:verify -- --book=<id>                          check the findings and write report.md
 *   npm run review:apply  -- --book=<id> --approve=003-1,007-2    change the book in dhamma_content
 */
import fs from "node:fs";
import path from "node:path";
import {
  applyFindings,
  buildReviewParts,
  findingProblem,
  numbersChanged,
  type ReviewFinding,
} from "./findings";
import type { BookTermRule } from "../check/text-rules";
import { BOOKS_ROOT, option, publishedBooksDir } from "../shared/locations";

const BOOKS = publishedBooksDir();
const command = process.argv[2];
function fail(message: string): never {
  console.error(message);
  process.exit(1);
}

const books = fs.readdirSync(BOOKS, { withFileTypes: true }).filter((d) => d.isDirectory()).map((d) => d.name);
const book = option("book");
if (!["split", "verify", "apply"].includes(command) || !books.includes(book)) {
  fail(`Usage: npm run review:split|review:verify|review:apply -- --book=<id>\nBooks: ${books.join(", ")}`);
}
const chapters = path.join(BOOKS, book, "chapters");
const work = path.join(BOOKS_ROOT, "review", "results", book);
const partsDir = path.join(work, "parts");
const findingsDir = path.join(work, "findings");
const file = (lesson: string, language: "eng" | "viet") => path.join(chapters, `${lesson}_${language}.txt`);

interface PlanEntry { id: string; lesson: string; from: number; to: number }
interface PartResult { part: string; findings: ReviewFinding[] }
const planFile = path.join(work, "plan.json");

function split() {
  const started = fs.existsSync(findingsDir) && fs.readdirSync(findingsDir).some((f) => f.endsWith(".json"));
  if (started && !fs.existsSync(planFile)) fail("Findings exist but plan.json is missing; restore it from git.");
  const lessons = (fs.readdirSync(chapters, { recursive: true }) as string[])
    .filter((f) => f.endsWith("_viet.txt"))
    .map((f) => f.replace(/_viet\.txt$/, "").split(path.sep).join("/"))
    .filter((lesson) => fs.existsSync(file(lesson, "eng")))
    .sort();
  const parts = lessons.flatMap((lesson) =>
    buildReviewParts(lesson, fs.readFileSync(file(lesson, "eng"), "utf8"), fs.readFileSync(file(lesson, "viet"), "utf8"))
  );
  const plan: PlanEntry[] = parts.map((p, i) => ({
    id: String(i + 1).padStart(3, "0"), lesson: p.lesson, from: p.from, to: p.to,
  }));
  const planText = `${JSON.stringify(plan, null, 2)}\n`;
  // Renumbering would attach finished findings to the wrong part.
  if (started && fs.readFileSync(planFile, "utf8") !== planText) {
    fail("The book was split differently after the review began. Finish or remove its findings first.");
  }
  fs.mkdirSync(partsDir, { recursive: true });
  fs.mkdirSync(findingsDir, { recursive: true });
  fs.writeFileSync(planFile, planText);
  parts.forEach((p, i) => {
    fs.writeFileSync(
      path.join(partsDir, `${plan[i].id}.md`),
      `# Part ${plan[i].id}\n\nlesson: ${p.lesson}\nparagraphs: ${p.from}-${p.to}\n\n${p.text}\n`
    );
  });
  console.log(`${book}: ${parts.length} parts in ${path.relative(BOOKS_ROOT, partsDir)}`);
}

function load(): { plan: PlanEntry[]; results: Map<string, PartResult>; problems: string[] } {
  if (!fs.existsSync(planFile)) fail("Run review:split first.");
  const plan = JSON.parse(fs.readFileSync(planFile, "utf8")) as PlanEntry[];
  const results = new Map<string, PartResult>();
  const problems: string[] = [];
  const names = fs.existsSync(findingsDir) ? fs.readdirSync(findingsDir).filter((f) => f.endsWith(".json")).sort() : [];
  for (const name of names) {
    const id = name.replace(/\.json$/, "");
    const entry = plan.find((p) => p.id === id);
    if (!entry) { problems.push(`${name}: no such part`); continue; }
    let result: PartResult;
    try {
      result = JSON.parse(fs.readFileSync(path.join(findingsDir, name), "utf8")) as PartResult;
    } catch {
      problems.push(`${name}: not valid JSON`);
      continue;
    }
    if (result?.part !== id || !Array.isArray(result.findings)) {
      problems.push(`${name}: needs {"part":"${id}","findings":[…]}`);
      continue;
    }
    const engRaw = fs.readFileSync(file(entry.lesson, "eng"), "utf8");
    const vietRaw = fs.readFileSync(file(entry.lesson, "viet"), "utf8");
    result.findings.forEach((f, i) => {
      if (f?.applied) return;
      let problem: string | null;
      if (f?.lesson !== entry.lesson) problem = `lesson must be "${entry.lesson}"`;
      else if (f.paragraph < entry.from || f.paragraph > entry.to) problem = `paragraph must be ${entry.from}-${entry.to}`;
      else problem = findingProblem(f, engRaw, vietRaw);
      if (problem) problems.push(`${id}-${i + 1}: ${problem}`);
    });
    results.set(id, result);
  }
  return { plan, results, problems };
}

function verify() {
  const { plan, results, problems } = load();
  const missing = plan.filter((p) => !results.has(p.id)).map((p) => p.id);
  const cell = (text: string) => String(text).replace(/[|<>`]/g, " ").replace(/\s+/g, " ").trim();
  const list = [...results].flatMap(([id, r]) => r.findings.map((f, i) => ({ id: `${id}-${i + 1}`, f })));
  const report = [
    `# Đối chiếu bản dịch: ${book}`,
    "",
    `Đã đọc ${results.size}/${plan.length} phần. Tìm thấy ${list.length} chỗ, đã sửa ${list.filter((x) => x.f.applied).length}.`,
    "",
    "| Mã | Loại | Bài, đoạn | Tiếng Anh | Đang ghi | Đề nghị sửa | Lý do |",
    "|---|---|---|---|---|---|---|",
    ...list.map(({ id, f }) =>
      `| ${id}${f.applied ? " ✓" : ""} | ${cell(f.type)} | ${cell(f.lesson)}, ${f.paragraph} | ${cell(f.eng)} | ${cell(f.viet)} | ${cell(f.fix)}${numbersChanged(f) ? " **(đổi số)**" : ""} | ${cell(f.reason)} |`
    ),
    "",
  ].join("\n");
  if (problems.length === 0) fs.writeFileSync(path.join(work, "report.md"), report);
  problems.forEach((p) => console.log(`SAI ${p}`));
  console.log(`${results.size}/${plan.length} phần, ${list.length} chỗ, ${problems.length} mục sai.`);
  if (missing.length) console.log(`Chưa đọc: ${missing.slice(0, 20).join(", ")}${missing.length > 20 ? "…" : ""}`);
  process.exitCode = problems.length ? 1 : 0;
}

function apply() {
  const approved = new Set(option("approve").split(",").map((s) => s.trim()).filter(Boolean));
  if (!approved.size) fail("List the approved ids: --approve=003-1,007-2");
  const { results, problems } = load();
  if (problems.length) fail(`Run review:verify and repair these first:\n${problems.join("\n")}`);
  const byLesson = new Map<string, ReviewFinding[]>();
  for (const [id, result] of results) {
    result.findings.forEach((f, i) => {
      if (!approved.delete(`${id}-${i + 1}`) || f.applied) return;
      byLesson.set(f.lesson, [...(byLesson.get(f.lesson) ?? []), f]);
    });
  }
  if (approved.size) fail(`Unknown ids: ${[...approved].join(", ")}`);
  const terms = JSON.parse(fs.readFileSync(path.join(BOOKS_ROOT, "check", "wrong-terms.json"), "utf8")) as BookTermRule[];
  // Work out every lesson before writing any, so a refusal leaves the book as it was.
  const outputs = [...byLesson].map(([lesson, findings]) => {
    try {
      const engRaw = fs.readFileSync(file(lesson, "eng"), "utf8");
      const text = applyFindings(engRaw, fs.readFileSync(file(lesson, "viet"), "utf8"), findings, terms);
      return { lesson, findings, text };
    } catch (err) {
      return fail(`${lesson}: ${err instanceof Error ? err.message : err}`);
    }
  });
  for (const { lesson, findings, text } of outputs) {
    fs.writeFileSync(file(lesson, "viet"), text);
    findings.forEach((f) => { f.applied = true; });
  }
  for (const [id, result] of results) {
    fs.writeFileSync(path.join(findingsDir, `${id}.json`), `${JSON.stringify(result, null, 2)}\n`);
  }
  console.log(`Đã sửa ${outputs.reduce((n, o) => n + o.findings.length, 0)} chỗ trong ${outputs.length} bài.`);
  verify();
}

if (command === "split") split();
else if (command === "verify") verify();
else apply();

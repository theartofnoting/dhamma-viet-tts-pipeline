/** Text rules for books: finds places where a translation is likely broken or hard to read. */

import { splitParagraphs } from "../shared/paragraphs";

export type BookTextLevel = "error" | "review";

export interface BookTextFinding {
  level: BookTextLevel;
  rule: string;
  /** Paragraph number in the named file, counted from the title as 1. */
  paragraph?: number;
  language: "eng" | "viet";
  message: string;
  excerpt: string;
}

/** One entry of `wrong-terms.json`. */
export interface BookTermRule {
  /** Vietnamese wording that is wrong. */
  viet: string;
  /** Optional: only wrong where the English paragraph contains this. */
  eng?: string;
  suggestion: string;
}

const ENGLISH_WORDS = new Set(
  "the and of is are was were that this with for from which who he she they his her their have has had not but be been it in by or".split(" ")
);
// Left out because they are correct: "từ từ" (slowly), "tánh không không…", "đôi khi khi…".
const REPEATED_WORD = /(?<!\p{L}|đôi\s)(của|và|là|được|các|những|trong|với|cho|có|một|để|khi|thì|mà|bị|đã|sẽ|rằng|này)\s+\1(?!\p{L})/iu;
const MARKUP = /\*{2,}|^#{1,6}\s|<\/?[a-z][^>]*>|\]\(|&(?:amp|nbsp|lt|gt|quot);|(?<!\S)_{2,}/im;
const BROKEN_CHARACTER = /\uFFFD|Ã[\u0080-\u00BF]|áº|á»/;
const FOREIGN_SCRIPT = /[^\p{Script=Latin}\p{Script=Common}\p{Script=Inherited}]/u;
const DITTO_MARK = /(?:^|\s)["”“]\s+(?:["”“]\s*)?(?:\(|\d)/m;

/** Numbers of two digits or more, without thousands separators or leading zeros. */
export function significantNumbers(text: string): string[] {
  return (text.replace(/(\d)[.,](?=\d{3}(?!\d))/g, "$1").match(/\d+/g) ?? [])
    .map((n) => n.replace(/^0+(?=\d)/, ""))
    .filter((n) => n.length >= 2);
}

/** Entries "n. … n+1. …" that share one line with the entry before them. */
export function countInlineListItems(line: string): number {
  let previous: number | null = null;
  let count = 0;
  for (const match of line.matchAll(/(?<!\S)(\d{1,3})\.\s+(?=\S)/g)) {
    const value = Number(match[1]);
    if (previous !== null && value === previous + 1) count++;
    previous = value;
  }
  return count;
}

function excerptOf(text: string, at = 0): string {
  const start = Math.max(0, at - 30);
  const flat = text.slice(start, start + 120).replace(/\s+/g, " ").trim();
  return `${start > 0 ? "…" : ""}${flat}${start + 120 < text.length ? "…" : ""}`;
}

function englishShare(text: string): { share: number; hits: number } {
  const words = text.toLowerCase().match(/\p{L}+/gu) ?? [];
  const hits = words.filter((w) => ENGLISH_WORDS.has(w)).length;
  return { share: words.length ? hits / words.length : 0, hits };
}

const DIGITS = ["", "một", "hai", "ba", "bốn", "năm", "sáu", "bảy", "tám", "chín"];

/** Vietnamese may spell a number out, which is not a loss. */
function isSpelledOut(number: string, viet: string): boolean {
  const n = Number(number);
  const text = viet.toLowerCase();
  if (n >= 1000) return /ngàn|nghìn|vạn|triệu/.test(text);
  if (n >= 100) return n % 100 === 0 && text.includes("trăm");
  const tens = n < 20 ? "mười" : `${DIGITS[Math.floor(n / 10)]} mươi`;
  const unit = n % 10;
  const units = [DIGITS[unit], ...(unit === 1 ? ["mốt"] : unit === 5 ? ["lăm"] : unit === 4 ? ["tư"] : [])];
  return units.some((u) => text.includes(`${tens} ${u}`.trim()));
}

function missingNumbers(eng: string, viet: string): string[] {
  const left = new Map<string, number>();
  for (const n of significantNumbers(viet)) left.set(n, (left.get(n) ?? 0) + 1);
  return significantNumbers(eng).filter((n) => {
    const have = left.get(n) ?? 0;
    left.set(n, have - 1);
    return have <= 0 && !isSpelledOut(n, viet);
  });
}

function auditLayout(
  paragraphs: string[],
  language: "eng" | "viet",
  add: (finding: BookTextFinding) => void
) {
  paragraphs.forEach((text, index) => {
    const paragraph = index + 1;
    const report = (level: BookTextLevel, rule: string, message: string, at = 0) =>
      add({ level, rule, paragraph, language, message, excerpt: excerptOf(text, at) });
    const broken = text.match(BROKEN_CHARACTER);
    if (broken) report("error", "broken-character", "Có ký tự bị hỏng.", broken.index);
    const markup = text.match(MARKUP);
    if (markup) report("error", "markup", `Còn sót ký hiệu định dạng "${markup[0].trim()}".`, markup.index);
    const inline = Math.max(...text.split("\n").map(countInlineListItems));
    if (inline >= 3) {
      // A few short items inside a sentence can be fine; a long run never is.
      report(inline >= 7 ? "error" : "review", "run-on-list", `Danh sách ${inline + 1} mục bị dồn vào một dòng. Mỗi mục nên ở một dòng riêng.`);
    }
    const ditto = text.match(DITTO_MARK);
    if (ditto) report("review", "ditto-mark", "Có dấu \" thay cho chữ lặp lại. Nên viết đủ chữ.", ditto.index);
  });
}

/** Checks one lesson. Pass `viet` as null when the Vietnamese file is missing. */
export function auditBookText(
  engRaw: string | null,
  vietRaw: string | null,
  terms: BookTermRule[] = []
): BookTextFinding[] {
  const findings: BookTextFinding[] = [];
  const add = (finding: BookTextFinding) => findings.push(finding);
  const eng = engRaw === null ? null : splitParagraphs(engRaw);
  const viet = vietRaw === null ? null : splitParagraphs(vietRaw);
  if (eng) auditLayout(eng, "eng", add);
  if (!viet) return findings;
  auditLayout(viet, "viet", add);

  const aligned = eng !== null && eng.length === viet.length;
  if (eng && !aligned) {
    add({
      level: "review", rule: "paragraph-count", language: "viet",
      message: `Số đoạn khác nhau: tiếng Anh ${eng.length}, tiếng Việt ${viet.length}.`,
      excerpt: viet[0] ?? "",
    });
    const lost = missingNumbers(eng.join("\n"), viet.join("\n"));
    if (lost.length) {
      add({
        level: "review", rule: "missing-number", language: "viet",
        message: `Bản Việt thiếu số: ${[...new Set(lost)].slice(0, 8).join(", ")}.`,
        excerpt: viet[0] ?? "",
      });
    }
  }

  viet.forEach((text, index) => {
    const source = aligned && eng ? eng[index] : undefined;
    const report = (level: BookTextLevel, rule: string, message: string, at = 0) =>
      add({ level, rule, paragraph: index + 1, language: "viet", message, excerpt: excerptOf(text, at) });

    const foreign = text.match(FOREIGN_SCRIPT);
    if (foreign && !(source && FOREIGN_SCRIPT.test(source))) {
      report("error", "foreign-script", `Có chữ không phải chữ Latin: "${foreign[0]}".`, foreign.index);
    }
    const english = englishShare(text);
    if (english.hits >= 3 && english.share >= 0.25) {
      report("error", "not-translated", "Đoạn này còn nguyên tiếng Anh.");
    }
    const repeated = text.match(REPEATED_WORD);
    if (repeated) report("review", "repeated-word", `Lặp chữ "${repeated[0]}".`, repeated.index);
    if (index > 0 && text.length >= 60 && text === viet[index - 1] && !(source && source === eng?.[index - 1])) {
      report("error", "repeated-paragraph", "Đoạn này giống hệt đoạn trước.");
    }
    for (const term of terms) {
      if (term.eng) {
        // Without matching paragraphs, the English condition cannot be checked.
        if (!source || !source.toLowerCase().includes(term.eng.toLowerCase())) continue;
      }
      const at = text.toLowerCase().indexOf(term.viet.toLowerCase());
      if (at >= 0) report("error", "term", `Từ sai "${term.viet}". Nên dùng: ${term.suggestion}.`, at);
    }

    if (!source) return;
    if (source.length >= 100 && text.length < source.length * 0.5) {
      report("error", "too-short", "Ngắn hơn nửa đoạn tiếng Anh, có thể thiếu câu.");
    } else if (source.length >= 100 && text.length > source.length * 2.5) {
      report("review", "too-long", "Dài hơn gấp đôi đoạn tiếng Anh, có thể thừa chữ.");
    }
    const lost = missingNumbers(source, text);
    if (lost.length) {
      report("review", "missing-number", `Bản Việt thiếu số: ${[...new Set(lost)].slice(0, 8).join(", ")}.`);
    }
  });
  return findings;
}

/** An agent reads EN against VI, a person approves the fixes. */
import { auditBookText, significantNumbers, type BookTermRule } from "../check/text-rules";
import { splitParagraphs } from "../shared/paragraphs";

export const FINDING_TYPES = ["meaning", "omission", "addition", "term", "unclear"] as const;
export type FindingType = (typeof FINDING_TYPES)[number];

export interface ReviewFinding {
  /** Lesson path inside `chapters/`, without `_viet.txt`. */
  lesson: string;
  /** Number in brackets before the Vietnamese paragraph. */
  paragraph: number;
  type: FindingType;
  /** Exact English words that show the fault. */
  eng: string;
  /** Exact Vietnamese words to replace; they stand once in the paragraph. */
  viet: string;
  /** What replaces `viet`; nothing else in the paragraph changes. */
  fix: string;
  reason: string;
  /** Set by `apply`. */
  applied?: boolean;
}

export interface ReviewPart {
  lesson: string;
  from: number;
  to: number;
  aligned: boolean;
  text: string;
}

const words = (text: string) => text.split(/\s+/).length;

/** Splits one lesson into numbered EN/VI parts short enough to read with care. */
export function buildReviewParts(lesson: string, engRaw: string, vietRaw: string, maxWords = 1500): ReviewPart[] {
  const eng = splitParagraphs(engRaw);
  const viet = splitParagraphs(vietRaw);
  if (eng.length !== viet.length) {
    const list = (items: string[]) => items.map((t, i) => `[${i + 1}] ${t}`).join("\n\n");
    return [{
      lesson, from: 1, to: viet.length, aligned: false,
      text: `Số đoạn hai bản khác nhau (EN ${eng.length}, VI ${viet.length}): hãy tự ghép đoạn theo nội dung.\n\n## EN\n\n${list(eng)}\n\n## VI\n\n${list(viet)}`,
    }];
  }
  const parts: ReviewPart[] = [];
  let from = 0;
  let size = 0;
  const close = (to: number) => {
    parts.push({
      lesson, from: from + 1, to, aligned: true,
      text: eng.slice(from, to).map((t, i) => `[${from + i + 1}]\nEN: ${t}\nVI: ${viet[from + i]}`).join("\n\n"),
    });
    from = to;
    size = 0;
  };
  eng.forEach((text, i) => {
    if (i > from && size + words(text) > maxWords) close(i);
    size += words(text);
  });
  if (from < eng.length) close(eng.length);
  return parts;
}

/** Explains what is wrong with a finding, or returns null when it can be used. */
export function findingProblem(finding: ReviewFinding, engRaw: string, vietRaw: string): string | null {
  const { paragraph, type, eng, viet, fix, reason } = finding;
  if (!FINDING_TYPES.includes(type)) return `type must be one of ${FINDING_TYPES.join(", ")}`;
  for (const [name, value] of Object.entries({ eng, viet, fix, reason })) {
    if (typeof value !== "string" || !value.trim()) return `"${name}" is empty`;
  }
  const engParagraphs = splitParagraphs(engRaw);
  const vietParagraphs = splitParagraphs(vietRaw);
  const target = vietParagraphs[paragraph - 1];
  if (!Number.isInteger(paragraph) || !target) return `paragraph ${paragraph} does not exist`;
  const sources = engParagraphs.length === vietParagraphs.length ? [engParagraphs[paragraph - 1]] : engParagraphs;
  if (!sources.some((s) => s.includes(eng))) return `"eng" is not an exact quotation of the English paragraph`;
  const copies = target.split(viet).length - 1;
  if (copies === 0) return `"viet" is not an exact quotation of the Vietnamese paragraph`;
  if (copies > 1) return `"viet" stands ${copies} times in the paragraph; quote more words around it`;
  if (fix === viet) return `"fix" changes nothing`;
  if (/\n\s*\n/.test(fix)) return `"fix" must stay inside one paragraph`;
  return null;
}

/** Applies approved fixes to one lesson; throws rather than writing a doubtful result. */
export function applyFindings(
  engRaw: string,
  vietRaw: string,
  findings: ReviewFinding[],
  terms: BookTermRule[] = []
): string {
  let result = vietRaw;
  for (const finding of findings) {
    const problem = findingProblem(finding, engRaw, result);
    if (problem) throw new Error(`paragraph ${finding.paragraph}: ${problem}`);
    let start = 0;
    for (const [i, text] of splitParagraphs(result).entries()) {
      start = result.indexOf(text, start);
      if (i === finding.paragraph - 1) break;
      start += text.length;
    }
    const at = result.indexOf(finding.viet, start);
    result = result.slice(0, at) + finding.fix + result.slice(at + finding.viet.length);
  }
  const faults = (raw: string) => auditBookText(engRaw, raw, terms).filter((f) => f.level === "error").length;
  if (splitParagraphs(result).length !== splitParagraphs(vietRaw).length) throw new Error("the paragraph count changed");
  if (faults(result) > faults(vietRaw)) throw new Error("the fixes break a rule of check-text");
  return result;
}

/** Numbers a fix drops that the faulty wording had; shown to the person who approves. */
export function numbersChanged(finding: ReviewFinding): boolean {
  return significantNumbers(finding.viet).join() !== significantNumbers(finding.fix).join();
}

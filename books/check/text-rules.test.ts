import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { auditBookText, countInlineListItems, significantNumbers } from "./text-rules";

const rules = (eng: string | null, viet: string | null, terms = [] as Parameters<typeof auditBookText>[2]) =>
  auditBookText(eng, viet, terms).map((f) => `${f.level}:${f.language}:${f.rule}`);
const LONG_EN = "The teacher said that the practice is to be done every day, and that it was good for the mind and the body.";
const LONG_VI = "Vị thầy nói rằng việc tu tập cần được làm mỗi ngày, và điều đó tốt cho cả tâm lẫn thân của người hành thiền.";

describe("book text audit", () => {
  it("accepts a clean lesson", () => {
    assert.deepEqual(rules(`Title\n\n${LONG_EN}`, `Tiêu đề\n\n${LONG_VI}`), []);
  });

  it("finds a catalogue that collapsed into one line", () => {
    const list = Array.from({ length: 9 }, (_, i) => `${i + 1}. Vinaya pāḷi ${381 + i}`).join(" ");
    assert.ok(rules(null, `Danh mục\n\n${list}`).includes("error:viet:run-on-list"));
    assert.deepEqual(rules(null, `Danh mục\n\n${list.replace(/ (?=\d\.)/g, "\n")}`), []);
    assert.equal(countInlineListItems("Năm 2005. Ngày 24. Tháng 8."), 0);
  });

  it("finds ditto marks and leftover markup, but not quotations", () => {
    assert.ok(rules(null, 'A\n\n13. " (tập II) 567').includes("review:viet:ditto-mark"));
    assert.ok(rules(null, "A\n\nTổng 2260 ********").includes("error:viet:markup"));
    assert.deepEqual(rules(null, 'A\n\nNgài dạy: "Hãy chánh niệm" (trang 5).'), []);
  });

  it("finds English left in place, short text and repeated paragraphs", () => {
    assert.ok(rules(`T\n\n${LONG_EN}`, `T\n\n${LONG_EN}`).includes("error:viet:not-translated"));
    assert.ok(rules(`T\n\n${LONG_EN}`, "T\n\nVị thầy nói vậy.").includes("error:viet:too-short"));
    assert.ok(rules(`T\n\n${LONG_EN}\n\nOther text.`, `T\n\n${LONG_VI}\n\n${LONG_VI}`).includes("error:viet:repeated-paragraph"));
  });

  it("finds lost numbers but accepts separators and spelled-out numbers", () => {
    assert.ok(rules("T\n\nIn 1885 he left.", "T\n\nNăm ấy ngài rời đi.").includes("review:viet:missing-number"));
    assert.deepEqual(rules("T\n\n84,000 articles in 50 parts", "T\n\n84.000 pháp uẩn trong năm mươi phần"), []);
    assert.deepEqual(significantNumbers("84,000 and 07 and 24-8-2005"), ["84000", "24", "2005"]);
  });

  it("finds doubled words but accepts correct repetitions", () => {
    assert.ok(rules(null, "A\n\nCon xin được được học.").includes("review:viet:repeated-word"));
    assert.deepEqual(rules(null, "A\n\nĐôi khi khi ngồi, hơi thở từ từ lắng xuống."), []);
  });

  it("uses the term list, with its English condition", () => {
    const terms = [{ viet: "sư đệ", eng: "brother", suggestion: "em họ" }];
    assert.ok(rules("T\n\nHis brother came.", "T\n\nSư đệ của ngài đến.", terms).includes("error:viet:term"));
    assert.deepEqual(rules("T\n\nHis junior came.", "T\n\nSư đệ của ngài đến.", terms), []);
  });

  it("reports a different paragraph count", () => {
    assert.ok(rules("T\n\nA\n\nB", "T\n\nA").includes("review:viet:paragraph-count"));
  });
});

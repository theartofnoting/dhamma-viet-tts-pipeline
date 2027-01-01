import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { applyFindings, buildReviewParts, findingProblem, numbersChanged, type ReviewFinding } from "./findings";

const ENG = "Title\n\nHis dear brother Ānanda came.\n\nHis dear brother left.\n";
const VIET = "Tiêu đề\n\nSư đệ Ānanda đến.\n\nSư đệ rời đi.\n";
const finding = (over: Partial<ReviewFinding> = {}): ReviewFinding => ({
  lesson: "01-a/001-b", paragraph: 3, type: "meaning", eng: "dear brother", viet: "Sư đệ", fix: "Người em họ", reason: "Sai quan hệ", ...over,
});

describe("book review", () => {
  it("covers every paragraph once, in numbered parts", () => {
    const parts = buildReviewParts("x", ENG, VIET, 6);
    assert.deepEqual(parts.map((p) => [p.from, p.to]), [[1, 2], [3, 3]]);
    assert.match(parts[1].text, /^\[3\]\nEN: His dear brother left\.\nVI: Sư đệ rời đi\.$/);
  });

  it("keeps a lesson whole when its paragraphs do not match", () => {
    const parts = buildReviewParts("x", ENG, "Tiêu đề\n\nMột đoạn", 2);
    assert.equal(parts.length, 1);
    assert.equal(parts[0].aligned, false);
  });

  it("rejects findings that do not quote the texts exactly", () => {
    assert.equal(findingProblem(finding(), ENG, VIET), null);
    assert.match(findingProblem(finding({ eng: "older brother" }), ENG, VIET) ?? "", /"eng"/);
    assert.match(findingProblem(finding({ viet: "Huynh đệ" }), ENG, VIET) ?? "", /"viet"/);
    assert.match(findingProblem(finding({ viet: "đ" }), ENG, VIET) ?? "", /2 times/);
    assert.match(findingProblem(finding({ paragraph: 9 }), ENG, VIET) ?? "", /does not exist/);
    assert.match(findingProblem(finding({ fix: "a\n\nb" }), ENG, VIET) ?? "", /one paragraph/);
  });

  it("changes only the named paragraph", () => {
    assert.equal(applyFindings(ENG, VIET, [finding()]), "Tiêu đề\n\nSư đệ Ānanda đến.\n\nNgười em họ rời đi.\n");
    assert.equal(
      applyFindings(ENG, VIET, [finding(), finding({ paragraph: 2, fix: "Em họ" })]),
      "Tiêu đề\n\nEm họ Ānanda đến.\n\nNgười em họ rời đi.\n"
    );
  });

  it("refuses a fix that breaks a text rule", () => {
    assert.throws(() => applyFindings(ENG, VIET, [finding({ fix: "**Em họ**" })]), /check-text/);
  });

  it("marks fixes that change a number", () => {
    assert.equal(numbersChanged(finding({ viet: "năm 1885", fix: "năm 1886" })), true);
    assert.equal(numbersChanged(finding()), false);
  });
});

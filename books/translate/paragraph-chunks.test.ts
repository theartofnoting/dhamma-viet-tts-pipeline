import assert from "node:assert/strict";
import test from "node:test";
import { assembleTranslation, chunkParagraphs, splitBookText } from "./paragraph-chunks";

const source = splitBookText("Summary\r\n\r\nA: I was afraid.\n\nThe end.\n");
const good = [
  { id: 1, vi: "Tóm tắt" },
  { id: 3, vi: "Kết thúc." },
  { id: 2, vi: "A: Con thấy\nsợ (bhaya-ñāṇa)." },
];

test("splits title and paragraphs, and restores source order", () => {
  assert.deepEqual(source, ["Summary", "A: I was afraid.", "The end."]);
  assert.deepEqual(assembleTranslation(source, good), [
    "Tóm tắt",
    "A: Con thấy sợ (bhaya-ñāṇa).",
    "Kết thúc.",
  ]);
});

test("rejects missing, duplicate, relabelled, non-Latin and truncated paragraphs", () => {
  assert.throws(() => assembleTranslation(source, good.slice(1)), /Expected 3/);
  assert.throws(() => assembleTranslation(source, [good[0], good[0], good[1]]), /Paragraph 2/);
  const withSecond = (vi: string) => [good[0], good[1], { id: 2, vi }];
  assert.throws(() => assembleTranslation(source, withSecond("Con sợ.")), /speaker label/);
  assert.throws(() => assembleTranslation(source, withSecond("A: ဘယ")), /non-Latin/);
  assert.throws(() => assembleTranslation(["x".repeat(100)], [{ id: 1, vi: "Ngắn" }]), /truncated/);
});

test("chunks by paragraph and word limits without losing text", () => {
  const paragraphs = ["a b c", "d", "e f", "g h i j k l"];
  const chunks = chunkParagraphs(paragraphs, 2, 5);
  assert.deepEqual(chunks, [["a b c", "d"], ["e f"], ["g h i j k l"]]);
  assert.deepEqual(chunks.flat(), paragraphs);
});

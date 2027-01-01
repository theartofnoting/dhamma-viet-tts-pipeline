import assert from "node:assert/strict";
import test from "node:test";
import { splitTranscriptBlocks } from "./transcript-blocks";

test("separates the title from the timestamped paragraphs", () => {
  assert.deepEqual(splitTranscriptBlocks("Title\r\n\r\n[00:00] One\n[00:40] Two\n"), {
    titleLine: "Title",
    paragraphs: ["[00:00] One", "[00:40] Two"],
  });
});

test("keeps the first paragraph when there is no title", () => {
  assert.equal(splitTranscriptBlocks("[00:00] One").titleLine, "");
  assert.equal(splitTranscriptBlocks("[00:00] One").paragraphs.length, 1);
});

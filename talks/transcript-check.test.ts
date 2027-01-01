import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import { translateCheckedBatch } from "./checked-batch";
import { paragraphMismatch } from "./transcript-check";

const source = ["[00:00] က", "[00:40] ခ", "[1:02:03] ဂ"];
const good = ["[00:00] One", "[00:40] Two", "[1:02:03] Three"];

test("accepts a one-to-one translation", () => {
  assert.equal(paragraphMismatch(source, good), null);
  assert.equal(paragraphMismatch(["က"], ["One"]), null);
});

test("rejects missing, extra, reordered, retimed and empty paragraphs", () => {
  assert.match(paragraphMismatch(source, good.slice(0, 2)) ?? "", /expected 3 paragraphs, got 2/);
  assert.match(paragraphMismatch(source, [...good, "[02:00] Four"]) ?? "", /got 4/);
  assert.match(paragraphMismatch(source, [good[1], good[0], good[2]]) ?? "", /paragraph 1 should start with \[00:00\]/);
  assert.match(paragraphMismatch(source, [good[0], "[00:41] Two", good[2]]) ?? "", /paragraph 2/);
  assert.match(paragraphMismatch(source, [good[0], "Two", good[2]]) ?? "", /got none/);
  assert.match(paragraphMismatch(source, [good[0], "[00:40]  …", good[2]]) ?? "", /paragraph 2 has no text/);
  assert.match(paragraphMismatch(["က"], ["[00:00] One"]) ?? "", /no timestamp/);
});

async function run(outputs: string[], cached?: string) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "talks-"));
  const cacheFile = path.join(dir, "batch_000.txt");
  if (cached !== undefined) fs.writeFileSync(cacheFile, cached);
  let calls = 0;
  try {
    const result = await translateCheckedBatch({
      label: "test",
      source,
      cacheFile,
      maxChars: 200,
      attempts: 2,
      generate: async () => outputs[calls++],
    }).catch((err: Error) => err);
    const saved = fs.existsSync(cacheFile) ? fs.readFileSync(cacheFile, "utf-8") : null;
    return { result, calls, saved };
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
}

const text = good.join("\n");
const short = good.slice(0, 2).join("\n");

test("retries a short answer and saves only the complete one", async () => {
  const done = await run([short, `${good[0]}\n\n${good[1]}\n${good[2]}\n`]);
  assert.deepEqual([done.result, done.calls, done.saved], [text, 2, `${text}\n`]);
});

test("stops with a clear error and caches nothing when every attempt is wrong", async () => {
  const done = await run([short, `${text} ${"x".repeat(200)}`]);
  assert.match((done.result as Error).message, /rejected after 2 attempts: abnormal length/);
  assert.deepEqual([done.calls, done.saved], [2, null]);
});

test("reuses a complete cache and replaces an incomplete one", async () => {
  assert.equal((await run([], `${text}\n`)).calls, 0);
  const redone = await run([text], `${short}\n`);
  assert.deepEqual([redone.calls, redone.saved], [1, `${text}\n`]);
  const failed = await run([short, short], `${short}\n`);
  assert.equal(failed.saved, null);
});

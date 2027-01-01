import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import test, { after } from "node:test";

// translate.ts looks for the website repository when it is loaded: give it an empty stand-in.
const content = fs.mkdtempSync(path.join(os.tmpdir(), "content-"));
fs.mkdirSync(path.join(content, "public", "assets", "books"), { recursive: true });
process.argv.push(`--content-repo=${content}`);
const { translateBurmeseTranscript } = await import("./translate");
after(() => fs.rmSync(content, { recursive: true, force: true }));

const entry = { number: "999", originalTitle: "Synthetic" } as Parameters<typeof translateBurmeseTranscript>[0];
const burmese = "ခေါင်းစဉ်\n[00:00] က\n[00:40] ခ\n";

// Each of these stops before anything is sent to Gemini.
test("stops when the English reference does not line up with the Burmese", async () => {
  for (const english of ["Title\n[00:00] One\n", "Title\n[00:00] One\n[00:41] Two\n", "Title\n[00:40] Two\n[00:00] One\n"]) {
    await assert.rejects(translateBurmeseTranscript(entry, burmese, "viet", english), /does not match the Burmese/);
  }
});

test("stops when there is nothing to translate", async () => {
  await assert.rejects(translateBurmeseTranscript(entry, "Title only\n", "eng"), /no Burmese paragraphs/);
});

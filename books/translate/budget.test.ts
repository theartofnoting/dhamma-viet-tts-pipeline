import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import fs from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import {
  assertWithinCap,
  type Budget,
  BudgetError,
  callWithinBudget,
  costUsd,
  inputTokenCeiling,
  maxOutputTokensFor,
  parseCapUsd,
  priceFor,
  usedTokens,
} from "./budget";

const rate = priceFor("gemini-3.8-flash");
const million = { input: 1_000_000, output: 1_000_000 };
const budget = (capUsd: number, spentUsd = 0): Budget => ({ capUsd, spentUsd, tokens: { input: 0, output: 0 } });
const ceiling = { input: 100_000, output: 100_000 }; // direct worst case $0.90

test("prices batch and direct calls, and refuses an unpriced model", () => {
  assert.equal(costUsd(rate.batch, million), 4.5);
  assert.equal(costUsd(rate.direct, million), 9);
  assert.throws(() => priceFor("gemini-9-pro"), /No price/);
  assert.throws(() => priceFor("toString"), /No price/);
});

test("accepts only a plain positive dollar limit", () => {
  assert.equal(parseCapUsd(" 2.5 "), 2.5);
  for (const bad of [undefined, "", "0", "-1", "1e3", "$5", "5,5", "NaN", "Infinity", "3; rm -rf /", "9".repeat(400)]) {
    assert.throws(() => parseCapUsd(bad), /positive number/, String(bad));
  }
  assert.throws(() => assertWithinCap(3.01, 3), /Refused/);
  assert.doesNotThrow(() => assertWithinCap(3, 3));
});

test("leaves room for thinking and bounds input by request size", () => {
  assert.equal(maxOutputTokensFor(["one two"]), 32_768);
  assert.equal(maxOutputTokensFor(Array(40).fill("w ".repeat(30).trim())), 32_768);
  assert.equal(maxOutputTokensFor(["w ".repeat(3000).trim()]), 48_000);
  assert.equal(maxOutputTokensFor(["w ".repeat(9000).trim()]), 65_536);
  assert.ok(inputTokenCeiling({ text: "ဘဝ" }) >= 1_000 + Buffer.byteLength("ဘဝ"));
});

test("books real usage, including thinking tokens", async () => {
  const b = budget(2);
  const saved: number[] = [];
  const usageMetadata = { promptTokenCount: 1000, candidatesTokenCount: 2000, thoughtsTokenCount: 3000 };
  await callWithinBudget(b, rate.direct, ceiling, async () => ({ usageMetadata }), () => saved.push(b.spentUsd));
  assert.deepEqual(b.tokens, { input: 1000, output: 5000 });
  assert.ok(Math.abs(b.spentUsd - 0.039) < 1e-9);
  assert.ok(Math.abs(saved[0] - 0.9) < 1e-9, "worst case is saved before the call");
  assert.equal(usedTokens({}), undefined);
});

test("does not call when the worst case would pass the limit", async () => {
  let calls = 0;
  const call = async () => {
    calls += 1;
    return {};
  };
  await assert.rejects(callWithinBudget(budget(1, 0.2), rate.direct, ceiling, call), BudgetError);
  assert.equal(calls, 0);
  const b = budget(1);
  await callWithinBudget(b, rate.direct, ceiling, call); // no usage reported: worst case stays
  await assert.rejects(callWithinBudget(b, rate.direct, ceiling, call), BudgetError);
  assert.equal(calls, 1);
});

test("frees the booking after an HTTP error but keeps it when the outcome is unknown", async () => {
  const b = budget(5);
  const fail = (error: Error) => () => Promise.reject(error);
  await assert.rejects(callWithinBudget(b, rate.direct, ceiling, fail(Object.assign(new Error("429"), { status: 429 }))));
  assert.equal(b.spentUsd, 0);
  await assert.rejects(callWithinBudget(b, rate.direct, ceiling, fail(new Error("socket hang up"))));
  assert.ok(Math.abs(b.spentUsd - 0.9) < 1e-9);
});

const BOOKS = path.dirname(path.dirname(fileURLToPath(import.meta.url)));

/** A throwaway copy of books/ and a website checkout, so real drafts are never touched. */
function sandbox() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "books-"));
  const books = path.join(root, "books");
  for (const folder of ["translate", "shared"]) {
    fs.cpSync(path.join(BOOKS, folder), path.join(books, folder), { recursive: true });
  }
  fs.symlinkSync(path.join(BOOKS, "node_modules"), path.join(books, "node_modules"));
  fs.copyFileSync(path.join(BOOKS, "package.json"), path.join(books, "package.json"));
  fs.mkdirSync(path.join(books, "drafts"));
  fs.writeFileSync(path.join(books, "drafts", "x_eng.txt"), "Title\n\nOne short paragraph.\n");
  fs.mkdirSync(path.join(root, "content", "public", "assets", "books"), { recursive: true });
  fs.mkdirSync(path.join(root, "content", "training"));
  fs.writeFileSync(path.join(root, "content", "training", "gemini_burmese_correction_guide.md"), "Synthetic.\n");
  const run = (mode: string, env: Record<string, string>) =>
    new Promise<{ status: number | null; stdout: string; stderr: string }>((resolve) => {
      const child = spawn(
        process.execPath,
        ["--import", "tsx", "translate/translate-drafts.ts", mode, `--content-repo=${path.join(root, "content")}`],
        { cwd: books, env: { PATH: process.env.PATH ?? "", ...env } }
      );
      let stdout = "";
      let stderr = "";
      child.stdout.on("data", (d) => (stdout += d));
      child.stderr.on("data", (d) => (stderr += d));
      child.on("close", (status) => resolve({ status, stdout, stderr }));
    });
  const draft = (name: string) => path.join(books, "drafts", name);
  return { run, draft, remove: () => fs.rmSync(root, { recursive: true, force: true }) };
}

test("batch submit refuses before anything is sent", async () => {
  const box = sandbox();
  try {
    // No key: getting as far as Gemini would fail with "GEMINI_API_KEY is not set".
    const refused: [Record<string, string>, RegExp][] = [
      [{}, /BOOK_TRANSLATE_MAX_USD/],
      [{ BOOK_TRANSLATE_MAX_USD: "abc" }, /BOOK_TRANSLATE_MAX_USD/],
      [{ BOOK_TRANSLATE_MAX_USD: "0.01" }, /Refused: this could cost/],
      [{ BOOK_TRANSLATE_MAX_USD: "5", GEMINI_TRANSLATE_MODEL: "gemini-9-pro" }, /No price/],
    ];
    for (const [env, message] of refused) {
      const result = await box.run("--batch-submit", env);
      assert.notEqual(result.status, 0);
      assert.match(result.stderr, message);
      assert.doesNotMatch(result.stderr, /GEMINI_API_KEY is not set/);
    }
    const allowed = await box.run("--batch-submit", { BOOK_TRANSLATE_MAX_USD: "5" });
    assert.match(allowed.stderr, /GEMINI_API_KEY is not set/);
    assert.ok(!fs.existsSync(box.draft("batch-job.json")));
    // A recorded batch can still be waited for without a new limit.
    fs.writeFileSync(box.draft("batch-job.json"), "{}");
    assert.equal((await box.run("--batch-submit", {})).status, 0);
  } finally {
    box.remove();
  }
});

/** Gemini stand-in: one batch whose only answer was cut off, then a direct call. */
async function fakeGemini() {
  const answer = (finishReason: string, text: string) => ({
    candidates: [{ finishReason, content: { parts: [{ text }] } }],
    usageMetadata: { promptTokenCount: 100, candidatesTokenCount: 200, thoughtsTokenCount: 300 },
  });
  const bodies: string[] = [];
  const direct: string[] = [];
  const server = http.createServer((req, res) => {
    let body = "";
    req.on("data", (d) => (body += d));
    req.on("end", () => {
      res.setHeader("content-type", "application/json");
      if (req.url?.includes(":batchGenerateContent")) {
        bodies.push(body);
        res.end(JSON.stringify({ name: "batches/fake" }));
      } else if (req.url?.includes("/batches/fake")) {
        const inlinedResponses = { inlinedResponses: [{ response: answer("MAX_TOKENS", "[") }] };
        res.end(JSON.stringify({ name: "batches/fake", metadata: { state: "BATCH_STATE_SUCCEEDED", output: { inlinedResponses } } }));
      } else {
        direct.push(body);
        res.end(JSON.stringify(answer("STOP", JSON.stringify([{ id: 1, vi: "Tiêu đề" }, { id: 2, vi: "Một đoạn ngắn." }]))));
      }
    });
  });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  const { port } = server.address() as { port: number };
  const env = { GEMINI_API_KEY: "synthetic", GOOGLE_GEMINI_BASE_URL: `http://127.0.0.1:${port}` };
  return { env, bodies, direct, close: () => server.close() };
}

test("sends the output limit, and counts a repair against the limit and in the log", async () => {
  const box = sandbox();
  const gemini = await fakeGemini();
  try {
    const env = { ...gemini.env, BOOK_TRANSLATE_MAX_USD: "5" };
    const submitted = await box.run("--batch-submit", env);
    assert.equal(submitted.status, 0, submitted.stderr);
    assert.match(gemini.bodies[0], /"maxOutputTokens":32768/);
    const collected = await box.run("--batch-collect", env);
    assert.equal(collected.status, 0, collected.stderr);
    assert.equal(gemini.direct.length, 1);
    assert.match(gemini.direct[0], /"maxOutputTokens":32768/);
    assert.match(collected.stdout, /Direct-call tokens: 100 in, 500 out and thinking/);
    assert.equal(fs.readFileSync(box.draft("x_viet.txt"), "utf-8"), "Tiêu đề\n\nMột đoạn ngắn.\n");
  } finally {
    gemini.close();
    box.remove();
  }
});

test("makes no repair call that the limit cannot cover", async () => {
  const box = sandbox();
  const gemini = await fakeGemini();
  try {
    // Enough for the batch (about $0.13), not for a direct call (about $0.25 at worst).
    const env = { ...gemini.env, BOOK_TRANSLATE_MAX_USD: "0.2" };
    assert.equal((await box.run("--batch-submit", env)).status, 0);
    // Asking for more on the re-run does not raise the limit the batch was sent under.
    const collected = await box.run("--batch-collect", { ...env, BOOK_TRANSLATE_MAX_USD: "50" });
    assert.notEqual(collected.status, 0);
    assert.match(collected.stderr, /Direct call refused/);
    assert.equal(gemini.direct.length, 0);
    assert.ok(!fs.existsSync(box.draft("x_viet.txt")));
  } finally {
    gemini.close();
    box.remove();
  }
});

test("the paid workflow runs only by hand, with a required limit", () => {
  const yml = fs.readFileSync(path.join(BOOKS, "..", ".github", "workflows", "books-translate.yml"), "utf-8");
  const triggers = yml.slice(yml.indexOf("\non:"), yml.indexOf("\npermissions:"));
  assert.match(triggers, /workflow_dispatch:/);
  assert.doesNotMatch(triggers, /\b(push|pull_request|schedule|workflow_run):/);
  assert.match(triggers, /max_usd:[\s\S]*required: true/);
  // The input reaches the script only through env, never inside a shell command.
  const uses = yml.split("\n").filter((line) => line.includes("inputs."));
  assert.ok(uses.length >= 2);
  for (const line of uses) assert.match(line, /^\s*BOOK_TRANSLATE_MAX_USD: \$\{\{ inputs\.max_usd \}\}$/);
});

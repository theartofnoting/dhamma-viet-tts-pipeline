/** Gemini client, retries, and the correction guide used in every prompt. */
import fs from "node:fs";
import { GoogleGenAI } from "@google/genai";
import { CORRECTION_GUIDE_PATH } from "./website-files";

const TEXT_MODEL = "gemini-3.5-flash-lite";
const FALLBACK_TEXT_MODEL = "gemini-4-hydrogen";

let client: GoogleGenAI | undefined;
/** Created on first use, after the key has been checked. */
export function gemini(): GoogleGenAI {
  client ??= new GoogleGenAI({ apiKey: process.env.GEMINI_API_KEY });
  return client;
}

export function loadCorrectionGuide(): string {
  if (fs.existsSync(CORRECTION_GUIDE_PATH)) {
    return fs.readFileSync(CORRECTION_GUIDE_PATH, "utf-8").trim();
  }
  return "";
}

export function isQuotaError(err: unknown): boolean {
  const msg = err instanceof Error ? err.message : String(err ?? "");
  return (
    msg.includes("429") ||
    msg.includes("RESOURCE_EXHAUSTED") ||
    msg.toLowerCase().includes("quota")
  );
}

export function stripCodeFences(raw: string): string {
  return raw
    .replace(/^```[a-zA-Z0-9_-]*\s*\n?/gm, "")
    .replace(/\n?```\s*$/gm, "")
    .trim();
}

export function isTransientRetryable(err: unknown): {
  retryable: boolean;
  isMinuteLimit: boolean;
  isOverloaded: boolean;
} {
  const msg = (err instanceof Error ? err.message : String(err ?? "")).toLowerCase();
  const isMinuteLimit =
    msg.includes("per minute") ||
    msg.includes("rate limit") ||
    msg.includes("too many requests");
  const isOverloaded =
    msg.includes("503") ||
    msg.includes("500") ||
    msg.includes("high demand") ||
    msg.includes("unavailable") ||
    msg.includes("overloaded") ||
    msg.includes("deadline exceeded");
  return {
    retryable: isMinuteLimit || isOverloaded,
    isMinuteLimit,
    isOverloaded,
  };
}

export function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

export async function callWithRateLimitRetry<T>(
  label: string,
  fn: (model: string) => Promise<T>,
  maxRetries = 4
): Promise<T> {
  let activeModel = TEXT_MODEL;
  for (let attempt = 0; attempt <= maxRetries; attempt += 1) {
    try {
      return await fn(activeModel);
    } catch (err) {
      const { retryable, isMinuteLimit, isOverloaded } = isTransientRetryable(err);
      if (retryable && attempt < maxRetries) {
        // Retry fast free-tier gemini-3.5-flash-lite once before switching to fallback
        if (isOverloaded && activeModel === TEXT_MODEL && attempt >= 1) {
          activeModel = FALLBACK_TEXT_MODEL;
          console.log(
            `        [${label}] ${TEXT_MODEL} still returning 503; switching to ${FALLBACK_TEXT_MODEL} after 5s...`
          );
          await sleep(5_000);
          continue;
        }
        const waitSec = isMinuteLimit ? 25 + attempt * 15 : 6 + attempt * 6;
        console.log(
          `        [${label}] Transient ${isMinuteLimit ? "rate limit" : "503"}, waiting ${waitSec}s before retry (${attempt + 1}/${maxRetries})...`
        );
        await sleep(waitSec * 1000);
        continue;
      }
      throw err;
    }
  }
  throw new Error(`${label} failed after retries.`);
}

export async function runWithConcurrency<T, R>(
  items: T[],
  concurrency: number,
  worker: (item: T, index: number) => Promise<R>
): Promise<R[]> {
  const results = new Array<R>(items.length);
  let nextIdx = 0;
  const workerCount = Math.min(Math.max(1, concurrency), items.length);
  await Promise.all(
    Array.from({ length: workerCount }, async () => {
      while (nextIdx < items.length) {
        const idx = nextIdx;
        nextIdx += 1;
        results[idx] = await worker(items[idx], idx);
      }
    })
  );
  return results;
}

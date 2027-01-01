/** Spending ceiling for book translation: prices, worst-case estimates, and a running budget. */

interface Rate {
  /** USD per million tokens. Output includes thinking tokens. */
  input: number;
  output: number;
}

/** Prices from 2027-01-01. A model that is not listed cannot be submitted as a batch. */
const PRICES: Record<string, { batch: Rate; direct: Rate }> = {
  "gemini-3.8-flash": {
    batch: { input: 0.75, output: 3.75 },
    direct: { input: 1.5, output: 7.5 },
  },
};

export function priceFor(model: string) {
  if (!Object.hasOwn(PRICES, model)) {
    throw new Error(`No price is recorded for ${model}; add it to translate/budget.ts first.`);
  }
  return PRICES[model];
}

export function parseCapUsd(raw: string | undefined): number {
  const text = raw?.trim() ?? "";
  const cap = /^\d+(\.\d+)?$/.test(text) ? Number(text) : NaN;
  if (!Number.isFinite(cap) || cap <= 0) {
    throw new Error("BOOK_TRANSLATE_MAX_USD must be a positive number of US dollars, such as 3 or 0.5.");
  }
  return cap;
}

/**
 * Output limit of one request. It covers thinking tokens too, so a tight limit cuts the
 * answer off (MAX_TOKENS). A normal chunk of chunkParagraphs() holds at most 1,200 English
 * words and 40 paragraphs, about 4,000 tokens of Vietnamese JSON: 32,768 leaves some seven
 * times that for thinking. A single longer paragraph forms its own chunk and gets 16 tokens
 * a word, up to the model's 65,536.
 */
export function maxOutputTokensFor(chunk: string[]): number {
  const words = chunk.join(" ").split(/\s+/).length;
  return Math.min(65_536, Math.max(32_768, words * 16));
}

export interface Tokens {
  input: number;
  output: number;
}

/** A token is at least one byte, so the request's size bounds its input tokens from above. */
export function inputTokenCeiling(request: unknown): number {
  return Buffer.byteLength(JSON.stringify(request), "utf-8") + 1_000;
}

export function costUsd(rate: Rate, tokens: Tokens): number {
  return (tokens.input * rate.input + tokens.output * rate.output) / 1_000_000;
}

export function assertWithinCap(ceilingUsd: number, capUsd: number): void {
  if (!(ceilingUsd <= capUsd)) {
    throw new Error(
      `Refused: this could cost up to $${ceilingUsd.toFixed(2)}, above the $${capUsd} limit. Nothing was sent.`
    );
  }
}

export interface Usage {
  promptTokenCount?: number;
  candidatesTokenCount?: number;
  thoughtsTokenCount?: number;
}

/** Billed tokens of one answer, or undefined when Gemini did not report them. */
export function usedTokens(usage: Usage | undefined): Tokens | undefined {
  if (usage?.promptTokenCount === undefined) return undefined;
  return {
    input: usage.promptTokenCount,
    output: (usage.candidatesTokenCount ?? 0) + (usage.thoughtsTokenCount ?? 0),
  };
}

export class BudgetError extends Error {}

export interface Budget {
  capUsd: number;
  spentUsd: number;
  /** Tokens of the calls made through callWithinBudget. */
  tokens: Tokens;
}

/**
 * Makes one paid call only if its worst case still fits. The worst case is booked (and saved)
 * before the call, then replaced by the real usage. An HTTP error is not billed; a call that
 * dies without a status may have been, so its worst case stays booked.
 */
export async function callWithinBudget<T extends { usageMetadata?: Usage }>(
  budget: Budget,
  rate: Rate,
  ceiling: Tokens,
  call: () => Promise<T>,
  save: () => void = () => {}
): Promise<T> {
  const worst = costUsd(rate, ceiling);
  if (!(budget.spentUsd + worst <= budget.capUsd)) {
    throw new BudgetError(
      `Direct call refused: $${budget.spentUsd.toFixed(2)} used and it could add $${worst.toFixed(2)}, above the $${budget.capUsd} limit.`
    );
  }
  budget.spentUsd += worst;
  save();
  let response: T;
  try {
    response = await call();
  } catch (err) {
    if ((err as { status?: number }).status !== undefined) {
      budget.spentUsd -= worst;
      save();
    }
    throw err;
  }
  const used = usedTokens(response.usageMetadata);
  if (used) {
    budget.spentUsd += costUsd(rate, used) - worst;
    budget.tokens.input += used.input;
    budget.tokens.output += used.output;
    save();
  }
  return response;
}

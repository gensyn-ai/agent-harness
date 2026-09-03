/**
 * Pace + cache + 429 backoff for Delphi REST/on-chain reads that go through Cloudflare.
 *
 * Live wallet enrichment used to fire one getMarket(?prices=1) per position every poll
 * (~300ms apart) and trip Error 1015. This module:
 *   1. Spaces upstream calls (MIN_GAP_MS)
 *   2. Retries 429s using retry_after from the error body (default 30s, then doubles)
 *   3. Caches getMarket results briefly so dashboard polls reuse them
 */

export const DEFAULT_MIN_GAP_MS = 400;
export const DEFAULT_MARKET_TTL_MS = 45_000;
export const DEFAULT_RETRY_AFTER_MS = 30_000;
export const DEFAULT_MAX_RETRIES = 4;

export function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

/** Extract Cloudflare/SDK retry_after (seconds) from an error message; 0 if not a 429. */
export function parseRetryAfterMs(err: unknown): number {
  const message = err instanceof Error ? err.message : String(err);
  if (!/429|rate.?limit|rate_limited|Error 1015/i.test(message)) return 0;
  const m = message.match(/"retry_after"\s*:\s*(\d+)/i) || message.match(/retry_after["\s:=]+(\d+)/i);
  if (m) return Math.max(1, Number(m[1])) * 1000;
  return DEFAULT_RETRY_AFTER_MS;
}

export function isRateLimited(err: unknown): boolean {
  return parseRetryAfterMs(err) > 0;
}

type CacheEntry<T> = { at: number; value: T };

export class UpstreamGate {
  private lastCallAt = 0;
  private chain: Promise<void> = Promise.resolve();
  private readonly marketCache = new Map<string, CacheEntry<unknown>>();

  constructor(
    private readonly minGapMs = Number(process.env.DELPHI_UPSTREAM_MIN_GAP_MS ?? DEFAULT_MIN_GAP_MS),
    private readonly marketTtlMs = Number(
      process.env.DELPHI_MARKET_CACHE_TTL_MS ?? DEFAULT_MARKET_TTL_MS,
    ),
    private readonly maxRetries = Number(process.env.DELPHI_UPSTREAM_MAX_RETRIES ?? DEFAULT_MAX_RETRIES),
  ) {}

  /** Clear caches (tests). */
  reset(): void {
    this.lastCallAt = 0;
    this.marketCache.clear();
    this.chain = Promise.resolve();
  }

  private async pace(): Promise<void> {
    const now = Date.now();
    const wait = Math.max(0, this.lastCallAt + this.minGapMs - now);
    if (wait > 0) await sleep(wait);
    this.lastCallAt = Date.now();
  }

  /**
   * Serialize + pace upstream work, retrying rate limits with exponential backoff
   * starting from the server's retry_after (or 30s).
   */
  async run<T>(fn: () => Promise<T>): Promise<T> {
    // Queue callers so N concurrent wallet enrichments don't all fire at once.
    const run = this.chain.then(async () => {
      let attempt = 0;
      for (;;) {
        await this.pace();
        try {
          return await fn();
        } catch (err) {
          const base = parseRetryAfterMs(err);
          if (!base || attempt >= this.maxRetries) throw err;
          const delay = base * 2 ** attempt;
          attempt += 1;
          await sleep(delay);
        }
      }
    });
    // Don't let a rejection stall the whole queue forever.
    this.chain = run.then(
      () => undefined,
      () => undefined,
    );
    return run;
  }

  getCachedMarket<T>(id: string, withPrices: boolean): T | undefined {
    const key = marketCacheKey(id, withPrices);
    const hit = this.marketCache.get(key);
    if (!hit) return undefined;
    if (Date.now() - hit.at > this.marketTtlMs) {
      this.marketCache.delete(key);
      return undefined;
    }
    return hit.value as T;
  }

  setCachedMarket(id: string, withPrices: boolean, value: unknown): void {
    const at = Date.now();
    this.marketCache.set(marketCacheKey(id, withPrices), { at, value });
    // A priced payload also satisfies a no-prices consumer.
    if (withPrices) {
      this.marketCache.set(marketCacheKey(id, false), { at, value });
    }
  }
}

export function marketCacheKey(id: string, withPrices: boolean): string {
  return `${id.toLowerCase()}:p${withPrices ? 1 : 0}`;
}

export const upstream = new UpstreamGate();

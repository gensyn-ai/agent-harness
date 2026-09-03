import assert from "node:assert/strict";
import test from "node:test";
import {
  UpstreamGate,
  isRateLimited,
  marketCacheKey,
  parseRetryAfterMs,
  sleep,
} from "./throttle.js";

test("parseRetryAfterMs reads Cloudflare retry_after seconds", () => {
  const msg = `API request failed (429): {"retry_after":30,"error_name":"rate_limited"}`;
  assert.equal(parseRetryAfterMs(new Error(msg)), 30_000);
  assert.equal(isRateLimited(new Error(msg)), true);
});

test("parseRetryAfterMs defaults to 30s on bare 429", () => {
  assert.equal(parseRetryAfterMs(new Error("Error 1015: rate limited")), 30_000);
  assert.equal(parseRetryAfterMs(new Error("boom unrelated")), 0);
});

test("market cache hits within TTL and misses after", async () => {
  const gate = new UpstreamGate(0, 50, 0);
  gate.setCachedMarket("0xAbC", true, { id: "0xabc", spotPrices: [0.5] });
  assert.deepEqual(gate.getCachedMarket("0xabc", true), { id: "0xabc", spotPrices: [0.5] });
  // priced cache also fills no-prices key
  assert.ok(gate.getCachedMarket("0xAbC", false));
  await sleep(60);
  assert.equal(gate.getCachedMarket("0xabc", true), undefined);
});

test("marketCacheKey normalizes address case", () => {
  assert.equal(marketCacheKey("0xAb", true), marketCacheKey("0xab", true));
  assert.notEqual(marketCacheKey("0xab", true), marketCacheKey("0xab", false));
});

test("UpstreamGate.run paces concurrent callers and retries 429 once", async () => {
  const gate = new UpstreamGate(20, 1000, 2);
  let calls = 0;
  const started: number[] = [];
  const work = () =>
    gate.run(async () => {
      started.push(Date.now());
      calls += 1;
      if (calls === 1) {
        throw new Error('API request failed (429): {"retry_after":1,"error_name":"rate_limited"}');
      }
      return "ok";
    });
  const a = work();
  const b = gate.run(async () => {
    started.push(Date.now());
    return "b";
  });
  assert.equal(await a, "ok");
  assert.equal(await b, "b");
  assert.ok(calls >= 2, "retried after 429");
  // Second scheduled call should not start before the min gap (serialized queue).
  assert.ok(started.length >= 2);
  assert.ok(started[1]! - started[0]! >= 15);
});

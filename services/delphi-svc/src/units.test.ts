import { test } from "node:test";
import assert from "node:assert/strict";
import {
  sharesToBigint,
  usdcToBigint,
  toShares,
  toUsdc,
  toEth,
  applySlippageUp,
  applySlippageDown,
} from "./units.js";

test("sharesToBigint scales by 1e18 without float overflow", () => {
  assert.equal(sharesToBigint(1), 1_000000000000000000n);
  assert.equal(sharesToBigint(12.5), 12_500000000000000000n);
  assert.equal(sharesToBigint(0), 0n);
});

test("usdcToBigint scales by token decimals", () => {
  assert.equal(usdcToBigint(5, 6), 5_000000n);
  assert.equal(usdcToBigint(1.234567, 6), 1_234567n);
});

test("round-trips back to human", () => {
  assert.equal(toShares(sharesToBigint(7.25)), 7.25);
  assert.equal(toUsdc(usdcToBigint(3.5, 6), 6), 3.5);
  assert.equal(toEth(1_000000000000000000n), 1);
});

test("slippage stays in bigint at basis-point precision", () => {
  // 2% up on 1_000000 -> 1_020000
  assert.equal(applySlippageUp(1_000000n, 2), 1_020000n);
  // 2% down on 1_000000 -> 980000
  assert.equal(applySlippageDown(1_000000n, 2), 980000n);
  // 0% is identity
  assert.equal(applySlippageUp(123456n, 0), 123456n);
});

test("rejects non-finite amounts", () => {
  assert.throws(() => sharesToBigint(Infinity));
  assert.throws(() => sharesToBigint(NaN));
});

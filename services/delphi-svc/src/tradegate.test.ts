import { test } from "node:test";
import assert from "node:assert/strict";
import { tradeGateError } from "./tradegate.js";

test("trades blocked entirely when ALLOW_TRADES is off", () => {
  const err = tradeGateError("testnet", false, false);
  assert.equal(err?.code, "trades_disabled");
});

test("testnet trades allowed when ALLOW_TRADES is on", () => {
  assert.equal(tradeGateError("testnet", true, false), null);
});

test("mainnet trades blocked even with ALLOW_TRADES on but ALLOW_MAINNET off", () => {
  const err = tradeGateError("mainnet", true, false);
  assert.equal(err?.code, "mainnet_trades_disabled");
});

test("mainnet trades allowed only with both flags on", () => {
  assert.equal(tradeGateError("mainnet", true, true), null);
});

test("mainnet still blocked by ALLOW_TRADES before ALLOW_MAINNET is consulted", () => {
  const err = tradeGateError("mainnet", false, true);
  assert.equal(err?.code, "trades_disabled");
});

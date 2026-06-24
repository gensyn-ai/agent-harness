import { test } from "node:test";
import assert from "node:assert/strict";

// Module-load-time constants (NETWORK, the ALLOW_* flags) are read from env at import,
// so configure the env BEFORE importing server.ts. SIDECAR_NO_LISTEN keeps it from
// binding a port. A validly-formatted dummy key lets DelphiClient construct (no network).
process.env.SIDECAR_NO_LISTEN = "1";
process.env.DELPHI_SIGNER_TYPE = "private_key";
process.env.WALLET_PRIVATE_KEY = "0x" + "ab".repeat(32);
process.env.DELPHI_API_ACCESS_KEY = "test";
process.env.DELPHI_NETWORK = "mainnet";
process.env.ALLOW_TRADES = "1";
delete process.env.ALLOW_MAINNET; // the case under test: trades on, mainnet NOT armed

const { app } = await import("./server.js");

const tradePayload = { marketAddress: "0x0", outcomeIdx: 0, shares: 1, slippagePct: 1 };

test("server wires NETWORK+ALLOW_MAINNET: mainnet /trade/buy is 403 fail-closed even with ALLOW_TRADES=1", async () => {
  const res = await app.inject({ method: "POST", url: "/trade/buy", payload: tradePayload });
  assert.equal(res.statusCode, 403);
  assert.equal(res.json().error.code, "mainnet_trades_disabled");
});

test("server wires the gate onto /trade/sell too", async () => {
  const res = await app.inject({ method: "POST", url: "/trade/sell", payload: tradePayload });
  assert.equal(res.statusCode, 403);
  assert.equal(res.json().error.code, "mainnet_trades_disabled");
});

test("/redeem is gated like /trade (mainnet fail-closed)", async () => {
  const res = await app.inject({
    method: "POST",
    url: "/redeem",
    payload: { marketAddress: "0x0" },
  });
  assert.equal(res.statusCode, 403);
  assert.equal(res.json().error.code, "mainnet_trades_disabled");
});

test("/liquidate is gated like /trade (mainnet fail-closed)", async () => {
  const res = await app.inject({
    method: "POST",
    url: "/liquidate",
    payload: { marketAddress: "0x0", outcomeIndices: [0, 1] },
  });
  assert.equal(res.statusCode, 403);
  assert.equal(res.json().error.code, "mainnet_trades_disabled");
});

test("/subgraph/trades rejects a missing/invalid market (no chain call)", async () => {
  const missing = await app.inject({ method: "GET", url: "/subgraph/trades" });
  assert.equal(missing.statusCode, 400);
  assert.equal(missing.json().error.code, "bad_request");

  const bad = await app.inject({ method: "GET", url: "/subgraph/trades?market=nope" });
  assert.equal(bad.statusCode, 400);
});

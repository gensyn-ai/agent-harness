import { test } from "node:test";
import assert from "node:assert/strict";
import { applyEnvAliases } from "./env.js";

const creds = (): NodeJS.ProcessEnv => ({
  TESTNET_API_KEY: "tkey",
  TESTNET_WALLET_PRIVATE_KEY: "0xtest",
  MAINNET_API_KEY: "mkey",
  MAINNET_WALLET_PRIVATE_KEY: "0xmain",
});

test("testnet: fills the SDK names from TESTNET_* creds", () => {
  const env: NodeJS.ProcessEnv = { ...creds(), DELPHI_NETWORK: "testnet" };
  applyEnvAliases(env);
  assert.equal(env.DELPHI_API_ACCESS_KEY, "tkey");
  assert.equal(env.WALLET_PRIVATE_KEY, "0xtest");
});

test("mainnet: fills the SDK names from MAINNET_* creds (never the testnet key)", () => {
  const env: NodeJS.ProcessEnv = { ...creds(), DELPHI_NETWORK: "mainnet" };
  applyEnvAliases(env);
  assert.equal(env.DELPHI_API_ACCESS_KEY, "mkey");
  assert.equal(env.WALLET_PRIVATE_KEY, "0xmain");
});

test("defaults to testnet when DELPHI_NETWORK is unset", () => {
  const env: NodeJS.ProcessEnv = { ...creds() };
  applyEnvAliases(env);
  assert.equal(env.DELPHI_API_ACCESS_KEY, "tkey");
  assert.equal(env.WALLET_PRIVATE_KEY, "0xtest");
});

test("does not clobber already-set SDK names (the dashboard-spawned path)", () => {
  const env: NodeJS.ProcessEnv = {
    ...creds(),
    DELPHI_NETWORK: "mainnet",
    DELPHI_API_ACCESS_KEY: "injected-key",
    WALLET_PRIVATE_KEY: "0xinjected",
  };
  applyEnvAliases(env);
  assert.equal(env.DELPHI_API_ACCESS_KEY, "injected-key");
  assert.equal(env.WALLET_PRIVATE_KEY, "0xinjected");
});

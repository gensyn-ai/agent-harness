/**
 * DelphiClient setup from env.
 *
 * The SDK reads all of its configuration directly from process.env
 * (WALLET_PRIVATE_KEY, DELPHI_SIGNER_TYPE, DELPHI_API_ACCESS_KEY, DELPHI_NETWORK,
 * plus network-default RPC / gateway / token addresses).
 *
 * SDK ≥ 2.0 routes each market to its owning gateway (legacy vs automated
 * settlement). Do NOT set DELPHI_GATEWAY_CONTRACT unless you intentionally want
 * to pin every call to one gateway (that disables routing and breaks the other).
 */
import { DelphiClient } from "@gensyn-ai/gensyn-delphi-sdk";
import { applyEnvAliases } from "./env.js";

// Map the active network's TESTNET_*/MAINNET_* creds onto the SDK's fixed env names
// (DELPHI_API_ACCESS_KEY / WALLET_PRIVATE_KEY) before the client reads process.env.
applyEnvAliases();

export const client = new DelphiClient();

// Normalize to lowercase: the trade gate compares `=== "mainnet"`, so an un-normalized
// "Mainnet"/"MAINNET" in .env would bypass the real-money ALLOW_MAINNET check.
export const NETWORK = (process.env.DELPHI_NETWORK ?? "testnet").toLowerCase();

let tokenDecimalsCache: number | null = null;
let walletAddressCache: `0x${string}` | null = null;

/** Collateral-token (USDC) decimals, read once from the chain and cached. */
export async function getTokenDecimals(): Promise<number> {
  if (tokenDecimalsCache === null) {
    const { decimals } = await client.getErc20BalanceWithDecimals();
    tokenDecimalsCache = decimals;
  }
  return tokenDecimalsCache;
}

/** Address of the configured signer wallet, cached after first lookup. */
export async function getWalletAddress(): Promise<`0x${string}`> {
  if (walletAddressCache === null) {
    const signer = await client.getSigner();
    walletAddressCache = signer.address;
  }
  return walletAddressCache;
}

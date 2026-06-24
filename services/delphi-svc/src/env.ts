/**
 * Credential env aliasing.
 *
 * The harness's user-facing `.env` names credentials per network: TESTNET_API_KEY /
 * MAINNET_API_KEY and TESTNET_WALLET_PRIVATE_KEY / MAINNET_WALLET_PRIVATE_KEY. The Delphi
 * SDK, however, reads the fixed names DELPHI_API_ACCESS_KEY and WALLET_PRIVATE_KEY straight
 * from process.env when DelphiClient is constructed. This maps the active network's creds
 * onto the SDK's names.
 *
 * `??=` only fills a name that is unset, so:
 *  - manual start (`npm run start:local`, .env loaded via --env-file): the SDK names are
 *    absent, so they get filled from the active network's prefixed names here;
 *  - dashboard-spawned start: `harness/api/sidecar.py` already injected the resolved SDK
 *    names into the child env, so this is a no-op and sidecar.py stays the authoritative
 *    (fail-closed) resolver.
 */
export function applyEnvAliases(env: NodeJS.ProcessEnv = process.env): void {
  const prefix = (env.DELPHI_NETWORK ?? "testnet").toLowerCase() === "mainnet" ? "MAINNET" : "TESTNET";
  env.DELPHI_API_ACCESS_KEY ??= env[`${prefix}_API_KEY`];
  env.WALLET_PRIVATE_KEY ??= env[`${prefix}_WALLET_PRIVATE_KEY`];
}

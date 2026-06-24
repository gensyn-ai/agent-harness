/**
 * Pure write-route gate: decide whether an on-chain trade is permitted, given the
 * network and the two opt-in flags. Kept side-effect-free so it can be unit-tested
 * without booting the Fastify server / constructing a DelphiClient.
 *
 * Layered, fail-closed:
 *   - trades are off unless ALLOW_TRADES=1.
 *   - mainnet trades (REAL money) are additionally off unless ALLOW_MAINNET=1.
 */
export interface GateError {
  code: string;
  message: string;
}

export function tradeGateError(
  network: string,
  tradesAllowed: boolean,
  mainnetAllowed: boolean,
): GateError | null {
  if (!tradesAllowed) {
    return {
      code: "trades_disabled",
      message: "On-chain trades are disabled. Start the sidecar with ALLOW_TRADES=1.",
    };
  }
  if (network === "mainnet" && !mainnetAllowed) {
    return {
      code: "mainnet_trades_disabled",
      message:
        "Mainnet (REAL MONEY) trades are disabled. Start the sidecar with ALLOW_MAINNET=1 " +
        "(in addition to ALLOW_TRADES=1) to permit them.",
    };
  }
  return null;
}

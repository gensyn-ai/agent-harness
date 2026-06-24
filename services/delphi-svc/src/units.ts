/**
 * Unit converters for the Delphi boundary.
 *
 * The chain speaks bigints; Python needs human numbers. This module is the
 * single place that converts between them. 
 * Shares are fixed at 18 decimals. The collateral token (USDC) decimal count is
 * read from the chain at runtime (see delphi.ts `getTokenDecimals`).
 */

export const SHARES_DECIMALS = 18;

/**
 * Convert a human number to a bigint with `decimals` precision, without the
 * `n * 10**decimals` float-overflow trap. Uses fixed-point string formatting.
 */
export function humanToBigint(value: number, decimals: number): bigint {
  if (!Number.isFinite(value)) {
    throw new Error(`non-finite amount: ${value}`);
  }
  const negative = value < 0;
  const fixed = Math.abs(value).toFixed(decimals); // "123.456000..."
  const [intPart, fracPart = ""] = fixed.split(".");
  const digits = (intPart + fracPart.padEnd(decimals, "0").slice(0, decimals)).replace(
    /^0+(?=\d)/,
    "",
  );
  const result = BigInt(digits === "" ? "0" : digits);
  return negative ? -result : result;
}

/** Human number -> raw bigint for share amounts (18 decimals). */
export const sharesToBigint = (n: number): bigint => humanToBigint(n, SHARES_DECIMALS);

/** Human number -> raw bigint for token amounts (USDC; decimals from chain). */
export const usdcToBigint = (n: number, decimals: number): bigint => humanToBigint(n, decimals);

/**
 * Raw bigint -> human number (for display/convenience only). May lose precision
 * for very large values; the decimal string is the source of truth.
 */
export function bigintToHuman(raw: bigint, decimals: number): number {
  return Number(raw) / 10 ** decimals;
}

/** Raw share bigint -> human number. */
export const toShares = (raw: bigint | string): number =>
  bigintToHuman(BigInt(raw), SHARES_DECIMALS);

/** Raw token bigint -> human number (decimals from chain). */
export const toUsdc = (raw: bigint | string, decimals: number): number =>
  bigintToHuman(BigInt(raw), decimals);

/** ETH (wei, 18 decimals) raw -> human number. */
export const toEth = (raw: bigint | string): number => bigintToHuman(BigInt(raw), 18);

/**
 * Apply slippage to a quoted token amount, staying in bigint to avoid rounding
 * drift. `slippagePct` is a percentage (e.g. 2.0 == 2%). Basis-point precision.
 */
export function applySlippageUp(tokens: bigint, slippagePct: number): bigint {
  const bps = BigInt(Math.round(slippagePct * 100)); // 2.0% -> 200 bps
  return (tokens * (10_000n + bps)) / 10_000n;
}

export function applySlippageDown(tokens: bigint, slippagePct: number): bigint {
  const bps = BigInt(Math.round(slippagePct * 100));
  return (tokens * (10_000n - bps)) / 10_000n;
}

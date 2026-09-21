/**
 * delphi-svc — thin long-running HTTP sidecar wrapping DelphiClient.
 *
 * The ONLY component that touches the chain. In: human numbers. Out: raw amounts
 * as decimal strings + human amounts as numbers. Secrets never cross the wire —
 * the sidecar reads its own env (API key, signer); Python passes only trade
 * parameters.
 *
 * Read routes:  /health /markets /markets/:id /markets/:id/prices
 *               /positions /balances /quote/buy /quote/sell /subgraph/trades
 * Write routes: /trade/buy /trade/sell /redeem /liquidate  (guarded by ALLOW_TRADES)
 */
import Fastify from "fastify";
import type { MarketStatus, Position } from "@gensyn-ai/gensyn-delphi-sdk";
import {
  client,
  NETWORK,
  getTokenDecimals,
  getWalletAddress,
} from "./delphi.js";
import {
  sharesToBigint,
  toShares,
  toUsdc,
  toEth,
  applySlippageUp,
  applySlippageDown,
} from "./units.js";
import { tradeGateError } from "./tradegate.js";
import { isRateLimited, upstream } from "./throttle.js";
import { walletWrites } from "./writequeue.js";

const PORT = Number(process.env.SERVICE_PORT ?? 8787);
const HOST = "127.0.0.1";
const TRADES_GLOBALLY_ALLOWED = process.env.ALLOW_TRADES === "1";
// Real-money trades are fail-closed: even with ALLOW_TRADES=1, a mainnet /trade is
// rejected unless ALLOW_MAINNET=1 is also set. A separate, deliberate opt-in.
const MAINNET_TRADES_ALLOWED = process.env.ALLOW_MAINNET === "1";

const MARKET_STATUSES = new Set<string>([
  "open",
  "awaiting_settlement",
  "settled",
  "expired",
  "failed",
]);

function parseMarketStatus(raw: string | undefined): MarketStatus | undefined {
  if (raw === undefined || raw === "") return undefined;
  if (!MARKET_STATUSES.has(raw)) {
    const err = new Error(`invalid market status: ${raw}`) as Error & { statusCode?: number };
    err.statusCode = 400;
    throw err;
  }
  return raw as MarketStatus;
}

const app = Fastify({ logger: { level: process.env.LOG_LEVEL ?? "info" } });

// Error mapping: SDK / contract errors -> { error: { code, message } } + status.
const KNOWN_CODES = [
  "TokensInExceedsMax",
  "TokensOutBelowMin",
  "MarketNotOpen",
  "SharesInExceedSupply",
  "InsufficientBalance",
  "InsufficientAllowance",
];

function classifyError(err: unknown): { status: number; code: string; message: string } {
  const message = err instanceof Error ? err.message : String(err);
  if (isRateLimited(err)) {
    return { status: 429, code: "rate_limited", message };
  }
  for (const code of KNOWN_CODES) {
    if (message.includes(code)) {
      return { status: 400, code, message };
    }
  }
  if (/env|environment variable|private key|signer|API key|apiKey/i.test(message)) {
    return { status: 500, code: "config_error", message };
  }
  return { status: 502, code: "sdk_error", message };
}

function sendError(reply: import("fastify").FastifyReply, err: unknown) {
  const { status, code, message } = classifyError(err);
  app.log.error({ err }, `request failed: ${code}`);
  return reply.code(status).send({ error: { code, message } });
}

// Read routes

app.get("/health", async (_req, reply) => {
  try {
    const walletAddress = await getWalletAddress();
    const ethRaw = await client.getEthBalance();
    const { balance, decimals } = await client.getErc20BalanceWithDecimals();
    return reply.send({
      ok: true,
      network: NETWORK,
      walletAddress,
      eth: toEth(ethRaw),
      ethRaw: ethRaw.toString(),
      token: toUsdc(balance, decimals),
      tokenRaw: balance.toString(),
      tokenDecimals: decimals,
    });
  } catch (err) {
    return sendError(reply, err);
  }
});

interface MarketsQuery {
  status?: string;
  category?: string;
  verifiable?: string;
  limit?: string;
  skip?: string;
  orderBy?: string;
  prices?: string;
}

app.get<{ Querystring: MarketsQuery }>("/markets", async (req, reply) => {
  try {
    const q = req.query;
    const { markets } = await upstream.run(() =>
      client.listMarkets({
        status: parseMarketStatus(q.status),
        category: q.category,
        verifiable: q.verifiable === undefined ? undefined : q.verifiable === "true",
        limit: q.limit === undefined ? undefined : Number(q.limit),
        skip: q.skip === undefined ? undefined : Number(q.skip),
        orderBy: q.orderBy,
        pricesAndImpliedProbabilities: q.prices === "1" || q.prices === "true",
      }),
    );
    return reply.send({ markets: markets ?? [] });
  } catch (err) {
    return sendError(reply, err);
  }
});

app.get<{ Params: { id: string }; Querystring: { prices?: string } }>(
  "/markets/:id",
  async (req, reply) => {
    try {
      const withPrices = req.query.prices === "1" || req.query.prices === "true";
      const cached = upstream.getCachedMarket<unknown>(req.params.id, withPrices);
      if (cached !== undefined) {
        return reply.send(cached);
      }
      const market = await upstream.run(() =>
        client.getMarket({
          id: req.params.id,
          pricesAndImpliedProbabilities: withPrices,
        }),
      );
      upstream.setCachedMarket(req.params.id, withPrices, market);
      return reply.send(market);
    } catch (err) {
      return sendError(reply, err);
    }
  },
);

app.get<{ Params: { id: string }; Querystring: { outcomes?: string } }>(
  "/markets/:id/prices",
  async (req, reply) => {
    try {
      const cached = upstream.getCachedMarket<{
        id?: string;
        spotPrices?: number[];
        spotImpliedProbabilities?: number[];
        metadata?: { outcomes?: string[] };
      }>(req.params.id, true);
      const market =
        cached ??
        (await upstream.run(() =>
          client.getMarket({
            id: req.params.id,
            pricesAndImpliedProbabilities: true,
          }),
        ));
      if (!cached) {
        upstream.setCachedMarket(req.params.id, true, market);
      }
      return reply.send({
        marketAddress: market.id,
        spotPrices: market.spotPrices ?? [],
        spotImpliedProbabilities: market.spotImpliedProbabilities ?? [],
        outcomes: market.metadata?.outcomes ?? [],
      });
    } catch (err) {
      return sendError(reply, err);
    }
  },
);

/**
 * Delphi `listPositions` defaults to limit=50 and hard-caps at 100 per page.
 * Zero-share (fully exited) rows still consume slots, so a single page misses
 * live holdings that sort later (e.g. by market address). Page through skip
 * until a short page; prefer active lots only so zero-share history doesn't
 * crowd out the first pages.
 */
const POSITIONS_PAGE_SIZE = 100;

async function listAllPositions(wallet: string): Promise<Position[]> {
  const all: Position[] = [];
  for (let skip = 0; ; skip += POSITIONS_PAGE_SIZE) {
    const { positions } = await client.listPositions({
      wallet,
      skip,
      limit: POSITIONS_PAGE_SIZE,
      redeemedOrLiquidated: false,
    });
    const page = positions ?? [];
    all.push(...page);
    if (page.length < POSITIONS_PAGE_SIZE) break;
  }
  return all;
}

app.get<{ Querystring: { wallet?: string } }>("/positions", async (req, reply) => {
  try {
    const wallet = req.query.wallet ?? (await getWalletAddress());
    const positions = await listAllPositions(wallet);
    // Defense in depth: API may still return zero-share rows even with the filter.
    const nonZero = positions.filter((p) => BigInt(p.shares ?? "0") > 0n);
    return reply.send({
      wallet,
      positions: nonZero.map((p) => ({
        marketAddress: p.marketProxy,
        outcomeIdx: Number(p.outcomeIdx),
        shares: toShares(p.shares),
        sharesRaw: p.shares,
        redeemedOrLiquidated: p.redeemedOrLiquidated,
        marketStatus: p.marketStatus,
      })),
    });
  } catch (err) {
    return sendError(reply, err);
  }
});

app.get("/balances", async (_req, reply) => {
  try {
    const walletAddress = await getWalletAddress();
    const ethRaw = await client.getEthBalance();
    const { balance, decimals } = await client.getErc20BalanceWithDecimals();
    return reply.send({
      walletAddress,
      eth: toEth(ethRaw),
      ethRaw: ethRaw.toString(),
      token: toUsdc(balance, decimals),
      tokenRaw: balance.toString(),
      tokenDecimals: decimals,
    });
  } catch (err) {
    return sendError(reply, err);
  }
});

interface QuoteBody {
  marketAddress: `0x${string}`;
  outcomeIdx: number;
  shares: number;
}

app.post<{ Body: QuoteBody }>("/quote/buy", async (req, reply) => {
  try {
    const { marketAddress, outcomeIdx, shares } = req.body;
    const sharesOut = sharesToBigint(shares);
    const { tokensIn } = await client.quoteBuy({ marketAddress, outcomeIdx, sharesOut });
    const decimals = await getTokenDecimals();
    return reply.send({
      marketAddress,
      outcomeIdx,
      shares,
      sharesRaw: sharesOut.toString(),
      tokensIn: toUsdc(tokensIn, decimals),
      tokensInRaw: tokensIn.toString(),
      tokenDecimals: decimals,
    });
  } catch (err) {
    return sendError(reply, err);
  }
});

app.post<{ Body: QuoteBody }>("/quote/sell", async (req, reply) => {
  try {
    const { marketAddress, outcomeIdx, shares } = req.body;
    const sharesIn = sharesToBigint(shares);
    const { tokensOut } = await client.quoteSell({ marketAddress, outcomeIdx, sharesIn });
    const decimals = await getTokenDecimals();
    return reply.send({
      marketAddress,
      outcomeIdx,
      shares,
      sharesRaw: sharesIn.toString(),
      tokensOut: toUsdc(tokensOut, decimals),
      tokensOutRaw: tokensOut.toString(),
      tokenDecimals: decimals,
    });
  } catch (err) {
    return sendError(reply, err);
  }
});

// Write routes — guarded. Refuse unless ALLOW_TRADES=1. A single process-level
// switch is the only real-money authorization: no per-request override (a URL
// query param would leak into access logs and be trivially/accidentally added).

interface TradeBody {
  marketAddress: `0x${string}`;
  outcomeIdx: number;
  shares: number;
  slippagePct: number;
}

/** Shared write-route guard: 403 unless trades are globally allowed AND, on mainnet,
 *  mainnet trades are explicitly allowed. Returns true if the request was rejected. */
function tradeBlocked(reply: import("fastify").FastifyReply): boolean {
  const err = tradeGateError(NETWORK, TRADES_GLOBALLY_ALLOWED, MAINNET_TRADES_ALLOWED);
  if (err) {
    reply.code(403).send({ error: err });
    return true;
  }
  return false;
}

app.post<{ Body: TradeBody }>(
  "/trade/buy",
  async (req, reply) => {
    if (tradeBlocked(reply)) return reply;
    return walletWrites.run(async () => {
      try {
        const { marketAddress, outcomeIdx, shares, slippagePct } = req.body;
        const sharesOut = sharesToBigint(shares);
        const { tokensIn } = await client.quoteBuy({ marketAddress, outcomeIdx, sharesOut });
        const maxTokensIn = applySlippageUp(tokensIn, slippagePct);
        const approval = await client.ensureTokenApproval({
          marketAddress,
          minimumAmount: maxTokensIn,
        });
        const { transactionHash } = await client.buyShares({
          marketAddress,
          outcomeIdx,
          sharesOut,
          maxTokensIn,
        });
        const decimals = await getTokenDecimals();
        return reply.send({
          transactionHash,
          marketAddress,
          outcomeIdx,
          side: "buy",
          shares,
          sharesRaw: sharesOut.toString(),
          quotedTokensIn: toUsdc(tokensIn, decimals),
          quotedTokensInRaw: tokensIn.toString(),
          maxTokensInRaw: maxTokensIn.toString(),
          slippagePct,
          tokenDecimals: decimals,
          approval: {
            approvalNeeded: approval.approvalNeeded,
            transactionHash: approval.transactionHash ?? null,
          },
        });
      } catch (err) {
        return sendError(reply, err);
      }
    });
  },
);

app.post<{ Body: TradeBody }>(
  "/trade/sell",
  async (req, reply) => {
    if (tradeBlocked(reply)) return reply;
    return walletWrites.run(async () => {
      try {
        const { marketAddress, outcomeIdx, shares, slippagePct } = req.body;
        const sharesIn = sharesToBigint(shares);
        const { tokensOut } = await client.quoteSell({ marketAddress, outcomeIdx, sharesIn });
        const minTokensOut = applySlippageDown(tokensOut, slippagePct);
        const { transactionHash } = await client.sellShares({
          marketAddress,
          outcomeIdx,
          sharesIn,
          minTokensOut,
        });
        const decimals = await getTokenDecimals();
        return reply.send({
          transactionHash,
          marketAddress,
          outcomeIdx,
          side: "sell",
          shares,
          sharesRaw: sharesIn.toString(),
          quotedTokensOut: toUsdc(tokensOut, decimals),
          quotedTokensOutRaw: tokensOut.toString(),
          minTokensOutRaw: minTokensOut.toString(),
          slippagePct,
          tokenDecimals: decimals,
        });
      } catch (err) {
        return sendError(reply, err);
      }
    });
  },
);

// Redeem winning shares of a RESOLVED market for collateral. State-changing +
// gas (and real money on mainnet), so it goes through the same fail-closed gate
// as /trade. Human in (just the market); raw + human amounts out.
interface RedeemBody {
  marketAddress: `0x${string}`;
}

app.post<{ Body: RedeemBody }>("/redeem", async (req, reply) => {
  if (tradeBlocked(reply)) return reply;
  return walletWrites.run(async () => {
    try {
      const { marketAddress } = req.body;
      const { transactionHash, sharesIn, tokensOut } = await client.redeemMarket({ marketAddress });
      const decimals = await getTokenDecimals();
      return reply.send({
        transactionHash,
        marketAddress,
        sharesIn: toShares(sharesIn),
        sharesInRaw: sharesIn.toString(),
        tokensOut: toUsdc(tokensOut, decimals),
        tokensOutRaw: tokensOut.toString(),
        tokenDecimals: decimals,
      });
    } catch (err) {
      return sendError(reply, err);
    }
  });
});

// Liquidate positions on an EXPIRED market across one or more outcome indices,
// reclaiming collateral. Same gate as /trade; per-outcome shares burned + total
// collateral out, raw and human.
interface LiquidateBody {
  marketAddress: `0x${string}`;
  outcomeIndices: number[];
}

app.post<{ Body: LiquidateBody }>("/liquidate", async (req, reply) => {
  if (tradeBlocked(reply)) return reply;
  return walletWrites.run(async () => {
    try {
      const { marketAddress, outcomeIndices } = req.body;
      const { transactionHash, sharesIn, totalTokensOut } = await client.liquidate({
        marketAddress,
        outcomeIndices,
      });
      const decimals = await getTokenDecimals();
      return reply.send({
        transactionHash,
        marketAddress,
        outcomeIndices,
        sharesIn: sharesIn.map((s) => toShares(s)),
        sharesInRaw: sharesIn.map((s) => s.toString()),
        totalTokensOut: toUsdc(totalTokensOut, decimals),
        totalTokensOutRaw: totalTokensOut.toString(),
        tokenDecimals: decimals,
      });
    } catch (err) {
      return sendError(reply, err);
    }
  });
});

// Subgraph (read-only historical activity) — no wallet, no gas, no secrets, so
// it's ungated. Buys + sells for a market are merged into one time-sorted feed
// with raw + human amounts. Subgraph URL is a network default in the SDK.
interface SubgraphTradesQuery {
  market?: string;
  first?: string;
  skip?: string;
}

const ADDRESS_RE = /^0x[0-9a-fA-F]{40}$/;

app.get<{ Querystring: SubgraphTradesQuery }>("/subgraph/trades", async (req, reply) => {
  const market = req.query.market;
  if (!market || !ADDRESS_RE.test(market)) {
    return reply.code(400).send({
      error: { code: "bad_request", message: "query param `market` must be a 0x-address" },
    });
  }
  const first = Math.min(Math.max(Number(req.query.first ?? 50), 1), 200);
  const skip = Math.max(Number(req.query.skip ?? 0), 0);
  try {
    const { buys, sells } = await client.getSubgraph().getMarketTrades(market, { first, skip });
    const decimals = await getTokenDecimals();
    const ts = (v: string | null) => Number(v ?? "0");
    const trades = [
      ...buys.map((b) => ({
        side: "buy" as const,
        txHash: b.transactionHash_,
        blockNumber: ts(b.block_number),
        timestamp: ts(b.timestamp_),
        trader: b.buyer,
        outcomeIdx: b.outcomeIdx === null ? null : Number(b.outcomeIdx),
        shares: toShares(b.sharesOut ?? "0"),
        sharesRaw: b.sharesOut ?? "0",
        tokens: toUsdc(b.tokensIn ?? "0", decimals),
        tokensRaw: b.tokensIn ?? "0",
      })),
      ...sells.map((s) => ({
        side: "sell" as const,
        txHash: s.transactionHash_,
        blockNumber: ts(s.block_number),
        timestamp: ts(s.timestamp_),
        trader: s.seller,
        outcomeIdx: s.outcomeIdx === null ? null : Number(s.outcomeIdx),
        shares: toShares(s.sharesIn ?? "0"),
        sharesRaw: s.sharesIn ?? "0",
        tokens: toUsdc(s.tokensOut ?? "0", decimals),
        tokensRaw: s.tokensOut ?? "0",
      })),
    ].sort((a, b) => b.timestamp - a.timestamp);
    return reply.send({ marketAddress: market, first, skip, trades, tokenDecimals: decimals });
  } catch (err) {
    return sendError(reply, err);
  }
});

const start = async () => {
  try {
    await app.listen({ port: PORT, host: HOST });
    const tradesState =
      NETWORK === "mainnet"
        ? TRADES_GLOBALLY_ALLOWED && MAINNET_TRADES_ALLOWED
          ? "ALLOWED (REAL MONEY)"
          : "blocked"
        : TRADES_GLOBALLY_ALLOWED
          ? "ALLOWED"
          : "blocked";
    app.log.info(
      `delphi-svc listening on http://${HOST}:${PORT} (network=${NETWORK}, trades=${tradesState})`,
    );
    if (NETWORK === "mainnet") {
      app.log.warn("*** MAINNET — trades use REAL MONEY ***");
    }
  } catch (err) {
    app.log.error(err);
    process.exit(1);
  }
};

// Export the configured app so tests can app.inject() routes without binding a port.
export { app };

// Don't bind a port when imported under test (server.test.ts sets SIDECAR_NO_LISTEN=1).
if (process.env.SIDECAR_NO_LISTEN !== "1") {
  start();
}

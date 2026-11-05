from datetime import datetime, timedelta, timezone

from harness.delphi.client import (
    Balances,
    Health,
    LiquidateResult,
    Market,
    Position,
    Prices,
    Quote,
    RedeemResult,
    SubgraphTrade,
    TradeResult,
)

"""In-process fake of `DelphiClientProtocol` for offline / deterministic tests.

Drives the full agent loop without a sidecar, a network, or any funds. Quotes
are computed from fixed spot prices so paper fills are reproducible.
"""


_TOKEN_DECIMALS = 6


def _default_markets() -> list[Market]:
    return [
        Market(
            id="0x1111111111111111111111111111111111111111",
            status="open",
            category="crypto",
            question="Will ETH be above $4000 on 2026-12-31?",
            outcomes=["Yes", "No"],
            spot_prices=[0.40, 0.60],
            implied_probabilities=[0.40, 0.60],
            verifiable=True,
            market_url="https://testnet.delphi.fyi/markets/0x1111",
            prompt_context="ETH price prediction.",
            data_sources=["https://api.coingecko.com/api/v3/coins/ethereum"],
            resolves_at=(datetime.now(timezone.utc) + timedelta(days=365)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        ),
        Market(
            id="0x2222222222222222222222222222222222222222",
            status="open",
            category="politics",
            question="Will candidate X win the 2026 election?",
            outcomes=["Yes", "No"],
            spot_prices=[0.55, 0.45],
            implied_probabilities=[0.55, 0.45],
            verifiable=True,
            market_url="https://testnet.delphi.fyi/markets/0x2222",
            prompt_context=None,
        ),
    ]


class MockDelphiClient:
    """Deterministic, offline implementation of the boundary."""

    def __init__(
        self,
        markets: list[Market] | None = None,
        *,
        eth: float = 0.5,
        token: float = 100.0,
        wallet: str = "0x000000000000000000000000000000000000dEaD",
        sell_spread: float = 0.98,
        network: str = "testnet",
        price_impact: float = 0.0,
    ):
        self._markets = {m.id: m for m in (markets or _default_markets())}
        self._eth = eth
        self._token = token
        self._wallet = wallet
        self._sell_spread = sell_spread
        self._network = network
        self._price_impact = price_impact

    # reads
    def health(self) -> Health:
        return Health(
            ok=True,
            network=self._network,
            wallet_address=self._wallet,
            eth=self._eth,
            token=self._token,
            token_decimals=_TOKEN_DECIMALS,
        )

    def list_markets(
        self,
        *,
        status: str | None = "open",
        category: str | None = None,
        verifiable: bool | None = None,
        limit: int | None = None,
        skip: int | None = None,
        order_by: str | None = None,
        with_prices: bool = True,
    ) -> list[Market]:
        out = list(self._markets.values())
        if status is not None:
            out = [m for m in out if m.status == status]
        if category is not None:
            out = [m for m in out if m.category == category]
        if verifiable is not None:
            out = [m for m in out if m.verifiable == verifiable]
        if order_by == "created":
            out = sorted(out, key=lambda m: m.created_at or "", reverse=True)
        elif order_by == "settles_at":
            # Earliest close first (same clock the harness ranks by); missing last.
            from harness.settlement import market_closes_at

            def _close_key(m: Market) -> tuple:
                closes = market_closes_at(m)
                return (closes is None, closes.timestamp() if closes else 0.0)

            out = sorted(out, key=_close_key)
        # liquidity (default): keep insertion / dict order as a stable proxy
        start = skip or 0
        if start:
            out = out[start:]
        if limit is not None:
            out = out[:limit]
        return out

    def get_market(self, market_id: str, *, with_prices: bool = True) -> Market:
        return self._markets[market_id]

    def get_prices(self, market_id: str) -> Prices:
        m = self._markets[market_id]
        return Prices(
            market_address=market_id,
            spot_prices=m.spot_prices or [],
            implied_probabilities=m.implied_probabilities or [],
            outcomes=m.outcomes,
        )

    def positions(self, wallet: str | None = None) -> list[Position]:
        # The chain holds no positions for a fresh wallet; paper portfolio is
        # tracked in Python, not here.
        return []

    def balances(self) -> Balances:
        return Balances(
            wallet_address=self._wallet,
            eth=self._eth,
            eth_raw=str(int(self._eth * 10**18)),
            token=self._token,
            token_raw=str(int(self._token * 10**_TOKEN_DECIMALS)),
            token_decimals=_TOKEN_DECIMALS,
        )

    # quotes
    def _price(self, market_id: str, outcome_idx: int) -> float:
        prices = self._markets[market_id].spot_prices or []
        return prices[outcome_idx] if outcome_idx < len(prices) else 0.5

    def quote_buy(self, market_address: str, outcome_idx: int, shares: float) -> Quote:
        price = self._price(market_address, outcome_idx)
        # Convex when price_impact > 0: the marginal (spot) price holds for ~1 share
        # but the average price rises with order size.
        cost = shares * price * (1 + self._price_impact * shares)
        return Quote(
            market_address=market_address,
            outcome_idx=outcome_idx,
            side="buy",
            shares=shares,
            shares_raw=str(int(shares * 10**18)),
            tokens_usdc=cost,
            tokens_raw=str(int(cost * 10**_TOKEN_DECIMALS)),
            token_decimals=_TOKEN_DECIMALS,
        )

    def quote_sell(self, market_address: str, outcome_idx: int, shares: float) -> Quote:
        proceeds = shares * self._price(market_address, outcome_idx) * self._sell_spread
        return Quote(
            market_address=market_address,
            outcome_idx=outcome_idx,
            side="sell",
            shares=shares,
            shares_raw=str(int(shares * 10**18)),
            tokens_usdc=proceeds,
            tokens_raw=str(int(proceeds * 10**_TOKEN_DECIMALS)),
            token_decimals=_TOKEN_DECIMALS,
        )

    # trades (synthetic; for executor wiring tests only)
    def trade_buy(
        self, market_address: str, outcome_idx: int, shares: float, slippage_pct: float
    ) -> TradeResult:
        q = self.quote_buy(market_address, outcome_idx, shares)
        return TradeResult(
            transaction_hash="0xdead" + "0" * 60,
            market_address=market_address,
            outcome_idx=outcome_idx,
            side="buy",
            shares=shares,
            shares_raw=q.shares_raw,
            quoted_tokens_usdc=q.tokens_usdc,
            slippage_pct=slippage_pct,
            approval_tx_hash=None,
        )

    def trade_sell(
        self, market_address: str, outcome_idx: int, shares: float, slippage_pct: float
    ) -> TradeResult:
        q = self.quote_sell(market_address, outcome_idx, shares)
        return TradeResult(
            transaction_hash="0xdead" + "1" * 60,
            market_address=market_address,
            outcome_idx=outcome_idx,
            side="sell",
            shares=shares,
            shares_raw=q.shares_raw,
            quoted_tokens_usdc=q.tokens_usdc,
            slippage_pct=slippage_pct,
            approval_tx_hash=None,
        )

    # settlement (synthetic; for wiring tests only)
    def redeem(self, market_address: str) -> RedeemResult:
        # A winning share redeems for ~1 USDC of collateral (see reflection.py).
        price = self._price(market_address, 0)
        shares = 10.0
        payout = shares  # 1 USDC per winning share
        return RedeemResult(
            transaction_hash="0xdead" + "2" * 60,
            market_address=market_address,
            shares_in=shares,
            shares_in_raw=str(int(shares * 10**18)),
            tokens_out_usdc=payout,
            tokens_out_raw=str(int(payout * 10**_TOKEN_DECIMALS)),
            token_decimals=_TOKEN_DECIMALS,
        )

    def liquidate(self, market_address: str, outcome_indices: list[int]) -> LiquidateResult:
        shares = [10.0 for _ in outcome_indices]
        total = sum(s * self._price(market_address, i) for s, i in zip(shares, outcome_indices))
        return LiquidateResult(
            transaction_hash="0xdead" + "3" * 60,
            market_address=market_address,
            outcome_indices=list(outcome_indices),
            shares_in=shares,
            shares_in_raw=[str(int(s * 10**18)) for s in shares],
            total_tokens_out_usdc=total,
            total_tokens_out_raw=str(int(total * 10**_TOKEN_DECIMALS)),
            token_decimals=_TOKEN_DECIMALS,
        )

    def subgraph_trades(
        self, market_address: str, *, first: int = 50, skip: int = 0
    ) -> list[SubgraphTrade]:
        # Two deterministic synthetic trades (newest first), for wiring tests.
        return [
            SubgraphTrade(
                side="buy",
                txHash="0xfeed" + "0" * 60,
                blockNumber=1001,
                timestamp=1_700_000_100,
                trader="0x" + "a" * 40,
                outcomeIdx=0,
                shares=10.0,
                sharesRaw=str(10 * 10**18),
                tokens=4.0,
                tokensRaw=str(4 * 10**_TOKEN_DECIMALS),
            ),
            SubgraphTrade(
                side="sell",
                txHash="0xfeed" + "1" * 60,
                blockNumber=1000,
                timestamp=1_700_000_000,
                trader="0x" + "b" * 40,
                outcomeIdx=1,
                shares=5.0,
                sharesRaw=str(5 * 10**18),
                tokens=2.0,
                tokensRaw=str(2 * 10**_TOKEN_DECIMALS),
            ),
        ][skip : skip + first]

    def close(self) -> None:
        pass

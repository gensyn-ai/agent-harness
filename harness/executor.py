from dataclasses import dataclass, field
from typing import Any, Optional

from harness.delphi.client import (
    REQUOTE_CODES,
    DelphiClientProtocol,
    DelphiError,
    Market,
)

"""
Executors for both paper (simulated) and live (real on-chain) trading. The live
executor is network-agnostic — it places a real trade on whatever chain the sidecar
is on (testnet or mainnet); `network` in the config picks the chain.
"""

@dataclass
class Fill:
    ok: bool
    shares: float = 0.0
    fill_usdc: float = 0.0
    quoted_usdc: float = 0.0
    simulated: bool = True
    tx_hash: Optional[str] = None
    approval_tx_hash: Optional[str] = None
    error: Optional[str] = None


def spot_price(market: Market, outcome_idx: int) -> Optional[float]:
    prices = market.spot_prices or []
    if outcome_idx < 0 or outcome_idx >= len(prices):
        return None
    return prices[outcome_idx]


def _size_shares_to_budget(
    client: DelphiClientProtocol,
    market: Market,
    outcome_idx: int,
    budget_usdc: float,
    price: float,
    *,
    max_iters: int = 6,
) -> tuple[float, float]:
    """Size `shares` so the AMM *quote* stays within `budget_usdc`.
    """
    shares = budget_usdc / price
    q = client.quote_buy(market.id, outcome_idx, shares)
    cost = q.tokens_usdc
    for _ in range(max_iters):
        if cost <= budget_usdc or cost <= 0 or shares <= 0:
            break
        shares *= (budget_usdc / cost) * 0.999
        q = client.quote_buy(market.id, outcome_idx, shares)
        cost = q.tokens_usdc
    return shares, cost


# Virtual portfolio (paper mode)
@dataclass
class VirtualPortfolio:
    starting_cash: float
    cash: float = field(init=False)  # seeded from starting_cash, then decremented by fills
    # (market_address, outcome_idx) -> {"shares": float, "cost": float}
    positions: dict[tuple[str, int], dict[str, float]] = field(default_factory=dict)
    invested: dict[str, float] = field(default_factory=dict)  # market -> cost basis

    def __post_init__(self) -> None:
        self.cash = self.starting_cash

    # Market addresses are normalized to lowercase for every key, because the SDK
    # returns EIP-55 checksummed (mixed-case) ids while store-derived seeds
    # (open_positions_from_trades) lowercase theirs — keying both the same way is what
    # lets a seeded position be found by a raw `market.id` lookup.
    def market_invested(self, market_address: str) -> float:
        return self.invested.get(market_address.lower(), 0.0)

    def apply_buy(self, market_address: str, outcome_idx: int, shares: float, cost: float) -> None:
        self.cash -= cost
        market_address = market_address.lower()
        key = (market_address, outcome_idx)
        pos = self.positions.setdefault(key, {"shares": 0.0, "cost": 0.0})
        pos["shares"] += shares
        pos["cost"] += cost
        self.invested[market_address] = self.invested.get(market_address, 0.0) + cost

    def position_shares(self, market_address: str, outcome_idx: int) -> float:
        return self.positions.get((market_address.lower(), outcome_idx), {}).get("shares", 0.0)

    def to_dict(self) -> dict[str, Any]:
        return {
            "starting_cash_usdc": round(self.starting_cash, 6),
            "cash_usdc": round(self.cash, 6),
            "positions": [
                {
                    "market_address": m,
                    "outcome_idx": o,
                    "shares": round(p["shares"], 8),
                    "cost_usdc": round(p["cost"], 6),
                }
                for (m, o), p in self.positions.items()
                if p["shares"] > 0
            ],
            "invested_per_market_usdc": {k: round(v, 6) for k, v in self.invested.items()},
        }


# Executors
class PaperExecutor:
    mode = "paper"

    def __init__(self, portfolio: VirtualPortfolio):
        self.portfolio = portfolio

    def buy(
        self,
        client: DelphiClientProtocol,
        market: Market,
        outcome_idx: int,
        size_usdc: float,
        slippage_pct: float,
    ) -> Fill:
        price = spot_price(market, outcome_idx)
        if not price or price <= 0:
            return Fill(False, error="no spot price for outcome; cannot size paper fill")

        # Cap the realized fill to the risk size and the virtual bankroll: size the
        # order so the (impact-aware) quote stays within whichever is smaller.
        budget = size_usdc
        if self.portfolio.cash > 0:
            budget = min(budget, self.portfolio.cash * 0.999)
        shares, cost = _size_shares_to_budget(client, market, outcome_idx, budget, price)
        if cost <= 0 or shares <= 0:
            return Fill(False, error="quote produced non-positive fill")

        self.portfolio.apply_buy(market.id, outcome_idx, shares, cost)
        return Fill(
            ok=True,
            shares=shares,
            fill_usdc=cost,
            quoted_usdc=cost,
            simulated=True,
            tx_hash=None,
        )


class LiveExecutor:
    mode = "live"

    def __init__(self, portfolio: Optional[VirtualPortfolio] = None):
        # A virtual portfolio is still handy for observation/position tracking,
        # but the source of truth for a live run is the chain.
        self.portfolio = portfolio

    def buy(
        self,
        client: DelphiClientProtocol,
        market: Market,
        outcome_idx: int,
        size_usdc: float,
        slippage_pct: float,
    ) -> Fill:
        price = spot_price(market, outcome_idx)
        if not price or price <= 0:
            return Fill(False, error="no spot price for outcome; cannot size trade")

        # Size against an impact-aware quote (read-only) so the on-chain spend stays
        # within the risk cap instead of `size_usdc / spot` shares costing far more.
        shares, _ = _size_shares_to_budget(client, market, outcome_idx, size_usdc, price)
        if shares <= 0:
            return Fill(False, error="quote produced non-positive size")

        try:
            tr = client.trade_buy(market.id, outcome_idx, shares, slippage_pct)
        except DelphiError as e:
            if e.code in REQUOTE_CODES:
                # price moved between quote and broadcast — retry once with a fresh quote.
                tr = client.trade_buy(market.id, outcome_idx, shares, slippage_pct)
            else:
                raise

        if self.portfolio is not None:
            self.portfolio.apply_buy(market.id, outcome_idx, shares, tr.quoted_tokens_usdc)
        return Fill(
            ok=True,
            shares=shares,
            fill_usdc=tr.quoted_tokens_usdc,
            quoted_usdc=tr.quoted_tokens_usdc,
            simulated=False,
            tx_hash=tr.transaction_hash,
            approval_tx_hash=tr.approval_tx_hash,
        )

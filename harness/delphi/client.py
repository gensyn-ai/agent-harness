import logging
import os
from typing import Any, Protocol

import httpx
from pydantic import BaseModel, ConfigDict, Field

"""
The Python boundary to the TS sidecar.

The rest of the harness reaches the chain ONLY through this module's
`DelphiClientProtocol`. 
"""

logger = logging.getLogger(__name__)


# Errors
class DelphiError(Exception):
    """A structured error returned by the sidecar (or a transport failure)."""

    def __init__(self, code: str, message: str, status: int | None = None):
        self.code = code
        self.message = message
        self.status = status
        super().__init__(f"[{code}] {message}")


# Re-quote triggers — the loop retries a fresh quote when it sees these.
REQUOTE_CODES = {"TokensInExceedsMax", "TokensOutBelowMin"}


# Boundary DTOs
class Health(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    ok: bool
    network: str
    wallet_address: str = Field(alias="walletAddress")
    eth: float
    token: float
    token_decimals: int = Field(alias="tokenDecimals")


class Balances(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    wallet_address: str = Field(alias="walletAddress")
    eth: float
    eth_raw: str = Field(alias="ethRaw")
    token: float
    token_raw: str = Field(alias="tokenRaw")
    token_decimals: int = Field(alias="tokenDecimals")


class Market(BaseModel):
    id: str  # on-chain market proxy address == market id
    status: str | None = None
    category: str | None = None
    question: str | None = None
    outcomes: list[str] = Field(default_factory=list)
    spot_prices: list[float] | None = None
    implied_probabilities: list[float] | None = None
    winning_outcome_idx: int | None = None
    resolves_at: str | None = None
    settles_at: str | None = None
    created_at: str | None = None
    verifiable: bool | None = None
    market_url: str | None = None
    prompt_context: str | None = None  # settlement rules written for the settlement judge
    data_sources: list[str] = Field(default_factory=list)  # URLs the judge settles from
    settled_at: str | None = None

    @classmethod
    def from_raw(cls, d: dict[str, Any]) -> "Market":
        meta = d.get("metadata") or {}
        model_meta = (meta.get("model") or {}) if isinstance(meta, dict) else {}
        woi = d.get("winningOutcomeIdx")
        question = None
        if isinstance(meta, dict):
            question = meta.get("question") or meta.get("title")
        return cls(
            id=d["id"],
            status=d.get("status"),
            category=d.get("category"),
            question=question,
            outcomes=list(meta.get("outcomes", [])) if isinstance(meta, dict) else [],
            spot_prices=d.get("spotPrices"),
            implied_probabilities=d.get("spotImpliedProbabilities"),
            winning_outcome_idx=int(woi) if woi not in (None, "") else None,
            resolves_at=d.get("resolvesAt"),
            settles_at=d.get("settlesAt"),
            created_at=d.get("createdAt"),
            verifiable=d.get("verifiable"),
            market_url=d.get("marketUrl"),
            prompt_context=model_meta.get("prompt_context"),
            data_sources=[str(s) for s in (d.get("dataSources") or []) if s],
            settled_at=d.get("settledAt"),
        )


class Prices(BaseModel):
    market_address: str
    spot_prices: list[float] = Field(default_factory=list)
    implied_probabilities: list[float] = Field(default_factory=list)
    outcomes: list[str] = Field(default_factory=list)


class Position(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    market_address: str = Field(alias="marketAddress")
    outcome_idx: int = Field(alias="outcomeIdx")
    shares: float
    shares_raw: str = Field(alias="sharesRaw")
    market_status: str | None = Field(default=None, alias="marketStatus")
    redeemed_or_liquidated: bool = Field(default=False, alias="redeemedOrLiquidated")


class Quote(BaseModel):
    market_address: str
    outcome_idx: int
    side: str  # "buy" | "sell"
    shares: float
    shares_raw: str
    # cost (buy) or proceeds (sell), in human USDC and raw token units
    tokens_usdc: float
    tokens_raw: str
    token_decimals: int


class TradeResult(BaseModel):
    transaction_hash: str
    market_address: str
    outcome_idx: int
    side: str
    shares: float
    shares_raw: str
    quoted_tokens_usdc: float
    slippage_pct: float
    approval_tx_hash: str | None = None


class RedeemResult(BaseModel):
    """Outcome of redeeming a resolved market's winning shares for collateral."""
    transaction_hash: str
    market_address: str
    shares_in: float          # winning shares burned (human)
    shares_in_raw: str
    tokens_out_usdc: float    # collateral received (human USDC)
    tokens_out_raw: str
    token_decimals: int


class LiquidateResult(BaseModel):
    """Outcome of liquidating an expired market across one or more outcomes."""
    transaction_hash: str
    market_address: str
    outcome_indices: list[int]
    shares_in: list[float]        # per-outcome shares burned (human)
    shares_in_raw: list[str]
    total_tokens_out_usdc: float  # total collateral received (human USDC)
    total_tokens_out_raw: str
    token_decimals: int


class SubgraphTrade(BaseModel):
    """One historical on-chain trade (buy or sell) for a market, from the subgraph."""
    model_config = ConfigDict(populate_by_name=True)
    side: str                                          # "buy" | "sell"
    tx_hash: str = Field(alias="txHash")
    block_number: int = Field(alias="blockNumber")
    timestamp: int                                     # unix seconds
    trader: str | None = None                          # buyer or seller
    outcome_idx: int | None = Field(default=None, alias="outcomeIdx")
    shares: float                                      # human
    shares_raw: str = Field(alias="sharesRaw")
    tokens_usdc: float = Field(alias="tokens")         # human USDC
    tokens_raw: str = Field(alias="tokensRaw")


# Protocol
class DelphiClientProtocol(Protocol):
    def health(self) -> Health: ...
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
    ) -> list[Market]: ...
    def get_market(self, market_id: str, *, with_prices: bool = True) -> Market: ...
    def get_prices(self, market_id: str) -> Prices: ...
    def positions(self, wallet: str | None = None) -> list[Position]: ...
    def balances(self) -> Balances: ...
    def quote_buy(self, market_address: str, outcome_idx: int, shares: float) -> Quote: ...
    def quote_sell(self, market_address: str, outcome_idx: int, shares: float) -> Quote: ...
    def trade_buy(
        self, market_address: str, outcome_idx: int, shares: float, slippage_pct: float
    ) -> TradeResult: ...
    def trade_sell(
        self, market_address: str, outcome_idx: int, shares: float, slippage_pct: float
    ) -> TradeResult: ...
    def redeem(self, market_address: str) -> RedeemResult: ...
    def liquidate(self, market_address: str, outcome_indices: list[int]) -> LiquidateResult: ...
    def subgraph_trades(
        self, market_address: str, *, first: int = 50, skip: int = 0
    ) -> list[SubgraphTrade]: ...
    def close(self) -> None: ...


# HTTP implementation
def default_base_url() -> str:
    port = os.environ.get("SERVICE_PORT", "8787")
    return f"http://127.0.0.1:{port}"


class _Page(list):
    """Parsed markets plus `raw_count`, the rows the API sent (skipped ones included),
    so callers paginate on what the API returned rather than what parsed."""

    raw_count = 0


class HttpDelphiClient:
    """httpx client to the long-running sidecar."""

    def __init__(self, base_url: str | None = None, timeout: float = 30.0):
        self.base_url = base_url or default_base_url()
        self._client = httpx.Client(base_url=self.base_url, timeout=timeout)

    # transport helpers
    def _handle(self, resp: httpx.Response) -> Any:
        if resp.is_success:
            # A 2xx whose body isn't valid JSON (truncated/empty/garbled) would
            # otherwise let a raw json.JSONDecodeError escape past _get/_post (which
            # only catch httpx.HTTPError) and crash the whole run with a cryptic
            # "Expecting value: line N column 1". Surface an attributable DelphiError
            # naming the route, mirroring the error-branch below.
            try:
                return resp.json()
            except ValueError as e:
                raise DelphiError(
                    "bad_response",
                    f"sidecar returned a non-JSON {resp.status_code} body for "
                    f"{resp.request.method} {resp.request.url.path}: {resp.text[:200]!r}",
                    resp.status_code,
                ) from e
        try:
            body = resp.json()
            err = body.get("error", {})
            raise DelphiError(
                err.get("code", "http_error"),
                err.get("message", resp.text),
                resp.status_code,
            )
        except ValueError:
            raise DelphiError("http_error", resp.text, resp.status_code)

    def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        try:
            return self._handle(self._client.get(path, params=params))
        except httpx.HTTPError as e:
            raise DelphiError("transport_error", str(e)) from e

    def _post(self, path: str, json: dict[str, Any]) -> Any:
        try:
            return self._handle(self._client.post(path, json=json))
        except httpx.HTTPError as e:
            raise DelphiError("transport_error", str(e)) from e

    # routes
    def health(self) -> Health:
        return Health.model_validate(self._get("/health"))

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
        params: dict[str, Any] = {}
        if status is not None:
            params["status"] = status
        if category is not None:
            params["category"] = category
        if verifiable is not None:
            params["verifiable"] = "true" if verifiable else "false"
        if limit is not None:
            params["limit"] = limit
        if skip is not None:
            params["skip"] = skip
        # SDK ListMarketsParams.orderBy: liquidity | created | settles_at.
        if order_by in ("liquidity", "created", "settles_at"):
            params["orderBy"] = order_by
        if with_prices:
            params["prices"] = "1"
        data = self._get("/markets", params)
        if not isinstance(data, dict):
            raise DelphiError("bad_response", f"/markets returned {type(data).__name__}, not an object")
        # The SDK types `markets` as nullable. A malformed row is skipped rather than
        # failing the whole page.
        out = _Page()
        rows = data.get("markets") or []
        out.raw_count = len(rows)
        for row in rows:
            try:
                out.append(Market.from_raw(row))
            except (KeyError, TypeError, ValueError, AttributeError) as e:
                logger.warning("skipping malformed /markets row: %s", e)
        return out

    def get_market(self, market_id: str, *, with_prices: bool = True) -> Market:
        params = {"prices": "1"} if with_prices else None
        return Market.from_raw(self._get(f"/markets/{market_id}", params))

    def get_prices(self, market_id: str) -> Prices:
        d = self._get(f"/markets/{market_id}/prices")
        return Prices(
            market_address=d.get("marketAddress", market_id),
            spot_prices=d.get("spotPrices", []),
            implied_probabilities=d.get("spotImpliedProbabilities", []),
            outcomes=d.get("outcomes", []),
        )

    def positions(self, wallet: str | None = None) -> list[Position]:
        params = {"wallet": wallet} if wallet else None
        d = self._get("/positions", params)
        return [Position.model_validate(p) for p in d.get("positions", [])]

    def balances(self) -> Balances:
        return Balances.model_validate(self._get("/balances"))

    def _quote(self, side: str, market_address: str, outcome_idx: int, shares: float) -> Quote:
        d = self._post(
            f"/quote/{side}",
            {"marketAddress": market_address, "outcomeIdx": outcome_idx, "shares": shares},
        )
        tokens_usdc = d["tokensIn"] if side == "buy" else d["tokensOut"]
        tokens_raw = d["tokensInRaw"] if side == "buy" else d["tokensOutRaw"]
        return Quote(
            market_address=market_address,
            outcome_idx=outcome_idx,
            side=side,
            shares=shares,
            shares_raw=d["sharesRaw"],
            tokens_usdc=tokens_usdc,
            tokens_raw=tokens_raw,
            token_decimals=d["tokenDecimals"],
        )

    def quote_buy(self, market_address: str, outcome_idx: int, shares: float) -> Quote:
        return self._quote("buy", market_address, outcome_idx, shares)

    def quote_sell(self, market_address: str, outcome_idx: int, shares: float) -> Quote:
        return self._quote("sell", market_address, outcome_idx, shares)

    def _trade(
        self, side: str, market_address: str, outcome_idx: int, shares: float, slippage_pct: float
    ) -> TradeResult:
        d = self._post(
            f"/trade/{side}",
            {
                "marketAddress": market_address,
                "outcomeIdx": outcome_idx,
                "shares": shares,
                "slippagePct": slippage_pct,
            },
        )
        quoted = d["quotedTokensIn"] if side == "buy" else d["quotedTokensOut"]
        approval = d.get("approval") or {}  # approval only present on the first trade
        return TradeResult(
            transaction_hash=d["transactionHash"],
            market_address=market_address,
            outcome_idx=outcome_idx,
            side=side,
            shares=shares,
            shares_raw=d["sharesRaw"],
            quoted_tokens_usdc=quoted,
            slippage_pct=slippage_pct,
            approval_tx_hash=approval.get("transactionHash"),
        )

    def trade_buy(
        self, market_address: str, outcome_idx: int, shares: float, slippage_pct: float
    ) -> TradeResult:
        return self._trade("buy", market_address, outcome_idx, shares, slippage_pct)

    def trade_sell(
        self, market_address: str, outcome_idx: int, shares: float, slippage_pct: float
    ) -> TradeResult:
        return self._trade("sell", market_address, outcome_idx, shares, slippage_pct)

    def redeem(self, market_address: str) -> RedeemResult:
        d = self._post("/redeem", {"marketAddress": market_address})
        return RedeemResult(
            transaction_hash=d["transactionHash"],
            market_address=d.get("marketAddress", market_address),
            shares_in=d["sharesIn"],
            shares_in_raw=d["sharesInRaw"],
            tokens_out_usdc=d["tokensOut"],
            tokens_out_raw=d["tokensOutRaw"],
            token_decimals=d["tokenDecimals"],
        )

    def liquidate(self, market_address: str, outcome_indices: list[int]) -> LiquidateResult:
        d = self._post(
            "/liquidate",
            {"marketAddress": market_address, "outcomeIndices": outcome_indices},
        )
        return LiquidateResult(
            transaction_hash=d["transactionHash"],
            market_address=d.get("marketAddress", market_address),
            outcome_indices=d.get("outcomeIndices", outcome_indices),
            shares_in=d["sharesIn"],
            shares_in_raw=d["sharesInRaw"],
            total_tokens_out_usdc=d["totalTokensOut"],
            total_tokens_out_raw=d["totalTokensOutRaw"],
            token_decimals=d["tokenDecimals"],
        )

    def subgraph_trades(
        self, market_address: str, *, first: int = 50, skip: int = 0
    ) -> list[SubgraphTrade]:
        d = self._get(
            "/subgraph/trades", {"market": market_address, "first": first, "skip": skip}
        )
        return [SubgraphTrade.model_validate(t) for t in d.get("trades", [])]

    def close(self) -> None:
        self._client.close()

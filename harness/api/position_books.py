"""Build Mainnet/Testnet Live + Paper position books for the Live page.

Combines on-chain wallet holdings (when the sidecar matches the requested network)
with SQLite trade history for paper books and agent attribution.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal, Optional

from harness.api.schemas import position_action_flags
from harness.delphi.client import DelphiClientProtocol, DelphiError, Market, Position
from harness.metrics import open_positions_from_trades
from harness.store.models import Run, Trade
from harness.store.repository import Repository

SyncStatus = Literal["on_chain", "history_only"]


@dataclass
class BookPosition:
    market_address: str
    outcome_idx: int
    shares: float
    source: Literal["chain", "store"]
    mode: Literal["live", "paper"]
    agent_name: Optional[str] = None
    run_ids: list[str] = field(default_factory=list)
    outcome_label: Optional[str] = None
    value_usdc: Optional[float] = None
    cost_usdc: Optional[float] = None
    market_status: Optional[str] = None
    market_question: Optional[str] = None
    market_url: Optional[str] = None
    redeemable: bool = False
    liquidatable: bool = False
    won: Optional[bool] = None
    market_available: bool = True  # False when get_market 404s / factory no longer lists it

    def to_dict(self) -> dict[str, Any]:
        return {
            "market_address": self.market_address,
            "outcome_idx": self.outcome_idx,
            "outcome_label": self.outcome_label,
            "shares": round(self.shares, 8),
            "value_usdc": None if self.value_usdc is None else round(self.value_usdc, 6),
            "cost_usdc": None if self.cost_usdc is None else round(self.cost_usdc, 6),
            "market_status": self.market_status,
            "market_question": self.market_question,
            "market_url": self.market_url,
            "redeemable": self.redeemable,
            "liquidatable": self.liquidatable,
            "won": self.won,
            "source": self.source,
            "mode": self.mode,
            "agent_name": self.agent_name,
            "run_ids": list(self.run_ids),
            "market_available": self.market_available,
        }


@dataclass
class AgentBookSummary:
    name: str
    live_count: int = 0
    paper_count: int = 0
    live_value: float = 0.0
    paper_value: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "live_count": self.live_count,
            "paper_count": self.paper_count,
            "live_value": round(self.live_value, 6),
            "paper_value": round(self.paper_value, 6),
        }


@dataclass
class PositionBooks:
    network: str
    sidecar_network: Optional[str]
    sync_status: SyncStatus
    fetched_at: str
    wallet_address: Optional[str] = None
    eth: Optional[float] = None
    token: Optional[float] = None
    live: list[BookPosition] = field(default_factory=list)
    paper: list[BookPosition] = field(default_factory=list)
    agents: list[AgentBookSummary] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "network": self.network,
            "sidecar_network": self.sidecar_network,
            "sync_status": self.sync_status,
            "fetched_at": self.fetched_at,
            "wallet_address": self.wallet_address,
            "eth": self.eth,
            "token": self.token,
            "live": [p.to_dict() for p in self.live],
            "paper": [p.to_dict() for p in self.paper],
            "agents": [a.to_dict() for a in self.agents],
        }


@dataclass
class _StoreOpen:
    """One agent's open lot on a (market, outcome)."""

    agent_name: str
    run_ids: list[str]
    shares: float
    cost_usdc: float
    market_question: Optional[str] = None
    outcome_label: Optional[str] = None
    market_url: Optional[str] = None


def _norm_network(network: str) -> str:
    return (network or "").strip().lower()


def _outcome_label(market: Optional[Market], outcome_idx: int) -> Optional[str]:
    if market and 0 <= outcome_idx < len(market.outcomes):
        return market.outcomes[outcome_idx]
    return None


def _position_value(
    market: Optional[Market], outcome_idx: int, shares: float, won: Optional[bool]
) -> Optional[float]:
    if won is not None:
        return shares if won else 0.0
    if market and market.spot_prices and 0 <= outcome_idx < len(market.spot_prices):
        return shares * market.spot_prices[outcome_idx]
    return None


def _runs_by_id(repo: Repository) -> dict[str, Run]:
    return {r.run_id: r for r in repo.list_runs()}


def _filled_trades_for_network_mode(
    repo: Repository, network: str, mode: str
) -> list[tuple[Trade, Run]]:
    """Filled trades whose run matches network + mode."""
    net = _norm_network(network)
    out: list[tuple[Trade, Run]] = []
    runs = _runs_by_id(repo)
    # Walk agents via runs to reuse get_agent_trades indexing.
    agents = sorted({r.agent_name for r in runs.values() if r.agent_name})
    seen_ids: set[int] = set()
    for agent in agents:
        for t in repo.get_agent_trades(agent, status="filled", settled=False):
            if t.trade_id in seen_ids:
                continue
            run = runs.get(t.run_id)
            if run is None:
                continue
            if _norm_network(run.network) != net:
                continue
            if (t.mode or run.mode or "").lower() != mode:
                continue
            seen_ids.add(t.trade_id or id(t))
            out.append((t, run))
    return out


def store_open_by_agent(
    repo: Repository, network: str, mode: str
) -> dict[tuple[str, int], list[_StoreOpen]]:
    """Open (market, outcome) lots from SQLite, split by agent."""
    pairs = _filled_trades_for_network_mode(repo, network, mode)
    by_agent: dict[str, list[dict[str, Any]]] = {}
    meta: dict[tuple[str, str, int], dict[str, Any]] = {}
    run_ids_by_agent_key: dict[tuple[str, str, int], set[str]] = {}

    for t, run in pairs:
        agent = run.agent_name or "unknown"
        d = t.model_dump()
        by_agent.setdefault(agent, []).append(d)
        key = (str(t.market_address).lower(), int(t.outcome_idx))
        mkey = (agent, key[0], key[1])
        meta.setdefault(
            mkey,
            {
                "market_question": t.market_question,
                "outcome_label": t.outcome_label,
                "market_url": t.market_url,
            },
        )
        run_ids_by_agent_key.setdefault(mkey, set()).add(run.run_id)

    out: dict[tuple[str, int], list[_StoreOpen]] = {}
    for agent, trades in by_agent.items():
        opens = open_positions_from_trades(trades)
        for (mkt, idx), pos in opens.items():
            mkey = (agent, mkt, idx)
            info = meta.get(mkey, {})
            lot = _StoreOpen(
                agent_name=agent,
                run_ids=sorted(run_ids_by_agent_key.get(mkey, set())),
                shares=float(pos["shares"]),
                cost_usdc=float(pos.get("cost_usdc") or 0.0),
                market_question=info.get("market_question"),
                outcome_label=info.get("outcome_label"),
                market_url=info.get("market_url"),
            )
            out.setdefault((mkt, idx), []).append(lot)
    return out


def attribute_chain_to_agents(
    chain: list[Position],
    store_lots: dict[tuple[str, int], list[_StoreOpen]],
) -> list[BookPosition]:
    """Split each on-chain lot across agents with matching store opens; leftover unattributed."""
    # Work on copies so we can deplete store lots.
    remaining: dict[tuple[str, int], list[_StoreOpen]] = {
        k: [
            _StoreOpen(
                agent_name=x.agent_name,
                run_ids=list(x.run_ids),
                shares=x.shares,
                cost_usdc=x.cost_usdc,
                market_question=x.market_question,
                outcome_label=x.outcome_label,
                market_url=x.market_url,
            )
            for x in lots
        ]
        for k, lots in store_lots.items()
    }

    rows: list[BookPosition] = []
    for p in chain:
        key = (str(p.market_address).lower(), int(p.outcome_idx))
        left = float(p.shares)
        lots = remaining.get(key, [])
        for lot in lots:
            if left <= 1e-12:
                break
            take = min(left, lot.shares)
            if take <= 1e-12:
                continue
            frac = take / lot.shares if lot.shares > 0 else 0.0
            cost = lot.cost_usdc * frac
            lot.shares -= take
            lot.cost_usdc -= cost
            left -= take
            rows.append(
                BookPosition(
                    market_address=p.market_address,
                    outcome_idx=p.outcome_idx,
                    shares=take,
                    source="chain",
                    mode="live",
                    agent_name=lot.agent_name,
                    run_ids=list(lot.run_ids),
                    outcome_label=lot.outcome_label,
                    cost_usdc=cost,
                    market_status=p.market_status,
                    market_question=lot.market_question,
                    market_url=lot.market_url,
                )
            )
        if left > 1e-12:
            rows.append(
                BookPosition(
                    market_address=p.market_address,
                    outcome_idx=p.outcome_idx,
                    shares=left,
                    source="chain",
                    mode="live",
                    agent_name=None,
                    run_ids=[],
                    market_status=p.market_status,
                )
            )
    return rows


def store_lots_to_book_positions(
    store_lots: dict[tuple[str, int], list[_StoreOpen]],
    *,
    mode: Literal["live", "paper"],
) -> list[BookPosition]:
    rows: list[BookPosition] = []
    for (mkt, idx), lots in store_lots.items():
        for lot in lots:
            if lot.shares <= 1e-12:
                continue
            rows.append(
                BookPosition(
                    market_address=mkt,
                    outcome_idx=idx,
                    shares=lot.shares,
                    source="store",
                    mode=mode,
                    agent_name=lot.agent_name,
                    run_ids=list(lot.run_ids),
                    outcome_label=lot.outcome_label,
                    cost_usdc=lot.cost_usdc,
                    market_question=lot.market_question,
                    market_url=lot.market_url,
                    # Open store lots are unsettled by construction.
                    market_status="open",
                    value_usdc=None,  # filled later if spots available
                )
            )
    return rows


def enrich_positions(
    rows: list[BookPosition],
    client: Optional[DelphiClientProtocol],
    *,
    with_chain_actions: bool,
    network: Optional[str] = None,
) -> None:
    """Mutate rows with market metadata / mark / redeem flags when client is usable."""
    if client is None:
        for r in rows:
            if r.value_usdc is None and r.cost_usdc is not None:
                r.value_usdc = r.cost_usdc
        return

    cache: dict[str, Market | None] = {}

    def market(mid: str) -> Market | None:
        key = mid.lower()
        if key not in cache:
            try:
                cache[key] = client.get_market(mid, with_prices=True)
            except DelphiError:
                cache[key] = None
        return cache[key]

    origin = "https://testnet.delphi.fyi" if network == "testnet" else "https://delphi.fyi"
    for r in rows:
        m = market(r.market_address)
        r.market_available = m is not None
        if m:
            if not r.market_question:
                r.market_question = m.question
            if m.market_url:
                r.market_url = m.market_url
            if not r.outcome_label:
                r.outcome_label = _outcome_label(m, r.outcome_idx)
        if not r.market_url:
            r.market_url = f"{origin}/markets/{r.market_address}"
        status = (r.market_status or (m.status if m else None) or "").lower() or None
        if m and m.status:
            r.market_status = m.status
            status = m.status.lower()
        winning = None
        if m and status in ("settled", "expired"):
            winning = m.winning_outcome_idx
        if with_chain_actions and r.source == "chain":
            # Assume not yet redeemed if still listed in listPositions.
            redeemable, liquidatable, won = position_action_flags(
                r.market_status, False, r.outcome_idx, winning, market_available=m is not None
            )
            r.redeemable = redeemable
            r.liquidatable = liquidatable
            r.won = won
        else:
            r.redeemable = False
            r.liquidatable = False
            r.won = None
        val = _position_value(m, r.outcome_idx, r.shares, r.won)
        if val is None and r.cost_usdc is not None:
            val = r.cost_usdc
        r.value_usdc = val


def _summarize_agents(live: list[BookPosition], paper: list[BookPosition]) -> list[AgentBookSummary]:
    by: dict[str, AgentBookSummary] = {}

    def bump(row: BookPosition, book: str) -> None:
        name = row.agent_name if row.agent_name else "Unattributed"
        s = by.setdefault(name, AgentBookSummary(name=name))
        v = float(row.value_usdc or 0.0)
        if book == "live":
            s.live_count += 1
            s.live_value += v
        else:
            s.paper_count += 1
            s.paper_value += v

    for r in live:
        bump(r, "live")
    for r in paper:
        bump(r, "paper")

    def sort_key(a: AgentBookSummary) -> tuple:
        # Unattributed last; else by total value desc.
        return (a.name == "Unattributed", -(a.live_value + a.paper_value), a.name)

    return sorted(by.values(), key=sort_key)


def build_position_books(
    repo: Repository,
    client: Optional[DelphiClientProtocol],
    *,
    network: str,
    sidecar_network: Optional[str] = None,
    wallet_address: Optional[str] = None,
    eth: Optional[float] = None,
    token: Optional[float] = None,
    chain_positions: Optional[list[Position]] = None,
) -> PositionBooks:
    """Assemble live + paper books for `network`."""
    net = _norm_network(network)
    side = _norm_network(sidecar_network) if sidecar_network else None
    # Chain-backed when the caller supplied positions for this network (sidecar match).
    # `client` is optional enrichment only — attribution works without market metadata.
    on_chain = side == net and chain_positions is not None
    sync: SyncStatus = "on_chain" if on_chain else "history_only"

    live_store = store_open_by_agent(repo, net, "live")
    paper_store = store_open_by_agent(repo, net, "paper")

    if on_chain:
        live_rows = attribute_chain_to_agents(chain_positions or [], live_store)
        enrich_positions(live_rows, client, with_chain_actions=True, network=net)
    else:
        live_rows = store_lots_to_book_positions(live_store, mode="live")
        # Only enrich marks if sidecar happens to be on this network (rare when history_only
        # because of down sidecar — client may still be None).
        enrich_positions(
            live_rows, client if side == net else None, with_chain_actions=False, network=net
        )

    paper_rows = store_lots_to_book_positions(paper_store, mode="paper")
    enrich_positions(
        paper_rows, client if side == net else None, with_chain_actions=False, network=net
    )

    return PositionBooks(
        network=net,
        sidecar_network=side,
        sync_status=sync,
        fetched_at=datetime.now(timezone.utc).isoformat(),
        wallet_address=wallet_address if on_chain else None,
        eth=eth if on_chain else None,
        token=token if on_chain else None,
        live=live_rows,
        paper=paper_rows,
        agents=_summarize_agents(live_rows, paper_rows),
    )

from typing import Optional

from pydantic import BaseModel

"""
Public leaderboard API contract. Self-contained so the bundle owns its surface;
shapes intentionally mirror the dashboard's WalletPosition / ActivityEvent where useful.
"""


class LeaderboardSeriesPoint(BaseModel):
    ts: str
    value_usdc: float       # mark-to-market portfolio value at this instant
    pct: float              # % return vs the agent's starting capital


class LeaderboardPosition(BaseModel):
    """An open holding, store-derived and marked with the latest observed spot
    (never a chain call — safe for the public read-only surface)."""

    market_address: str
    market_question: Optional[str] = None
    outcome_idx: int
    outcome_label: Optional[str] = None
    shares: float
    cost_usdc: float
    mark_price: Optional[float] = None        # latest observed spot, if known from the store
    value_usdc: Optional[float] = None
    unrealized_pnl_usdc: Optional[float] = None


class LeaderboardDecision(BaseModel):
    ts: Optional[str] = None
    action_type: str
    status: str
    summary: str
    reasoning: Optional[str] = None           # trimmed model rationale
    tx_hash: Optional[str] = None


class LeaderboardDisplay(BaseModel):
    label: str                                # always populated (falls back to agent_name)
    color: str                                # always populated (deterministic fallback)
    avatar: Optional[str] = None              # provider/logo key (model-derived fallback)


class LeaderboardRow(BaseModel):
    agent_name: str
    model_identifier: str
    archetype: str
    network: str
    mode: str
    display: LeaderboardDisplay
    wallet_address: Optional[str] = None      # only set when display.show_address opted in
    starting_capital_usdc: float
    current_value_usdc: float
    cash_usdc: float
    pct_return: float
    abs_pnl_usdc: float
    rank: int
    win_rate: Optional[float] = None
    brier: Optional[float] = None
    total_trades: int
    settled_trades: int
    won_trades: int
    last_decision: Optional[LeaderboardDecision] = None
    open_positions: list[LeaderboardPosition] = []
    run_id: str                               # representative (newest) run
    run_ids: list[str] = []
    series: list[LeaderboardSeriesPoint] = []

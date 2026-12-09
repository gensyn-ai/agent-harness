from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import JSON, Column, DateTime, TypeDecorator
from sqlmodel import Field, SQLModel

"""
SQLModel tables
"""

def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso_utc(dt: Optional[datetime]) -> Optional[str]:
    """ISO-8601 string guaranteed to carry a UTC offset.

    Timestamps are written as tz-aware UTC (`_utcnow`), but SQLite's DateTime
    column drops the tzinfo on read, yielding a naive datetime. Serializing that
    as-is (no offset) makes browsers parse it as *local* time and shift it by the
    viewer's UTC offset. Re-attaching UTC — the zone it was written in — keeps the
    wire format unambiguous so clients convert to their own local time correctly.
    """
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


class UTCDateTime(TypeDecorator):
    """DateTime that always reads back tz-aware UTC.

    SQLite stores no offset, so a plain DateTime column returns naive values and
    every `model_dump(mode="json")` would emit an offset-less ISO string. Browsers
    parse those as local time and shift them by the viewer's UTC offset. Storing
    UTC and re-attaching it on read keeps every serialized timestamp unambiguous.
    """

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is not None and value.tzinfo is not None:
            value = value.astimezone(timezone.utc).replace(tzinfo=None)
        return value

    def process_result_value(self, value, dialect):
        return value.replace(tzinfo=timezone.utc) if value is not None else None


class Run(SQLModel, table=True):
    __tablename__ = "runs"

    run_id: str = Field(primary_key=True)
    agent_name: str
    archetype: str
    model_identifier: str
    network: str
    mode: str
    wallet_address: Optional[str] = None
    config_json: Optional[dict[str, Any]] = Field(default=None, sa_column=Column(JSON))
    config_hash: str
    status: str = "running"  # running | completed | failed
    started_at: datetime = Field(default_factory=_utcnow, sa_type=UTCDateTime)
    ended_at: Optional[datetime] = Field(default=None, sa_type=UTCDateTime)
    # The portfolio baseline this run started from: paper = configured
    # risk.starting_capital_usdc; real = wallet USDC snapshotted at run start.
    starting_capital_usdc: Optional[float] = None
    final_pnl_usdc: Optional[float] = None
    error: Optional[str] = None
    # Why the runner ended the run early, when it is a reason the run page shows (spend cap).
    stop_reason: Optional[str] = None
    # Usage of model calls made for this run outside the step loop (start-of-run reflection).
    llm_usage_json: Optional[dict[str, Any]] = Field(default=None, sa_column=Column(JSON))
    tags_json: Optional[list[str]] = Field(default=None, sa_column=Column(JSON))
    # Running totals of this run's model calls, updated after every call (#100, #107), so
    # session and day totals are one SUM and hold across processes. Null on older rows.
    spend_usd: Optional[float] = None
    model_calls: Optional[int] = None
    web_searches: Optional[int] = None
    prompt_tokens: Optional[int] = None
    cached_tokens: Optional[int] = None
    completion_tokens: Optional[int] = None
    # Continuous-session identity (nullable for one-shot / pre-migration rows).
    session_id: Optional[str] = Field(default=None, index=True)
    wake_reason: Optional[str] = None
    cycle_idx: Optional[int] = None


class Step(SQLModel, table=True):
    __tablename__ = "steps"

    step_id: Optional[int] = Field(default=None, primary_key=True)
    run_id: str = Field(foreign_key="runs.run_id", index=True)
    step_idx: int
    timestamp: datetime = Field(default_factory=_utcnow, sa_type=UTCDateTime)
    observation_json: Optional[dict[str, Any]] = Field(default=None, sa_column=Column(JSON))
    prompt_json: Optional[dict[str, Any]] = Field(default=None, sa_column=Column(JSON))
    llm_response_raw: Optional[str] = None
    llm_usage_json: Optional[dict[str, Any]] = Field(default=None, sa_column=Column(JSON))
    action_type: str = "hold"  # buy | sell | hold | quote
    action_params_json: Optional[dict[str, Any]] = Field(default=None, sa_column=Column(JSON))
    action_result_json: Optional[dict[str, Any]] = Field(default=None, sa_column=Column(JSON))
    tx_hash: Optional[str] = None
    latency_ms: Optional[int] = None


class Trade(SQLModel, table=True):
    __tablename__ = "trades"

    trade_id: Optional[int] = Field(default=None, primary_key=True)
    run_id: str = Field(foreign_key="runs.run_id", index=True)
    step_id: Optional[int] = Field(default=None, foreign_key="steps.step_id")
    market_address: str
    market_question: Optional[str] = None
    outcome_idx: int
    outcome_label: Optional[str] = None
    market_url: Optional[str] = None
    side: str  # buy | sell
    shares: float
    quoted_usdc: Optional[float] = None
    fill_usdc: Optional[float] = None
    slippage_pct: Optional[float] = None
    mode: str  # paper | live
    simulated: bool = True
    tx_hash: Optional[str] = None
    status: str = "filled"  # filled | rejected | failed
    error: Optional[str] = None
    created_at: datetime = Field(default_factory=_utcnow, sa_type=UTCDateTime)

    # --- settlement backfill (nullable) ---
    market_settled: Optional[bool] = None
    winning_outcome_idx: Optional[int] = None
    won: Optional[bool] = None
    payout_usdc: Optional[float] = None
    # When this resolved trade was fed into the agent's journal. Separate from settlement:
    # the dashboard/daemon settle trades on their own clocks, and reflection must still see them.
    reflected_at: Optional[datetime] = Field(default=None, sa_type=UTCDateTime)


class MarketSettlementCheck(SQLModel, table=True):
    """Per-market polling state for the settlement backfill.

    A market resolves on its own clock — usually long after the run that traded it has
    ended — so learning the outcome is a poll, not an event. Persisting when each market
    is next due keeps the cadence across restarts and stops every tick from re-querying
    markets that can't possibly have resolved yet.
    """

    __tablename__ = "market_settlement_checks"

    market_address: str = Field(primary_key=True)
    closes_at: Optional[datetime] = Field(default=None, sa_type=UTCDateTime)  # chain's resolve time, once it reports one
    next_check_at: datetime = Field(default_factory=_utcnow, sa_type=UTCDateTime, index=True)
    last_checked_at: Optional[datetime] = Field(default=None, sa_type=UTCDateTime)
    checks: Optional[int] = 0                 # total chain queries for this market
    consecutive_errors: Optional[int] = 0     # unreadable market (e.g. dropped from the factory)
    settled_at: Optional[datetime] = Field(default=None, sa_type=UTCDateTime)  # set once the chain named a winner
    last_error: Optional[str] = None


class EquitySnapshot(SQLModel, table=True):
    """A mark-to-market portfolio snapshot for one run at one instant.

    Written (a) at each decision step and (b) on a background timer (the leaderboard
    daemon), so the public chart's portfolio-value-over-wall-clock-time lines move
    continuously as prices move, not only when markets settle.
    """

    __tablename__ = "equity_snapshots"

    id: Optional[int] = Field(default=None, primary_key=True)
    run_id: str = Field(foreign_key="runs.run_id", index=True)
    ts: datetime = Field(default_factory=_utcnow, sa_type=UTCDateTime, index=True)
    portfolio_value_usdc: float       # cash + Σ(open_shares × current_spot)
    cash_usdc: float
    positions_value_usdc: float       # Σ(open_shares × current_spot)
    realized_pnl_usdc: float          # from settled trades
    unrealized_pnl_usdc: float        # positions_value − cost basis of open positions

import statistics
from typing import Any, Optional

from pydantic import BaseModel

from harness.store.repository import Repository

"""
Run-level evaluation metrics: P&L, drawdown, Sharpe-style return, and
Brier / calibration scoring.
"""


class EquityPoint(BaseModel):
    index: int
    trade_id: Optional[int]
    created_at: Optional[str]
    realized_pnl: float       # this trade's realized P&L (payout - fill)
    cumulative_pnl: float     # running sum


class CalibrationBin(BaseModel):
    lower: float
    upper: float
    predicted: Optional[float]  # mean predicted prob of points in this bin
    observed: Optional[float]   # empirical win frequency of points in this bin
    count: int


class RunMetrics(BaseModel):
    run_id: str
    mode: str
    status: str
    trades: int                 # filled
    settled_trades: int
    won_trades: int
    win_rate: Optional[float]   # 0..1 over settled trades
    realized_pnl_usdc: float
    final_pnl_usdc: Optional[float]  # paper unrealized, copied from the Run row
    max_drawdown_usdc: float
    sharpe: Optional[float]     # Sharpe-style: mean/stdev of per-trade P&L (not annualized)
    brier: Optional[float]      # mean (p - outcome)^2 over scored bets, 0=perfect..1=worst
    n_scored: int               # bets with a usable probability (agent or implied)
    n_agent_estimates: int      # of n_scored, how many used the agent's own estimate
    equity_curve: list[EquityPoint]
    calibration: list[CalibrationBin]


# Pure helpers
def _trade_pnl(trade: dict[str, Any]) -> float:
    return round((trade.get("payout_usdc") or 0.0) - (trade.get("fill_usdc") or 0.0), 6)


def realized_pnl(settled_trades: list[dict[str, Any]]) -> float:
    return round(sum(_trade_pnl(t) for t in settled_trades), 6)


def equity_curve(settled_trades: list[dict[str, Any]]) -> list[EquityPoint]:
    """Cumulative realized P&L, one point per settled trade in trade order."""
    points: list[EquityPoint] = []
    cum = 0.0
    for i, t in enumerate(settled_trades):
        pnl = _trade_pnl(t)
        cum = round(cum + pnl, 6)
        points.append(
            EquityPoint(
                index=i,
                trade_id=t.get("trade_id"),
                created_at=t.get("created_at"),
                realized_pnl=pnl,
                cumulative_pnl=cum,
            )
        )
    return points


def max_drawdown(points: list[EquityPoint]) -> float:
    """Largest peak-to-trough drop in cumulative realized P&L (USDC, >= 0).

    The baseline peak is 0.0 (no realized P&L before the first settled bet), so a
    book that goes underwater from the start registers a drawdown.
    """
    peak = 0.0
    worst = 0.0
    for p in points:
        peak = max(peak, p.cumulative_pnl)
        worst = max(worst, peak - p.cumulative_pnl)
    return round(worst, 6)


def sharpe(returns: list[float]) -> Optional[float]:
    """Sharpe-STYLE ratio: mean / stdev of per-trade P&L (no risk-free rate, not
    annualized). None when there are < 2 trades or all returns are identical."""
    if len(returns) < 2:
        return None
    sd = statistics.stdev(returns)
    if sd == 0:
        return None
    return round(statistics.mean(returns) / sd, 6)


# Mark-to-market
class EquitySnapshotValue(BaseModel):
    """A computed mark-to-market portfolio value (mirrors the EquitySnapshot row)."""

    portfolio_value_usdc: float
    cash_usdc: float
    positions_value_usdc: float
    realized_pnl_usdc: float
    unrealized_pnl_usdc: float


def open_positions_from_trades(
    trades: list[dict[str, Any]],
) -> dict[tuple[str, int], dict[str, float]]:
    """Reconstruct open positions + cost basis from Trade rows — the only
    money-model-agnostic source of truth (paper portfolios are in-memory; chain
    positions carry no cost basis). Aggregates FILLED, UNSETTLED buys by
    (market_address.lower(), outcome_idx), summing shares and fill_usdc (cost)."""
    positions: dict[tuple[str, int], dict[str, float]] = {}
    for t in trades:
        if t.get("side") != "buy" or t.get("status") != "filled":
            continue
        if t.get("market_settled"):  # realized already (NULL/False = still open)
            continue
        idx = t.get("outcome_idx")
        mkt = t.get("market_address")
        if idx is None or not mkt:
            continue
        key = (str(mkt).lower(), int(idx))
        pos = positions.setdefault(key, {"shares": 0.0, "cost_usdc": 0.0})
        pos["shares"] += float(t.get("shares") or 0.0)
        pos["cost_usdc"] += float(t.get("fill_usdc") or 0.0)
    return {k: v for k, v in positions.items() if v["shares"] > 0}


def reconstruct_portfolio_state(
    trades: list[dict[str, Any]], baseline_usdc: float
) -> tuple[float, float, dict[tuple[str, int], dict[str, float]]]:
    """Store-derived (cash, realized_pnl, open_positions) from a set of Trade rows — the
    money-model-agnostic portfolio reconstruction shared by the runner (seed a continuing
    paper portfolio across wakes) and the leaderboard daemon (cumulative per-agent mark):

      cash     = baseline − Σ fills(all filled buys) + Σ payouts(settled)
      realized = Σ (payout − fill) over settled trades
      open     = filled & unsettled buys (via open_positions_from_trades)
    """
    filled = [t for t in trades if t.get("side") == "buy" and t.get("status") == "filled"]
    spent = sum(float(t.get("fill_usdc") or 0.0) for t in filled)
    settled = [t for t in filled if t.get("market_settled")]
    payouts = sum(float(t.get("payout_usdc") or 0.0) for t in settled)
    realized = sum(
        float(t.get("payout_usdc") or 0.0) - float(t.get("fill_usdc") or 0.0) for t in settled
    )
    open_positions = open_positions_from_trades(filled)
    return round(baseline_usdc - spent + payouts, 6), round(realized, 6), open_positions


def mark_to_market(
    positions: dict[tuple[str, int], dict[str, float]],
    spot: dict[str, list[float]],
    *,
    cash_usdc: float,
    realized_pnl_usdc: float,
) -> EquitySnapshotValue:
    """Mark open positions to current spot. `spot` maps market_address.lower() ->
    per-outcome spot prices. When spot is temporarily unavailable, fall back to cost
    basis so portfolio value does not collapse to cash-only (which saw-tooths the chart).
    `cash_usdc` and `realized_pnl_usdc` are inputs so the helper stays pure."""
    positions_value = 0.0
    marked_cost = 0.0
    for (mkt, idx), pos in positions.items():
        cost = float(pos.get("cost_usdc", 0.0))
        shares = float(pos.get("shares", 0.0))
        prices = spot.get(str(mkt).lower())
        if prices and 0 <= idx < len(prices) and prices[idx] is not None:
            mark = float(prices[idx])
        else:
            # Transient quote failures must not drop held positions from the portfolio
            # (which saw-tooths the chart between cash-only and fully marked).
            mark = cost / shares if shares > 0 else 0.0
        positions_value += shares * mark
        marked_cost += cost
    portfolio_value = cash_usdc + positions_value
    return EquitySnapshotValue(
        portfolio_value_usdc=round(portfolio_value, 6),
        cash_usdc=round(cash_usdc, 6),
        positions_value_usdc=round(positions_value, 6),
        realized_pnl_usdc=round(realized_pnl_usdc, 6),
        unrealized_pnl_usdc=round(positions_value - marked_cost, 6),
    )


# Probability extraction (agent estimate, implied fallback)
class ScoredDecision(BaseModel):
    p: float          # predicted probability of the outcome the agent bet on
    won: bool         # did that outcome resolve as the winner
    source: str       # "agent" | "implied"


def _estimate_for(estimates: Optional[dict], idx: int) -> Optional[float]:
    """Estimates persist through a JSON column, so keys come back as strings;
    tolerate both string and int keys."""
    if not isinstance(estimates, dict):
        return None
    for k in (str(idx), idx):
        if k in estimates:
            v = estimates[k]
            if isinstance(v, (int, float)):
                return float(v)
    return None


def _implied_for(observation: Optional[dict], market_address: str, idx: int) -> Optional[float]:
    if not isinstance(observation, dict):
        return None
    for m in observation.get("markets") or []:
        if str(m.get("id", "")).lower() == (market_address or "").lower():
            implied = m.get("implied_probabilities") or []
            if 0 <= idx < len(implied) and isinstance(implied[idx], (int, float)):
                return float(implied[idx])
    return None


def extract_settled_decisions(
    settled_trades: list[dict[str, Any]],
    steps_by_id: dict[int, dict[str, Any]],
) -> list[ScoredDecision]:
    """For each settled trade, the probability it assigned to the outcome it bet
    on — preferring the agent's own estimate, else the market-implied prob. Trades
    with neither (and no recoverable outcome index) are skipped."""
    out: list[ScoredDecision] = []
    for t in settled_trades:
        idx = t.get("outcome_idx")
        if idx is None:
            continue
        step = steps_by_id.get(t.get("step_id"))
        params = (step or {}).get("action_params_json") or {}
        observation = (step or {}).get("observation_json") or {}
        p = _estimate_for(params.get("estimates"), idx)
        source = "agent"
        if p is None:
            p = _implied_for(observation, t.get("market_address", ""), idx)
            source = "implied"
        if p is None:
            continue
        p = min(1.0, max(0.0, p))  # clamp to [0,1]
        out.append(ScoredDecision(p=p, won=bool(t.get("won")), source=source))
    return out


def brier_score(decisions: list[ScoredDecision]) -> Optional[float]:
    """Mean (p - outcome)^2 over scored bets (0 = perfect, 1 = worst)."""
    if not decisions:
        return None
    total = sum((d.p - (1.0 if d.won else 0.0)) ** 2 for d in decisions)
    return round(total / len(decisions), 6)


def calibration_bins(decisions: list[ScoredDecision], n_bins: int = 10) -> list[CalibrationBin]:
    """Reliability bins: predicted probability vs. empirical win frequency.

    Bins span [0,1] in `n_bins` equal widths; the predicted prob 1.0 falls in the
    top bin. Empty bins report predicted/observed = None with count 0.
    """
    buckets: list[list[ScoredDecision]] = [[] for _ in range(n_bins)]
    for d in decisions:
        b = min(int(d.p * n_bins), n_bins - 1)
        buckets[b].append(d)
    bins: list[CalibrationBin] = []
    for i, bucket in enumerate(buckets):
        lower = i / n_bins
        upper = (i + 1) / n_bins
        if bucket:
            predicted = round(sum(d.p for d in bucket) / len(bucket), 6)
            observed = round(sum(1 for d in bucket if d.won) / len(bucket), 6)
        else:
            predicted = observed = None
        bins.append(
            CalibrationBin(
                lower=round(lower, 6),
                upper=round(upper, 6),
                predicted=predicted,
                observed=observed,
                count=len(bucket),
            )
        )
    return bins


# Assembly
def compute_run_metrics(repo: Repository, run_id: str) -> RunMetrics:
    """Pull a run's trajectory and compute every metric. Raises KeyError if the
    run does not exist (propagated from `repo.get_trajectory`)."""
    traj = repo.get_trajectory(run_id)
    run = traj["run"]
    steps_by_id = {s["step_id"]: s for s in traj["steps"] if s.get("step_id") is not None}
    return metrics_from_trajectory(run, traj["trades"], steps_by_id)


def metrics_from_trajectory(
    run: dict[str, Any],
    trades: list[dict[str, Any]],
    steps_by_id: dict[int, dict[str, Any]],
) -> RunMetrics:
    """The pure core of `compute_run_metrics` — testable with plain dict fixtures."""
    filled = [t for t in trades if t.get("status") == "filled"]
    settled = [t for t in filled if t.get("market_settled")]
    won = sum(1 for t in settled if t.get("won"))

    curve = equity_curve(settled)
    decisions = extract_settled_decisions(settled, steps_by_id)

    return RunMetrics(
        run_id=run["run_id"],
        mode=run.get("mode", ""),
        status=run.get("status", ""),
        trades=len(filled),
        settled_trades=len(settled),
        won_trades=won,
        win_rate=(won / len(settled)) if settled else None,
        realized_pnl_usdc=realized_pnl(settled),
        final_pnl_usdc=run.get("final_pnl_usdc"),
        max_drawdown_usdc=max_drawdown(curve),
        sharpe=sharpe([_trade_pnl(t) for t in settled]),
        brier=brier_score(decisions),
        n_scored=len(decisions),
        n_agent_estimates=sum(1 for d in decisions if d.source == "agent"),
        equity_curve=curve,
        calibration=calibration_bins(decisions),
    )

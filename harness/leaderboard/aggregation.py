import hashlib
from typing import Any, Optional

from harness.leaderboard.schemas import (
    LeaderboardDecision,
    LeaderboardDisplay,
    LeaderboardPosition,
    LeaderboardRow,
    LeaderboardSeriesPoint,
)
from harness.metrics import (
    brier_score,
    market_resolved,
    extract_settled_decisions,
    open_positions_from_trades,
    win_record,
)
from harness.store.repository import Repository

"""
Leaderboard aggregation: one row per AGENT, with the time series and current
standing. Grouped by agent_name and enriched with the mark-to-market series +
open positions. Purely store-derived — it never calls the chain (safe for the
public read-only app).
"""

# A fixed, colorblind-ish palette for the deterministic color fallback.
_PALETTE = [
    "#4363d8", "#3cb44b", "#e6194B", "#f58231", "#911eb4",
    "#42d4f4", "#f032e6", "#bfef45", "#fabed4", "#469990",
]


def _color(agent_name: str) -> str:
    h = int(hashlib.sha256(agent_name.encode("utf-8")).hexdigest(), 16)
    return _PALETTE[h % len(_PALETTE)]


def _avatar_for_model(model_identifier: Optional[str]) -> str:
    """Map a model id to a provider/logo key with a deterministic fallback."""
    m = (model_identifier or "").lower()
    if "claude" in m or "anthropic" in m:
        return "anthropic"
    if "gpt" in m or "openai" in m or m.startswith("o1") or m.startswith("o3"):
        return "openai"
    if "deepseek" in m:
        return "deepseek"
    if "gemini" in m or "google" in m:
        return "google"
    if "llama" in m or "meta" in m:
        return "meta"
    if "mistral" in m or "mixtral" in m:
        return "mistral"
    if "grok" in m or "xai" in m:
        return "xai"
    if "qwen" in m:
        return "qwen"
    return "generic"


def _display(run: Any) -> LeaderboardDisplay:
    d = (run.config_json or {}).get("display") or {}
    return LeaderboardDisplay(
        label=d.get("label") or run.agent_name,
        color=d.get("color") or _color(run.agent_name),
        avatar=d.get("avatar") or _avatar_for_model(run.model_identifier),
    )


def _show_address(run: Any) -> bool:
    return bool(((run.config_json or {}).get("display") or {}).get("show_address"))


def _baseline(agent_runs: list[Any]) -> float:
    """The competition baseline = the OLDEST run's starting capital."""
    for r in reversed(agent_runs):  # agent_runs is newest-first
        if r.starting_capital_usdc is not None:
            return float(r.starting_capital_usdc)
    return 0.0


def _pct(value: float, baseline: float) -> float:
    if not baseline:
        return 0.0
    return round((value - baseline) / baseline * 100.0, 4)


def _spot_from_steps(steps: list[dict[str, Any]]) -> dict[str, list[float]]:
    """Latest observed spot per market from a run's steps (steps are oldest->newest,
    so later steps overwrite — newest wins). Store-only, no chain call."""
    spot: dict[str, list[float]] = {}
    for st in steps:
        for m in (st.get("observation_json") or {}).get("markets") or []:
            mid = str(m.get("id", "")).lower()
            sp = m.get("spot_prices")
            if mid and sp:
                spot[mid] = sp
    return spot


def _summary(action_type: str, p: dict[str, Any], r: dict[str, Any]) -> str:
    if action_type == "buy":
        if r.get("status") == "filled":
            return f"bought outcome {p.get('outcome_idx')} for {r.get('fill_usdc')} USDC"
        return f"buy {r.get('status') or 'attempt'}: {r.get('reason') or r.get('error') or ''}".strip()
    if action_type == "hold":
        return "held — no trade"
    return action_type


def _last_decision(steps: list[dict[str, Any]]) -> Optional[LeaderboardDecision]:
    if not steps:
        return None
    st = steps[-1]  # newest by step_idx
    p = st.get("action_params_json") or {}
    r = st.get("action_result_json") or {}
    reasoning = p.get("reasoning")
    if isinstance(reasoning, str) and len(reasoning) > 200:
        reasoning = reasoning[:199] + "…"
    return LeaderboardDecision(
        ts=st.get("timestamp"),
        action_type=st.get("action_type", ""),
        status=str(r.get("status") or st.get("action_type", "")),
        summary=_summary(st.get("action_type", ""), p, r),
        reasoning=reasoning if isinstance(reasoning, str) else None,
        tx_hash=st.get("tx_hash"),
    )


def _agent_spot(
    repo: Repository,
    agent_runs: list[Any],
    rep_steps: list[dict[str, Any]],
    needed: set[str],
) -> dict[str, list[float]]:
    """Latest observed spot per market across the agent's runs. An open position can come
    from an OLDER run whose market the newest run never re-observed, so fall back through
    older runs (newest-first, first match wins) until every held market is priced — rather
    than only the representative run's steps, which would leave such positions unmarked."""
    spot = _spot_from_steps(rep_steps)
    missing = needed - spot.keys()
    for r in agent_runs[1:]:  # older runs, newest-first; stop once every held market priced
        if not missing:
            break
        for mkt, sp in _spot_from_steps(repo.get_trajectory(r.run_id)["steps"]).items():
            if mkt in missing:
                spot.setdefault(mkt, sp)
        missing = needed - spot.keys()
    return spot


def _open_positions(
    repo: Repository,
    agent_runs: list[Any],
    rep_steps: list[dict[str, Any]],
    filled: list[Any],
) -> list[LeaderboardPosition]:
    """Build position cards from an agent's already-fetched filled trades (the caller
    passes them in so the trade query isn't repeated on the hot path). Settled sells stay
    in the replay so a partial sale reduces the holding. Only runs with the newest run's
    mode and network (and wallet, for live) count, as in the runner's portfolio seed."""
    rep = agent_runs[0]
    same_book = {
        r.run_id
        for r in agent_runs
        if r.mode == rep.mode
        and r.network == rep.network
        and (rep.mode != "live" or r.wallet_address == rep.wallet_address)
    }
    open_trades = [t for t in filled if t.run_id in same_book]
    if not open_trades:
        return []
    positions = open_positions_from_trades([t.model_dump() for t in open_trades])
    spot = _agent_spot(repo, agent_runs, rep_steps, {mkt for (mkt, _idx) in positions})
    meta = {
        (t.market_address.lower(), t.outcome_idx): (t.market_question, t.outcome_label)
        for t in open_trades
    }
    out: list[LeaderboardPosition] = []
    for (mkt, idx), pos in positions.items():
        prices = spot.get(mkt)
        mark = (
            prices[idx]
            if prices and 0 <= idx < len(prices) and prices[idx] is not None
            else None
        )
        value = round(pos["shares"] * mark, 6) if mark is not None else None
        unreal = round(value - pos["cost_usdc"], 6) if value is not None else None
        q, label = meta.get((mkt, idx), (None, None))
        out.append(
            LeaderboardPosition(
                market_address=mkt,
                market_question=q,
                outcome_idx=idx,
                outcome_label=label,
                shares=round(pos["shares"], 8),
                cost_usdc=round(pos["cost_usdc"], 6),
                mark_price=mark,
                value_usdc=value,
                unrealized_pnl_usdc=unreal,
            )
        )
    return out


def agent_open_positions(
    repo: Repository, agent_name: str
) -> Optional[list[LeaderboardPosition]]:
    """One agent's open positions, computed DIRECTLY (resolve its runs + trades only) —
    not by aggregating the whole board. Returns None when the agent has no runs, so the
    API can 404. This is what the public /agents/{id}/positions endpoint calls."""
    agent_runs = [r for r in repo.list_runs() if r.agent_name == agent_name]
    if not agent_runs:
        return None
    filled = repo.get_agent_trades(agent_name, status="filled")
    rep_steps = repo.get_trajectory(agent_runs[0].run_id)["steps"]
    return _open_positions(repo, agent_runs, rep_steps, filled)


def _brier(repo: Repository, settled: list[Any]) -> Optional[float]:
    if not settled:
        return None
    steps_by_id = repo.get_steps_by_ids([t.step_id for t in settled if t.step_id is not None])
    steps_dicts = {sid: st.model_dump() for sid, st in steps_by_id.items()}
    decs = extract_settled_decisions([t.model_dump() for t in settled], steps_dicts)
    return brier_score(decs)


def summarize_leaderboard(repo: Repository) -> list[LeaderboardRow]:
    """One row per agent, ranked by % return (desc). Aggregates every run of an
    agent: the series is the union of all runs' EquitySnapshots (oldest first), the
    baseline is the oldest run's starting capital, and win-rate/Brier span all
    settled trades. Representative (newest) run drives identity + open positions."""
    runs = repo.list_runs()  # newest first
    by_agent: dict[str, list[Any]] = {}
    for r in runs:
        by_agent.setdefault(r.agent_name, []).append(r)

    rows: list[LeaderboardRow] = []
    for agent, agent_runs in by_agent.items():
        rep = agent_runs[0]
        baseline = _baseline(agent_runs)

        raw_series: list[dict[str, Any]] = []
        for r in reversed(agent_runs):  # oldest run first
            raw_series.extend(repo.get_equity_series(r.run_id))
        raw_series.sort(key=lambda s: s.get("ts") or "")
        series = [
            LeaderboardSeriesPoint(
                ts=s["ts"],
                value_usdc=s["portfolio_value_usdc"],
                pct=_pct(s["portfolio_value_usdc"], baseline),
            )
            for s in raw_series
        ]
        # 'Current' standing comes from the representative (newest) run's latest snapshot,
        # NOT the max-ts point of the cross-run union: the daemon marks the agent's newest
        # run each tick, but older runs also carry snapshots, so the union's last element
        # could be a stale run and misreport the live standing. The chart still uses the
        # full union; only the current value/cash are pinned to the representative run.
        rep_series = [s for s in raw_series if s.get("run_id") == rep.run_id]
        latest = rep_series[-1] if rep_series else (raw_series[-1] if raw_series else None)
        current_value = latest["portfolio_value_usdc"] if latest else baseline
        cash = latest["cash_usdc"] if latest else baseline

        # Fetch the agent's filled trades ONCE; settled stats and open positions both
        # derive from it in memory instead of a second JOIN query per agent.
        filled = repo.get_agent_trades(agent, status="filled", settled=None)
        settled = [t for t in filled if market_resolved(t)]
        won, n_settled, win_rate = win_record(filled)

        rep_steps = repo.get_trajectory(rep.run_id)["steps"]

        rows.append(
            LeaderboardRow(
                agent_name=agent,
                model_identifier=rep.model_identifier,
                archetype=rep.archetype,
                network=rep.network,
                mode=rep.mode,
                display=_display(rep),
                wallet_address=rep.wallet_address if _show_address(rep) else None,
                starting_capital_usdc=round(baseline, 6),
                current_value_usdc=round(current_value, 6),
                cash_usdc=round(cash, 6),
                pct_return=_pct(current_value, baseline),
                abs_pnl_usdc=round(current_value - baseline, 6),
                rank=0,  # assigned after sort
                win_rate=win_rate,
                brier=_brier(repo, settled),
                total_trades=len(filled),
                settled_trades=n_settled,
                won_trades=won,
                last_decision=_last_decision(rep_steps),
                open_positions=_open_positions(repo, agent_runs, rep_steps, filled),
                run_id=rep.run_id,
                run_ids=[r.run_id for r in agent_runs],
                series=series,
            )
        )

    rows.sort(key=lambda r: r.pct_return, reverse=True)
    for i, row in enumerate(rows):
        row.rank = i + 1
    return rows

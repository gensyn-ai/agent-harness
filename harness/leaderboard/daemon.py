import logging
import time
from typing import Callable, Optional

from harness import reflection
from harness.delphi.client import DelphiClientProtocol
from harness.metrics import mark_to_market, reconstruct_portfolio_state
from harness.store.models import EquitySnapshot, Run
from harness.store.repository import Repository
from harness.watcher import _read_prices  # reuse the watcher's best-effort spot fetch

logger = logging.getLogger(__name__)

"""
The settle + mark loop — "the leaderboard updates as outcomes resolve."

On a timer it (1) SETTLES newly-resolved markets across every agent (reusing the
reflection settlement path — NULL->True dedup, idempotent) and (2) MARKS every
competitor's open positions to current spot, writing an EquitySnapshot per run so
the public chart's portfolio-value-over-time lines keep moving between agent wakes.

Marking is STORE-DERIVED (positions + cost basis reconstructed from Trade rows), the
only money-model-agnostic source — paper portfolios are in-memory and chain positions
carry no cost basis. Held markets are re-quoted via the watcher's `_read_prices`, so a
position whose market wasn't traded this step still marks to a fresh price.

Offline-testable: inject a `MockDelphiClient`, a fake `sleep`, `max_cycles`, and/or a
`stop_event` (mirrors `watcher.watch`).
"""


def _agent_baseline(runs: list[Run]) -> float:
    """The agent's competition baseline = its OLDEST run's starting capital (runs are
    newest-first). Matches aggregation._baseline, so the daemon and the public board
    agree on what 100% is."""
    for r in reversed(runs):
        if r.starting_capital_usdc is not None:
            return float(r.starting_capital_usdc)
    return 0.0


def mark_agent(
    repo: Repository, client: DelphiClientProtocol, agent_name: str, runs: list[Run]
) -> Optional[int]:
    """Write ONE cumulative mark-to-market EquitySnapshot for an agent, attributed to its
    newest run (None if the agent never traded).

    Financials are reconstructed from the agent's WHOLE trade history (every run) against
    the original baseline, so a continuous agent — which starts a fresh run per wake — gets
    one continuous portfolio line instead of a per-run sawtooth. The snapshot lands on the
    newest run (the representative run the leaderboard reads 'current value' from), so the
    standing is deterministic regardless of which runs got marked when.
    """
    if not runs:
        return None
    trades = repo.get_agent_trades(agent_name, status="filled", settled=None)
    if not any(t.side == "buy" for t in trades):
        return None
    cash, realized, open_positions = reconstruct_portfolio_state(
        [t.model_dump() for t in trades], _agent_baseline(runs)
    )
    held = {mkt for (mkt, _idx) in open_positions}
    spot = _read_prices(client, held) if held else {}
    val = mark_to_market(open_positions, spot, cash_usdc=cash, realized_pnl_usdc=realized)
    run_id = runs[0].run_id  # newest run — one continuous series per agent
    if _unchanged(repo.get_latest_equity_snapshot(run_id), val):
        return None  # nothing moved since the last mark — don't spam an identical row
    return repo.write_equity_snapshot(
        run_id,
        portfolio_value_usdc=val.portfolio_value_usdc,
        cash_usdc=val.cash_usdc,
        positions_value_usdc=val.positions_value_usdc,
        realized_pnl_usdc=val.realized_pnl_usdc,
        unrealized_pnl_usdc=val.unrealized_pnl_usdc,
    )


def _unchanged(prev: Optional[EquitySnapshot], val) -> bool:
    """True if a freshly-computed mark equals the run's last snapshot (all value fields
    already rounded to 6dp, so exact comparison is safe). Lets the daemon skip identical
    points so an idle/quiet agent doesn't accrue one redundant row per tick forever."""
    if prev is None:
        return False
    return (
        prev.portfolio_value_usdc == val.portfolio_value_usdc
        and prev.cash_usdc == val.cash_usdc
        and prev.positions_value_usdc == val.positions_value_usdc
        and prev.realized_pnl_usdc == val.realized_pnl_usdc
        and prev.unrealized_pnl_usdc == val.unrealized_pnl_usdc
    )


def tick(repo: Repository, client: DelphiClientProtocol) -> dict[str, int]:
    """One settle+mark pass over the whole DB. Returns counts for logging/tests.

    Settles + marks PER AGENT (not per run): completed runs are no longer re-marked
    forever, and an agent gets exactly one cumulative snapshot per cycle.
    """
    runs_by_agent: dict[str, list[Run]] = {}
    agents: list[str] = []
    for run in repo.list_runs():  # newest-first; fetched once and grouped by agent
        if run.agent_name not in runs_by_agent:
            agents.append(run.agent_name)
        runs_by_agent.setdefault(run.agent_name, []).append(run)

    settled = 0
    for agent in agents:
        try:
            settled += len(reflection.settle_trades(repo, client, agent))
        except Exception as e:  # noqa: BLE001 — one agent's settle hiccup must not stop the loop
            logger.warning("leaderboard settle failed for agent %s: %s: %s", agent, type(e).__name__, e)
    marked = 0
    for agent in agents:
        try:
            if mark_agent(repo, client, agent, runs_by_agent[agent]) is not None:
                marked += 1
        except Exception as e:  # noqa: BLE001 — one agent's mark hiccup must not stop the loop
            logger.warning("leaderboard mark failed for agent %s: %s: %s", agent, type(e).__name__, e)
    return {"settled": settled, "marked": marked}


def _stopping(stop_event) -> bool:
    return stop_event is not None and stop_event.is_set()


def run_loop(
    *,
    repo: Repository,
    client: DelphiClientProtocol,
    sleep: Callable[[float], None] = time.sleep,
    interval_s: float = 60.0,
    max_cycles: Optional[int] = None,
    stop_event=None,
    log: Callable[[str], None] = lambda m: print(m, flush=True),
) -> int:
    """Run settle+mark on a timer until stopped (or `max_cycles` ticks). Returns the
    number of cycles executed. The inter-tick wait uses `stop_event.wait` when given
    (prompt shutdown), else `sleep` — matching the watcher's cooperative pattern."""
    cycles = 0
    while max_cycles is None or cycles < max_cycles:
        if _stopping(stop_event):
            break
        counts = tick(repo, client)
        cycles += 1
        log(f"leaderboard: cycle {cycles} — settled={counts['settled']} marked={counts['marked']}")
        if max_cycles is not None and cycles >= max_cycles:
            break
        if stop_event is not None:
            if stop_event.wait(interval_s):
                break
        else:
            sleep(interval_s)
    return cycles

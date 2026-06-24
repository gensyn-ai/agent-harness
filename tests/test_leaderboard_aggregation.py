"""Leaderboard aggregation — multi-run correctness, fully offline.

Covers the cases that bite an agent with MORE THAN ONE run (continuous mode starts a
fresh run per wake): the 'current' standing must follow the newest run, and an open
position from an older run must still be marked.
"""
import textwrap
from datetime import datetime, timedelta, timezone

from harness.config import load_config
from harness.leaderboard.aggregation import summarize_leaderboard
from harness.store.db import make_engine
from harness.store.repository import Repository

MINIMAL = """
agent: {{name: {name}}}
mode: paper
model: {{model_identifier: test/model}}
scaffold: {{archetype: single_market_analyst}}
risk: {{max_trade_usdc: 5, max_position_per_market_usdc: 20, starting_capital_usdc: 10000}}
"""


def _cfg(tmp_path, name):
    p = tmp_path / f"{name}.yaml"
    p.write_text(textwrap.dedent(MINIMAL.format(name=name)))
    return load_config(p)


def test_current_value_comes_from_newest_run_not_max_ts(tmp_path):
    # The daemon marks every run, so an OLD run can carry a snapshot with a later ts than
    # the active run's. 'Current value' must still follow the newest (representative) run.
    repo = Repository(make_engine(":memory:"))
    cfg = _cfg(tmp_path, "alpha")
    t0 = datetime(2026, 1, 1, tzinfo=timezone.utc)

    run1 = repo.start_run(cfg, "test/model", starting_capital_usdc=10_000.0)  # older
    repo.write_equity_snapshot(
        run1, portfolio_value_usdc=12_000.0, cash_usdc=12_000.0, positions_value_usdc=0.0,
        realized_pnl_usdc=2000.0, unrealized_pnl_usdc=0.0, ts=t0 + timedelta(hours=1),
    )
    run2 = repo.start_run(cfg, "test/model", starting_capital_usdc=10_000.0)  # newer/active
    repo.write_equity_snapshot(
        run2, portfolio_value_usdc=9_000.0, cash_usdc=9_000.0, positions_value_usdc=0.0,
        realized_pnl_usdc=-1000.0, unrealized_pnl_usdc=0.0, ts=t0 + timedelta(hours=2),
    )
    # Daemon re-marks the OLD run AFTER run2's latest snapshot (the bug scenario: max ts
    # belongs to a stale run).
    repo.write_equity_snapshot(
        run1, portfolio_value_usdc=12_500.0, cash_usdc=12_500.0, positions_value_usdc=0.0,
        realized_pnl_usdc=2500.0, unrealized_pnl_usdc=0.0, ts=t0 + timedelta(hours=3),
    )

    row = next(r for r in summarize_leaderboard(repo) if r.agent_name == "alpha")
    assert row.run_id == run2            # representative = newest run
    assert row.current_value_usdc == 9_000.0   # NOT the stale old run's later-ts 12500
    assert row.pct_return == -10.0       # (9000 - 10000) / 10000
    assert len(row.series) == 3          # chart still shows the full cross-run history


def test_open_position_from_older_run_is_marked(tmp_path):
    # A position opened in an older run whose market the newest run never re-observed must
    # still be marked, by falling back through older runs for the latest observed spot.
    repo = Repository(make_engine(":memory:"))
    cfg = _cfg(tmp_path, "alpha")
    OLD = "0x" + "a" * 40
    NEW = "0x" + "b" * 40

    run1 = repo.start_run(cfg, "test/model", starting_capital_usdc=10_000.0)
    repo.write_step(
        run1, step_idx=0, action_type="buy",
        observation={"markets": [{"id": OLD, "spot_prices": [0.6, 0.4]}]},
        trade={
            "market_address": OLD, "outcome_idx": 0, "side": "buy", "shares": 10.0,
            "fill_usdc": 5.0, "mode": "paper", "status": "filled",
            "market_question": "Will X?", "outcome_label": "Yes",
        },
    )
    run2 = repo.start_run(cfg, "test/model", starting_capital_usdc=10_000.0)
    repo.write_step(  # newer run observes a DIFFERENT market only
        run2, step_idx=0, action_type="hold",
        observation={"markets": [{"id": NEW, "spot_prices": [0.5, 0.5]}]},
    )

    row = next(r for r in summarize_leaderboard(repo) if r.agent_name == "alpha")
    pos = next(p for p in row.open_positions if p.market_address == OLD.lower())
    assert pos.mark_price == 0.6                       # from the older run's observed spot
    assert abs(pos.value_usdc - 6.0) < 1e-6            # 10 shares * 0.6
    assert abs(pos.unrealized_pnl_usdc - 1.0) < 1e-6   # 6.0 value - 5.0 cost

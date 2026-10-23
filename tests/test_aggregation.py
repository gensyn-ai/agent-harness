from harness.aggregation import history_for_config, summarize_by_config
from harness.config import load_config
from harness.leaderboard.aggregation import summarize_leaderboard
from harness.metrics import compute_run_metrics
from harness.store.db import make_engine
from harness.store.repository import Repository

EXAMPLE = "configs/example.testnet.yaml"


def _seed_two_runs_same_config():
    cfg = load_config(EXAMPLE)
    cfg.model.model_identifier = "m"
    repo = Repository(make_engine(":memory:"))
    for _ in range(2):
        rid = repo.start_run(cfg, "m")
        repo.write_step(
            rid,
            step_idx=0,
            action_type="buy",
            trade={
                "market_address": "0xM",
                "outcome_idx": 0,
                "side": "buy",
                "shares": 10.0,
                "fill_usdc": 5.0,
                "mode": "paper",
                "simulated": True,
                "status": "filled",
            },
        )
        t = repo.get_trades_for_run(rid)[0]
        repo.update_trade_settlement(
            t.trade_id, market_settled=True, winning_outcome_idx=0, won=True, payout_usdc=10.0
        )
        repo.finalize_run(rid, "completed", pnl=5.0)
    return repo


def test_summarize_groups_runs_by_config():
    repo = _seed_two_runs_same_config()
    summaries = summarize_by_config(repo)
    assert len(summaries) == 1
    row = summaries[0]
    assert row.runs == 2
    assert row.total_trades == 2
    assert row.settled_trades == 2
    assert row.won_trades == 2
    assert row.win_rate == 1.0
    assert row.last_pnl_usdc == 10.0
    assert row.archetype == "single_market_analyst"
    assert len(row.run_ids) == 2


def test_summarize_empty_db_is_empty():
    repo = Repository(make_engine(":memory:"))
    assert summarize_by_config(repo) == []


def test_summarize_pnl_is_cumulative_not_latest_run_only():
    """A 2-step latest run with no PnL must not hide earlier settled P&L on the fleet row."""
    cfg = load_config(EXAMPLE)
    cfg.model.model_identifier = "m"
    repo = Repository(make_engine(":memory:"))
    first = repo.start_run(cfg, "m")
    repo.write_step(
        first,
        step_idx=0,
        action_type="buy",
        trade={
            "market_address": "0xM",
            "outcome_idx": 0,
            "side": "buy",
            "shares": 10.0,
            "fill_usdc": 5.0,
            "mode": "paper",
            "simulated": True,
            "status": "filled",
        },
    )
    t = repo.get_trades_for_run(first)[0]
    repo.update_trade_settlement(
        t.trade_id, market_settled=True, winning_outcome_idx=0, won=True, payout_usdc=10.0
    )
    repo.finalize_run(first, "completed", pnl=5.0)
    latest = repo.start_run(cfg, "m")
    repo.write_step(latest, step_idx=0, action_type="hold")
    repo.write_step(latest, step_idx=1, action_type="hold")
    repo.finalize_run(latest, "completed", pnl=None)

    row = summarize_by_config(repo)[0]
    assert row.runs == 2
    assert row.last_run_id == latest
    assert row.last_pnl_usdc == 5.0
    assert row.last_pnl_usdc != 0

    hist = history_for_config(repo, cfg.config_hash())
    assert hist is not None
    # The empty latest wake must not zero the record the fleet row is showing.
    assert hist["metrics"].realized_pnl_usdc == 5.0
    assert hist["metrics"].trades == 1
    assert hist["metrics"].win_rate == 1.0
    assert hist["trade_count"] == 1
    assert hist["step_count"] == 3


def test_win_rate_is_wins_over_resolved_and_every_view_agrees():
    """Sells, buys closed by a sell, and open bets are not settled wins or losses."""
    cfg = load_config(EXAMPLE)
    cfg.model.model_identifier = "m"
    repo = Repository(make_engine(":memory:"))
    base = {"outcome_idx": 0, "shares": 10.0, "fill_usdc": 5.0, "mode": "paper",
            "simulated": True, "status": "filled"}
    # (side, settlement written later): resolved win, resolved loss, a buy closed by a
    # sell (booked without a winner), the profitable sell itself, and an open buy.
    rows = [
        ("buy", "0xA", dict(market_settled=True, winning_outcome_idx=0, won=True, payout_usdc=10.0)),
        ("buy", "0xB", dict(market_settled=True, winning_outcome_idx=1, won=False, payout_usdc=0.0)),
        ("buy", "0xC", dict(market_settled=True, winning_outcome_idx=None, won=None, payout_usdc=5.0)),
        ("sell", "0xC", dict(market_settled=True, winning_outcome_idx=None, won=True, payout_usdc=5.0)),
        ("buy", "0xD", None),
    ]
    runs = []
    for wake in range(2):
        rid = repo.start_run(cfg, "m")
        runs.append(rid)
        for i, (side, market, settle) in enumerate(rows if wake == 0 else rows[:1]):
            repo.write_step(rid, step_idx=i, action_type=side,
                            trade={**base, "side": side, "market_address": f"{market}{wake}"})
            if settle:
                t = repo.get_trades_for_run(rid)[-1]
                repo.update_trade_settlement(t.trade_id, **settle)
        repo.finalize_run(rid, "completed", pnl=None)

    fleet = summarize_by_config(repo)[0]
    record = history_for_config(repo, cfg.config_hash())["metrics"]
    board = summarize_leaderboard(repo)[0]
    for view in (fleet, record, board):
        assert (view.won_trades, view.settled_trades, view.win_rate) == (2, 3, 2 / 3)
    wake0 = compute_run_metrics(repo, runs[0])
    assert (wake0.won_trades, wake0.settled_trades, wake0.win_rate) == (1, 2, 0.5)

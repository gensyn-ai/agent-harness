from harness.aggregation import summarize_by_config
from harness.config import load_config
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
    assert row.last_pnl_usdc == 5.0
    assert row.archetype == "single_market_analyst"
    assert len(row.run_ids) == 2


def test_summarize_empty_db_is_empty():
    repo = Repository(make_engine(":memory:"))
    assert summarize_by_config(repo) == []

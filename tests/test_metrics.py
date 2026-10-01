from harness.metrics import (
    ScoredDecision,
    brier_score,
    calibration_bins,
    equity_curve,
    extract_settled_decisions,
    max_drawdown,
    metrics_from_trajectory,
    realized_pnl,
    sharpe,
)

"""
Pure metric math, exercised with plain dict fixtures (the shape the API serves).
"""


def _trade(tid, idx, fill, payout, won, *, settled=True, status="filled", step_id=None, market="0xM"):
    return {
        "trade_id": tid,
        "step_id": step_id,
        "status": status,
        "market_address": market,
        "outcome_idx": idx,
        "fill_usdc": fill,
        "payout_usdc": payout,
        "won": won,
        "market_settled": settled,
        "winning_outcome_idx": (idx if won else 1 - idx) if settled and won is not None else None,
        "created_at": f"2026-06-14T00:00:0{tid}",
    }


def test_realized_pnl_and_equity_and_drawdown():
    trades = [_trade(1, 0, 5, 10, True), _trade(2, 1, 4, 0, False)]
    assert realized_pnl(trades) == 1.0
    curve = equity_curve(trades)
    assert [p.cumulative_pnl for p in curve] == [5.0, 1.0]
    # peak 5 -> trough 1 => drawdown 4
    assert max_drawdown(curve) == 4.0


def test_drawdown_underwater_from_start():
    # A losing first bet is a drawdown from the 0 baseline.
    trades = [_trade(1, 0, 5, 0, False)]
    assert max_drawdown(equity_curve(trades)) == 5.0


def test_sharpe_edge_cases():
    assert sharpe([1.0]) is None          # need >= 2
    assert sharpe([2.0, 2.0]) is None     # zero variance
    assert sharpe([1.0, 3.0]) is not None


def test_brier_uses_agent_estimate_for_bet_outcome():
    trades = [_trade(1, 0, 5, 10, True, step_id=10), _trade(2, 1, 4, 0, False, step_id=11)]
    steps = {
        10: {"action_params_json": {"estimates": {"0": 0.7, "1": 0.3}}},
        11: {"action_params_json": {"estimates": {"0": 0.4, "1": 0.6}}},
    }
    decs = extract_settled_decisions(trades, steps)
    assert [d.source for d in decs] == ["agent", "agent"]
    assert decs[0].p == 0.7 and decs[0].won is True
    assert decs[1].p == 0.6 and decs[1].won is False
    assert brier_score(decs) == round(((0.7 - 1) ** 2 + (0.6 - 0) ** 2) / 2, 6)


def test_extract_falls_back_to_implied_when_no_estimate():
    trades = [_trade(1, 0, 5, 10, True, step_id=10)]
    steps = {
        10: {
            "action_params_json": {},
            "observation_json": {"markets": [{"id": "0xM", "implied_probabilities": [0.55, 0.45]}]},
        }
    }
    decs = extract_settled_decisions(trades, steps)
    assert decs[0].source == "implied" and decs[0].p == 0.55


def test_calibration_bins_placement():
    decs = [
        ScoredDecision(p=0.7, won=True, source="agent"),
        ScoredDecision(p=0.62, won=False, source="agent"),
    ]
    bins = calibration_bins(decs)
    assert bins[7].count == 1 and bins[7].observed == 1.0  # 0.7 -> bin 7
    assert bins[6].count == 1 and bins[6].observed == 0.0  # 0.62 -> bin 6
    # p == 1.0 must land in the top bin, not overflow.
    top = calibration_bins([ScoredDecision(p=1.0, won=True, source="agent")])
    assert top[9].count == 1


def test_metrics_from_trajectory_excludes_unsettled_from_realized():
    run = {"run_id": "r", "mode": "paper", "status": "completed", "final_pnl_usdc": 1.0}
    trades = [
        _trade(1, 0, 5, 10, True, step_id=10),
        _trade(2, 1, 4, 0, False, step_id=11),
        _trade(3, 0, 3, None, None, settled=False),  # filled but not settled
    ]
    steps = {
        10: {"action_params_json": {"estimates": {"0": 0.7}}},
        11: {"action_params_json": {"estimates": {"1": 0.6}}},
    }
    m = metrics_from_trajectory(run, trades, steps)
    assert m.trades == 3
    assert m.settled_trades == 2
    assert m.won_trades == 1
    assert m.realized_pnl_usdc == 1.0
    assert m.n_scored == 2 and m.n_agent_estimates == 2
    assert m.brier is not None
    assert m.final_pnl_usdc == 1.0


def test_early_sell_is_realized_pnl_not_a_win():
    """A profitable sell on a still-open market banks P&L but says nothing about how
    the market resolves, so it must not count as a settled win or feed Brier."""
    run = {"run_id": "r", "mode": "live", "status": "running", "final_pnl_usdc": None}
    sell = {
        "trade_id": 1,
        "step_id": 10,
        "status": "filled",
        "side": "sell",
        "market_address": "0xM",
        "outcome_idx": 0,
        "fill_usdc": 1.00,
        "payout_usdc": 0.92,
        "won": True,
        "market_settled": True,
        "winning_outcome_idx": None,
    }
    m = metrics_from_trajectory(run, [sell], {10: {"action_params_json": {"estimates": {"0": 0.9}}}})
    assert m.realized_pnl_usdc == 0.08
    assert m.settled_trades == 0 and m.won_trades == 0 and m.win_rate is None
    assert m.n_scored == 0 and m.brier is None

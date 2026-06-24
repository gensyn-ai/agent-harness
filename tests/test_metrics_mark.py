from harness.metrics import mark_to_market, open_positions_from_trades

"""
Mark-to-market helpers, exercised with plain dict fixtures — the only
money-model-agnostic path (reconstruct positions + cost basis from Trade rows).
"""


def _trade(tid, idx, shares, fill, *, side="buy", status="filled", settled=None, market="0xM"):
    return {
        "trade_id": tid,
        "side": side,
        "status": status,
        "market_address": market,
        "outcome_idx": idx,
        "shares": shares,
        "fill_usdc": fill,
        "market_settled": settled,
    }


def test_open_positions_aggregates_filled_unsettled_buys():
    trades = [
        _trade(1, 0, 10.0, 6.0),
        _trade(2, 0, 5.0, 3.0),                 # same (market, outcome) -> aggregated
        _trade(3, 1, 4.0, 2.0, market="0xN"),
    ]
    pos = open_positions_from_trades(trades)
    assert pos[("0xm", 0)] == {"shares": 15.0, "cost_usdc": 9.0}
    assert pos[("0xn", 1)] == {"shares": 4.0, "cost_usdc": 2.0}


def test_open_positions_excludes_settled_rejected_and_sells():
    trades = [
        _trade(1, 0, 10.0, 6.0, settled=True),   # realized already
        _trade(2, 0, 10.0, 6.0, status="rejected"),
        _trade(3, 0, 10.0, 6.0, side="sell"),
        _trade(4, 1, 3.0, 2.0),                   # the only open one
    ]
    pos = open_positions_from_trades(trades)
    assert list(pos.keys()) == [("0xm", 1)]


def test_mark_to_market_values_and_unrealized():
    positions = {("0xm", 0): {"shares": 10.0, "cost_usdc": 6.0}}
    spot = {"0xm": [0.8, 0.2]}                    # outcome 0 now marks at 0.8
    val = mark_to_market(positions, spot, cash_usdc=100.0, realized_pnl_usdc=2.0)
    assert val.positions_value_usdc == 8.0       # 10 * 0.8
    assert val.portfolio_value_usdc == 108.0     # cash + positions
    assert val.unrealized_pnl_usdc == 2.0        # 8 marked - 6 cost
    assert val.realized_pnl_usdc == 2.0


def test_mark_to_market_skips_positions_without_spot():
    positions = {
        ("0xm", 0): {"shares": 10.0, "cost_usdc": 6.0},
        ("0xn", 0): {"shares": 5.0, "cost_usdc": 4.0},   # no spot for 0xn -> skipped
    }
    spot = {"0xm": [0.5, 0.5]}
    val = mark_to_market(positions, spot, cash_usdc=50.0, realized_pnl_usdc=0.0)
    assert val.positions_value_usdc == 5.0       # only 0xm marked (10 * 0.5)
    assert val.portfolio_value_usdc == 55.0
    assert val.unrealized_pnl_usdc == -1.0       # 5 marked - 6 cost (unpriced cost excluded)

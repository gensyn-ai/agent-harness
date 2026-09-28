"""Risk gate tests."""

from harness import risk
from harness.config import load_config
from harness.llm.base import Decision
from tests.test_config import EXAMPLE


def _cfg():
    return load_config(EXAMPLE)  # max_trade=5, max_pos=20, max_buys=3, max_sells=-1, slippage=2


def _buy(size):
    return Decision(action="buy", market_address="0x1", outcome_idx=0, size_usdc=size)


def test_caps_to_max_trade():
    rr = risk.enforce(_buy(50), _cfg(), available_usdc=1000, current_position_usdc=0, buys_done=0)
    assert rr.approved and rr.size_usdc == 5.0
    assert rr.slippage_pct == 2.0


def test_caps_to_available_budget():
    rr = risk.enforce(_buy(5), _cfg(), available_usdc=3.0, current_position_usdc=0, buys_done=0)
    assert rr.approved and rr.size_usdc == 3.0


def test_caps_to_position_room():
    rr = risk.enforce(_buy(5), _cfg(), available_usdc=1000, current_position_usdc=18.0, buys_done=0)
    assert rr.approved and rr.size_usdc == 2.0  # 20 - 18 room


def test_rejects_when_position_full():
    rr = risk.enforce(_buy(5), _cfg(), available_usdc=1000, current_position_usdc=20.0, buys_done=0)
    assert not rr.approved and rr.code == "position_full"
    assert "max_position_per_market_usdc" in (rr.reason or "")


def test_empty_budget_is_distinct_from_a_full_market():
    rr = risk.enforce(_buy(5), _cfg(), available_usdc=0.0, current_position_usdc=0.0, buys_done=0)
    assert not rr.approved and rr.code == "insufficient_funds"


def test_dust_request_is_rejected_below_the_minimum():
    rr = risk.enforce(
        _buy(0.001), _cfg(), available_usdc=1000, current_position_usdc=0.0, buys_done=0
    )
    assert not rr.approved and rr.code == "below_minimum"


def test_rejects_at_max_buys():
    rr = risk.enforce(_buy(5), _cfg(), available_usdc=1000, current_position_usdc=0, buys_done=3)
    assert not rr.approved and "max_buys" in (rr.reason or "")


def test_unlimited_max_buys_never_caps_on_count():
    cfg = _cfg()
    cfg.risk.max_buys = -1  # unlimited
    rr = risk.enforce(_buy(5), cfg, available_usdc=1000, current_position_usdc=0, buys_done=999)
    assert rr.approved and rr.size_usdc == 5.0


def test_max_open_markets_blocks_only_a_new_market():
    cfg = _cfg()
    cfg.risk.max_open_markets = 2

    blocked = risk.enforce(
        _buy(5),
        cfg,
        available_usdc=1000,
        current_position_usdc=0,
        buys_done=0,
        current_open_markets=2,
        target_market_is_open=False,
    )
    assert not blocked.approved
    assert blocked.code == "max_open_markets"

    # Capacity limits breadth, not depth: adding to either existing market remains
    # legal and is still bounded by max_position_per_market_usdc.
    existing = risk.enforce(
        _buy(5),
        cfg,
        available_usdc=1000,
        current_position_usdc=10,
        buys_done=0,
        current_open_markets=2,
        target_market_is_open=True,
    )
    assert existing.approved and existing.size_usdc == 5.0


def test_unlimited_open_markets_preserves_existing_behavior():
    cfg = _cfg()
    cfg.risk.max_open_markets = -1
    rr = risk.enforce(
        _buy(5),
        cfg,
        available_usdc=1000,
        current_position_usdc=0,
        buys_done=0,
        current_open_markets=999,
        target_market_is_open=False,
    )
    assert rr.approved


def test_rejects_zero_budget():
    rr = risk.enforce(_buy(5), _cfg(), available_usdc=0.0, current_position_usdc=0, buys_done=0)
    assert not rr.approved


def _sell(size):
    return Decision(action="sell", market_address="0x1", outcome_idx=0, size_usdc=size)


def test_sell_caps_to_position_mark():
    rr = risk.enforce_sell(
        _sell(50), _cfg(), held_shares=10.0, position_mark_usdc=4.0, sells_done=0
    )
    assert rr.approved and rr.size_usdc == 4.0  # mark, not max_trade (5)


def test_sell_rejects_with_no_position():
    rr = risk.enforce_sell(
        _sell(5), _cfg(), held_shares=0.0, position_mark_usdc=0.0, sells_done=0
    )
    assert not rr.approved and "position" in (rr.reason or "")


def test_sell_unlimited_by_default_ignores_buy_count():
    # Default max_sells=-1: many prior buys must not block a sell.
    rr = risk.enforce_sell(
        _sell(5), _cfg(), held_shares=10.0, position_mark_usdc=4.0, sells_done=99
    )
    assert rr.approved and rr.size_usdc == 4.0


def test_sell_respects_max_sells():
    cfg = _cfg()
    cfg.risk.max_sells = 2
    rr = risk.enforce_sell(
        _sell(5), cfg, held_shares=10.0, position_mark_usdc=4.0, sells_done=2
    )
    assert not rr.approved and "max_sells" in (rr.reason or "")

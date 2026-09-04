"""Risk gate tests."""

from harness import risk
from harness.config import load_config
from harness.llm.base import Decision
from tests.test_config import EXAMPLE


def _cfg():
    return load_config(EXAMPLE)  # max_trade=5, max_pos=20, max_trades=3, slippage=2


def _buy(size):
    return Decision(action="buy", market_address="0x1", outcome_idx=0, size_usdc=size)


def test_caps_to_max_trade():
    rr = risk.enforce(_buy(50), _cfg(), available_usdc=1000, current_position_usdc=0, trades_done=0)
    assert rr.approved and rr.size_usdc == 5.0
    assert rr.slippage_pct == 2.0


def test_caps_to_available_budget():
    rr = risk.enforce(_buy(5), _cfg(), available_usdc=3.0, current_position_usdc=0, trades_done=0)
    assert rr.approved and rr.size_usdc == 3.0


def test_caps_to_position_room():
    rr = risk.enforce(_buy(5), _cfg(), available_usdc=1000, current_position_usdc=18.0, trades_done=0)
    assert rr.approved and rr.size_usdc == 2.0  # 20 - 18 room


def test_rejects_when_position_full():
    rr = risk.enforce(_buy(5), _cfg(), available_usdc=1000, current_position_usdc=20.0, trades_done=0)
    assert not rr.approved and "room" in (rr.reason or "")


def test_rejects_at_max_trades():
    rr = risk.enforce(_buy(5), _cfg(), available_usdc=1000, current_position_usdc=0, trades_done=3)
    assert not rr.approved and "max_trades" in (rr.reason or "")


def test_unlimited_max_trades_never_caps_on_count():
    cfg = _cfg()
    cfg.risk.max_trades = -1  # unlimited
    rr = risk.enforce(_buy(5), cfg, available_usdc=1000, current_position_usdc=0, trades_done=999)
    assert rr.approved and rr.size_usdc == 5.0


def test_rejects_zero_budget():
    rr = risk.enforce(_buy(5), _cfg(), available_usdc=0.0, current_position_usdc=0, trades_done=0)
    assert not rr.approved


def _sell(size):
    return Decision(action="sell", market_address="0x1", outcome_idx=0, size_usdc=size)


def test_sell_caps_to_position_mark():
    rr = risk.enforce_sell(
        _sell(50), _cfg(), held_shares=10.0, position_mark_usdc=4.0, trades_done=0
    )
    assert rr.approved and rr.size_usdc == 4.0  # mark, not max_trade (5)


def test_sell_rejects_with_no_position():
    rr = risk.enforce_sell(
        _sell(5), _cfg(), held_shares=0.0, position_mark_usdc=0.0, trades_done=0
    )
    assert not rr.approved and "position" in (rr.reason or "")


def test_sell_respects_max_trades():
    rr = risk.enforce_sell(
        _sell(5), _cfg(), held_shares=10.0, position_mark_usdc=4.0, trades_done=3
    )
    assert not rr.approved and "max_trades" in (rr.reason or "")

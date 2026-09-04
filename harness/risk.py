from dataclasses import dataclass

from harness.config import HarnessConfig
from harness.llm.base import Decision

"""
Pre-trade risk gate.

Called before any fill (paper or testnet). Limits live in Python so they're
testable and shared across modes — the sidecar executes, it does not police.
"""


MIN_TRADE_USDC = 0.01  # below this, a "trade" is dust; reject instead.


@dataclass
class RiskResult:
    approved: bool
    size_usdc: float = 0.0
    slippage_pct: float = 0.0
    reason: str | None = None


def enforce(
    decision: Decision,
    config: HarnessConfig,
    *,
    available_usdc: float,
    current_position_usdc: float,
    trades_done: int,
) -> RiskResult:
    """Cap buy size to limits + budget + per-market room; clamp slippage; reject when full."""
    if decision.action == "sell":
        raise ValueError("use enforce_sell for sell decisions")

    risk = config.risk

    if risk.max_trades >= 0 and trades_done >= risk.max_trades:
        return RiskResult(False, reason=f"max_trades ({risk.max_trades}) reached")

    requested = decision.size_usdc or 0.0
    if requested <= 0:
        return RiskResult(False, reason="non-positive size requested")

    size = min(requested, risk.max_trade_usdc)          # per-trade cap
    size = min(size, max(0.0, available_usdc))           # remaining budget/balance
    room = max(0.0, risk.max_position_per_market_usdc - current_position_usdc)
    size = min(size, room)                               # per-market position cap

    if size < MIN_TRADE_USDC:
        return RiskResult(
            False,
            reason=(
                "no room after caps "
                f"(requested={requested}, available={available_usdc:.4f}, "
                f"position_room={room:.4f})"
            ),
        )

    return RiskResult(True, size_usdc=round(size, 6), slippage_pct=risk.slippage_pct)


def enforce_sell(
    decision: Decision,
    config: HarnessConfig,
    *,
    held_shares: float,
    position_mark_usdc: float,
    trades_done: int,
) -> RiskResult:
    """Cap sell notional to max_trade and held mark; reject when nothing is held."""
    risk = config.risk

    if risk.max_trades >= 0 and trades_done >= risk.max_trades:
        return RiskResult(False, reason=f"max_trades ({risk.max_trades}) reached")

    if held_shares <= 0 or position_mark_usdc <= 0:
        return RiskResult(False, reason="no open position to sell")

    requested = decision.size_usdc or 0.0
    if requested <= 0:
        return RiskResult(False, reason="non-positive size requested")

    # size_usdc = approx USDC notional to exit (full exit when >= mark).
    size = min(requested, risk.max_trade_usdc, position_mark_usdc)

    if size < MIN_TRADE_USDC:
        return RiskResult(
            False,
            reason=(
                "sell size below minimum after caps "
                f"(requested={requested}, mark={position_mark_usdc:.4f})"
            ),
        )

    return RiskResult(True, size_usdc=round(size, 6), slippage_pct=risk.slippage_pct)

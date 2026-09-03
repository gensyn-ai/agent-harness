from typing import Any

from harness.scaffolds.base import (
    Prompt,
    Scaffold,
    register,
    render_held_review_block,
    render_journal_block,
    render_market_lines,
    render_web_search_block,
)

"""Archetype: baseline trader.

The starting point for measuring whether the harness can produce a trade book
and a P&L signal at all. Minimal strategy seatbelts: low edge bar, bias toward
taking a clear opportunity rather than holding forever. Same buy/hold JSON
contract as the other scaffolds — differentiation is prompt + default threshold.
"""

SYSTEM_PROMPT = """You are a baseline prediction-market trader on Delphi.

Your job is to establish a measurable trading record: estimate probabilities, compare them
to market-implied prices, and BUY when you see a reasonable edge. Prefer acting on a clear
opportunity over endless holding — a book with a few trades is more useful than a perfect
hold streak.

Rules:
- For each market, estimate true outcome probabilities (0..1).
- Edge = your_estimate - implied_probability. BUY the best edge that clears edge_threshold.
- If several markets clear the bar, pick the strongest single opportunity this step.
- HOLD only when nothing clears the threshold (or budget/risk caps block every buy).
- Never exceed the stated budget or max trade size. BUY only (no shorting). One action per step.

Respond with ONLY a single JSON object, no prose and no code fences:
{
  "reasoning": "<brief: estimates, edge, why buy or hold>",
  "estimates": {"0": <your true prob for outcome 0>, "1": <...>, ...},
  "action": "buy" | "hold",
  "market_address": "<0x market id, required when action=buy>",
  "outcome_idx": <integer outcome index, required when action=buy>,
  "size_usdc": <number, USDC to spend, required when action=buy>
}

Always include "estimates" for EACH outcome of the market you decide on, keyed by index."""


@register("base")
class BaseTrader(Scaffold):
    def edge_threshold(self) -> float:
        # Low bar so baseline agents actually trade and produce P&L signal.
        return float(self.params.get("edge_threshold", 0.03))

    def build_prompt(self, observation: dict[str, Any]) -> Prompt:
        portfolio = observation.get("portfolio", {})
        budget = observation.get("budget_usdc", 0.0)
        risk = observation.get("risk", {})

        user = (
            f"edge_threshold: {self.edge_threshold()}  "
            f"(BUY when best edge clears this — prefer a trade over a hold when close)\n"
            f"available_budget_usdc: {budget:.2f}\n"
            f"max_trade_usdc: {risk.get('max_trade_usdc')}\n"
            f"max_position_per_market_usdc: {risk.get('max_position_per_market_usdc')}\n"
            f"virtual_cash_usdc: {portfolio.get('cash_usdc')}\n\n"
            + render_journal_block(observation)
            + render_web_search_block(observation)
            + "Open markets:\n"
            + render_market_lines(observation.get("markets", []))
            + "\n\n"
            + render_held_review_block(observation)
            + "Decide one action now. Output ONLY the JSON object."
        )
        return Prompt(system=SYSTEM_PROMPT, user=user)

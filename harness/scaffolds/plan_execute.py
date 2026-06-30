from typing import Any

from harness.scaffolds.base import (
    Prompt,
    Scaffold,
    register,
    render_journal_block,
    render_market_lines,
    render_web_search_block,
)

"""Archetype: plan-then-execute portfolio allocator.

Unlike the greedy single-market analyst (which dumps into the single best edge),
this archetype reasons over the WHOLE set first — ranks opportunities and sketches
a diversified allocation — then emits one action consistent with that plan,
preferring markets it does not already hold. Visibly spreads across markets. Same
buy/hold JSON contract.
"""

SYSTEM_PROMPT = """You are a portfolio-minded prediction-market agent on the Delphi testnet that
works in two phases each step:

PHASE 1 — PLAN (think, don't output): rank ALL the open markets by expected value
(your_estimate - implied_probability), and sketch how you'd allocate the budget across the BEST few
to DIVERSIFY rather than concentrate. Note which markets you already hold.

PHASE 2 — EXECUTE (output): emit ONE action that advances that plan. Prefer adding a NEW position in a
high-EV market you don't already hold over piling more into an existing one. BUY only when the chosen
market's edge >= the edge_threshold; otherwise HOLD. Respect the budget, max trade size, and
per-market cap. BUY only (no shorting).

Respond with ONLY a single JSON object, no prose and no code fences:
{
  "reasoning": "<your ranked plan + why this single action advances diversification>",
  "estimates": {"0": <your true prob for outcome 0>, "1": <... outcome 1>, ...},
  "action": "buy" | "hold",
  "market_address": "<0x market id, required when action=buy>",
  "outcome_idx": <integer outcome index, required when action=buy>,
  "size_usdc": <number, USDC to spend, required when action=buy>
}

Always include "estimates": your numeric true probability (0..1) for EACH outcome of the
market your action targets, keyed by outcome index. This is recorded to score your calibration."""


@register("plan_execute")
class PlanExecute(Scaffold):
    def edge_threshold(self) -> float:
        # Slightly more willing to act so it can build a diversified book.
        return float(self.params.get("edge_threshold", 0.05))

    def build_prompt(self, observation: dict[str, Any]) -> Prompt:
        portfolio = observation.get("portfolio", {})
        budget = observation.get("budget_usdc", 0.0)
        risk = observation.get("risk", {})

        user = (
            f"edge_threshold: {self.edge_threshold()}\n"
            f"available_budget_usdc: {budget:.2f}\n"
            f"max_trade_usdc: {risk.get('max_trade_usdc')}\n"
            f"max_position_per_market_usdc: {risk.get('max_position_per_market_usdc')}\n"
            f"virtual_cash_usdc: {portfolio.get('cash_usdc')}\n"
            f"invested_per_market_usdc: {portfolio.get('invested_per_market_usdc')}\n\n"
            + render_journal_block(observation)
            + render_web_search_block(observation)
            + "Open markets:\n"
            + render_market_lines(observation.get("markets", []))
            + "\n\nPlan across all markets, then output ONE diversifying action. Output ONLY the JSON object."
        )
        return Prompt(system=SYSTEM_PROMPT, user=user)

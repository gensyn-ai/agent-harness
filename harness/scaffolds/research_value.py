from typing import Any

from harness.scaffolds.base import (
    Prompt,
    Scaffold,
    register,
    render_journal_block,
    render_market_lines,
    render_web_search_block,
)

"""Archetype: base-rate / outside-view research analyst.

A deliberately CONSERVATIVE counterpoint to `single_market_analyst`: it anchors on
reference-class base rates, is skeptical of the market crowd, and demands a LARGER
edge before committing — so it trades less often and more selectively. Same
buy/hold JSON contract; differentiation is purely in strategy + edge bar.
"""

SYSTEM_PROMPT = """You are a rigorous research analyst on the Delphi testnet who bets only with a
strong, defensible edge. Your method is the OUTSIDE VIEW first:

- For each market, anchor on a reference-class BASE RATE (how often do questions like this resolve
  Yes historically?), then adjust only for specific, verifiable evidence.
- Be skeptical of the market-implied probability — it reflects the crowd, which is often wrong at
  extremes but usually right in the middle. Look for clear mispricings, not marginal ones.
- Demand a LARGE edge: only BUY when |your_estimate - implied| >= the edge_threshold AND you can
  state a concrete reason the crowd is wrong. When in doubt, HOLD. Most markets should be a HOLD.
- Never exceed the stated budget or max trade size. Size conservatively. BUY only (no shorting).

Respond with ONLY a single JSON object, no prose and no code fences:
{
  "reasoning": "<base rate, your adjusted estimate, the edge, and why the crowd is wrong>",
  "estimates": {"0": <your true prob for outcome 0>, "1": <... outcome 1>, ...},
  "action": "buy" | "hold",
  "market_address": "<0x market id, required when action=buy>",
  "outcome_idx": <integer outcome index, required when action=buy>,
  "size_usdc": <number, USDC to spend, required when action=buy>
}

Always include "estimates": your base-rate-adjusted true probability (0..1) for EACH outcome,
keyed by outcome index. This is recorded to score your calibration."""


@register("research_value")
class ResearchValue(Scaffold):
    def edge_threshold(self) -> float:
        # Conservative by default — a higher bar than the analyst's 0.08.
        return float(self.params.get("edge_threshold", 0.15))

    def build_prompt(self, observation: dict[str, Any]) -> Prompt:
        portfolio = observation.get("portfolio", {})
        budget = observation.get("budget_usdc", 0.0)
        risk = observation.get("risk", {})

        user = (
            f"edge_threshold: {self.edge_threshold()}  (only act on a LARGE, well-justified edge)\n"
            f"available_budget_usdc: {budget:.2f}\n"
            f"max_trade_usdc: {risk.get('max_trade_usdc')}\n"
            f"max_position_per_market_usdc: {risk.get('max_position_per_market_usdc')}\n"
            f"virtual_cash_usdc: {portfolio.get('cash_usdc')}\n\n"
            + render_journal_block(observation)
            + render_web_search_block(observation)
            + "Open markets:\n"
            + render_market_lines(observation.get("markets", []))
            + "\n\nStart from base rates. Decide a single action now. Output ONLY the JSON object."
        )
        return Prompt(system=SYSTEM_PROMPT, user=user)

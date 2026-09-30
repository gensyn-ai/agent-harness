import json
from typing import Any

from harness.scaffolds.base import (
    DECISION_JSON_CONTRACT,
    Prompt,
    Scaffold,
    register,
    render_held_review_block,
    render_trade_permissions_block,
    render_web_search_block,
)

"""Archetype: value-betting single-market analyst.

observe -> reason -> trade -> log. Estimate the true probability of each outcome,
compare to the market-implied probability, and buy the outcome when the edge
clears `edge_threshold`; sell held positions when the edge flips; otherwise hold.
At most one trade per step.
"""

SYSTEM_PROMPT = f"""You are a disciplined prediction-market analyst running on the Delphi testnet.
Your job is value betting: estimate the TRUE probability of each market outcome, compare it to
the market-IMPLIED probability, and only trade when you have a real edge. Re-evaluate open
positions and SELL when the edge that justified the buy is gone (odds moved against you).
You may not short — only exit shares you already hold.

Rules:
- For each outcome, estimate its true probability (0..1).
- Compute edge = your_estimate - implied_probability for each outcome.
- If the best edge across outcomes is >= the edge_threshold, BUY that outcome.
- If you hold an outcome whose edge has turned negative / thesis broken, SELL it.
- Otherwise HOLD.
- Never exceed the stated budget or max trade size. Size positions sensibly within limits.
- One action per step.

{DECISION_JSON_CONTRACT}"""


@register("single_market_analyst")
class SingleMarketAnalyst(Scaffold):
    default_edge = 0.08
    summary = (
        "Value bettor. Estimates each outcome's true probability, then buys the single "
        "best edge it finds and acts readily; tends to concentrate rather than spread."
    )

    def edge_threshold(self) -> float:
        return float(self.params.get("edge_threshold", 0.08))

    def build_prompt(self, observation: dict[str, Any]) -> Prompt:
        markets = observation.get("markets", [])
        portfolio = observation.get("portfolio", {})
        budget = observation.get("budget_usdc", 0.0)
        risk = observation.get("risk", {})
        journal = (observation.get("journal") or "").strip()

        lines: list[str] = []
        for m in markets:
            lines.append(f"- market_address: {m['id']}")
            if m.get("question"):
                lines.append(f"  question: {m['question']}")
            outcomes = m.get("outcomes") or []
            implied = m.get("implied_probabilities") or []
            spot = m.get("spot_prices") or []
            for i, name in enumerate(outcomes):
                imp = implied[i] if i < len(implied) else None
                sp = spot[i] if i < len(spot) else None
                imp_s = f"{imp:.4f}" if isinstance(imp, (int, float)) else "n/a"
                sp_s = f"{sp:.4f}" if isinstance(sp, (int, float)) else "n/a"
                lines.append(
                    f"    outcome {i}: \"{name}\" — implied_prob={imp_s}, spot_price={sp_s} USDC/share"
                )
            pos = m.get("position")
            if pos:
                lines.append(f"  your_position_shares: {pos}")
            if m.get("buy_allowed") is False:
                lines.append(f"  BUY DISABLED: {m.get('buy_block_reason') or 'risk policy'}")
            elif m.get("position_room_usdc") is not None:
                lines.append(f"  buy_room_usdc: {m['position_room_usdc']}")
            # NOTE: market `metadata.model.prompt_context` is deliberately NOT injected.
            # On the live testnet it carries *settlement-judge* instructions ("output
            # exactly one and nothing else: Yes/No") that hijack the analyst into
            # non-JSON output. It's kept in the logged observation, not the prompt.

        user = (
            f"edge_threshold: {self.edge_threshold()}\n"
            f"available_budget_usdc: {budget:.2f}\n"
            f"max_trade_usdc: {risk.get('max_trade_usdc')}\n"
            f"max_position_per_market_usdc: {risk.get('max_position_per_market_usdc')}\n"
            f"virtual_cash_usdc: {portfolio.get('cash_usdc')}\n\n"
            + render_trade_permissions_block(observation)
            # Lessons curated from how past bets actually settled (won/lost). Empty on a
            # fresh agent, in which case the prompt is identical to the no-memory case.
            + (
                f"Your trading journal (lessons from past settled bets — weigh these):\n"
                f"{journal}\n\n"
                if journal
                else ""
            )
            + render_web_search_block(observation)
            + f"Open markets:\n" + ("\n".join(lines) if lines else "  (none)") + "\n\n"
            + render_held_review_block(observation)
            + "Decide a single action now. Output ONLY the JSON object."
        )
        return Prompt(system=SYSTEM_PROMPT, user=user)


# A tiny helper used by tests to craft a valid buy decision for a market.
def example_buy_decision(
    market_address: str,
    outcome_idx: int,
    size_usdc: float,
    estimates: dict[int, float] | None = None,
) -> str:
    decision: dict[str, Any] = {
        "reasoning": "estimated edge above threshold",
        "action": "buy",
        "market_address": market_address,
        "outcome_idx": outcome_idx,
        "size_usdc": size_usdc,
    }
    if estimates is not None:
        decision["estimates"] = estimates
    return json.dumps(decision)


def example_sell_decision(
    market_address: str,
    outcome_idx: int,
    size_usdc: float,
    estimates: dict[int, float] | None = None,
) -> str:
    decision: dict[str, Any] = {
        "reasoning": "edge gone; exiting position",
        "action": "sell",
        "market_address": market_address,
        "outcome_idx": outcome_idx,
        "size_usdc": size_usdc,
    }
    if estimates is not None:
        decision["estimates"] = estimates
    return json.dumps(decision)

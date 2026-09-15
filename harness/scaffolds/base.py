from abc import ABC, abstractmethod
from typing import Any, Callable, Optional

from pydantic import BaseModel

from harness.config import HarnessConfig
from harness.delphi.client import DelphiClientProtocol, Market
from harness.llm.base import Decision, parse_decision

"""
Scaffold ABC + archetype registry.
"""

class Prompt(BaseModel):
    system: str
    user: str


def render_market_lines(markets: list[dict[str, Any]]) -> str:
    """Human-readable market list with per-outcome implied/spot prices + positions."""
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
                f'    outcome {i}: "{name}" — implied_prob={imp_s}, spot_price={sp_s} USDC/share'
            )
        pos = m.get("position")
        if pos:
            lines.append(f"  your_position_shares: {pos}")
    return "\n".join(lines) if lines else "  (none)"


def render_journal_block(observation: dict[str, Any]) -> str:
    """The learned-journal block for the prompt, or '' when there are no lessons."""
    journal = (observation.get("journal") or "").strip()
    if not journal:
        return ""
    return f"Your trading journal (lessons from past settled bets — weigh these):\n{journal}\n\n"


def render_held_review_block(observation: dict[str, Any]) -> str:
    """Ask the model to give a one-line verdict on EACH currently-held position.

    The scaffolds emit a single decision per step — so without this the agent's other
    positions go uncommented even though they're in the prompt. Enumerating the held
    markets and requiring a short keep/exit note per position surfaces the agent's view
    of the whole book. When exiting, the model should emit action=sell. Returns '' when
    nothing is held.
    """
    held = [m for m in (observation.get("markets") or []) if m.get("position")]
    if not held:
        return ""
    lines = [f"  - {m.get('question') or m['id']} ({m['id']})" for m in held]
    return (
        "You currently hold these positions:\n"
        + "\n".join(lines)
        + "\n\nIn your \"reasoning\", give a one-line verdict on EACH held position above "
        "(keep or exit, and why) before stating your single action. If odds have moved "
        "against a held position (edge gone / thesis broken), prefer action=\"sell\" with "
        "size_usdc covering the notional you want to exit (use a large size to exit fully). "
        "Keep every note inside the reasoning string — still respond with ONLY the JSON "
        "object described above.\n\n"
    )


DECISION_JSON_CONTRACT = '''Respond with ONLY a single JSON object, no prose and no code fences:
{
  "reasoning": "<brief: estimates, edge, and why buy / sell / hold>",
  "estimates": {"0": <your true prob for outcome 0>, "1": <...>, ...},
  "action": "buy" | "sell" | "hold",
  "market_address": "<0x market id, required when action=buy or sell>",
  "outcome_idx": <integer outcome index, required when action=buy or sell>,
  "size_usdc": <number; USDC to spend on buy, or approx USDC notional to exit on sell>
}

Always include "estimates" for EACH outcome of the market you decide on, keyed by index.'''


def render_web_search_block(observation: dict[str, Any]) -> str:
    """Tell the model it may search the web — only when web search is enabled for this run."""
    if not observation.get("web_search"):
        return ""
    return (
        "Web search: you can look up current information. Use it ONLY when this outcome hinges "
        "on recent or breaking developments (elections, sports results, prices, ongoing events, "
        "anything likely after your training cutoff). For evergreen or already-known questions, "
        "do not search. After any research you MUST still respond with ONLY the JSON object "
        "described above; no prose, no source list outside the JSON.\n\n"
    )


class Scaffold(ABC):
    """Base archetype. Concrete archetypes override `build_prompt`."""

    name: str = "base"

    def __init__(self, config: HarnessConfig):
        self.config = config
        self.params: dict[str, Any] = dict(config.scaffold.params)

    def select_markets(self, client: DelphiClientProtocol) -> list[Market]:
        """Watchlist: explicit ids, or filtered/ranked open markets."""
        from harness.market_selection import select_filter_markets

        ms = self.config.market_selection
        if ms.mode == "explicit":
            return [client.get_market(mid, with_prices=True) for mid in ms.market_ids]
        return select_filter_markets(client, ms)

    @abstractmethod
    def build_prompt(self, observation: dict[str, Any]) -> Prompt: ...

    def parse_decision(self, raw_text: str) -> Optional[Decision]:
        return parse_decision(raw_text)


# Registry
REGISTRY: dict[str, type[Scaffold]] = {}


def register(name: str) -> Callable[[type[Scaffold]], type[Scaffold]]:
    def deco(cls: type[Scaffold]) -> type[Scaffold]:
        cls.name = name
        REGISTRY[name] = cls
        return cls

    return deco


def get_scaffold(config: HarnessConfig) -> Scaffold:
    archetype = config.scaffold.archetype
    cls = REGISTRY.get(archetype)
    if cls is None:
        raise KeyError(
            f"Unknown scaffold archetype '{archetype}'. Registered: {sorted(REGISTRY)}"
        )
    return cls(config)

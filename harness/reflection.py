import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from harness.config import HarnessConfig
from harness.delphi.client import DelphiClientProtocol, DelphiError, HttpDelphiClient
from harness.llm.base import LLMClient
from harness.store.models import Step, Trade
from harness.store.repository import Repository

"""
Agent memory: learn from settled trades and curate a bounded journal of lessons.

The learning signal is REALIZED — a bet is "won/lost" only once its market resolves
(asynchronously). 
"""

# A winning share redeems for ~1 USDC of collateral; a losing share for 0. The exact
# redeemed amount lives behind the /redeem route — this approximation is plenty
# for a learning signal.
_WINNING_SHARE_USDC = 1.0


@dataclass
class ReflectionOutcome:
    settled: int          # trades newly settled (won/lost determined) this pass
    reflected: int        # significant settled trades fed into the journal update
    called_llm: bool      # whether an LLM reflection call was made
    journal: Optional[str]  # path to the journal file (None if untouched)


# Journal file
def _safe_name(agent_name: str) -> str:
    """Filesystem-safe slug for an agent name."""
    slug = re.sub(r"[^A-Za-z0-9._-]+", "_", agent_name.strip()) or "agent"
    return slug


def journal_path(config: HarnessConfig) -> Path:
    """Resolve the journal path: config override, else <db dir>/journal/<agent>.journal.md."""
    if config.memory.journal_path:
        return Path(config.memory.journal_path)
    data_dir = Path(config.logging.sqlite_path).parent
    return data_dir / "journal" / f"{_safe_name(config.agent.name)}.journal.md"


def load_journal(config: HarnessConfig) -> str:
    """Current journal text for prompt injection, or '' if none exists."""
    p = journal_path(config)
    try:
        return p.read_text()
    except FileNotFoundError:
        return ""


def _write_journal(config: HarnessConfig, text: str) -> Path:
    p = journal_path(config)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    return p


# Settlement
def settle_trades(
    repo: Repository, client: DelphiClientProtocol, agent_name: str
) -> list[Trade]:
    """Backfill won/lost on the agent's filled-but-unsettled trades; return the
    ones that resolved this pass (with `won`/`payout_usdc` populated in-memory).

    Sells are settled at exit time (proceeds vs cost basis). This pass only
    resolves BUY trades against on-chain winning outcomes, reducing share counts
    by prior sells so exited size is not paid out again.
    """
    pending = repo.get_agent_trades(agent_name, status="filled", settled=False)
    pending_buys = [t for t in pending if t.side == "buy"]
    if not pending_buys:
        return []

    # Shares already exited via sells (all filled sells, including settled exits).
    sold_remaining: dict[tuple[str, int], float] = {}
    for t in repo.get_agent_trades(agent_name, status="filled", settled=None):
        if t.side != "sell":
            continue
        key = ((t.market_address or "").lower(), int(t.outcome_idx))
        sold_remaining[key] = sold_remaining.get(key, 0.0) + float(t.shares or 0.0)

    newly: list[Trade] = []
    # Cache per market — many trades share a few markets; avoid N identical get_market calls.
    market_cache: dict[str, int | None] = {}
    for t in pending_buys:
        mid = (t.market_address or "").lower()
        key = (mid, int(t.outcome_idx))
        buy_shares = float(t.shares or 0.0)
        sell_alloc = min(buy_shares, sold_remaining.get(key, 0.0))
        sold_remaining[key] = sold_remaining.get(key, 0.0) - sell_alloc
        open_shares = buy_shares - sell_alloc

        if open_shares <= 1e-12:
            # Fully exited via sells — attribute P&L to sell rows; buy is cash-neutral.
            fill = float(t.fill_usdc or 0.0)
            repo.update_trade_settlement(
                t.trade_id,
                market_settled=True,
                winning_outcome_idx=None,
                won=None,
                payout_usdc=fill,
            )
            t.market_settled, t.winning_outcome_idx, t.won, t.payout_usdc = (
                True,
                None,
                None,
                fill,
            )
            newly.append(t)
            continue

        if mid not in market_cache:
            try:
                # Prices unused for settlement — skip the expensive priced fetch.
                market = client.get_market(t.market_address, with_prices=False)
                market_cache[mid] = market.winning_outcome_idx
            except DelphiError:
                market_cache[mid] = None  # re-check next pass
        widx = market_cache[mid]
        if widx is None:
            continue  # not resolved yet (or unreadable)

        won = t.outcome_idx == widx
        # Partial exits: redemption only on remaining shares; inflate payout so
        # payout − fill = redemption − remaining_cost (sold cost already on sell rows).
        fill = float(t.fill_usdc or 0.0)
        remaining_cost = fill * (open_shares / buy_shares) if buy_shares > 0 else 0.0
        sold_cost = fill - remaining_cost
        redemption = round(open_shares * _WINNING_SHARE_USDC if won else 0.0, 6)
        payout = round(redemption + sold_cost, 6)
        repo.update_trade_settlement(
            t.trade_id,
            market_settled=True,
            winning_outcome_idx=widx,
            won=won,
            payout_usdc=payout,
        )
        # Enrich the detached object so the caller sees the result.
        t.market_settled, t.winning_outcome_idx, t.won, t.payout_usdc = True, widx, won, payout
        newly.append(t)
    return newly


def settle_all_agents(repo: Repository, client: DelphiClientProtocol) -> dict[str, int]:
    """Settle pending filled trades for every known agent. Returns agent -> newly settled count."""
    agents = sorted({r.agent_name for r in repo.list_runs() if r.agent_name})
    out: dict[str, int] = {}
    for name in agents:
        n = len(settle_trades(repo, client, name))
        if n:
            out[name] = n
    return out


# Reflection
REFLECTION_SYSTEM = """You are the keeper of a prediction-market trading agent's journal.
You maintain a SMALL, curated set of durable, high-signal lessons and priors that improve future
bets — like a concise playbook, NOT an append-only diary.

You are given the CURRENT journal and a batch of recently SETTLED trades: what the agent bet, the
reasoning it gave, and whether it won or lost with realized P&L. Produce the UPDATED journal.

Rules:
- Integrate the new evidence into existing lessons: merge, replace, strengthen, or weaken them.
- Remove stale, redundant, low-value, or contradicted lessons.
- Prefer specific, actionable priors: probability biases by category, edge calibration, sizing
  discipline, market types to favor or avoid.
- Keep it tight — under about {max_chars} characters. Quality over quantity.
- Output ONLY the Markdown journal. No preamble, no code fences, no commentary."""


def _reasoning_for(trade: Trade, steps: dict[int, Step]) -> str:
    step = steps.get(trade.step_id) if trade.step_id is not None else None
    params = (step.action_params_json or {}) if step else {}
    return (params.get("reasoning") or "").strip() or "(no recorded reasoning)"


def _summaries(trades: list[Trade], steps: dict[int, Step]) -> str:
    lines: list[str] = []
    for t in trades:
        pnl = round((t.payout_usdc or 0.0) - (t.fill_usdc or 0.0), 6)
        result = "WON" if t.won else "LOST"
        question = t.market_question or t.market_address
        label = f' "{t.outcome_label}"' if t.outcome_label else ""
        lines.append(
            f'- "{question}" | bet outcome {t.outcome_idx}{label} '
            f"for {t.fill_usdc:.4f} USDC | reasoning: {_reasoning_for(t, steps)} "
            f"| result: {result}, realized_pnl={pnl} USDC"
        )
    return "\n".join(lines)


def _clean(text: str) -> str:
    """Strip surrounding code fences/whitespace from a model's markdown output."""
    t = text.strip()
    if t.startswith("```"):
        t = re.sub(r"^```[a-zA-Z]*\n?", "", t)
        t = re.sub(r"\n?```$", "", t).strip()
    return t


def reflect(
    config: HarnessConfig,
    *,
    client: Optional[DelphiClientProtocol] = None,
    llm: Optional[LLMClient] = None,
    repo: Optional[Repository] = None,
) -> ReflectionOutcome:
    """Settle the agent's past bets and, if any significant trade newly resolved,
    make ONE LLM call to curate the journal. Cheap (reads only) when nothing settled."""
    owns_client = client is None
    if client is None:
        client = HttpDelphiClient()
    try:
        if repo is None:
            repo = Repository.from_sqlite(config.logging.sqlite_path)

        newly = settle_trades(repo, client, config.agent.name)

        significant = [
            t for t in newly if (t.fill_usdc or 0.0) >= config.memory.min_trade_usdc
        ][: config.memory.max_trades_per_reflection]
        if not significant:
            # Nothing new to learn from — cheap reads only, no LLM/API key needed.
            return ReflectionOutcome(len(newly), 0, called_llm=False, journal=None)

        if llm is None:  # constructed lazily, only when we actually reflect
            from harness.llm.openrouter_client import OpenRouterClient

            llm = OpenRouterClient(api_key_env=config.model.api_key_env)

        old = load_journal(config)
        steps = repo.get_steps_by_ids([t.step_id for t in significant])
        system = REFLECTION_SYSTEM.format(max_chars=config.memory.max_chars)
        user = (
            "CURRENT JOURNAL:\n"
            + (old if old.strip() else "(empty — start one)")
            + "\n\nNEWLY SETTLED TRADES:\n"
            + _summaries(significant, steps)
            + "\n\nRewrite the journal. Output ONLY the Markdown."
        )
        result = llm.complete(
            system,
            user,
            model_identifier=config.model.resolve_model_identifier(),
            temperature=config.model.temperature,
            max_tokens=config.model.max_tokens,
        )
        text = _clean(result.text)[: config.memory.max_chars]
        journal = None
        if text.strip():  # keep the old journal if the model returned nothing usable
            journal = str(_write_journal(config, text))
        return ReflectionOutcome(len(newly), len(significant), called_llm=True, journal=journal)
    finally:
        if owns_client:
            client.close()

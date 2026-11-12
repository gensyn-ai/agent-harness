import json
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from harness.case_files import CaseFile, build_case_files, render_case
from harness.config import HarnessConfig
from harness.delphi.client import DelphiClientProtocol, DelphiError, HttpDelphiClient
from harness.llm.base import LLMClient, extract_json_object
from harness.store.models import Trade
from harness.store.repository import Repository

"""
Agent memory: learn from settled trades and curate a bounded journal of lessons.

The learning signal is REALIZED — a bet is "won/lost" only once its market resolves
(asynchronously).
"""

# A winning share redeems for ~1 USDC of collateral; a losing share for 0.
_WINNING_SHARE_USDC = 1.0


@dataclass
class ReflectionOutcome:
    settled: int          # trades newly settled (won/lost determined) this pass
    reflected: int        # significant settled trades fed into the journal update
    called_llm: bool      # whether an LLM reflection call was made
    journal: Optional[str]  # path to the journal file (None if untouched)
    usage: Optional[dict[str, Any]] = None  # the reflection call's LLM usage (incl. reported cost)
    seed_note: Optional[str] = None  # memory.seed_from result: seeded, or why not


# Journal file
def _safe_name(agent_name: str) -> str:
    """Filesystem-safe slug for an agent name."""
    slug = re.sub(r"[^A-Za-z0-9._-]+", "_", agent_name.strip()) or "agent"
    return slug


def journal_path(config: HarnessConfig) -> Path:
    """Resolve the journal path: config override, else <db dir>/journal/<agent>.journal.md."""
    return journal_path_for(
        config.agent.name, config.memory.journal_path, config.logging.sqlite_path
    )


def journal_path_for(agent_name: str, override: Optional[str], sqlite_path: str) -> Path:
    if override:
        return Path(override)
    return Path(sqlite_path).parent / "journal" / f"{_safe_name(agent_name)}.journal.md"


def load_journal(config: HarnessConfig) -> str:
    """Current journal text for prompt injection, or '' if none exists."""
    p = journal_path(config)
    try:
        return p.read_text()
    except FileNotFoundError:
        return ""


def seed_journal(config: HarnessConfig) -> Optional[str]:
    """Start a new agent from another agent's lessons (#51): copy `memory.seed_from`'s
    journal (default location under the same db dir) into this agent's journal, once,
    while this agent has none. A copy, so the source stays untouched. Returns a note
    for the run (seeded, or why not), or None when there is nothing to say."""
    src_name = config.memory.seed_from
    if not src_name or src_name == config.agent.name or load_journal(config).strip():
        return None
    src = journal_path_for(src_name, None, config.logging.sqlite_path)
    try:
        text = src.read_text()
    except FileNotFoundError:
        return f"memory: seed_from {src_name!r} has no journal at {src} yet; starting empty"
    except (OSError, UnicodeDecodeError) as e:  # best-effort: never block settlement
        return f"memory: seed_from {src_name!r} unreadable ({type(e).__name__}); starting empty"
    if not text.strip():
        return f"memory: seed_from {src_name!r} journal is empty; starting empty"
    _write_journal(config, text)
    return f"memory: started from journal {src}"


def _write_journal(config: HarnessConfig, text: str) -> Path:
    p = journal_path(config)
    p.parent.mkdir(parents=True, exist_ok=True)
    # Atomic replace: a reader (another agent seeding from this one, the dashboard) never
    # sees a half-written journal.
    tmp = p.with_name(f".{p.name}.{os.getpid()}.tmp")
    tmp.write_text(text)
    os.replace(tmp, p)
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
    filled = repo.get_agent_trades(agent_name, status="filled", settled=None)

    # Shares already exited via sells (all filled sells, including settled exits).
    sold_remaining: dict[tuple[str, int], float] = {}
    for t in filled:
        if t.side != "sell":
            continue
        key = ((t.market_address or "").lower(), int(t.outcome_idx))
        sold_remaining[key] = sold_remaining.get(key, 0.0) + float(t.shares or 0.0)

    newly: list[Trade] = []
    # Cache per market — many trades share a few markets; avoid N identical get_market calls.
    market_cache: dict[str, int | None] = {}
    # Walk every buy oldest-first so sells are spent on the buys they closed; skipping
    # settled buys here would hand their sells to a later re-buy and settle it away.
    for t in filled:
        if t.side != "buy":
            continue
        mid = (t.market_address or "").lower()
        key = (mid, int(t.outcome_idx))
        buy_shares = float(t.shares or 0.0)
        sell_alloc = min(buy_shares, sold_remaining.get(key, 0.0))
        sold_remaining[key] = sold_remaining.get(key, 0.0) - sell_alloc
        open_shares = buy_shares - sell_alloc
        if t.market_settled is not None:
            if t.winning_outcome_idx is not None or open_shares <= 1e-12:
                continue
            # Exit-closed by a sell that an earlier buy had already spent (#22): reopen it.
            repo.update_trade_settlement(
                t.trade_id, market_settled=None, winning_outcome_idx=None, won=None, payout_usdc=None
            )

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
CATEGORIES = (
    "wrong_source",     # used a source or instrument other than what settles the market
    "stale_data",       # right source, but the figure was out of date for the window
    "misread_rules",    # misunderstood what the settlement rules count
    "miscalibrated",    # sound inputs, but the probability estimate was badly off
    "sizing",           # direction defensible, size or repeated adds were not
    "timing",           # traded too early/late relative to when the figure is fixed
    "sound_unlucky",    # good process, lost anyway: NOT a lesson
    "sound_correct",    # good process, won
    "lucky_win",        # won despite a flawed process: a warning, not a pattern to repeat
)

REFLECTION_SYSTEM = """You are the keeper of a prediction-market trading agent's journal.
You maintain a SMALL, curated playbook of durable, high-signal lessons that improve future
bets, NOT an append-only diary.

You are given the CURRENT journal and CASE FILES for markets that have now resolved. Each case
shows how the market settles (rules, official data sources), what the agent bet and paid, its
own probability estimate, the evidence and web pages it relied on and when, and the result.

First grade the PROCESS behind each case, not just the result:
- Compare the agent's evidence with the settlement rules and official data sources. Did it use
  the governing source and instrument (same contract, venue, time window)? Was the figure
  current? Did it read the rules correctly? Was its probability reasonable given the market's?
- A loss with sound process is NOT a lesson. A win with a flawed process is a warning.
- Pick exactly one category per case: {categories}.

Then update the journal:
- Prefer procedures over opinions: "Before betting X-type markets, do Y" (e.g. "for Yahoo
  futures-close markets, quote the named contract on Yahoo, not spot gold from news sites").
- Merge, strengthen, weaken, or remove lessons as the new cases warrant; drop stale ones.
- Keep it under about {max_chars} characters.
{web_search_note}
Respond with ONLY this JSON object, no prose and no code fences:
{{"cases": [{{"case": <case number>, "category": "<one category>", "note": "<one line: what went right or wrong and why>"}}],
 "journal": "<the full updated journal as Markdown>"}}"""

_WEB_SEARCH_NOTE = (
    "\nYou may web-search a case's official data sources to find the figure that actually "
    "settled it (e.g. the official close) and compare it with what the agent believed.\n"
)


@dataclass
class Diagnosis:
    case: CaseFile
    category: str
    note: str


def cases_path_for(agent_name: str, override: Optional[str], sqlite_path: str) -> Path:
    """Per-case diagnoses log, next to the journal."""
    j = journal_path_for(agent_name, override, sqlite_path)
    return j.with_name(j.name.removesuffix(".md").removesuffix(".journal") + ".cases.jsonl")


def cases_path(config: HarnessConfig) -> Path:
    return cases_path_for(config.agent.name, config.memory.journal_path, config.logging.sqlite_path)


def load_diagnoses(path: Path) -> list[dict[str, Any]]:
    try:
        lines = path.read_text().splitlines()
    except FileNotFoundError:
        return []
    out: list[dict[str, Any]] = []
    for line in lines:
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def _append_diagnoses(config: HarnessConfig, diagnoses: list[Diagnosis]) -> None:
    if not diagnoses:
        return
    p = cases_path(config)
    p.parent.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc).isoformat()
    with p.open("a") as f:
        for d in diagnoses:
            c = d.case
            f.write(
                json.dumps(
                    {
                        "reflected_at": now,
                        "market_address": c.market_address,
                        "question": c.question,
                        "category": d.category,
                        "note": d.note,
                        "won": c.won,
                        "pnl_usdc": c.pnl_usdc,
                        "cost_usdc": c.total_cost_usdc,
                        "brier": c.brier,
                        "official_source_used": c.official_source_used,
                        "official_source_claimed": c.official_source_claimed,
                        "has_data_sources": bool(c.data_sources),
                        "first_trade_at": c.trades[0].created_at if c.trades else None,
                        "trade_ids": c.trade_ids,
                    }
                )
                + "\n"
            )


def _clean(text: str) -> str:
    """Strip surrounding code fences/whitespace from a model's markdown output."""
    t = text.strip()
    if t.startswith("```"):
        t = re.sub(r"^```[a-zA-Z]*\n?", "", t)
        t = re.sub(r"\n?```$", "", t).strip()
    return t


def parse_reflection(text: str, cases: list[CaseFile]) -> tuple[Optional[str], list[Diagnosis]]:
    """(journal, diagnoses) from the reflection output. JSON is expected; plain Markdown is
    accepted as the journal alone. Broken JSON yields no journal, so the cases stay queued."""
    obj = extract_json_object(text)
    if isinstance(obj, dict) and isinstance(obj.get("journal"), str):
        diagnoses: list[Diagnosis] = []
        for item in obj.get("cases") or []:
            if not isinstance(item, dict):
                continue
            try:
                n = int(item.get("case"))
            except (TypeError, ValueError):
                continue
            category = str(item.get("category") or "").strip().lower()
            if 1 <= n <= len(cases) and category in CATEGORIES:
                diagnoses.append(Diagnosis(cases[n - 1], category, str(item.get("note") or "")[:400]))
        return _clean(obj["journal"]), diagnoses
    cleaned = _clean(text)
    if not cleaned or cleaned.startswith("{"):
        return None, []
    return cleaned, []


def reflect(
    config: HarnessConfig,
    *,
    client: Optional[DelphiClientProtocol] = None,
    llm: Optional[LLMClient] = None,
    repo: Optional[Repository] = None,
) -> ReflectionOutcome:
    """Settle the agent's past bets, then make ONE LLM call that reviews the oldest resolved,
    unreflected markets as case files and folds them into the journal. Trades settled
    elsewhere (dashboard loop, daemon, run page) still queue here; a backlog drains one batch
    of markets per wake. Cheap (reads only) when the queue is empty."""
    owns_client = client is None
    if client is None:
        client = HttpDelphiClient()
    try:
        if repo is None:
            repo = Repository.from_sqlite(config.logging.sqlite_path)

        seed_note = seed_journal(config)
        newly = settle_trades(repo, client, config.agent.name)

        cases = build_case_files(
            repo,
            config.agent.name,
            client=client,
            min_fill_usdc=config.memory.min_trade_usdc,
            max_cases=config.memory.max_trades_per_reflection,
        )
        if not cases:
            # Nothing new to learn from — cheap reads only, no LLM/API key needed.
            return ReflectionOutcome(
                len(newly), 0, called_llm=False, journal=None, seed_note=seed_note
            )

        if llm is None:  # constructed lazily, only when we actually reflect
            from harness.llm.openrouter_client import client_for

            llm = client_for(config.model)

        web = config.memory.reflection_web_search
        old = load_journal(config)
        system = REFLECTION_SYSTEM.format(
            categories=", ".join(CATEGORIES),
            max_chars=config.memory.max_chars,
            web_search_note=_WEB_SEARCH_NOTE if web else "",
        )
        user = (
            "CURRENT JOURNAL:\n"
            + (old if old.strip() else "(empty — start one)")
            + "\n\nRESOLVED CASES:\n\n"
            + "\n\n".join(render_case(i + 1, c) for i, c in enumerate(cases))
            + "\n\nGrade each case, then rewrite the journal. Output ONLY the JSON object."
        )
        kw: dict[str, Any] = {}
        if web:
            kw = {
                "web_search": True,
                "web_search_max_results": config.model.web_search_max_results,
                "web_search_max_total_results": config.model.web_search_max_total_results,
            }
        result = llm.complete(
            system,
            user,
            model_identifier=config.model.resolve_model_identifier(),
            temperature=config.model.temperature,
            max_tokens=config.model.max_tokens,
            **kw,
        )
        text, diagnoses = parse_reflection(result.text, cases)
        journal = None
        trade_ids = [i for c in cases for i in c.trade_ids if i]
        if text and text.strip():  # keep the old journal (and the queue) if nothing usable came back
            journal = str(_write_journal(config, text[: config.memory.max_chars]))
            _append_diagnoses(config, diagnoses)
            repo.mark_trades_reflected(trade_ids)
        return ReflectionOutcome(
            len(newly),
            len(trade_ids) if journal else 0,
            called_llm=True,
            journal=journal,
            usage=result.usage,
            seed_note=seed_note,
        )
    finally:
        if owns_client:
            client.close()

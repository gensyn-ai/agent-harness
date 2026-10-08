"""
Case files: one review unit per resolved market, built for reflection.

A case gathers everything needed to grade the PROCESS behind a bet, not just its result:
how the market settles (rules, official data sources, resolve time), what the agent paid
and believed (entry implied probability, its own estimate), when it traded, which facts
and sources it relied on, and how it turned out. Several buys of the same market form one
case, so repeated bets count as one decision to learn from.
"""

from datetime import datetime
from typing import Any, Optional
from urllib.parse import urlparse

from pydantic import BaseModel, Field

from harness.delphi.client import DelphiClientProtocol, DelphiError, Market
from harness.scaffolds.base import sanitize_rules
from harness.store.models import Step, Trade, iso_utc
from harness.store.repository import Repository

_MAX_CASE_RULES_CHARS = 1200
_MAX_CASE_REASONING_CHARS = 800
_MAX_CASE_EVIDENCE = 8
_MAX_CASE_CITATIONS = 6


class CaseTrade(BaseModel):
    trade_id: int
    outcome_idx: int
    outcome_label: Optional[str] = None
    fill_usdc: float
    created_at: Optional[str] = None
    implied_at_entry: Optional[float] = None


class CaseFile(BaseModel):
    market_address: str
    question: Optional[str] = None
    outcomes: list[str] = Field(default_factory=list)
    winning_outcome_idx: int
    winning_label: Optional[str] = None
    resolution_rules: Optional[str] = None
    data_sources: list[str] = Field(default_factory=list)
    resolves_at: Optional[str] = None
    settled_at: Optional[str] = None
    trades: list[CaseTrade]
    total_cost_usdc: float
    payout_usdc: float
    pnl_usdc: float
    won: bool
    estimates: Optional[dict[str, float]] = None
    brier: Optional[float] = None
    reasoning: str = ""
    evidence: list[dict[str, Any]] = Field(default_factory=list)
    citations: list[dict[str, Any]] = Field(default_factory=list)
    official_source_claimed: Optional[bool] = None   # what the agent said
    # An evidence/citation host matches a data source; None when no sources were recorded.
    official_source_used: Optional[bool] = None

    @property
    def trade_ids(self) -> list[int]:
        return [t.trade_id for t in self.trades]


def host_of(url: Optional[str]) -> str:
    if not url:
        return ""
    try:
        host = urlparse(str(url)).hostname or ""
    except ValueError:
        return ""
    return host[4:] if host.startswith("www.") else host


def _same_site(a: str, b: str) -> bool:
    """query1.finance.yahoo.com ~ finance.yahoo.com ~ yahoo.com: compare registrable tails."""
    if not a or not b:
        return False
    ta, tb = a.split(".")[-2:], b.split(".")[-2:]
    return ta == tb


def uses_official_source(urls: list[str], data_sources: list[str]) -> bool:
    official = [host_of(u) for u in data_sources]
    return any(_same_site(host_of(u), h) for u in urls for h in official)


def brier(estimates: Optional[dict[Any, Any]], winner: int) -> Optional[float]:
    if not isinstance(estimates, dict) or not estimates:
        return None
    errs: list[float] = []
    for k, v in estimates.items():
        try:
            idx = int(k)
        except (TypeError, ValueError):
            continue
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            errs.append((float(v) - (1.0 if idx == winner else 0.0)) ** 2)
    return round(sum(errs) / len(errs), 6) if errs else None


def _market_view(step: Optional[Step], market: str) -> dict[str, Any]:
    if step is None:
        return {}
    for m in (step.observation_json or {}).get("markets") or []:
        if str(m.get("id", "")).lower() == market.lower():
            return m
    return {}


def _fetch_markets(client: Optional[DelphiClientProtocol], ids: list[str]) -> dict[str, Market]:
    out: dict[str, Market] = {}
    if client is None:
        return out
    for mid in ids:
        try:
            out[mid.lower()] = client.get_market(mid, with_prices=False)
        except DelphiError:
            continue
    return out


def _ts(d: Optional[datetime]) -> Optional[str]:
    return iso_utc(d) if d else None


def build_case_files(
    repo: Repository,
    agent_name: str,
    *,
    client: Optional[DelphiClientProtocol] = None,
    min_fill_usdc: float = 0.0,
    max_cases: int = 20,
) -> list[CaseFile]:
    """Unreflected resolved buys grouped per market, oldest market first, at most `max_cases`."""
    trades = repo.get_unreflected_trades(agent_name, min_fill_usdc=min_fill_usdc)
    groups: dict[str, list[Trade]] = {}
    for t in trades:
        key = (t.market_address or "").lower()
        if key in groups or len(groups) < max_cases:
            groups.setdefault(key, []).append(t)
    if not groups:
        return []

    steps = repo.get_steps_by_ids([t.step_id for g in groups.values() for t in g])
    markets = _fetch_markets(client, [g[0].market_address for g in groups.values()])
    cases: list[CaseFile] = []
    for key, group in groups.items():
        first = group[0]
        last_step = steps.get(group[-1].step_id) if group[-1].step_id is not None else None
        view = _market_view(last_step, key)
        m = markets.get(key)
        winner = int(first.winning_outcome_idx)  # queue only holds resolved buys
        outcomes = list((m.outcomes if m else None) or view.get("outcomes") or [])
        rules = sanitize_rules(m.prompt_context) if m else (view.get("resolution_rules") or "")
        if len(rules) > _MAX_CASE_RULES_CHARS:
            rules = rules[:_MAX_CASE_RULES_CHARS].rstrip() + "…"
        sources = list((m.data_sources if m else None) or view.get("data_sources") or [])

        case_trades: list[CaseTrade] = []
        evidence: list[dict[str, Any]] = []
        citations: list[dict[str, Any]] = []
        claimed: Optional[bool] = None
        for t in group:
            st = steps.get(t.step_id) if t.step_id is not None else None
            implied = (_market_view(st, key).get("implied_probabilities") or [])
            case_trades.append(
                CaseTrade(
                    trade_id=t.trade_id or 0,
                    outcome_idx=int(t.outcome_idx),
                    outcome_label=t.outcome_label,
                    fill_usdc=float(t.fill_usdc or 0.0),
                    created_at=_ts(t.created_at),
                    implied_at_entry=(
                        float(implied[t.outcome_idx]) if t.outcome_idx < len(implied) else None
                    ),
                )
            )
            params = (st.action_params_json or {}) if st else {}
            for e in params.get("evidence") or []:
                if isinstance(e, dict) and e not in evidence and len(evidence) < _MAX_CASE_EVIDENCE:
                    evidence.append(e)
            if isinstance(params.get("official_source_checked"), bool):
                claimed = bool(claimed) or params["official_source_checked"]
            usage = (st.llm_usage_json or {}) if st else {}
            for c in usage.get("web_citations") or []:
                if isinstance(c, dict) and len(citations) < _MAX_CASE_CITATIONS:
                    if all(c.get("url") != x.get("url") for x in citations):
                        citations.append(c)

        params = (last_step.action_params_json or {}) if last_step else {}
        reasoning = (params.get("reasoning") or "").strip()
        if len(reasoning) > _MAX_CASE_REASONING_CHARS:
            reasoning = reasoning[:_MAX_CASE_REASONING_CHARS] + "…"
        estimates = params.get("estimates") if isinstance(params.get("estimates"), dict) else None
        cost = round(sum(float(t.fill_usdc or 0.0) for t in group), 6)
        payout = round(sum(float(t.payout_usdc or 0.0) for t in group), 6)
        urls = [e.get("source_url") for e in evidence if e.get("source_url")] + [
            c.get("url") for c in citations if c.get("url")
        ]
        cases.append(
            CaseFile(
                market_address=first.market_address,
                question=first.market_question or (m.question if m else None) or view.get("question"),
                outcomes=outcomes,
                winning_outcome_idx=winner,
                winning_label=outcomes[winner] if 0 <= winner < len(outcomes) else None,
                resolution_rules=rules or None,
                data_sources=sources,
                resolves_at=(m.resolves_at if m else None) or view.get("resolves_at"),
                settled_at=m.settled_at if m else None,
                trades=case_trades,
                total_cost_usdc=cost,
                payout_usdc=payout,
                pnl_usdc=round(payout - cost, 6),
                won=any(t.outcome_idx == winner for t in group),
                estimates={str(k): v for k, v in estimates.items()} if estimates else None,
                brier=brier(estimates, winner),
                reasoning=reasoning,
                evidence=evidence,
                citations=citations,
                official_source_claimed=claimed,
                official_source_used=uses_official_source(urls, sources) if urls else None,
            )
        )
    return cases


def _pct(x: Optional[float]) -> str:
    return f"{x:.0%}" if isinstance(x, (int, float)) else "n/a"


def render_case(n: int, c: CaseFile) -> str:
    """The case as reflection reads it."""
    sides: dict[int, list[CaseTrade]] = {}
    for t in c.trades:
        sides.setdefault(t.outcome_idx, []).append(t)
    position = "; ".join(
        f'{len(ts)} buy(s) of "{ts[0].outcome_label or (c.outcomes[o] if o < len(c.outcomes) else o)}" '
        f"(outcome {o}) for {sum(t.fill_usdc for t in ts):.2f} USDC, market implied "
        f"{_pct(_mean([t.implied_at_entry for t in ts]))} at entry"
        for o, ts in sides.items()
    )
    times = [t.created_at for t in c.trades if t.created_at]
    lines = [
        f'CASE {n}: "{c.question or c.market_address}"',
        f"  Settled: {c.winning_label or 'outcome'} (outcome {c.winning_outcome_idx})"
        + (f", settled_at {c.settled_at}" if c.settled_at else "")
        + (f", resolves_at {c.resolves_at}" if c.resolves_at else ""),
        f"  Position: {position}. Result: {'WON' if c.won else 'LOST'}, P&L {c.pnl_usdc:+.2f} USDC",
        f"  Trade times: {times[0]} to {times[-1]}" if times else "  Trade times: unknown",
        f"  Agent's estimate: {c.estimates or 'none recorded'}"
        + (f" (Brier {c.brier:.3f}; 0 is perfect, 0.25 is a coin flip)" if c.brier is not None else ""),
        "  Official data sources: " + ("; ".join(c.data_sources) if c.data_sources else "none listed"),
        "  Official source used: "
        + (
            "unknown (no sources recorded)"
            if c.official_source_used is None
            else "yes" if c.official_source_used else "no"
        )
        + (
            f" (agent claimed {'yes' if c.official_source_claimed else 'no'})"
            if c.official_source_claimed is not None
            else ""
        ),
    ]
    if c.resolution_rules:
        lines.append("  Settlement rules:")
        lines.extend(f"    | {r}" for r in c.resolution_rules.splitlines() if r.strip())
    if c.evidence:
        lines.append("  Evidence the agent relied on:")
        for e in c.evidence:
            src = host_of(e.get("source_url")) or e.get("source_url") or "no source"
            lines.append(
                f"    - {e.get('claim')}: {e.get('value') or '?'} ({src}"
                + (f", as of {e['as_of']}" if e.get("as_of") else "")
                + ")"
            )
    if c.citations:
        lines.append("  Web pages it read:")
        for ct in c.citations:
            snippet = " ".join(str(ct.get("snippet") or "").split())[:160]
            lines.append(f"    - {host_of(ct.get('url'))}: {ct.get('title') or ''} {snippet}".rstrip())
    lines.append(f"  Its reasoning: {c.reasoning or '(none recorded)'}")
    return "\n".join(lines)


def _mean(xs: list[Optional[float]]) -> Optional[float]:
    vals = [x for x in xs if isinstance(x, (int, float))]
    return sum(vals) / len(vals) if vals else None

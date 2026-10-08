"""
Same-moment comparison of decisions made with vs without the journal.

Each compared step holds two answers to one observation: the executed decision (with
the journal) and a shadow decision (identical prompt minus the journal, never executed).
Agreement needs no resolution. Scoring waits for the market to resolve and prices BOTH
choices hypothetically at the quote in that observation, so neither side gets credit
for a better or worse fill. Sells are compared for agreement but not scored, because
their value depends on cost basis the shadow never had.
"""

from typing import Any, Optional

from pydantic import BaseModel

from harness.store.models import Step, iso_utc
from harness.store.repository import Repository

SAME = "same"
DIFFERENT_TRADE = "different_trade"
MEMORY_ONLY = "memory_only_traded"
SHADOW_ONLY = "shadow_only_traded"


class Choice(BaseModel):
    action: str
    market_address: Optional[str] = None
    outcome_idx: Optional[int] = None
    size_usdc: Optional[float] = None
    estimates: Optional[dict[str, Any]] = None


class ShadowRow(BaseModel):
    step_id: int
    run_id: str
    timestamp: Optional[str] = None
    kind: str
    with_journal: str
    without_journal: str
    with_pnl_usdc: Optional[float] = None
    without_pnl_usdc: Optional[float] = None


class ShadowSummary(BaseModel):
    agent_name: str
    compared: int
    errors: int
    same: int
    different_trade: int
    memory_only_traded: int
    shadow_only_traded: int
    scored: int                       # steps where both choices could be priced at resolution
    with_pnl_usdc: float
    without_pnl_usdc: float
    paired_brier_n: int               # both sides estimated the same resolved market
    with_brier: Optional[float] = None
    without_brier: Optional[float] = None
    shadow_tokens: int
    # Noise floor: steps that also got a second no-journal answer, and how often the two
    # no-journal answers disagreed with each other. The journal's effect on decisions is
    # the with-vs-without disagreement rate minus this.
    noise_compared: int = 0
    noise_disagreed: int = 0
    disagree_rate: Optional[float] = None
    noise_disagree_rate: Optional[float] = None
    net_effect_rate: Optional[float] = None
    disagreements: list[ShadowRow]


def _choice_from_step(step: Step) -> Choice:
    p = step.action_params_json or {}
    return Choice(
        action=step.action_type,
        market_address=p.get("market_address"),
        outcome_idx=p.get("outcome_idx"),
        size_usdc=p.get("size_usdc"),
        estimates=p.get("estimates"),
    )


def _to_choice(d: dict[str, Any]) -> Choice:
    return Choice(**{k: d.get(k) for k in Choice.model_fields})


def _is_trade(c: Choice) -> bool:
    return c.action in ("buy", "sell") and bool(c.market_address)


def classify(with_j: Choice, without_j: Choice) -> str:
    a, b = _is_trade(with_j), _is_trade(without_j)
    if not a and not b:
        return SAME
    if a and not b:
        return MEMORY_ONLY
    if b and not a:
        return SHADOW_ONLY
    same = (
        with_j.action == without_j.action
        and (with_j.market_address or "").lower() == (without_j.market_address or "").lower()
        and with_j.outcome_idx == without_j.outcome_idx
    )
    return SAME if same else DIFFERENT_TRADE


def _quote(observation: dict[str, Any], market: str, idx: int) -> Optional[float]:
    for m in observation.get("markets") or []:
        if str(m.get("id", "")).lower() == market.lower():
            for key in ("spot_prices", "implied_probabilities"):
                prices = m.get(key) or []
                if 0 <= idx < len(prices) and isinstance(prices[idx], (int, float)) and prices[idx] > 0:
                    return float(prices[idx])
    return None


def hypothetical_pnl(
    c: Choice, observation: dict[str, Any], resolved: dict[str, int]
) -> Optional[float]:
    """P&L of acting on `c` at the observed quote, once its market resolved. None when
    it can't be priced (unresolved, sell, missing size or quote)."""
    if not _is_trade(c):
        return 0.0
    if c.action != "buy" or c.outcome_idx is None or not c.size_usdc:
        return None
    winner = resolved.get((c.market_address or "").lower())
    price = _quote(observation, c.market_address or "", c.outcome_idx)
    if winner is None or price is None:
        return None
    shares = c.size_usdc / price
    return round((shares if winner == c.outcome_idx else 0.0) - c.size_usdc, 6)


def _brier(estimates: Optional[dict[str, Any]], winner: int) -> Optional[float]:
    if not isinstance(estimates, dict) or not estimates:
        return None
    errs = []
    for k, v in estimates.items():
        try:
            idx = int(k)
        except (TypeError, ValueError):
            continue
        if isinstance(v, (int, float)):
            errs.append((float(v) - (1.0 if idx == winner else 0.0)) ** 2)
    return sum(errs) / len(errs) if errs else None


def _label(c: Choice, observation: dict[str, Any]) -> str:
    if not _is_trade(c):
        return "hold"
    question = c.market_address or ""
    outcome = f"#{c.outcome_idx}"
    for m in observation.get("markets") or []:
        if str(m.get("id", "")).lower() == question.lower():
            question = m.get("question") or question
            outs = m.get("outcomes") or []
            if c.outcome_idx is not None and 0 <= c.outcome_idx < len(outs):
                outcome = str(outs[c.outcome_idx])
    size = f" ${c.size_usdc:.2f}" if c.size_usdc else ""
    return f"{c.action.upper()} {outcome}{size} · {question}"


def summarize(repo: Repository, agent_name: str, *, max_rows: int = 25) -> ShadowSummary:
    steps = repo.shadow_steps(agent_name)
    pairs: list[tuple[Step, Choice, Choice]] = []
    errors = tokens = noise_compared = noise_disagreed = 0
    for st in steps:
        params = st.action_params_json or {}
        sh = params.get("shadow_without_journal") or {}
        noise = params.get("shadow_noise") or {}
        tokens += int((sh.get("usage") or {}).get("total_tokens") or 0)
        tokens += int((noise.get("usage") or {}).get("total_tokens") or 0)
        if sh.get("error"):
            errors += 1
            continue
        shadow_choice = _to_choice(sh)
        pairs.append((st, _choice_from_step(st), shadow_choice))
        if noise and not noise.get("error"):
            noise_compared += 1
            noise_disagreed += classify(shadow_choice, _to_choice(noise)) != SAME

    markets = [c.market_address for _, a, b in pairs for c in (a, b) if c.market_address]
    resolved = repo.resolved_outcomes(markets)

    counts = {SAME: 0, DIFFERENT_TRADE: 0, MEMORY_ONLY: 0, SHADOW_ONLY: 0}
    scored = 0
    with_pnl = without_pnl = 0.0
    brier_with: list[float] = []
    brier_without: list[float] = []
    rows: list[ShadowRow] = []
    for st, a, b in pairs:
        kind = classify(a, b)
        counts[kind] += 1
        obs = st.observation_json or {}
        pa, pb = hypothetical_pnl(a, obs, resolved), hypothetical_pnl(b, obs, resolved)
        if pa is not None and pb is not None and (_is_trade(a) or _is_trade(b)):
            scored += 1
            with_pnl += pa
            without_pnl += pb
        if (
            a.market_address
            and b.market_address
            and a.market_address.lower() == b.market_address.lower()
            and a.market_address.lower() in resolved
        ):
            winner = resolved[a.market_address.lower()]
            ba, bb = _brier(a.estimates, winner), _brier(b.estimates, winner)
            if ba is not None and bb is not None:
                brier_with.append(ba)
                brier_without.append(bb)
        if kind != SAME and len(rows) < max_rows:
            rows.append(
                ShadowRow(
                    step_id=st.step_id or 0,
                    run_id=st.run_id,
                    timestamp=iso_utc(st.timestamp),
                    kind=kind,
                    with_journal=_label(a, obs),
                    without_journal=_label(b, obs),
                    with_pnl_usdc=pa,
                    without_pnl_usdc=pb,
                )
            )

    mean = lambda xs: round(sum(xs) / len(xs), 6) if xs else None  # noqa: E731
    disagree = round(1 - counts[SAME] / len(pairs), 6) if pairs else None
    noise_rate = round(noise_disagreed / noise_compared, 6) if noise_compared else None
    return ShadowSummary(
        noise_compared=noise_compared,
        noise_disagreed=noise_disagreed,
        disagree_rate=disagree,
        noise_disagree_rate=noise_rate,
        net_effect_rate=(
            round(disagree - noise_rate, 6) if disagree is not None and noise_rate is not None else None
        ),
        agent_name=agent_name,
        compared=len(pairs),
        errors=errors,
        same=counts[SAME],
        different_trade=counts[DIFFERENT_TRADE],
        memory_only_traded=counts[MEMORY_ONLY],
        shadow_only_traded=counts[SHADOW_ONLY],
        scored=scored,
        with_pnl_usdc=round(with_pnl, 6),
        without_pnl_usdc=round(without_pnl, 6),
        paired_brier_n=len(brier_with),
        with_brier=mean(brier_with),
        without_brier=mean(brier_without),
        shadow_tokens=tokens,
        disagreements=rows,
    )

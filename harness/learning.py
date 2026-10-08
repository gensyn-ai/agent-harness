"""
Process metrics: is the agent learning to decide better, not just winning or losing?

- Official-source use: of trade decisions on markets that name settlement data sources,
  how many relied on one (an evidence or citation host matching a data source).
- Calibration: Brier score of the agent's own estimate on resolved markets, by week.
- Error categories: reflection's per-case diagnoses, by week.
- Repeat mistakes: diagnosed errors whose bet was placed AFTER the same category had
  already been diagnosed (the journal should have prevented it).
"""

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from pydantic import BaseModel, Field

from harness.case_files import brier, host_of, uses_official_source
from harness.reflection import load_diagnoses
from harness.store.models import Step
from harness.store.repository import Repository

GOOD_PROCESS = {"sound_unlucky", "sound_correct"}


class WeekStats(BaseModel):
    week: str                          # ISO date of the week's Monday (UTC)
    decisions: int = 0                 # trade decisions on markets that name data sources
    with_sources: int = 0              # ...that recorded any evidence/citation source
    official_used: int = 0             # ...whose sources include an official data source
    resolved: int = 0                  # resolved decisions with an estimate
    brier: Optional[float] = None
    categories: dict[str, int] = Field(default_factory=dict)


class DiagnosisRow(BaseModel):
    reflected_at: Optional[str] = None
    question: Optional[str] = None
    category: str
    note: str = ""
    won: Optional[bool] = None
    pnl_usdc: Optional[float] = None
    official_source_used: Optional[bool] = None


class LearningSummary(BaseModel):
    agent_name: str
    decisions: int                     # trade decisions on markets that name data sources
    with_sources: int
    official_used: int
    official_rate: Optional[float] = None   # official_used / with_sources
    resolved: int
    brier: Optional[float] = None
    diagnosed: int
    mistakes: int                      # diagnoses outside the good-process categories
    repeat_mistakes: int
    repeat_rate: Optional[float] = None
    categories: dict[str, int] = Field(default_factory=dict)
    weeks: list[WeekStats] = Field(default_factory=list)
    recent: list[DiagnosisRow] = Field(default_factory=list)


def _week(d: Optional[datetime]) -> Optional[str]:
    if d is None:
        return None
    day = d.date()
    return (day - timedelta(days=day.weekday())).isoformat()


def _parse(ts: Any) -> Optional[datetime]:
    if not isinstance(ts, str) or not ts:
        return None
    try:
        d = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _decided_market(step: Step) -> dict[str, Any]:
    market = str((step.action_params_json or {}).get("market_address") or "").lower()
    for m in (step.observation_json or {}).get("markets") or []:
        if str(m.get("id", "")).lower() == market:
            return m
    return {}


def _source_urls(step: Step) -> list[str]:
    params = step.action_params_json or {}
    urls = [e.get("source_url") for e in params.get("evidence") or [] if isinstance(e, dict)]
    urls += [c.get("url") for c in (step.llm_usage_json or {}).get("web_citations") or [] if isinstance(c, dict)]
    return [u for u in urls if u and host_of(u)]


def summarize(repo: Repository, agent_name: str, diagnoses_path, *, recent: int = 15) -> LearningSummary:
    weeks: dict[str, WeekStats] = {}

    def wk(key: Optional[str]) -> Optional[WeekStats]:
        if key is None:
            return None
        return weeks.setdefault(key, WeekStats(week=key))

    steps = repo.trade_decision_steps(agent_name)
    resolved = repo.resolved_outcomes(
        [str((s.action_params_json or {}).get("market_address") or "") for s in steps]
    )
    decisions = with_sources = official = 0
    briers: list[float] = []
    week_briers: dict[str, list[float]] = defaultdict(list)
    for st in steps:
        params = st.action_params_json or {}
        w = wk(_week(st.timestamp))
        view = _decided_market(st)
        sources = view.get("data_sources") or []
        if sources:
            decisions += 1
            urls = _source_urls(st)
            used = bool(urls) and uses_official_source(urls, sources)
            with_sources += bool(urls)
            official += used
            if w:
                w.decisions += 1
                w.with_sources += bool(urls)
                w.official_used += used
        if st.action_type == "buy":
            winner = resolved.get(str(params.get("market_address") or "").lower())
            b = brier(params.get("estimates"), winner) if winner is not None else None
            if b is not None:
                briers.append(b)
                if w:
                    w.resolved += 1
                    week_briers[w.week].append(b)
    for key, bs in week_briers.items():
        weeks[key].brier = round(sum(bs) / len(bs), 6)

    rows = load_diagnoses(diagnoses_path)
    categories: dict[str, int] = defaultdict(int)
    first_diagnosed: dict[str, datetime] = {}
    mistakes = repeats = 0
    for r in sorted(rows, key=lambda r: r.get("reflected_at") or ""):
        cat = str(r.get("category") or "")
        categories[cat] += 1
        w = wk(_week(_parse(r.get("first_trade_at")) or _parse(r.get("reflected_at"))))
        if w:
            w.categories[cat] = w.categories.get(cat, 0) + 1
        if cat in GOOD_PROCESS:
            continue
        mistakes += 1
        traded = _parse(r.get("first_trade_at"))
        seen = first_diagnosed.get(cat)
        if seen is not None and traded is not None and traded > seen:
            repeats += 1
        reflected = _parse(r.get("reflected_at"))
        if reflected is not None and cat not in first_diagnosed:
            first_diagnosed[cat] = reflected

    return LearningSummary(
        agent_name=agent_name,
        decisions=decisions,
        with_sources=with_sources,
        official_used=official,
        official_rate=round(official / with_sources, 6) if with_sources else None,
        resolved=len(briers),
        brier=round(sum(briers) / len(briers), 6) if briers else None,
        diagnosed=len(rows),
        mistakes=mistakes,
        repeat_mistakes=repeats,
        repeat_rate=round(repeats / mistakes, 6) if mistakes else None,
        categories=dict(categories),
        weeks=[weeks[k] for k in sorted(weeks)],
        recent=[
            DiagnosisRow(**{k: r.get(k) for k in DiagnosisRow.model_fields if k in r})
            for r in reversed(rows[-recent:])
            if r.get("category")
        ],
    )

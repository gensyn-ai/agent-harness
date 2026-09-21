from typing import Optional

from pydantic import BaseModel

from harness.metrics import realized_pnl
from harness.store.models import iso_utc
from harness.store.repository import Repository

"""
Config-level aggregation
"""


class ConfigSummary(BaseModel):
    """One row per distinct config (`config_hash`), aggregated across its runs."""

    config_hash: str
    agent_name: str
    archetype: str
    mode: str
    model_identifier: str
    runs: int
    total_trades: int          # filled trades across all runs of this config
    settled_trades: int        # of those, how many markets resolved
    won_trades: int            # of settled, how many won
    win_rate: Optional[float]  # won/settled in 0..1, or None when nothing settled
    last_pnl_usdc: Optional[float]   # cumulative settled P&L across this config's trades
    last_run_id: str
    last_started_at: Optional[str]   # ISO timestamp of the newest run
    last_status: str
    run_ids: list[str]


def summarize_by_config(repo: Repository) -> list[ConfigSummary]:
    """Group `repo.list_runs()` (newest first) by config_hash and aggregate.

    The representative row per config is the NEWEST run (runs come newest-first),
    so `last_*` fields reflect the most recent run while counts span every run.
    """
    runs = repo.list_runs()  # newest first
    groups: dict[str, list] = {}
    for run in runs:
        groups.setdefault(run.config_hash, []).append(run)

    summaries: list[ConfigSummary] = []
    for chash, grp in groups.items():
        rep = grp[0]  # newest run for this config
        total_trades = settled = won = 0
        run_ids: list[str] = []
        settled_rows: list[dict] = []
        for run in grp:
            run_ids.append(run.run_id)
            filled = [t for t in repo.get_trades_for_run(run.run_id) if t.status == "filled"]
            total_trades += len(filled)
            for t in filled:
                if t.market_settled:
                    settled += 1
                    won += 1 if t.won else 0
                    settled_rows.append(t.model_dump())
        cum_pnl = realized_pnl(settled_rows) if settled_rows else None
        summaries.append(
            ConfigSummary(
                config_hash=chash,
                agent_name=rep.agent_name,
                archetype=rep.archetype,
                mode=rep.mode,
                model_identifier=rep.model_identifier,
                runs=len(grp),
                total_trades=total_trades,
                settled_trades=settled,
                won_trades=won,
                win_rate=(won / settled) if settled else None,
                last_pnl_usdc=cum_pnl,
                last_run_id=rep.run_id,
                last_started_at=iso_utc(rep.started_at),
                last_status=rep.status,
                run_ids=run_ids,
            )
        )
    return summaries

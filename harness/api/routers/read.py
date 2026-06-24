from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException

from harness.aggregation import ConfigSummary, summarize_by_config
from harness.api.deps import Settings, get_repo, get_settings
from harness.api.schemas import ActivityEvent, HealthInfo, RunSummary
from harness.metrics import RunMetrics, compute_run_metrics
from harness.store.repository import Repository

"""
Read-only views, served PURELY from the SQLite store
"""

router = APIRouter(tags=["read"])


@router.get("/health", response_model=HealthInfo)
def health(settings: Settings = Depends(get_settings)) -> HealthInfo:
    return HealthInfo(
        ok=True,
        db_path=settings.db_path,
        db_exists=Path(settings.db_path).exists(),
        sidecar_base_url=settings.sidecar_base_url,
        configs_dir=settings.configs_dir,
    )


@router.get("/configs", response_model=list[ConfigSummary])
def configs(repo: Repository = Depends(get_repo)) -> list[ConfigSummary]:
    """The fleet/overview grid: runs grouped by config with rolled-up stats."""
    return summarize_by_config(repo)


@router.get("/runs", response_model=list[RunSummary])
def runs(repo: Repository = Depends(get_repo)) -> list[RunSummary]:
    return [RunSummary.from_run(r) for r in repo.list_runs()]


@router.get("/activity", response_model=list[ActivityEvent])
def activity(
    limit: int = 80, since_id: int | None = None, repo: Repository = Depends(get_repo)
) -> list[ActivityEvent]:
    """Recent decision/trade steps across ALL runs (newest first) — the Live page's
    collective activity feed, so the whole fleet is watchable without opening each run.
    `since_id` (a step_id cursor) returns only newer events for incremental polling."""
    limit = max(1, min(limit, 300))
    rows = repo.recent_activity(limit=limit, since_id=since_id)
    return [ActivityEvent.from_step(step, run) for step, run in rows]


@router.get("/runs/{run_id}")
def trajectory(run_id: str, repo: Repository = Depends(get_repo)) -> dict:
    """Full trajectory (run + steps + trades) for the decision drill-down."""
    try:
        return repo.get_trajectory(run_id)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"no such run: {run_id}")


@router.get("/runs/{run_id}/metrics", response_model=RunMetrics)
def run_metrics(run_id: str, repo: Repository = Depends(get_repo)) -> RunMetrics:
    try:
        return compute_run_metrics(repo, run_id)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"no such run: {run_id}")

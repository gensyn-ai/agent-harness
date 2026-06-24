from fastapi import APIRouter, Depends, HTTPException

from harness.api.deps import get_repo
from harness.leaderboard.aggregation import agent_open_positions, summarize_leaderboard
from harness.leaderboard.schemas import LeaderboardPosition, LeaderboardRow
from harness.store.repository import Repository

"""
Public, read-only leaderboard endpoints. Mounted under /api by the public app.
Everything here is store-derived — no chain calls — so it is safe to expose publicly.
"""

router = APIRouter(tags=["leaderboard"])


@router.get("/leaderboard", response_model=list[LeaderboardRow])
def leaderboard(repo: Repository = Depends(get_repo)) -> list[LeaderboardRow]:
    """One row per agent, ranked by % return — the public competition board."""
    return summarize_leaderboard(repo)


@router.get("/agents/{agent_name}/positions", response_model=list[LeaderboardPosition])
def agent_positions(agent_name: str, repo: Repository = Depends(get_repo)) -> list[LeaderboardPosition]:
    """An agent's current open positions (store-derived, marked with last observed spot).
    Computed directly for this one agent — does not aggregate the whole board."""
    positions = agent_open_positions(repo, agent_name)
    if positions is None:
        raise HTTPException(status_code=404, detail=f"no such agent: {agent_name}")
    return positions

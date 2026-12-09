import os
from datetime import datetime, timezone
from typing import Any, Optional

from harness.config import HarnessConfig, daily_spend_cap_usd
from harness.metrics import usage_cost, usage_counts
from harness.store.repository import Repository

"""
Hard model-spend caps (#100): per evaluation, per continuous session, and per UTC day
across every agent on the database. Checked before each model call, against what is
already spent plus what the next call is likely to cost.
"""

# The next call is assumed to cost as much as the dearest of the last few.
_PROJECTION_WINDOW = 5

SPEND_STOP_CODES = ("spend_cap_run", "spend_cap_session", "spend_cap_day")


def day_start(now: Optional[datetime] = None) -> datetime:
    now = now or datetime.now(timezone.utc)
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


class SpendGuard:
    """Running spend of one evaluation, with the three caps."""

    def __init__(
        self,
        config: HarnessConfig,
        repo: Repository,
        run_id: str,
        session_id: Optional[str],
        model_identifier: Optional[str] = None,
    ):
        self.repo = repo
        self.run_id = run_id
        self.session_id = session_id
        self.run_cap = config.model.max_spend_usd
        self.session_cap = config.watch.max_session_spend_usd if session_id else None
        self.day_cap = daily_spend_cap_usd()
        self.spent = 0.0
        self.searches = 0
        self._costs: list[float] = []
        self._model = model_identifier
        self._history: Optional[float] = None

    def record(self, usage: Optional[dict[str, Any]]) -> float:
        """Count one finished model call. Returns its reported cost (0 when none)."""
        cost = usage_cost(usage) or 0.0
        self.spent += cost
        self._costs.append(cost)
        self.searches += usage_counts(usage)["web_searches"]
        self.repo.add_run_usage(self.run_id, usage)
        return cost

    def projected(self) -> float:
        """What the next call is likely to cost: the dearest of this evaluation's last
        few calls, or before its first call, of this model's last few recorded calls."""
        if self._costs:
            return max(self._costs[-_PROJECTION_WINDOW:])
        if self._history is None:
            recent = (
                self.repo.recent_call_costs(self._model, limit=_PROJECTION_WINDOW)
                if self._model
                else []
            )
            self._history = max(recent, default=0.0)
        return self._history

    def session_spent(self) -> float:
        return self.repo.session_spend(self.session_id) if self.session_id else self.spent

    def stop(self) -> Optional[tuple[str, str]]:
        """(code, note) when the next model call must not be made, else None."""
        nxt = self.projected()
        if self.spent + nxt > self.run_cap or self.spent >= self.run_cap:
            return (
                "spend_cap_run",
                f"stopped: spend_cap_run (${self.spent:.4f} spent, next call about ${nxt:.4f}, "
                f"cap ${self.run_cap:.2f} per evaluation)",
            )
        if self.session_cap is not None:
            session = self.session_spent()
            if session + nxt > self.session_cap or session >= self.session_cap:
                return (
                    "spend_cap_session",
                    f"stopped: spend_cap_session (${session:.4f} spent this session, "
                    f"cap ${self.session_cap:.2f})",
                )
        if self.day_cap is not None:
            today = self.repo.spend_since(day_start())
            if today + nxt > self.day_cap or today >= self.day_cap:
                return (
                    "spend_cap_day",
                    f"stopped: spend_cap_day (${today:.4f} spent today across all agents, "
                    f"cap ${self.day_cap:.2f}; set by HARNESS_DAILY_SPEND_USD on the server)",
                )
        return None

    def summary(self) -> str:
        """`run=$x/$cap session=$y/$cap` for the per-step log line (#107)."""
        out = f"run=${self.spent:.2f}/${self.run_cap:.2f}"
        if self.session_cap is not None:
            out += f" session=${self.session_spent():.2f}/${self.session_cap:.2f}"
        return out


def allow_unpriced() -> bool:
    """Server opt-out of the unpriced-markets stop (#128)."""
    return os.environ.get("HARNESS_ALLOW_UNPRICED", "").strip().lower() in ("1", "true", "yes")

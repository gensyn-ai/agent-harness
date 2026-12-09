import threading
import uuid
from datetime import datetime, timezone
from typing import Optional

"""
In-memory registry of control-plane launches (one-shot `run` / `batch`).
"""

from harness.config import is_live_mode

_LOCK = threading.Lock()
_JOBS: dict[str, dict] = {}
_STOP_EVENTS: dict[str, "threading.Event"] = {}
_WAKE_EVENTS: dict[str, "threading.Event"] = {}

# Held across the <=1-live-trader check + thread start for live launches.
LIVE_LOCK = threading.Lock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def create_job(
    kind: str,
    label: str,
    *,
    mode: Optional[str] = None,
    status: str = "queued",
    agent_names: Optional[list[str]] = None,
    ends_at: Optional[str] = None,
    spend_cap_usd: Optional[float] = None,
) -> str:
    job_id = uuid.uuid4().hex
    with _LOCK:
        _JOBS[job_id] = {
            "job_id": job_id,
            "kind": kind,
            "label": label,
            "mode": mode,
            "status": status,
            "run_id": None,
            "run_ids": [],
            "agent_names": list(agent_names or []),
            "stopped_agents": [],
            "error": None,
            "last_wake_error": None,
            "started_at": _now(),
            "finished_at": None,
            "ends_at": ends_at,
            "stop_reason": None,
            "spend_cap_usd": spend_cap_usd,
        }
    return job_id


def update_job(job_id: str, **fields) -> None:
    with _LOCK:
        if job_id in _JOBS:
            _JOBS[job_id].update(fields)


def record_run(job_id: str, run_id: str) -> None:
    """Record one wake's completed run on a continuous (watch) job.

    `run_id` becomes the latest decision (drives the existing "open" link);
    `run_ids` accumulates the full ordered history across wakes, so every
    evaluation a long-running agent makes stays retrievable.
    """
    with _LOCK:
        j = _JOBS.get(job_id)
        if j is not None:
            j["run_id"] = run_id
            if run_id not in j["run_ids"]:
                j["run_ids"].append(run_id)


def get_job(job_id: str) -> Optional[dict]:
    with _LOCK:
        return dict(_JOBS[job_id]) if job_id in _JOBS else None


def list_jobs() -> list[dict]:
    with _LOCK:
        return [dict(v) for v in _JOBS.values()]


def has_active_live_job() -> bool:
    """True if a live launch is queued/running in THIS process."""
    with _LOCK:
        return any(
            is_live_mode(j.get("mode")) and j.get("status") in ("queued", "running")
            for j in _JOBS.values()
        )


def register_stop(job_id: str, event: "threading.Event") -> None:
    """Associate a stop Event with a (continuous) job so it can be stopped."""
    with _LOCK:
        _STOP_EVENTS[job_id] = event


def request_stop(job_id: str) -> bool:
    """Signal a continuous job to stop. Returns False if it isn't stoppable."""
    with _LOCK:
        event = _STOP_EVENTS.get(job_id)
    if event is None:
        return False
    event.set()
    return True


def request_agent_stop(job_id: str, agent_name: str) -> bool:
    """Stop one agent of a fleet job (its FleetStop switch); the rest keep running.
    False if the job is not a fleet with that agent."""
    with _LOCK:
        event = _STOP_EVENTS.get(job_id)
        if event is None or not hasattr(event, "stop_agent") or not event.stop_agent(agent_name):
            return False
        j = _JOBS.get(job_id)
        if j is not None and agent_name not in j["stopped_agents"]:
            j["stopped_agents"].append(agent_name)
    return True


def register_wake(job_id: str, event: "threading.Event") -> None:
    """Associate a wake Event with a (continuous) job so it can be evaluated on demand."""
    with _LOCK:
        _WAKE_EVENTS[job_id] = event


def request_wake(job_id: str) -> bool:
    """Signal a continuous job to evaluate now (skipping the price-move/timer wait).
    Returns False if the job has no wake event (one-shot run, or already finished)."""
    with _LOCK:
        event = _WAKE_EVENTS.get(job_id)
    if event is None:
        return False
    event.set()
    return True

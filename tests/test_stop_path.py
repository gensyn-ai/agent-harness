"""Issue #20: every dashboard Stop control ends in one shared stop path, and after a stop
the "live run in progress" lock is released so redeem is allowed again."""
import os
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from harness.api import jobs
from harness.api.app import create_app
from harness.api.routers import control
from harness.config import load_config
from harness.daemon import write_pid as _real_write_pid
from harness.runner import RunResult
from harness.store.repository import Repository

EXAMPLE = "configs/example.testnet.yaml"
LOCKED = "live run is in progress"


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    monkeypatch.setattr(jobs, "_JOBS", {})  # no jobs leaking in from other tests
    monkeypatch.setattr(jobs, "_STOP_EVENTS", {})
    monkeypatch.setattr("harness.api.sidecar.is_healthy", lambda _url: True)
    db = str(tmp_path / "batch.db")
    Repository.from_sqlite(db).engine.dispose()
    app = create_app(
        db_path=db, configs_dir=str(tmp_path / "ui"),
        sidecar_base_url="http://127.0.0.1:59999", dist_dir=None,
    )
    return TestClient(app), db


def _live_cfg(db: str, agent: str):
    cfg = load_config(EXAMPLE)
    cfg.mode = "live"
    cfg.agent.name = agent
    cfg.model.model_identifier = "m"
    cfg.logging.sqlite_path = db
    return cfg


def _seed_running_live_run(db: str, agent: str = "agent-a") -> str:
    """A live row left `running` by a worker that is gone (restart, killed daemon)."""
    repo = Repository.from_sqlite(db)
    rid = repo.start_run(_live_cfg(db, agent), "m", wallet_address="0xW")
    repo.engine.dispose()
    return rid


def _status(db: str, rid: str) -> str:
    repo = Repository.from_sqlite(db)
    try:
        return next(r.status for r in repo.list_runs() if r.run_id == rid)
    finally:
        repo.engine.dispose()


def _redeem_locked(client) -> bool:
    return LOCKED in client.post("/api/live/redeem", json={"market_address": "0xM"}).text


def _fake_daemon(monkeypatch, *, dies: bool = True):
    """A background fleet daemon that is up until SIGTERM'd (then gone, unless `dies`
    is False — still finishing its step past the stop timeout)."""
    state = {"up": True}

    def stop(pid_file):
        was_up, state["up"] = state["up"], not dies
        return was_up, 4242

    monkeypatch.setattr(control.daemon, "status", lambda pf: (state["up"], 4242))
    monkeypatch.setattr(control.daemon, "stop", stop)
    monkeypatch.setattr(control.daemon, "_is_alive", lambda pid: state["up"])
    monkeypatch.setattr(control.daemon, "write_pid", lambda pf, pid: None)
    return state


def _launch_live_one_shot(client, monkeypatch, db: str, agent: str = "agent-a"):
    """Launch a live one-shot whose (fake) runner trades until the stop event is set."""
    started = threading.Event()

    def fake_run(config, *, stop_event=None, on_started=None, **_kw):
        repo = Repository.from_sqlite(db)
        rid = repo.start_run(config, "m", wallet_address="0xW")
        on_started(rid)
        started.set()
        stop_event.wait(10)
        repo.finalize_run(rid, "stopped")
        repo.engine.dispose()
        return RunResult(rid, "stopped", config.mode, 0, None)

    monkeypatch.setattr("harness.runner.run", fake_run)
    cfg = _live_cfg(db, agent).canonical_dict()
    job = client.post("/api/runs/launch", json={"config": cfg}).json()
    assert started.wait(5)
    return job


def _wait_finished(client, job_id: str) -> None:
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and not client.get(f"/api/jobs/{job_id}").json()["finished_at"]:
        time.sleep(0.05)


@pytest.mark.parametrize("how", ["job", "run", "all"])
def test_after_stopping_an_in_process_live_run_redeem_is_allowed(ctx, monkeypatch, how):
    client, db = ctx
    job = _launch_live_one_shot(client, monkeypatch, db)
    assert _redeem_locked(client)

    rid = client.get(f"/api/jobs/{job['job_id']}").json()["run_id"]
    url = {"job": f"/api/jobs/{job['job_id']}/stop", "run": f"/api/runs/{rid}/stop",
           "all": "/api/jobs/stop-all"}[how]
    assert client.post(url).status_code == 200
    _wait_finished(client, job["job_id"])

    assert _status(db, rid) == "stopped"
    assert not _redeem_locked(client)


@pytest.mark.parametrize("how", ["watch", "all"])
def test_after_stopping_the_background_fleet_its_dead_rows_release_the_lock(ctx, monkeypatch, how):
    """A one-shot background fleet killed by Stop (or one that crashed) used to leave its
    live rows `running` forever, so redeem stayed blocked after the fleet was gone."""
    client, db = ctx
    _fake_daemon(monkeypatch)
    rid = _seed_running_live_run(db)
    assert _redeem_locked(client)

    url = {"watch": "/api/watch/stop", "all": "/api/jobs/stop-all"}[how]
    assert client.post(url).status_code == 200

    assert _status(db, rid) == "stopped"
    assert not _redeem_locked(client)


def test_daemon_still_finishing_its_step_keeps_the_lock(ctx, monkeypatch):
    client, db = ctx
    _fake_daemon(monkeypatch, dies=False)
    rid = _seed_running_live_run(db)

    assert client.post("/api/watch/stop").status_code == 200
    assert _status(db, rid) == "running"  # its own runner finalizes it on exit
    assert _redeem_locked(client)


def test_second_stop_force_kills_a_wedged_daemon_and_releases_the_lock(ctx, monkeypatch):
    """A daemon hung where it never checks its stop flag used to survive every Stop."""
    client, db = ctx
    state = _fake_daemon(monkeypatch, dies=False)
    monkeypatch.setattr(control.daemon, "write_pid", _real_write_pid)
    killed = []
    monkeypatch.setattr(
        control.daemon, "force_kill", lambda pid: killed.append(pid) or state.update(up=False)
    )
    rid = _seed_running_live_run(db)

    assert client.post("/api/watch/stop").json()["running"] is True  # first Stop: grace
    assert killed == [] and _redeem_locked(client)
    assert client.post("/api/watch/stop").json()["running"] is False  # second: forced
    assert killed == [4242]
    assert _status(db, rid) == "stopped"
    assert not _redeem_locked(client)


def test_orphan_row_is_not_mistaken_for_a_newer_job_with_the_same_agent_name(ctx, monkeypatch):
    """An orphan left by a restart, then the same agent relaunched: Stop on the orphan
    used to signal the new job and leave the orphan (and the lock) in place."""
    client, db = ctx
    orphan = _seed_running_live_run(db, agent="agent-a")
    time.sleep(0.01)
    job = _launch_live_one_shot(client, monkeypatch, db, agent="agent-a")

    r = client.post(f"/api/runs/{orphan}/stop").json()
    assert r["mode"] == "finalize"
    assert _status(db, orphan) == "stopped"
    assert client.get(f"/api/jobs/{job['job_id']}").json()["status"] == "running"

    client.post(f"/api/jobs/{job['job_id']}/stop")
    _wait_finished(client, job["job_id"])
    assert not _redeem_locked(client)


def test_every_stop_endpoint_uses_the_shared_stop_path(ctx, monkeypatch):
    client, db = ctx
    job = _launch_live_one_shot(client, monkeypatch, db)
    rid = client.get(f"/api/jobs/{job['job_id']}").json()["run_id"]

    signaled, daemon_stops = [], []
    monkeypatch.setattr(
        control, "_signal_stop", lambda job_id, agent=None: signaled.append((job_id, agent)) or True
    )
    monkeypatch.setattr(control, "_stop_daemon", lambda s: daemon_stops.append(1) or False)

    # Per-agent Stop: Live/Fleet agent rows + Run detail -> /runs/{id}/stop, or
    # /jobs/{id}/stop?agent= for a fleet member with no run yet; "Stop all" -> stop-all.
    client.post(f"/api/runs/{rid}/stop")
    client.post(f"/api/jobs/{job['job_id']}/stop", params={"agent": "agent-a"})
    client.post("/api/jobs/stop-all")
    assert signaled == [(job["job_id"], "agent-a")] * 2 + [(job["job_id"], None)]

    # Stop all also covers the background fleet daemon (/watch/stop is API/CLI only now).
    client.post("/api/watch/stop")
    assert len(daemon_stops) == 2

    jobs.request_stop(job["job_id"])  # let the fake worker exit
    _wait_finished(client, job["job_id"])


def test_daemon_stop_leaves_a_row_older_than_the_daemon_alone(ctx, monkeypatch):
    """A `running` row that predates the daemon is another process's (e.g. a CLI run)."""
    client, db = ctx
    _fake_daemon(monkeypatch)
    rid = _seed_running_live_run(db)
    pid_file = Path(db).parent / "batch.pid"
    pid_file.write_text("4242")
    later = time.time() + 60
    os.utime(pid_file, (later, later))

    assert client.post("/api/watch/stop").status_code == 200
    assert _status(db, rid) == "running"


# ------------------------------------------------------- per-agent stop switch (#71)
def _fleet_run_fn(db: str, started: dict):
    """Fake runner for a fleet member: opens its row, then trades until its stop switch."""

    def run(config, *, stop_event=None, on_started=None, **_kw):
        repo = Repository.from_sqlite(db)
        rid = repo.start_run(config, "m", wallet_address="0xW")
        if on_started:
            on_started(rid)
        started[config.agent.name] = rid
        stop_event.wait(10)
        repo.finalize_run(rid, "stopped")
        repo.engine.dispose()
        return RunResult(rid, "stopped", config.mode, 0, None)

    return run


def _wait_for(cond, timeout: float = 5) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cond():
            return True
        time.sleep(0.05)
    return False


def _launch_live_fleet(client, monkeypatch, db: str) -> tuple[dict, dict]:
    """In-process fleet of two live agents (alpha-agent, beta-agent) via /batch/launch."""
    from functools import partial

    from harness import batch

    for name in ("alpha", "beta"):
        cfg = _live_cfg(db, f"{name}-agent").canonical_dict()
        assert client.post("/api/configs", json={"name": name, "config": cfg}).status_code == 200
    started: dict = {}
    monkeypatch.setattr(
        "harness.batch.run_batch", partial(batch.run_batch, run_fn=_fleet_run_fn(db, started))
    )
    job = client.post("/api/batch/launch", json={"names": ["alpha", "beta"], "live": ["alpha", "beta"]})
    assert job.status_code == 200, job.text
    assert _wait_for(lambda: len(started) == 2)
    return job.json(), started


def test_stopping_one_agent_in_a_fleet_leaves_the_others_running(ctx, monkeypatch):
    client, db = ctx
    job, started = _launch_live_fleet(client, monkeypatch, db)

    r = client.post(f"/api/runs/{started['alpha-agent']}/stop").json()
    assert r["mode"] == "signal"
    assert _wait_for(lambda: _status(db, started["alpha-agent"]) == "stopped")

    body = client.get(f"/api/jobs/{job['job_id']}").json()
    assert body["status"] == "running" and not body["finished_at"]
    assert body["stopped_agents"] == ["alpha-agent"]
    assert _status(db, started["beta-agent"]) == "running"
    assert _redeem_locked(client)  # beta is still trading live

    # A member with no run row yet is reached by agent name on its job.
    client.post(f"/api/jobs/{job['job_id']}/stop", params={"agent": "beta-agent"})
    _wait_finished(client, job["job_id"])
    assert _status(db, started["beta-agent"]) == "stopped"
    assert not _redeem_locked(client)


def test_background_fleet_stops_one_agent_via_its_stop_file(ctx, monkeypatch, tmp_path):
    """The daemon is a separate process: per-agent Stop drops a stop file that the
    daemon's poller turns into that agent's switch. The rest of the fleet keeps going."""
    from harness import batch
    from harness.cli import _fleet_stop

    client, db = ctx
    _fake_daemon(monkeypatch)
    items = [(n, _live_cfg(db, f"{n}-agent")) for n in ("alpha", "beta")]
    batch.stop_dir(db).mkdir(parents=True, exist_ok=True)
    batch.stop_file(db, "beta-agent").touch()  # stale file from an earlier fleet
    stop = _fleet_stop(items, db)  # what `run-batch --foreground` builds
    assert not batch.stop_file(db, "beta-agent").exists()

    started: dict = {}
    results: list = []
    fleet = threading.Thread(
        target=lambda: results.extend(
            batch.run_batch(items, db_path=db, run_fn=_fleet_run_fn(db, started), stop_event=stop)
        )
    )
    fleet.start()
    assert _wait_for(lambda: len(started) == 2)

    r = client.post(f"/api/runs/{started['alpha-agent']}/stop").json()
    assert r["mode"] == "daemon"
    assert batch.stop_file(db, "alpha-agent").exists()
    assert _wait_for(lambda: _status(db, started["alpha-agent"]) == "stopped")
    assert _status(db, started["beta-agent"]) == "running"
    assert fleet.is_alive()

    stop.set()  # SIGTERM from Stop all
    fleet.join(5)
    assert {r.status for r in results} == {"stopped"}


def test_daemon_up_stop_on_an_older_orphan_finalizes_it_not_the_fleet_agent(ctx, monkeypatch):
    """A crashed fleet's orphan row, then the fleet relaunched with the same agent: Stop
    on the orphan used to drop the stop file and stop the healthy new agent instead."""
    from harness import batch

    client, db = ctx
    _fake_daemon(monkeypatch)
    orphan = _seed_running_live_run(db, agent="alpha-agent")
    pid_file = Path(db).parent / "batch.pid"
    pid_file.write_text("4242")
    later = time.time() + 60  # the daemon launched after the orphan row
    os.utime(pid_file, (later, later))

    r = client.post(f"/api/runs/{orphan}/stop").json()
    assert r["mode"] == "finalize"
    assert _status(db, orphan) == "stopped"
    assert not batch.stop_file(db, "alpha-agent").exists()


def test_stop_all_stops_every_agent_and_fleet_then_redeem_is_allowed(ctx, monkeypatch):
    client, db = ctx
    _fake_daemon(monkeypatch)
    daemon_row = _seed_running_live_run(db, agent="daemon-agent")
    job, started = _launch_live_fleet(client, monkeypatch, db)
    one_shot = _launch_live_one_shot(client, monkeypatch, db, agent="solo-agent")
    assert _redeem_locked(client)

    assert client.post("/api/jobs/stop-all").status_code == 200
    _wait_finished(client, job["job_id"])
    _wait_finished(client, one_shot["job_id"])

    for rid in (*started.values(), daemon_row):
        assert _status(db, rid) == "stopped"
    assert not _redeem_locked(client)

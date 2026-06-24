"""Trajectory store round-trip tests."""

import json
from datetime import timedelta

import pytest
from sqlmodel import Session, select

from harness.config import load_config
from harness.store.db import make_engine
from harness.store.models import Step
from harness.store.repository import Repository, _utcnow
from tests.test_config import EXAMPLE


def _repo() -> Repository:
    return Repository(make_engine(":memory:"))


def test_run_step_trade_roundtrip():
    repo = _repo()
    cfg = load_config(EXAMPLE)
    run_id = repo.start_run(cfg, model_identifier="deepseek/deepseek-v4-flash", wallet_address="0xabc")

    sid = repo.write_step(
        run_id,
        step_idx=0,
        observation={"markets": [{"id": "0x1", "implied": [0.4, 0.6]}], "cash": 1000.0},
        prompt={"system": "you are an analyst", "user": "market 0x1 ..."},
        llm_response_raw='{"action":"buy","market_address":"0x1","outcome_idx":0,"size_usdc":5}',
        llm_usage={"prompt_tokens": 100, "completion_tokens": 20},
        action_type="buy",
        action_params={"market_address": "0x1", "outcome_idx": 0, "size_usdc": 5.0, "shares": 12.5},
        action_result={"fill_usdc": 5.0, "shares": 12.5},
        tx_hash=None,
        latency_ms=1234,
        trade={
            "market_address": "0x1",
            "outcome_idx": 0,
            "side": "buy",
            "shares": 12.5,
            "quoted_usdc": 5.0,
            "fill_usdc": 5.0,
            "slippage_pct": 2.0,
            "mode": "paper",
            "simulated": True,
            "tx_hash": None,
            "status": "filled",
        },
    )
    assert isinstance(sid, int)

    repo.finalize_run(run_id, status="completed", pnl=1.5)

    traj = repo.get_trajectory(run_id)
    assert traj["run"]["run_id"] == run_id
    assert traj["run"]["status"] == "completed"
    assert traj["run"]["final_pnl_usdc"] == 1.5
    assert traj["run"]["config_hash"] == cfg.config_hash()
    assert traj["run"]["model_identifier"] == "deepseek/deepseek-v4-flash"
    assert len(traj["steps"]) == 1
    step = traj["steps"][0]
    assert step["action_type"] == "buy"
    assert step["observation_json"]["cash"] == 1000.0
    assert step["llm_usage_json"]["prompt_tokens"] == 100
    assert len(traj["trades"]) == 1
    assert traj["trades"][0]["fill_usdc"] == 5.0
    assert traj["trades"][0]["simulated"] is True


def test_export_jsonl(tmp_path):
    repo = _repo()
    cfg = load_config(EXAMPLE)
    run_id = repo.start_run(cfg, model_identifier="m/x")
    repo.write_step(
        run_id,
        step_idx=0,
        observation={"k": "v"},
        prompt={"system": "S", "user": "U"},
        llm_response_raw="A",
        action_type="hold",
    )
    out = repo.export_jsonl(run_id, tmp_path / "run.jsonl")
    lines = out.read_text().strip().splitlines()
    assert len(lines) == 1
    rec = json.loads(lines[0])
    assert rec["messages"][0] == {"role": "system", "content": "S"}
    assert rec["messages"][1] == {"role": "user", "content": "U"}
    assert rec["messages"][2] == {"role": "assistant", "content": "A"}
    assert rec["metadata"]["model_identifier"] == "m/x"
    assert rec["metadata"]["config_hash"] == cfg.config_hash()


def test_make_engine_must_exist_does_not_fabricate_db(tmp_path):
    # Read paths must surface a path typo, not silently create an empty DB.
    missing = tmp_path / "typo.db"
    with pytest.raises(FileNotFoundError):
        make_engine(str(missing), must_exist=True)
    assert not missing.exists()
    with pytest.raises(FileNotFoundError):
        Repository.from_sqlite(str(missing), must_exist=True)
    assert not missing.exists()


def test_recent_activity_excludes_stale_steps():
    repo = _repo()
    cfg = load_config(EXAMPLE)
    run_id = repo.start_run(cfg, model_identifier="m")
    fresh = repo.write_step(run_id, step_idx=0, action_type="hold")
    stale = repo.write_step(run_id, step_idx=1, action_type="hold")

    # Backdate the second step to two days ago.
    with Session(repo.engine) as s:
        row = s.exec(select(Step).where(Step.step_id == stale)).one()
        row.timestamp = _utcnow() - timedelta(days=2)
        s.add(row)
        s.commit()

    ids = [step.step_id for step, _run in repo.recent_activity()]
    assert fresh in ids
    assert stale not in ids  # default 24h window drops it

    # The bound is opt-out: within_seconds=None restores the unfiltered behaviour.
    all_ids = [step.step_id for step, _run in repo.recent_activity(within_seconds=None)]
    assert fresh in all_ids and stale in all_ids


def test_get_trajectory_missing_run():
    repo = _repo()
    try:
        repo.get_trajectory("nope")
    except KeyError:
        pass
    else:
        raise AssertionError("expected KeyError for missing run")

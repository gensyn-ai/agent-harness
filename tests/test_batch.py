"""Parallel batch tests — fully offline.

Multi-live mode selection and parallel orchestration are tested with an injected
`run_fn` (no real runs, no network, no DB), matching the `run_batch` seam.
"""

import textwrap
from pathlib import Path

import pytest

from harness import batch
from harness.config import load_config
from harness.runner import RunResult
from harness.store.db import make_engine
from harness.store.repository import Repository

MINIMAL = """
agent: {{name: {name}}}
mode: {mode}
model: {{}}
scaffold: {{archetype: {archetype}}}
risk: {{max_trade_usdc: 5, max_position_per_market_usdc: 20}}
"""


def _write_fleet(tmp_path, specs):
    d = tmp_path / "fleet"
    d.mkdir()
    for name, mode, arch in specs:
        (d / f"{name}.yaml").write_text(
            textwrap.dedent(MINIMAL.format(name=name, mode=mode, archetype=arch))
        )
    return d


def _items(specs):
    """Build (label, config) items without touching disk."""
    out = []
    for name, mode, arch in specs:
        import tempfile

        # load_config needs a file; use a throwaway.
        import os

        fd, p = tempfile.mkstemp(suffix=".yaml")
        os.write(fd, textwrap.dedent(MINIMAL.format(name=name, mode=mode, archetype=arch)).encode())
        os.close(fd)
        out.append((name, load_config(p)))
    return out


def _run_fn(record, *, raise_for=None):
    def run_fn(cfg):
        record.append(cfg.agent.name)
        if raise_for and cfg.agent.name == raise_for:
            raise RuntimeError("boom")
        return RunResult(
            run_id=f"run-{cfg.agent.name}", status="completed", mode=cfg.mode,
            trades=1, final_pnl_usdc=None,
        )

    return run_fn


# fleet loading
def test_load_fleet_reads_all_yaml(tmp_path):
    d = _write_fleet(tmp_path, [
        ("analyst", "paper", "single_market_analyst"),
        ("researcher", "paper", "research_value"),
        ("planner", "paper", "plan_execute"),
    ])
    items = batch.load_fleet(d)
    assert [label for label, _ in items] == ["analyst", "planner", "researcher"]  # sorted by filename


def test_load_fleet_empty_dir_errors(tmp_path):
    d = tmp_path / "empty"
    d.mkdir()
    with pytest.raises(batch.BatchError):
        batch.load_fleet(d)


def test_cli_run_batch_background_foreground_runs_selected(tmp_path, monkeypatch):
    """`run-batch --config <p> --background --foreground` loads only the chosen subset,
    runs the fleet once, and cleans up its own PID record + live marker."""
    import argparse
    import os

    from harness import cli, daemon

    d = _write_fleet(tmp_path, [
        ("a", "paper", "single_market_analyst"),
        ("b", "paper", "research_value"),
        ("c", "paper", "plan_execute"),
    ])
    db = tmp_path / "batch.db"
    pid_file = tmp_path / "batch.pid"
    daemon.write_pid(pid_file, os.getpid())  # the launcher recorded our pid

    loaded: dict = {}

    def fake_run_batch(items, *, db_path, max_workers=None, manifest=None, stop_event=None):
        loaded["labels"] = sorted(label for label, _ in items)
        loaded["stop_event"] = stop_event
        return [
            type("R", (), {"label": label, "status": "completed", "error": None})()
            for label, _ in items
        ]

    monkeypatch.setattr(batch, "run_batch", fake_run_batch)

    args = argparse.Namespace(
        stop=False, status=False,
        configs=[str(d / "a.yaml"), str(d / "b.yaml")],  # subset — exclude c
        configs_dir=None, db=str(db),
        all_paper=True, live=None, max_workers=None,
        watch=False, background=True, foreground=True,
        max_cycles=None, pid_file=str(pid_file), log_file=None,
    )
    assert cli._cmd_run_batch(args) == cli.EXIT_OK
    assert loaded["labels"] == ["a", "b"]            # c was not selected
    assert loaded["stop_event"] is not None          # SIGTERM (Stop) ends runs cleanly
    assert not pid_file.exists()                     # foreground body cleaned up its PID
    assert not (tmp_path / "batch.live").exists()    # no live trader -> no marker


# Multiple strategies may trade live through the same sidecar. The sidecar serializes
# wallet writes so their signer/nonce sequences cannot overlap.
def test_two_live_agents_allowed():
    items = _items([
        ("a", "live", "single_market_analyst"),
        ("b", "live", "research_value"),
        ("c", "paper", "plan_execute"),
    ])
    batch.resolve_modes(items, all_paper=False)
    assert [cfg.mode for _, cfg in items] == ["live", "live", "paper"]


def test_explicit_live_list_selects_multiple_agents():
    items = _items([
        ("a", "paper", "single_market_analyst"),
        ("b", "paper", "research_value"),
        ("c", "live", "plan_execute"),
    ])
    batch.resolve_modes(items, live=["a", "b"])
    assert [cfg.mode for _, cfg in items] == ["live", "live", "paper"]


def test_one_live_plus_paper_ok():
    items = _items([
        ("a", "live", "single_market_analyst"),
        ("b", "paper", "research_value"),
    ])
    batch.resolve_modes(items, all_paper=False)  # no raise
    assert [cfg.mode for _, cfg in items] == ["live", "paper"]


def test_all_paper_forces_everyone_paper():
    items = _items([
        ("a", "live", "single_market_analyst"),
        ("b", "paper", "research_value"),
    ])
    batch.resolve_modes(items, all_paper=True)
    assert all(cfg.mode == "paper" for _, cfg in items)


# parallel orchestration (injected run_fn)
def test_run_batch_runs_each_config_once():
    items = _items([
        ("a", "paper", "single_market_analyst"),
        ("b", "paper", "research_value"),
        ("c", "paper", "plan_execute"),
    ])
    record: list[str] = []
    results = batch.run_batch(items, run_fn=_run_fn(record))
    assert sorted(record) == ["a", "b", "c"]
    assert {r.label for r in results} == {"a", "b", "c"}
    assert all(r.status == "completed" and r.trades == 1 for r in results)
    # archetype is carried through for reporting
    assert {r.archetype for r in results} == {
        "single_market_analyst", "research_value", "plan_execute"
    }


def test_run_batch_is_crash_isolated():
    items = _items([
        ("ok1", "paper", "single_market_analyst"),
        ("bad", "paper", "research_value"),
        ("ok2", "paper", "plan_execute"),
    ])
    record: list[str] = []
    results = batch.run_batch(items, run_fn=_run_fn(record, raise_for="bad"))
    by_label = {r.label: r for r in results}
    assert by_label["bad"].status == "error" and "boom" in by_label["bad"].error
    assert by_label["ok1"].status == "completed"
    assert by_label["ok2"].status == "completed"  # one crash doesn't abort the fleet


def test_run_batch_forwards_on_started_as_each_agent_begins():
    items = _items([
        ("a", "paper", "single_market_analyst"),
        ("b", "paper", "research_value"),
    ])
    seen: list[str] = []

    def run_fn(cfg, on_started=None, **_kw):
        if on_started:
            on_started(f"run-{cfg.agent.name}")
        return RunResult(
            run_id=f"run-{cfg.agent.name}", status="completed", mode=cfg.mode,
            trades=0, final_pnl_usdc=None,
        )

    batch.run_batch(items, run_fn=run_fn, on_started=seen.append)
    assert sorted(seen) == ["run-a", "run-b"]


# retrieval by config (repository read methods)
def test_runs_retrievable_and_groupable_by_config():
    repo = Repository(make_engine(":memory:"))
    cfg_a = _items([("a", "paper", "single_market_analyst")])[0][1]
    cfg_b = _items([("b", "paper", "research_value")])[0][1]
    repo.start_run(cfg_a, "test/model")
    repo.start_run(cfg_b, "test/model")
    repo.start_run(cfg_a, "test/model")  # a second run of config A

    runs = repo.list_runs()
    assert len(runs) == 3
    groups: dict[str, list] = {}
    for r in runs:
        groups.setdefault(r.config_hash, []).append(r)
    assert len(groups) == 2  # two distinct configs
    counts = sorted(len(g) for g in groups.values())
    assert counts == [1, 2]

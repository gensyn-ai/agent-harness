"""Offline tests for the dashboard background settle loop."""

from __future__ import annotations

import threading
from unittest.mock import MagicMock, patch

from harness.api.settle_loop import SettleLoop


def test_settle_loop_one_pass_runs_due_settlement():
    loop = SettleLoop(
        db_path="/tmp/unused.db",
        sidecar_base_url="http://127.0.0.1:59997",
        interval_s=60,
    )
    fake_client = MagicMock()
    fake_client.health.return_value = {"ok": True}
    fake_repo = MagicMock()
    fake_repo.engine.dispose = MagicMock()
    fake_result = MagicMock()
    fake_result.settled_trades = 2
    fake_result.settled_markets = 1

    with (
        patch("harness.api.settle_loop.HttpDelphiClient", return_value=fake_client),
        patch("harness.api.settle_loop.Repository") as Repo,
        patch("harness.api.settle_loop.settlement.run_pass", return_value=fake_result) as settle,
    ):
        Repo.from_sqlite.return_value = fake_repo
        loop._one_pass()

    settle.assert_called_once_with(fake_repo, fake_client)
    assert loop.last_settled == 2
    assert loop.last_error is None
    fake_client.close.assert_called_once()
    fake_repo.engine.dispose.assert_called_once()


def test_settle_loop_skips_when_sidecar_down():
    loop = SettleLoop(
        db_path="/tmp/unused.db",
        sidecar_base_url="http://127.0.0.1:59997",
        interval_s=60,
    )
    from harness.delphi.client import DelphiError

    fake_client = MagicMock()
    fake_client.health.side_effect = DelphiError("unavailable", "down")
    fake_repo = MagicMock()
    fake_repo.engine.dispose = MagicMock()

    with (
        patch("harness.api.settle_loop.HttpDelphiClient", return_value=fake_client),
        patch("harness.api.settle_loop.Repository") as Repo,
        patch("harness.api.settle_loop.settlement.run_pass") as settle,
    ):
        Repo.from_sqlite.return_value = fake_repo
        loop._one_pass()

    settle.assert_not_called()
    assert loop.last_settled == 0
    assert loop.last_error is not None
    assert "sidecar" in loop.last_error


def test_settle_loop_start_stop():
    loop = SettleLoop(
        db_path="/tmp/unused.db",
        sidecar_base_url="http://127.0.0.1:59997",
        interval_s=3600,
    )
    with patch.object(loop, "_one_pass"):
        loop.start()
        assert loop.running
        # Let the thread enter wait
        threading.Event().wait(0.05)
        loop.stop(join_timeout=2.0)
    assert not loop.running


def test_create_app_respects_enable_settle_loop_false(tmp_path, monkeypatch):
    monkeypatch.delenv("DASHBOARD_SETTLE_LOOP", raising=False)
    from fastapi.testclient import TestClient

    from harness.api.app import create_app

    app = create_app(
        db_path=str(tmp_path / "t.db"),
        configs_dir=str(tmp_path / "ui"),
        sidecar_base_url="http://127.0.0.1:59997",
        dist_dir=None,
        enable_settle_loop=False,
    )
    with TestClient(app) as client:
        assert client.get("/api/health").json()["ok"] is True
        assert app.state.settle_loop is None

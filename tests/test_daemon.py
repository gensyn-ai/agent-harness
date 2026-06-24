"""Daemon PID-file + stop/status tests — no real processes are forked.

The fork/detach path (`daemon.start`) is exercised by the offline demo and manual
runs; here we test the pure helpers with injected `is_alive`/`kill` predicates,
matching the repo's dependency-injection-for-tests style.
"""

import signal

from harness import daemon
from harness.config import load_config
from tests.test_config import EXAMPLE


def test_pid_round_trip(tmp_path):
    pid_file = tmp_path / "watch.pid"
    daemon.write_pid(pid_file, 4321)
    assert daemon.read_pid(pid_file) == 4321


def test_read_pid_missing_or_garbage(tmp_path):
    assert daemon.read_pid(tmp_path / "absent.pid") is None
    p = tmp_path / "garbage.pid"
    p.write_text("not-a-pid")
    assert daemon.read_pid(p) is None


def test_default_paths_derive_from_db_dir():
    cfg = load_config(EXAMPLE)  # sqlite_path: ./data/harness.db
    pid_file, log_file = daemon.default_paths(cfg)
    assert pid_file.name == "watch.pid" and pid_file.parent.name == "data"
    assert log_file.name == "watch.log" and log_file.parent.name == "data"


def test_status_running(tmp_path):
    pid_file = tmp_path / "watch.pid"
    daemon.write_pid(pid_file, 111)
    running, pid = daemon.status(pid_file, is_alive=lambda _: True)
    assert running is True and pid == 111
    assert pid_file.exists()  # live -> file kept


def test_status_stale_is_cleaned(tmp_path):
    pid_file = tmp_path / "watch.pid"
    daemon.write_pid(pid_file, 222)
    running, pid = daemon.status(pid_file, is_alive=lambda _: False)
    assert running is False and pid == 222
    assert not pid_file.exists()  # stale -> removed


def test_status_no_file(tmp_path):
    running, pid = daemon.status(tmp_path / "absent.pid")
    assert running is False and pid is None


def test_stop_not_running(tmp_path):
    stopped, pid = daemon.stop(tmp_path / "absent.pid")
    assert stopped is False and pid is None


def test_stop_stale_file(tmp_path):
    pid_file = tmp_path / "watch.pid"
    daemon.write_pid(pid_file, 333)
    killed = []
    stopped, pid = daemon.stop(
        pid_file, kill=lambda *a: killed.append(a), is_alive=lambda _: False, sleep=lambda _: None
    )
    assert stopped is False and pid == 333
    assert killed == []            # nothing alive -> no signal sent
    assert not pid_file.exists()   # stale file cleaned


def test_stop_live_process(tmp_path):
    pid_file = tmp_path / "watch.pid"
    daemon.write_pid(pid_file, 444)
    killed = []
    alive = {"v": True}

    def kill(pid, sig):
        killed.append((pid, sig))
        alive["v"] = False  # process dies after SIGTERM

    stopped, pid = daemon.stop(
        pid_file, kill=kill, is_alive=lambda _: alive["v"], sleep=lambda _: None
    )
    assert stopped is True and pid == 444
    assert killed == [(444, signal.SIGTERM)]
    assert not pid_file.exists()   # cleaned after stop

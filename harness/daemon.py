import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable, Optional

from harness.config import HarnessConfig

"""
POSIX daemon plumbing for `harness watch`: detach a background process, track it
with a PID file, and stop/query it.

Detaching is done by re-launching the SAME entrypoint with `--foreground` under a
new session (`start_new_session=True`) — simpler and less fragile than a manual
double-fork, with the same effect (the child outlives the launching shell). The
foreground worker inherits `os.environ`, so secrets injected by
`uv run --env-file .env` carry over without re-running uv.

The PID-file helpers take injectable `is_alive` / `kill` so they unit-test
without spawning real processes.
"""


def data_dir_paths(data_dir: str | Path, name: str = "watch") -> tuple[Path, Path]:
    """`(pid_file, log_file)` named `<name>.pid`/`<name>.log` in `data_dir`.

    Used by config-less daemons (e.g. the leaderboard daemon, which spans a whole
    DB rather than one config) where pid/log derive from the DB directory directly."""
    d = Path(data_dir)
    return d / f"{name}.pid", d / f"{name}.log"


def default_paths(config: HarnessConfig) -> tuple[Path, Path]:
    """`(pid_file, log_file)` derived from the configured DB directory."""
    return data_dir_paths(Path(config.logging.sqlite_path).parent, "watch")


def read_pid(pid_file: Path) -> Optional[int]:
    """The PID recorded in `pid_file`, or None if absent/empty/garbage."""
    try:
        text = Path(pid_file).read_text().strip()
    except FileNotFoundError:
        return None
    try:
        return int(text)
    except ValueError:
        return None


def write_pid(pid_file: Path, pid: int) -> None:
    p = Path(pid_file)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(str(pid))


def _is_alive(pid: int) -> bool:
    """True if a process with `pid` exists.

    On Windows `os.kill(pid, 0)` is not a harmless probe: it sends a console
    control event that can interrupt the caller, so there we open a wait-only
    handle and poll it with a zero timeout instead."""
    if pid <= 0:
        return False
    try:
        if os.name == "nt":
            import _winapi

            try:
                handle = _winapi.OpenProcess(_winapi.SYNCHRONIZE, False, pid)
            except OSError as exc:
                if exc.winerror == 87:  # ERROR_INVALID_PARAMETER: no such PID
                    return False
                raise
            try:
                return _winapi.WaitForSingleObject(handle, 0) == _winapi.WAIT_TIMEOUT
            finally:
                _winapi.CloseHandle(handle)
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # exists, owned by someone else
    return True


def status(
    pid_file: Path, *, is_alive: Callable[[int], bool] = _is_alive
) -> tuple[bool, Optional[int]]:
    """`(running, pid)`. A stale PID file (recorded process gone) is removed."""
    pid = read_pid(pid_file)
    if pid is None:
        return False, None
    if is_alive(pid):
        return True, pid
    _unlink(pid_file)  # stale
    return False, pid


def stop(
    pid_file: Path,
    *,
    kill: Callable[[int, int], None] = os.kill,
    is_alive: Callable[[int], bool] = _is_alive,
    sleep: Callable[[float], None] = time.sleep,
    timeout_s: float = 10.0,
) -> tuple[bool, Optional[int]]:
    """Stop the daemon via SIGTERM and clean up the PID file.

    Returns `(stopped, pid)` — `stopped` is True if a live process was signalled
    (False if nothing was running / the file was stale).
    """
    pid = read_pid(pid_file)
    if pid is None:
        return False, None
    if not is_alive(pid):
        _unlink(pid_file)  # stale
        return False, pid

    kill(pid, signal.SIGTERM)
    deadline = timeout_s
    while deadline > 0 and is_alive(pid):
        sleep(0.2)
        deadline -= 0.2
    _unlink(pid_file)
    return True, pid


def force_kill(pid: int) -> None:
    """SIGKILL a daemon that ignored SIGTERM. The kernel ends it; it gets no cleanup."""
    try:
        os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def start(
    foreground_argv: list[str], *, pid_file: Path, log_file: Path, label: str = "watch"
) -> int:
    """Launch `foreground_argv` detached, recording its PID. Returns the PID.

    Raises RuntimeError if a live daemon is already recorded in `pid_file`.
    """
    running, pid = status(pid_file)
    if running:
        raise RuntimeError(f"{label} already running (pid {pid}); stop it first")

    log_path = Path(log_file)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log = open(log_path, "a", buffering=1)  # noqa: SIM115 — handed to the child
    try:
        proc = subprocess.Popen(
            foreground_argv,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,  # detach into its own session (setsid)
            cwd=os.getcwd(),
            env=os.environ.copy(),
        )
    finally:
        log.close()  # the child holds its own dup'd fd
    write_pid(pid_file, proc.pid)
    return proc.pid


def foreground_argv(
    config_path: str,
    *,
    max_cycles: Optional[int] = None,
    pid_file: Optional[Path] = None,
    competition: bool = False,
) -> list[str]:
    """The argv that runs the watch loop attached — what the daemon (and systemd) exec.

    `pid_file` is threaded through so the foreground worker cleans up the same
    record the launcher wrote.
    """
    argv = [sys.executable, "-m", "harness.cli", "watch", "--foreground", "--config", config_path]
    if max_cycles is not None:
        argv += ["--max-cycles", str(max_cycles)]
    if pid_file is not None:
        argv += ["--pid-file", str(pid_file)]
    if competition:
        argv.append("--competition")
    return argv


def _unlink(pid_file: Path) -> None:
    try:
        Path(pid_file).unlink()
    except FileNotFoundError:
        pass

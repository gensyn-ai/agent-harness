import re
import sys
from pathlib import Path
from typing import Callable, Optional

import yaml

from harness import daemon
from harness.config import HarnessConfig

"""
Competition fleet manager — one detached `harness watch` daemon PER agent.

A local competition is N agents racing on the same markets. Each agent runs as its
OWN detached watch daemon with its own PID file, so the leaderboard UI can stop and
start agents INDIVIDUALLY (a single `run-batch --watch` daemon runs every agent as a
thread in one process — one SIGTERM there would kill the whole fleet). The roster is
persisted as YAML under the competition's config dir, so restarting the serve process
shows + resumes the same agents instead of orphaning them.
"""

# The settle+mark daemon shares the leaderboard-daemon PID name/dir (one per DB), so
# `harness leaderboard-daemon --status/--stop` and the UI see the same process.
SETTLE_MARK_NAME = "leaderboard"


def _safe(name: str) -> str:
    """Filesystem-safe stem (same rule as the control router's `_safe_name`)."""
    return re.sub(r"[^A-Za-z0-9._-]+", "_", (name or "").strip()) or "agent"


def agents_dir(db_path: str) -> Path:
    """Where per-agent PID/log files live — `<db dir>/agents/`."""
    return Path(db_path).parent / "agents"


def agent_paths(db_path: str, name: str) -> tuple[Path, Path]:
    """`(pid_file, log_file)` for one agent, named by its (sanitised) agent name."""
    d = agents_dir(db_path)
    stem = _safe(name)
    return d / f"{stem}.pid", d / f"{stem}.log"


def config_path(configs_dir: str, name: str) -> Path:
    return Path(configs_dir) / f"{_safe(name)}.yaml"


def save_agent_config(configs_dir: str, cfg: HarnessConfig) -> Path:
    """Persist one agent's canonical config to the roster dir. The caller has already
    pointed `cfg.logging.sqlite_path` at the competition DB so the watch daemon writes
    there."""
    out_dir = Path(configs_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = config_path(configs_dir, cfg.agent.name)
    path.write_text(yaml.safe_dump(cfg.canonical_dict(), sort_keys=False))
    return path


def list_roster(configs_dir: str) -> list[Path]:
    """The saved roster (sorted YAML files), or [] when the dir is absent/empty."""
    d = Path(configs_dir)
    if not d.is_dir():
        return []
    return sorted(p for p in d.iterdir() if p.suffix in (".yaml", ".yml"))


def delete_roster(configs_dir: str) -> int:
    """Delete every saved roster config (used by the full-competition reset). Returns the
    number removed. Leaves the (now-empty) dir in place — harmless and avoids racing a
    concurrent save."""
    paths = list_roster(configs_dir)
    for p in paths:
        p.unlink(missing_ok=True)
    return len(paths)


def clear_agent_runtime(db_path: str) -> None:
    """Remove leftover per-agent PID/log files in `<db dir>/agents/`. The daemons are
    already stopped by the caller; this just tidies the runtime footprint so a fresh
    competition starts clean."""
    d = agents_dir(db_path)
    if not d.is_dir():
        return
    for p in d.iterdir():
        if p.suffix in (".pid", ".log"):
            p.unlink(missing_ok=True)


def clear_journals(db_path: str) -> None:
    """Remove curated reflection journals (`<db dir>/journal/*.journal.md`) so an agent
    name reused in a new competition starts with no leftover memory. Matches
    `reflection.journal_path`'s default location."""
    d = Path(db_path).parent / "journal"
    if not d.is_dir():
        return
    for p in d.glob("*.journal.md"):
        p.unlink(missing_ok=True)


def read_identity(p: str | Path) -> tuple[str, str, str]:
    """`(name, mode, network)` read cheaply from a roster YAML — no full validation/registry
    lookup, so a frequent status poll doesn't re-validate every config. Falls back to the
    filename stem + '?' on any parse error (a broken file shouldn't hide the others)."""
    path = Path(p)
    try:
        raw = yaml.safe_load(path.read_text())
        if not isinstance(raw, dict):
            return path.stem, "?", "?"
        name = (raw.get("agent") or {}).get("name") or path.stem
        return str(name), str(raw.get("mode", "?")), str(raw.get("network", "?"))
    except Exception:  # noqa: BLE001 — resilience: never let one bad file break /status
        return path.stem, "?", "?"


def launch_agent(
    config_file: str | Path,
    db_path: str,
    name: str,
    *,
    start: Optional[Callable[..., int]] = None,
) -> int:
    """Start a detached `harness watch` daemon for one agent. Returns its PID.

    Raises RuntimeError (from `daemon.start`) if the agent's daemon is already running.
    `start` defaults to `daemon.start` (resolved at call time, so tests can patch it).
    """
    pid_file, log_file = agent_paths(db_path, name)
    argv = daemon.foreground_argv(str(config_file), pid_file=pid_file, competition=True)
    return (start or daemon.start)(argv, pid_file=pid_file, log_file=log_file, label=f"agent:{name}")


def stop_agent(
    db_path: str,
    name: str,
    *,
    stop: Optional[Callable[..., tuple[bool, Optional[int]]]] = None,
) -> tuple[bool, Optional[int]]:
    pid_file, _ = agent_paths(db_path, name)
    return (stop or daemon.stop)(pid_file)


def agent_status(
    db_path: str,
    name: str,
    *,
    status_fn: Optional[Callable[..., tuple[bool, Optional[int]]]] = None,
) -> tuple[bool, Optional[int]]:
    pid_file, _ = agent_paths(db_path, name)
    return (status_fn or daemon.status)(pid_file)


# --------------------------------------------------------------------------- settle+mark
def _settle_mark_paths(db_path: str) -> tuple[Path, Path]:
    return daemon.data_dir_paths(Path(db_path).parent, SETTLE_MARK_NAME)


def _settle_mark_argv(db_path: str, pid_file: Path, interval_s: float, sidecar_url: Optional[str]) -> list[str]:
    argv = [
        sys.executable, "-m", "harness.cli", "leaderboard-daemon", "--foreground",
        "--db", db_path, "--interval", str(interval_s), "--pid-file", str(pid_file),
    ]
    if sidecar_url:
        argv += ["--sidecar-url", sidecar_url]
    return argv


def start_settle_mark(
    db_path: str,
    *,
    interval_s: float = 60.0,
    sidecar_url: Optional[str] = None,
    start: Optional[Callable[..., int]] = None,
) -> int:
    """Start the detached settle+mark loop (keeps the chart moving as markets resolve).
    Returns its PID. Raises RuntimeError if it's already running."""
    pid_file, log_file = _settle_mark_paths(db_path)
    argv = _settle_mark_argv(db_path, pid_file, interval_s, sidecar_url)
    return (start or daemon.start)(argv, pid_file=pid_file, log_file=log_file, label=SETTLE_MARK_NAME)


def stop_settle_mark(
    db_path: str,
    *,
    stop: Optional[Callable[..., tuple[bool, Optional[int]]]] = None,
) -> tuple[bool, Optional[int]]:
    pid_file, _ = _settle_mark_paths(db_path)
    return (stop or daemon.stop)(pid_file)


def settle_mark_status(
    db_path: str,
    *,
    status_fn: Optional[Callable[..., tuple[bool, Optional[int]]]] = None,
) -> tuple[bool, Optional[int]]:
    pid_file, _ = _settle_mark_paths(db_path)
    return (status_fn or daemon.status)(pid_file)

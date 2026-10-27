import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import quote

from harness import runner, watcher, wallets
from harness.config import HarnessConfig, assert_continuous_session_bounds, is_live_mode, load_config
from harness.delphi.client import HttpDelphiClient
from harness.store.repository import Repository
from harness.wallets import WalletEntry

"""
Parallel multi-agent execution.

A "fleet" is a directory of YAML configs. A single command runs them concurrently
against one or more sidecars/wallets. Several agents may trade live through the same
sidecar: the sidecar serializes wallet mutations to prevent signer/nonce races, while
the harness attributes each fill to the agent/run that requested it.

Two shapes:
- one-shot: each agent runs once (`run_batch`, a thread pool).
- continuous: one process, one watcher thread per agent (`run_batch_watch`).

Pass a `FleetStop` as `stop_event` to give every agent its own stop switch:
`stop_agent(name)` ends one agent, `set()` ends the whole fleet.

`run_batch` takes an injectable `run_fn` (default `runner.run`) so the
orchestration is exercised fully offline in tests.
"""


class BatchError(Exception):
    """Raised when a fleet selection or wallet mapping is invalid."""


@dataclass
class AgentResult:
    label: str                 # config filename stem
    agent_name: str
    archetype: str
    mode: str
    run_id: Optional[str]
    status: str                # completed | failed | error
    trades: int
    error: Optional[str] = None


FleetItem = tuple[str, HarnessConfig]


class _FileStop(threading.Event):
    """An agent's switch that also counts as set while any of `paths` exists, so the
    order-time check sees a recorded Stop before the 1 s poller copies it over."""

    def __init__(self, *paths: Path) -> None:
        super().__init__()
        self.paths = paths

    def is_set(self) -> bool:
        return super().is_set() or any(p.exists() for p in self.paths)


class FleetStop(threading.Event):
    """Fleet-wide stop with one switch per agent: `set()` stops every agent,
    `stop_agent(name)` stops only that one and the rest keep running.
    With `db_path` (the background fleet), each switch also reads the agent's stop
    file and the fleet-wide stop-all file."""

    def __init__(self, names, db_path: str | Path | None = None) -> None:
        super().__init__()
        self.agents = {
            n: _FileStop(stop_file(db_path, n), stop_all_file(db_path))
            if db_path is not None
            else threading.Event()
            for n in names
        }

    def set(self) -> None:
        for ev in self.agents.values():
            ev.set()
        super().set()

    def stop_agent(self, name: str) -> bool:
        ev = self.agents.get(name)
        if ev is not None:
            ev.set()
        return ev is not None


def _agent_stop(stop_event: Optional[threading.Event], name: str) -> Optional[threading.Event]:
    """The switch one agent watches: its own under a FleetStop, else the shared one."""
    return getattr(stop_event, "agents", {}).get(name, stop_event)


def stop_dir(db_path: str | Path) -> Path:
    return Path(db_path).parent / "batch.stop"


def stop_file(db_path: str | Path, agent_name: str) -> Path:
    """Per-agent stop file the background fleet daemon polls (`watch_stop_files`)."""
    return stop_dir(db_path) / quote(agent_name, safe="")


def stop_all_file(db_path: str | Path) -> Path:
    """Fleet-wide stop record (Stop all). `quote` escapes '%', so no agent's file is named this."""
    return stop_dir(db_path) / "%all"


def watch_stop_files(stop: FleetStop, db_path: str | Path, interval: float = 1.0) -> None:
    """Background-fleet poller: a stop file for an agent sets only that agent's switch;
    the stop-all file sets every switch. Runs until the whole fleet is stopped (call in a
    daemon thread)."""
    while not stop.wait(interval):
        if stop_all_file(db_path).exists():
            stop.set()
        for name in stop.agents:
            if stop_file(db_path, name).exists():
                stop.stop_agent(name)


def load_fleet(configs_dir: str | Path) -> list[FleetItem]:
    """Load + validate every `*.yaml`/`*.yml` in a directory, sorted by filename."""
    d = Path(configs_dir)
    if not d.is_dir():
        raise BatchError(f"configs dir not found: {d}")
    paths = sorted(p for p in d.iterdir() if p.suffix in (".yaml", ".yml"))
    if not paths:
        raise BatchError(f"no .yaml configs in {d}")
    return [(p.stem, load_config(p)) for p in paths]


def resolve_modes(
    items: list[FleetItem],
    *,
    all_paper: bool = False,
    live: Optional[str | list[str]] = None,
    manifest: Optional[dict[str, WalletEntry]] = None,
) -> None:
    """Resolve which fleet members trade live, in place.

    Precedence:
    - `live=<label or labels>` makes those agents `live` and every other agent `paper`.
      Errors if any requested label isn't in the fleet.
    - else `all_paper=True` forces every agent to paper.
    - else the saved per-config modes are used.

    Wallet-less agents share the default sidecar. Agents with wallet labels use the
    corresponding manifest entry; a missing entry is rejected for live trading rather
    than silently sending real-money orders through the default wallet.
    """
    manifest = manifest or {}
    if live is not None:
        requested = [live] if isinstance(live, str) else list(live)
        labels = [label for label, _ in items]
        missing = [label for label in requested if label not in labels]
        if missing:
            raise BatchError(
                f"live config(s) not found in fleet: {', '.join(missing)} "
                f"(have: {', '.join(labels)})"
            )
        requested_set = set(requested)
        for label, cfg in items:
            cfg.mode = "live" if label in requested_set else "paper"
    elif all_paper:
        for _, cfg in items:
            cfg.mode = "paper"

    # A named wallet must resolve explicitly; silently falling back to the default signer
    # would send a real-money order from the wrong wallet.
    for label, cfg in items:
        if not is_live_mode(cfg.mode):
            continue
        if cfg.wallet:
            entry = wallets.resolve(cfg.wallet, manifest)
            if entry is None:
                raise BatchError(
                    f"live agent '{label}' references wallet '{cfg.wallet}' which is not in the "
                    "wallet manifest. Add it to configs/wallets.yaml (or set WALLET_MANIFEST), "
                    "or set the agent to mode: paper."
                )


def _set_db(items: list[FleetItem], db_path: str) -> None:
    """Point the whole fleet at one trajectory DB (shared, WAL-enabled) and create
    the schema ONCE up front, so concurrent workers don't race on `create_all` DDL."""
    for _, cfg in items:
        cfg.logging.sqlite_path = db_path
    Repository.from_sqlite(db_path)  # init_db once in this thread; workers then no-op


def _result(label: str, cfg: HarnessConfig, *, run_id, status, trades, error=None) -> AgentResult:
    return AgentResult(
        label=label,
        agent_name=cfg.agent.name,
        archetype=cfg.scaffold.archetype,
        mode=cfg.mode,
        run_id=run_id,
        status=status,
        trades=trades,
        error=error,
    )


def run_batch(
    items: list[FleetItem],
    *,
    db_path: Optional[str] = None,
    run_fn: Callable[..., "runner.RunResult"] = runner.run,
    max_workers: Optional[int] = None,
    manifest: Optional[dict[str, WalletEntry]] = None,
    stop_event: Optional[threading.Event] = None,
    on_started: Optional[Callable[[str], None]] = None,
) -> list[AgentResult]:
    """Run each agent once, concurrently. Crash-isolated: one config's failure
    becomes its own `AgentResult(status="error")` and never aborts the fleet.

    When a config carries a `wallet` label present in `manifest`, that worker gets
    its own `HttpDelphiClient(base_url=...)` against that wallet's sidecar (pool);
    otherwise it runs against the shared default sidecar.

    `stop_event` (optional) is checked before each agent starts and forwarded to
    `run_fn` so a dashboard Stop can end in-flight runs between steps.

    `on_started` (optional) is forwarded to `run_fn` and fired as soon as each
    agent's run row exists, so a dashboard job can attach run ids while the
    fleet is still trading.
    """
    if db_path is not None:
        _set_db(items, db_path)
    manifest = manifest or {}

    def _invoke(cfg: HarnessConfig, client: Optional[HttpDelphiClient]):
        kwargs: dict = {}
        if client is not None:
            kwargs["client"] = client
        if stop_event is not None:
            kwargs["stop_event"] = _agent_stop(stop_event, cfg.agent.name)
        if on_started is not None:
            kwargs["on_started"] = on_started
        if not kwargs:
            return run_fn(cfg)
        try:
            return run_fn(cfg, **kwargs)
        except TypeError:
            # Injectable test fakes often only accept `cfg`.
            return run_fn(cfg)

    def _one(label: str, cfg: HarnessConfig) -> AgentResult:
        agent_stop = _agent_stop(stop_event, cfg.agent.name)
        if agent_stop is not None and agent_stop.is_set():
            return _result(
                label, cfg, run_id=None, status="stopped", trades=0,
                error="stopped: user requested stop",
            )
        entry = wallets.resolve(cfg.wallet, manifest)
        client = HttpDelphiClient(base_url=entry.base_url) if entry else None
        try:
            res = _invoke(cfg, client)
            return _result(label, cfg, run_id=res.run_id, status=res.status, trades=res.trades)
        except Exception as e:  # noqa: BLE001 — isolate a crashed agent from the fleet
            return _result(label, cfg, run_id=None, status="error", trades=0,
                           error=f"{type(e).__name__}: {e}")
        finally:
            if client is not None:
                client.close()  # batch owns the client it created (runner won't close it)

    workers = max_workers or min(len(items), 8)
    results: list[AgentResult] = []
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futures = {}
        for label, cfg in items:
            if stop_event is not None and stop_event.is_set():
                results.append(
                    _result(
                        label, cfg, run_id=None, status="stopped", trades=0,
                        error="stopped: user requested stop",
                    )
                )
                continue
            futures[ex.submit(_one, label, cfg)] = label
        for fut in as_completed(futures):
            results.append(fut.result())
    # Stable order by filename for predictable reporting.
    results.sort(key=lambda r: r.label)
    return results


def run_batch_watch(
    items: list[FleetItem],
    *,
    db_path: Optional[str] = None,
    stop_event: threading.Event,
    watch_fn: Callable[..., object] = watcher.watch,
    max_cycles: Optional[int] = None,
    manifest: Optional[dict[str, WalletEntry]] = None,
) -> None:
    """Continuous fleet: one watcher thread per agent, each on its own switch when
    `stop_event` is a FleetStop. Blocks until every watcher exits (set the event to
    shut the fleet down).

    A config with a `wallet` label in `manifest` watches against that wallet's own
    sidecar (pool); otherwise it uses the shared default sidecar."""
    for _, cfg in items:
        assert_continuous_session_bounds(cfg)
    if db_path is not None:
        _set_db(items, db_path)
    manifest = manifest or {}

    def _one(label: str, cfg: HarnessConfig) -> None:
        entry = wallets.resolve(cfg.wallet, manifest)
        try:
            watch_fn(
                cfg,
                stop_event=_agent_stop(stop_event, cfg.agent.name),
                max_cycles=max_cycles,
                base_url=entry.base_url if entry else None,
            )
        except Exception as e:  # noqa: BLE001 — a crashed watcher must not kill the fleet
            print(f"batch: agent {label} stopped — {type(e).__name__}: {e}", flush=True)

    threads = [
        threading.Thread(target=_one, args=(label, cfg), name=f"watch-{label}", daemon=True)
        for label, cfg in items
    ]
    for t in threads:
        t.start()
    # Join cooperatively so a KeyboardInterrupt in the caller can set the event.
    for t in threads:
        while t.is_alive():
            t.join(timeout=0.5)

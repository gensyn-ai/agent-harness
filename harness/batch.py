import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from harness import runner, watcher, wallets
from harness.config import HarnessConfig, is_live_mode, load_config
from harness.delphi.client import HttpDelphiClient
from harness.store.repository import Repository
from harness.wallets import WalletEntry

"""
Parallel multi-agent execution.

A "fleet" is a directory of YAML configs. A single command runs them concurrently
against ONE shared sidecar/wallet. Because Delphi has no sub-wallets, the safety
rule is: at most ONE agent may be live (`mode: live`); all others are `paper`.
Only `LiveExecutor` touches `/trade`, so exactly one agent ever mutates the
wallet and its trades are sequential within its own run — no combined live-wallet
state to track across parallel decisions.

Two shapes:
- one-shot: each agent runs once (`run_batch`, a thread pool).
- continuous: one process, one watcher thread per agent (`run_batch_watch`),
  sharing a stop_event for clean shutdown.

`run_batch` takes an injectable `run_fn` (default `runner.run`) so the
orchestration is exercised fully offline in tests.
"""


class BatchError(Exception):
    """Raised when a fleet violates the single-wallet / one-live invariant."""


# Delphi has no sub-wallets yet, so concurrent live traders on one wallet would corrupt
# portfolio attribution. The default is the strict global invariant
ALLOW_MULTI_LIVE = False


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
    live: Optional[str] = None,
    manifest: Optional[dict[str, WalletEntry]] = None,
) -> None:
    """Enforce the live-trader invariant in place.

    Precedence:
    - `live=<label>` makes exactly that agent `live` and every other `paper`
      (an explicit "pick the one live trader"). Errors if the label isn't in the fleet.
    - else `all_paper=True` forces every agent to paper.
    - else the saved per-config modes are used, subject to the live-trader rule below.

    Default rule (`ALLOW_MULTI_LIVE = False`): at most ONE live agent in the whole fleet,
    regardless of `wallet` labels. Delphi has no sub-wallets yet, so several real traders
    sharing one wallet would corrupt portfolio attribution. Everything beyond the single
    live agent must be `paper`.

    Dormant extension (`ALLOW_MULTI_LIVE = True`): the original per-wallet relaxation —
    at most one live agent per resolved sidecar (`base_url`), so N agents with distinct
    `wallet` labels (each → its own sidecar via the manifest) may all be live concurrently.
    Grouping is by the RESOLVED sidecar, not the raw label, so two labels pointing at the
    same sidecar still collide. A live agent whose label is missing from the manifest is
    rejected (else it silently trades on the shared default sidecar). This path is opt-in
    via the wallet manifest and is gated off by default; see `ALLOW_MULTI_LIVE`.
    """
    manifest = manifest or {}
    if live is not None:
        labels = [label for label, _ in items]
        if live not in labels:
            raise BatchError(f"live config not found in fleet: {live} (have: {', '.join(labels)})")
        for label, cfg in items:
            cfg.mode = "live" if label == live else "paper"
    elif all_paper:
        for _, cfg in items:
            cfg.mode = "paper"

    if not ALLOW_MULTI_LIVE:
        # Strict global invariant: at most one live agent across the whole fleet.
        live_labels = [label for label, cfg in items if is_live_mode(cfg.mode)]
        if len(live_labels) > 1:
            raise BatchError(
                f"more than one live agent in the fleet: {', '.join(live_labels)}. At most one "
                "live trader is allowed for now (Delphi has no sub-wallets). Set all but one to "
                "mode: paper, pass --all-paper, or use --live <label> to pick the single trader."
            )
        return

    # Group live agents by their resolved sidecar (None = the shared default sidecar).
    live_by_sidecar: dict[Optional[str], list[str]] = {}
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
            sidecar: Optional[str] = entry.base_url  # the resolved wallet/sidecar identity
        else:
            sidecar = None
        live_by_sidecar.setdefault(sidecar, []).append(label)

    shared = live_by_sidecar.get(None, [])
    if len(shared) > 1:
        raise BatchError(
            "more than one live agent shares the default wallet (no `wallet` label): "
            f"{', '.join(shared)}. Give each its own `wallet` label (one sidecar/wallet "
            "each), set all but one to mode: paper, or pass --all-paper."
        )
    for sidecar, labels in live_by_sidecar.items():
        if sidecar is not None and len(labels) > 1:
            raise BatchError(
                f"agents {', '.join(labels)} are all live on the same sidecar ({sidecar}) — two "
                "live agents on one wallet would corrupt portfolio attribution. Give each its "
                "own `wallet` label mapping to a distinct sidecar. One live agent per wallet."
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
) -> list[AgentResult]:
    """Run each agent once, concurrently. Crash-isolated: one config's failure
    becomes its own `AgentResult(status="error")` and never aborts the fleet.

    When a config carries a `wallet` label present in `manifest`, that worker gets
    its own `HttpDelphiClient(base_url=...)` against that wallet's sidecar (pool);
    otherwise it runs against the shared default sidecar.

    `stop_event` (optional) is checked before each agent starts and forwarded to
    `run_fn` so a dashboard Stop can end in-flight runs between steps.
    """
    if db_path is not None:
        _set_db(items, db_path)
    manifest = manifest or {}

    def _invoke(cfg: HarnessConfig, client: Optional[HttpDelphiClient]):
        kwargs: dict = {}
        if client is not None:
            kwargs["client"] = client
        if stop_event is not None:
            kwargs["stop_event"] = stop_event
        if not kwargs:
            return run_fn(cfg)
        try:
            return run_fn(cfg, **kwargs)
        except TypeError:
            # Injectable test fakes often only accept `cfg`.
            return run_fn(cfg)

    def _one(label: str, cfg: HarnessConfig) -> AgentResult:
        if stop_event is not None and stop_event.is_set():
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
    """Continuous fleet: one watcher thread per agent, all sharing `stop_event`.
    Blocks until every watcher exits (set the event to shut the fleet down).

    A config with a `wallet` label in `manifest` watches against that wallet's own
    sidecar (pool); otherwise it uses the shared default sidecar."""
    if db_path is not None:
        _set_db(items, db_path)
    manifest = manifest or {}

    def _one(label: str, cfg: HarnessConfig) -> None:
        entry = wallets.resolve(cfg.wallet, manifest)
        try:
            watch_fn(
                cfg,
                stop_event=stop_event,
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

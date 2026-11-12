import threading
import time
import uuid
from typing import Any, Callable, Optional

from harness import runner
from harness.config import HarnessConfig
from harness.delphi.client import (
    DelphiClientProtocol,
    DelphiError,
    HttpDelphiClient,
)
from harness.llm.base import LLMClient
from harness.runner import RunResult
from harness.scaffolds import get_scaffold
from harness.store.repository import Repository

"""
Continuous (daemon) mode: stay up and wake an evaluation on a significant price
move or a fixed timer.

A "wake" is just one call to `runner.run(config, ...)`. This module owns only
the *when* (polling + trigger detection); the *what* (observe -> think -> act ->
log) lives in the runner.
"""

# Prices keyed by lowercased market id -> per-outcome spot prices.
PriceMap = dict[str, list[float]]

# How finely the wake-enabled wait re-checks its events. 
_WAKE_POLL_SLICE_SECONDS = 0.5


def _read_prices(client: DelphiClientProtocol, market_ids: set[str]) -> PriceMap:
    """Best-effort current prices for a set of market ids.

    Markets that error (e.g. closed / window passed) or report no prices are
    simply skipped — a missing reading never crashes the watcher.
    """
    out: PriceMap = {}
    for mid in market_ids:
        try:
            prices = client.get_prices(mid).spot_prices
        except DelphiError:
            continue
        if prices:
            out[mid] = list(prices)
    return out


def _snapshot_selected(
    config: HarnessConfig, client: DelphiClientProtocol
) -> tuple[set[str], PriceMap]:
    """Monitored market ids + their baseline prices.

    Monitored = the scaffold's watchlist (`market_selection`) UNION markets the
    agent currently holds. Watchlist markets already carry prices from
    `select_markets(with_prices=True)`, so reuse them; held-but-unselected
    markets are baselined with a single `get_prices` each. All ids are
    lowercased so on-chain `positions()` addresses match `Market.id` /
    `get_prices` keys (matching `runner._market_by_id`'s case-insensitive view).
    """
    baseline: PriceMap = {}
    for m in get_scaffold(config).select_markets(client):
        if m.spot_prices:
            baseline[m.id.lower()] = list(m.spot_prices)

    held: set[str] = set()
    try:
        held = {p.market_address.lower() for p in client.positions()}
    except DelphiError:
        held = set()

    missing = held - baseline.keys()
    if missing:
        baseline.update(_read_prices(client, missing))

    monitored = baseline.keys() | held
    return set(monitored), baseline


def _moved(baseline: PriceMap, current: PriceMap, points: float) -> Optional[str]:
    """First market whose price moved >= `points` (absolute) on any outcome, else None."""
    for mid, base in baseline.items():
        cur = current.get(mid)
        if not cur:
            continue
        for b, c in zip(base, cur):
            if abs(c - b) >= points:
                return mid
    return None


def _log(message: str) -> None:
    """Progress line; goes to stdout so the daemon's log file captures it."""
    print(f"watch: {message}", flush=True)


def _wait_between_polls(
    timeout: float,
    *,
    stop_event: Optional[threading.Event],
    wake_event: Optional[threading.Event],
    sleep: Callable[[float], None],
    monotonic: Callable[[], float],
) -> None:
    """Block up to `timeout` seconds, returning early if stop or wake is signalled.
    """
    if wake_event is None:
        if stop_event is not None:
            stop_event.wait(timeout)
        else:
            sleep(timeout)
        return

    deadline = monotonic() + timeout
    while not wake_event.is_set():
        remaining = deadline - monotonic()
        if remaining <= 0:
            return
        slice_s = min(remaining, _WAKE_POLL_SLICE_SECONDS)
        if stop_event is not None:
            if stop_event.wait(slice_s):
                return  # stop set during the wait -> shut down promptly
        else:
            sleep(slice_s)


def _wake_key(reason: str, moved_id: Optional[str] = None) -> str:
    if reason.startswith("startup"):
        return "startup"
    if reason.startswith("manual"):
        return "manual"
    if moved_id:
        return f"price:{moved_id}"
    if "timer" in reason:
        return "timer"
    if reason.startswith("position review"):
        return "position_review"
    return reason[:80]


def _session_cap_reason(
    config: HarnessConfig,
    *,
    repo: Optional[Repository],
    session_id: str,
    evaluations_done: int,
    elapsed_s: float,
    cycle_cap: Optional[int],
) -> Optional[str]:
    """Return a stop note when a session-level count or clock is exhausted."""
    if cycle_cap is not None and evaluations_done >= cycle_cap:
        return f"stopped: max_cycles ({cycle_cap}) reached"
    runtime = config.watch.max_runtime_seconds
    if runtime is not None and elapsed_s >= runtime:
        return f"stopped: max_runtime_seconds ({runtime}) reached"
    if not isinstance(repo, Repository) or not session_id:
        return None
    stats = repo.session_stats(session_id)
    buy_cap = config.risk.max_session_buys
    if buy_cap >= 0 and stats["filled_buys"] >= buy_cap:
        return f"stopped: max_session_buys ({buy_cap}) reached"
    return None


def watch(
    config: HarnessConfig,
    *,
    client: Optional[DelphiClientProtocol] = None,
    llm: Optional[LLMClient] = None,
    repo: Optional[Repository] = None,
    run_fn: Callable[..., RunResult] = runner.run,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
    max_cycles: Optional[int] = None,
    stop_event: Optional[threading.Event] = None,
    wake_event: Optional[threading.Event] = None,
    base_url: Optional[str] = None,
) -> list[RunResult]:
    """Run the agent continuously until stopped (or `max_cycles` evaluations).

    Wakes an evaluation when a monitored market moves >= `watch.price_move_points`
    or `watch.timer_seconds` elapses since the last evaluation, or — while the last
    evaluation left positions open — `watch.position_review_seconds` elapses. `run_fn`/`sleep`/
    `monotonic` are injectable for offline tests.

    `stop_event` (optional) makes the loop cooperatively interruptible from another
    thread — the parallel batch daemon runs one watcher per agent and sets a shared
    event on SIGTERM. When provided, the inter-poll wait uses it so shutdown is
    prompt; when None, the loop uses the plain `sleep` (single-agent daemon path).

    `wake_event` (optional) lets a user force an evaluation immediately, regardless of
    the price-move/timer triggers — the dashboard's manual "wake" button sets it. It is
    consumed (cleared) once acted on, so each click yields exactly one extra wake.

    Error policy: the first evaluation fails fast (a misconfig / unfunded wallet
    surfaces immediately, like `harness run`). On later cycles a transient
    `DelphiError` is logged and the loop continues, but a `FundingError` /
    `NetworkMismatchError` (persistent faults) propagates and stops the daemon —
    a drained wallet should not spin forever.
    """
    owns_client = client is None
    if client is None:
        # `base_url` (wallet pool) points this watcher at its agent's dedicated
        # sidecar; None falls back to the shared default (SERVICE_PORT).
        client = HttpDelphiClient(base_url=base_url)

    cap = max_cycles if max_cycles is not None else config.watch.max_cycles
    session_id = uuid.uuid4().hex
    session_started = monotonic()
    cycle_idx = 0
    cooldown = max(0, int(config.watch.min_wake_interval_seconds or 0))

    results: list[RunResult] = []
    state: dict[str, Any] = {}  # holds monitored/baseline/last_eval (mutated by _run_once)

    def _run_once(reason: str, *, moved_id: Optional[str] = None) -> None:
        nonlocal cycle_idx
        cycle_idx += 1
        wake_reason = _wake_key(reason, moved_id)
        _log(f"waking — {reason} (session={session_id[:8]} cycle={cycle_idx})")
        # Forward the stop event INTO the evaluation: a wake can run many steps
        # (max_steps=-1 by default), so without this a stop request sits unseen
        # until the whole evaluation finishes instead of ending it between steps.
        result = run_fn(
            config,
            client=client,
            llm=llm,
            repo=repo,
            stop_event=stop_event,
            session_id=session_id,
            wake_reason=wake_reason,
            cycle_idx=cycle_idx,
        )
        results.append(result)
        # A failed run (429, auth, crash) never computed holdings — keep the last
        # known value so one transient error doesn't switch position reviews off.
        if result.status != "failed":
            state["holds_positions"] = getattr(result, "holds_positions", False)
        suffix = f" — {result.error}" if result.status != "completed" and result.error else ""
        _log(
            f"run {result.run_id} {result.status} "
            f"(trades={result.trades}, evaluations={len(results)}){suffix}"
        )
        # Positions and the open top-N can change after a trade — re-derive.
        state["monitored"], state["baseline"] = _snapshot_selected(config, client)
        state["last_eval"] = monotonic()

    try:
        # Built inside the try so a construction failure still closes the client.
        if llm is None:
            from harness.llm.openrouter_client import client_for

            llm = client_for(config.model)
        if repo is None:
            repo = Repository.from_sqlite(config.logging.sqlite_path)

        state["monitored"], state["baseline"] = _snapshot_selected(config, client)
        state["last_eval"] = None  # cooldown starts only after a completed evaluation
        _log(
            f"started — session={session_id[:8]} monitoring {len(state['monitored'])} market(s); "
            f"move>={config.watch.price_move_points} or timer>={config.watch.timer_seconds}s; "
            f"cooldown>={cooldown}s"
        )

        def _stopping() -> bool:
            return stop_event is not None and stop_event.is_set()

        def _should_stop_session() -> Optional[str]:
            return _session_cap_reason(
                config,
                repo=repo if isinstance(repo, Repository) else None,
                session_id=session_id,
                evaluations_done=len(results),
                elapsed_s=monotonic() - session_started,
                cycle_cap=cap,
            )

        if config.watch.evaluate_on_start and not _stopping():
            _run_once("startup")  # outside the try below: first eval fails fast
            stop_note = _should_stop_session()
            if stop_note:
                _log(stop_note)
                return results

        while (cap is None or len(results) < cap) and not _stopping():
            stop_note = _should_stop_session()
            if stop_note:
                _log(stop_note)
                break

            last_eval = state.get("last_eval")
            remaining_cooldown = 0.0
            if last_eval is not None and cooldown > 0:
                remaining_cooldown = max(0.0, cooldown - (monotonic() - last_eval))
            wait_s = config.watch.poll_interval_seconds
            if remaining_cooldown > 0:
                wait_s = min(wait_s, remaining_cooldown)

            _wait_between_polls(
                wait_s,
                stop_event=stop_event,
                # Ignore manual wake during cooldown so the event stays set until it can run.
                wake_event=None if remaining_cooldown > 0 else wake_event,
                sleep=sleep,
                monotonic=monotonic,
            )
            if _stopping():
                break  # stop set during the wait -> shut down

            last_eval = state.get("last_eval")
            in_cooldown = (
                last_eval is not None
                and cooldown > 0
                and (monotonic() - last_eval) < cooldown
            )
            if in_cooldown:
                continue

            # A manual wake forces an evaluation now, independent of move/timer.
            forced = wake_event is not None and wake_event.is_set()
            if forced:
                wake_event.clear()

            current = _read_prices(client, state["monitored"])
            moved_id = _moved(state["baseline"], current, config.watch.price_move_points)
            anchor = last_eval if last_eval is not None else session_started
            elapsed = monotonic() - anchor
            timer = elapsed >= config.watch.timer_seconds
            review_s = config.watch.position_review_seconds
            review = bool(
                state.get("holds_positions") and review_s is not None and elapsed >= review_s
            )

            if not (forced or moved_id or timer or review):
                continue

            reason = (
                "manual wake"
                if forced
                else f"price move in {moved_id}"
                if moved_id
                else f"{int(elapsed)}s timer"
                if timer
                else f"position review after {int(elapsed)}s"
            )
            if not results:
                _run_once(reason, moved_id=moved_id)  # still the first eval — fail fast
                continue
            try:
                _run_once(reason, moved_id=moved_id)
            except DelphiError as e:  # transient sidecar/chain blip — keep watching
                _log(f"evaluation skipped — transient error: {e}")

        return results
    finally:
        if owns_client:
            client.close()

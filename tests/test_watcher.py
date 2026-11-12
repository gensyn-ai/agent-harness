"""Continuous (watch) loop tests — fully offline.

Drives `watcher.watch` with an injected fake clock, fake `sleep`, fake `run_fn`,
and a `MockDelphiClient` whose prices are mutated to simulate swings. No sidecar,
no network, no real waiting. Mirrors the injection style of test_runner_paper.py.
"""

import threading

import pytest

from harness import watcher
from harness.config import load_config
from harness.delphi.client import DelphiError
from harness.delphi.mock import MockDelphiClient
from harness.runner import FundingError, RunResult
from tests.test_config import EXAMPLE

MOCK_MARKET = "0x1111111111111111111111111111111111111111"


class Clock:
    """Mutable monotonic clock; `monotonic()` returns the current value."""

    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


class StopWatch(Exception):
    """Sentinel raised by the fake sleep to bound an otherwise-infinite idle loop."""


class Sleeper:
    """Fake `sleep`: advances the clock, optionally runs a per-call hook, and can
    raise `StopWatch` after a bounded number of calls."""

    def __init__(self, clock, *, advance=0.0, hooks=None, stop_after=None):
        self.clock = clock
        self.advance = advance
        self.hooks = hooks or {}          # call-index -> callable
        self.stop_after = stop_after
        self.calls = 0

    def __call__(self, _seconds):
        hook = self.hooks.get(self.calls)
        if hook:
            hook()
        self.clock.t += self.advance
        self.calls += 1
        if self.stop_after is not None and self.calls >= self.stop_after:
            raise StopWatch()


def _recording_run_fn(records, *, raises=None):
    """A fake `run_fn` that records each call and returns a completed RunResult.

    `raises` maps a call-index to an exception to raise on that call.
    """
    raises = raises or {}

    def run_fn(config, *, client, llm, repo, stop_event=None, **_kw):
        i = len(records)
        records.append(i)
        if i in raises:
            raise raises[i]
        return RunResult(f"run-{i}", "completed", config.mode, 0, None)

    return run_fn


def _cfg(**watch_overrides):
    cfg = load_config(EXAMPLE)
    cfg.model.model_identifier = "test/model"
    # Defaults that isolate the trigger under test; override per case.
    cfg.watch.evaluate_on_start = False
    cfg.watch.price_move_points = 0.10
    cfg.watch.timer_seconds = 10**9       # effectively disabled unless overridden
    cfg.watch.poll_interval_seconds = 1
    cfg.watch.min_wake_interval_seconds = 0  # isolate trigger tests from the cooldown default
    for k, v in watch_overrides.items():
        setattr(cfg.watch, k, v)
    return cfg


def _set_price(client, market, prices):
    client._markets[market].spot_prices = prices
    client._markets[market].implied_probabilities = prices


def _watch(cfg, client, records, sleeper, clock, **kw):
    return watcher.watch(
        cfg,
        client=client,
        llm=object(),                      # never used: run_fn is faked
        repo=object(),
        run_fn=_recording_run_fn(records, **kw),
        sleep=sleeper,
        monotonic=clock,
        max_cycles=cfg.watch.max_cycles,
    )


def test_wakes_on_price_move():
    cfg = _cfg(max_cycles=1)
    client = MockDelphiClient()
    records: list[int] = []
    clock = Clock()
    # On the first poll, swing 0x1111 from 0.40 -> 0.55 (Δ=0.15 >= 0.10).
    sleeper = Sleeper(clock, hooks={0: lambda: _set_price(client, MOCK_MARKET, [0.55, 0.45])})

    results = watcher.watch(
        cfg, client=client, llm=object(), repo=object(),
        run_fn=_recording_run_fn(records), sleep=sleeper, monotonic=clock, max_cycles=1,
    )

    assert len(records) == 1
    assert len(results) == 1 and results[0].run_id == "run-0"


def test_below_threshold_does_not_wake():
    cfg = _cfg()  # max_cycles=None -> runs forever; bounded by the sleeper
    client = MockDelphiClient()
    records: list[int] = []
    clock = Clock()
    # A small move (Δ=0.04 < 0.10) and the timer is disabled -> never wakes.
    sleeper = Sleeper(
        clock,
        hooks={0: lambda: _set_price(client, MOCK_MARKET, [0.44, 0.56])},
        stop_after=4,
    )
    with pytest.raises(StopWatch):
        _watch(cfg, client, records, sleeper, clock)
    assert records == []  # never evaluated


def test_wakes_on_timer():
    cfg = _cfg(timer_seconds=100, max_cycles=1)
    client = MockDelphiClient()
    records: list[int] = []
    clock = Clock()
    # Prices static; each poll advances the clock 60s -> timer fires on the 2nd.
    sleeper = Sleeper(clock, advance=60.0)

    _watch(cfg, client, records, sleeper, clock)

    assert len(records) == 1
    assert sleeper.calls == 2  # first poll under the timer, second crosses it


def test_baseline_resets_after_evaluation():
    cfg = _cfg()  # forever; bounded by the sleeper. timer disabled.
    client = MockDelphiClient()
    records: list[int] = []
    clock = Clock()
    # Jump once to a new sustained level: first poll wakes; later polls at the
    # SAME level must not re-wake (proves the baseline re-snapshots on eval).
    sleeper = Sleeper(
        clock,
        hooks={0: lambda: _set_price(client, MOCK_MARKET, [0.55, 0.45])},
        stop_after=5,
    )
    with pytest.raises(StopWatch):
        _watch(cfg, client, records, sleeper, clock)
    assert records == [0]  # exactly one evaluation despite many polls


def test_max_cycles_bounds_evaluations():
    cfg = _cfg(max_cycles=3)
    client = MockDelphiClient()
    records: list[int] = []
    clock = Clock()

    # Toggle the price far enough on every poll so each poll clears the (re-based) threshold.
    levels = [[0.55, 0.45], [0.40, 0.60]]

    def toggle():
        _set_price(client, MOCK_MARKET, levels[sleeper.calls % 2])

    sleeper = Sleeper(clock, hooks={i: toggle for i in range(10)})
    results = _watch(cfg, client, records, sleeper, clock)
    assert len(results) == 3
    assert len(records) == 3


def test_evaluate_on_start_runs_before_first_sleep():
    cfg = _cfg(evaluate_on_start=True, max_cycles=1)
    client = MockDelphiClient()
    records: list[int] = []
    clock = Clock()
    sleeper = Sleeper(clock)

    _watch(cfg, client, records, sleeper, clock)

    assert records == [0]
    assert sleeper.calls == 0  # the startup eval happened, then cap hit, no sleep


def test_first_evaluation_fails_fast():
    cfg = _cfg(evaluate_on_start=True, max_cycles=1)
    client = MockDelphiClient()
    records: list[int] = []
    clock = Clock()
    sleeper = Sleeper(clock)
    # A FundingError on the first (startup) eval must propagate, not be swallowed.
    with pytest.raises(FundingError):
        _watch(cfg, client, records, sleeper, clock,
               raises={0: FundingError("unfunded")})
    assert records == [0]


def test_stop_event_is_forwarded_into_each_evaluation():
    # A stop clicked mid-evaluation must reach the runner (which checks it between
    # steps). Without forwarding, an evaluation with max_steps=-1 ignores stop until
    # its own fill caps end it.
    cfg = _cfg(evaluate_on_start=True, max_cycles=1)
    client = MockDelphiClient()
    clock = Clock()
    sleeper = Sleeper(clock)
    stop = threading.Event()
    seen: dict[str, object] = {}

    def run_fn(config, *, client, llm, repo, stop_event=None, **_kw):
        seen["stop_event"] = stop_event
        seen["session_id"] = _kw.get("session_id")
        seen["wake_reason"] = _kw.get("wake_reason")
        return RunResult("run-0", "completed", config.mode, 0, None)

    watcher.watch(
        cfg, client=client, llm=object(), repo=object(),
        run_fn=run_fn, sleep=sleeper, monotonic=clock, max_cycles=1,
        stop_event=stop,
    )
    assert seen["stop_event"] is stop
    assert seen["wake_reason"] == "startup"
    assert seen["session_id"]


def test_pre_set_stop_event_returns_without_evaluating():
    # The parallel batch stops all watchers via a shared Event; a set event must
    # short-circuit the loop (no startup eval, no sleeping).
    cfg = _cfg(evaluate_on_start=True, max_cycles=None)
    client = MockDelphiClient()
    records: list[int] = []
    clock = Clock()
    sleeper = Sleeper(clock)
    stop = threading.Event()
    stop.set()

    results = watcher.watch(
        cfg, client=client, llm=object(), repo=object(),
        run_fn=_recording_run_fn(records), sleep=sleeper, monotonic=clock,
        stop_event=stop,
    )
    assert results == []
    assert records == []
    assert sleeper.calls == 0


def test_pre_set_wake_event_forces_evaluation():
    # A manual wake forces one evaluation even with no price move and the timer disabled.
    cfg = _cfg(max_cycles=1)  # timer effectively off; prices static
    client = MockDelphiClient()
    records: list[int] = []
    clock = Clock()
    sleeper = Sleeper(clock)
    wake = threading.Event()
    wake.set()

    results = watcher.watch(
        cfg, client=client, llm=object(), repo=object(),
        run_fn=_recording_run_fn(records), sleep=sleeper, monotonic=clock,
        max_cycles=1, wake_event=wake,
    )
    assert len(records) == 1                  # evaluated despite no move/timer trigger
    assert results[0].run_id == "run-0"
    assert not wake.is_set()                  # the wake was consumed (one click -> one wake)


def test_wake_event_set_mid_wait_triggers_evaluation():
    # Setting the wake event while the loop is sleeping is detected on the next slice and
    # forces an evaluation — proves the interruptible wait honours an asynchronous wake.
    cfg = _cfg(max_cycles=1)
    client = MockDelphiClient()
    records: list[int] = []
    clock = Clock()
    wake = threading.Event()
    sleeper = Sleeper(clock, hooks={0: wake.set})  # set the wake during the first slice-sleep

    results = watcher.watch(
        cfg, client=client, llm=object(), repo=object(),
        run_fn=_recording_run_fn(records), sleep=sleeper, monotonic=clock,
        max_cycles=1, wake_event=wake,
    )
    assert len(records) == 1
    assert not wake.is_set()


def test_stop_takes_priority_over_a_pending_wake():
    # A set stop must short-circuit even if a wake is also pending — Stop wins over Wake.
    cfg = _cfg(max_cycles=None)
    client = MockDelphiClient()
    records: list[int] = []
    clock = Clock()
    sleeper = Sleeper(clock)
    stop = threading.Event()
    stop.set()
    wake = threading.Event()
    wake.set()

    results = watcher.watch(
        cfg, client=client, llm=object(), repo=object(),
        run_fn=_recording_run_fn(records), sleep=sleeper, monotonic=clock,
        stop_event=stop, wake_event=wake,
    )
    assert results == []
    assert records == []
    assert sleeper.calls == 0


def test_later_transient_error_is_tolerated():
    # Use the timer to trigger every poll so we don't depend on price baselines.
    cfg = _cfg(evaluate_on_start=True, timer_seconds=10, max_cycles=2)
    client = MockDelphiClient()
    records: list[int] = []
    clock = Clock()
    sleeper = Sleeper(clock, advance=100.0)  # every poll crosses the 10s timer
    # call 0 (startup) ok, call 1 transient DelphiError (swallowed), call 2 ok.
    results = _watch(cfg, client, records, sleeper, clock,
                     raises={1: DelphiError("transient", "sidecar blip")})

    assert len(records) == 3       # run_fn invoked three times
    assert len(results) == 2       # only the two successful evals count
    assert [r.run_id for r in results] == ["run-0", "run-2"]


def test_cooldown_blocks_price_and_timer_wakes():
    cfg = _cfg(
        evaluate_on_start=True,
        max_cycles=2,
        timer_seconds=1,
        min_wake_interval_seconds=100,
    )
    client = MockDelphiClient()
    records: list[int] = []
    clock = Clock()
    sleeper = Sleeper(clock, advance=10.0, stop_after=4)
    with pytest.raises(StopWatch):
        _watch(cfg, client, records, sleeper, clock)
    assert records == [0]


def test_wake_after_cooldown_elapses():
    cfg = _cfg(
        evaluate_on_start=True,
        max_cycles=2,
        timer_seconds=1,
        min_wake_interval_seconds=50,
    )
    client = MockDelphiClient()
    records: list[int] = []
    clock = Clock()
    sleeper = Sleeper(clock, advance=50.0)
    results = _watch(cfg, client, records, sleeper, clock)
    assert len(records) == 2
    assert len(results) == 2


def test_runtime_cap_stops_the_session():
    cfg = _cfg(evaluate_on_start=True, max_cycles=99, max_runtime_seconds=5)
    cfg.watch.min_wake_interval_seconds = 0
    client = MockDelphiClient()
    records: list[int] = []
    clock = Clock()

    def run_fn(config, *, client, llm, repo, stop_event=None, **_kw):
        records.append(len(records))
        clock.t += 10  # evaluation itself burns the runtime budget
        return RunResult(f"run-{records[-1]}", "completed", config.mode, 0, None)

    results = watcher.watch(
        cfg,
        client=client,
        llm=object(),
        repo=object(),
        run_fn=run_fn,
        sleep=Sleeper(clock, advance=1.0, stop_after=8),
        monotonic=clock,
        max_cycles=99,
    )
    assert len(results) == 1


def _holding_run_fn(records):
    def run_fn(config, **_kw):
        records.append(len(records))
        return RunResult(f"run-{len(records)}", "completed", config.mode, 1, None, holds_positions=True)

    return run_fn


def test_open_position_wakes_a_review_before_the_timer():
    # #50: while the last evaluation left a position open, re-check it after
    # position_review_seconds even though prices and the long timer have not moved.
    cfg = _cfg(evaluate_on_start=True, position_review_seconds=100, max_cycles=2)
    clock = Clock()
    sleeper = Sleeper(clock, advance=60.0)
    records: list[int] = []
    watcher.watch(
        cfg, client=MockDelphiClient(), llm=object(), repo=object(),
        run_fn=_holding_run_fn(records), sleep=sleeper, monotonic=clock, max_cycles=2,
    )
    assert len(records) == 2 and sleeper.calls == 2


def test_no_review_wake_without_a_position():
    cfg = _cfg(evaluate_on_start=True, position_review_seconds=100)
    clock = Clock()
    sleeper = Sleeper(clock, advance=60.0, stop_after=5)
    records: list[int] = []
    with pytest.raises(StopWatch):
        _watch(cfg, MockDelphiClient(), records, sleeper, clock)
    assert records == [0]  # only the startup evaluation


def test_failed_run_keeps_position_review_armed():
    # A transient failure (e.g. a 429) between holding runs must not clear the
    # held-position flag, or the next wake falls back to the 12h timer.
    cfg = _cfg(evaluate_on_start=True, position_review_seconds=100, max_cycles=3)
    clock = Clock()
    sleeper = Sleeper(clock, advance=60.0)
    records: list[int] = []

    def run_fn(config, **_kw):
        records.append(len(records))
        if len(records) == 2:
            return RunResult(f"run-{len(records)}", "failed", config.mode, 0, None, error="429")
        return RunResult(f"run-{len(records)}", "completed", config.mode, 1, None, holds_positions=True)

    watcher.watch(
        cfg, client=MockDelphiClient(), llm=object(), repo=object(),
        run_fn=run_fn, sleep=sleeper, monotonic=clock, max_cycles=3,
    )
    assert len(records) == 3 and sleeper.calls == 4

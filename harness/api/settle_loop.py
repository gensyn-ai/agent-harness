"""Background settlement loop for the dashboard API process.

While the FastAPI server is up, periodically ask Delphi which markets have
resolved and backfill won/lost on filled trades. Without this, one-shot runs
stay stuck at "pending" until someone opens the run detail or calls POST /settle.

Settle-only (no mark-to-market equity spam) — cheap when nothing is pending.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from typing import Optional

from harness import settlement
from harness.delphi.client import DelphiError, HttpDelphiClient
from harness.store.repository import Repository

logger = logging.getLogger(__name__)

# Default 60s — matches the leaderboard settle/mark cadence. Override via env.
DEFAULT_INTERVAL_S = 60.0


def _interval_s() -> float:
    raw = os.environ.get("DASHBOARD_SETTLE_INTERVAL_S")
    if raw is None:
        return DEFAULT_INTERVAL_S
    try:
        return max(15.0, float(raw))
    except ValueError:
        return DEFAULT_INTERVAL_S


class SettleLoop:
    """Daemon thread: due settlement checks on a timer until stop().

    Honours each market's 12h-after-close then 4h retry schedule (`harness.settlement`);
    ticks that find nothing due make no extra chain calls beyond health.
    """

    def __init__(
        self,
        *,
        db_path: str,
        sidecar_base_url: str,
        interval_s: Optional[float] = None,
    ):
        self.db_path = db_path
        self.sidecar_base_url = sidecar_base_url
        self.interval_s = interval_s if interval_s is not None else _interval_s()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.last_pass_at: Optional[float] = None
        self.last_settled: int = 0
        self.last_error: Optional[str] = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, name="dashboard-settle-loop", daemon=True
        )
        self._thread.start()
        logger.info(
            "dashboard settle loop started (interval=%.0fs, db=%s)",
            self.interval_s,
            self.db_path,
        )

    def stop(self, *, join_timeout: float = 5.0) -> None:
        self._stop.set()
        t = self._thread
        if t is not None:
            t.join(timeout=join_timeout)
        self._thread = None
        logger.info("dashboard settle loop stopped")

    def _run(self) -> None:
        # First pass soon after boot so a restart picks up overnight settlements.
        while not self._stop.is_set():
            self._one_pass()
            self._stop.wait(self.interval_s)

    def _one_pass(self) -> None:
        client = HttpDelphiClient(base_url=self.sidecar_base_url, timeout=60.0)
        repo = Repository.from_sqlite(self.db_path)
        try:
            # Sidecar may be down — skip quietly; next tick retries.
            try:
                client.health()
            except DelphiError as e:
                self.last_error = f"sidecar unavailable: [{e.code}] {e.message}"
                self.last_pass_at = time.time()
                self.last_settled = 0
                return
            result = settlement.run_pass(repo, client)
            total = result.settled_trades
            self.last_settled = total
            self.last_error = None
            self.last_pass_at = time.time()
            if total:
                logger.info(
                    "dashboard settle pass: %d trade(s) across %d market(s)",
                    total,
                    result.settled_markets,
                )
        except Exception as e:  # noqa: BLE001 — never kill the loop
            self.last_error = f"{type(e).__name__}: {e}"
            self.last_pass_at = time.time()
            logger.warning("dashboard settle pass failed: %s", e)
        finally:
            client.close()
            repo.engine.dispose()

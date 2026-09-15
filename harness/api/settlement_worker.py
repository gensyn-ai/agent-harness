import logging
import threading
from typing import Optional

from harness import settlement
from harness.delphi.client import HttpDelphiClient
from harness.store.repository import Repository

logger = logging.getLogger(__name__)

"""
The dashboard's standing settlement poll.

Markets resolve on their own clock, so knowing a bet won or lost requires asking the
chain after the fact. `harness.settlement` decides WHEN each market is next worth asking
about; this is just the timer that keeps asking for as long as the dashboard is up, so a
completed run's trades stop sitting at "pending" forever with nobody to update them.

The tick is cheap by design: it only queries markets that are actually due, and a pass
with nothing due makes no network calls at all.
"""

DEFAULT_TICK_SECONDS = settlement.DEFAULT_POLL_SECONDS


class SettlementWorker:
    """Background thread that runs due settlement checks until the process exits."""

    def __init__(
        self,
        *,
        db_path: str,
        sidecar_base_url: str,
        tick_seconds: float = DEFAULT_TICK_SECONDS,
    ) -> None:
        self.db_path = db_path
        self.sidecar_base_url = sidecar_base_url
        self.tick_seconds = tick_seconds
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.last_result: Optional[settlement.SettlementResult] = None

    def tick(self) -> settlement.SettlementResult:
        """One pass. Never raises — the sidecar being down is normal, not fatal."""
        repo = Repository.from_sqlite(self.db_path)
        client = HttpDelphiClient(base_url=self.sidecar_base_url)
        try:
            result = settlement.run_pass(repo, client)
            if result.settled_trades:
                logger.info(
                    "settlement: settled %d trade(s) across %d market(s)",
                    result.settled_trades,
                    result.settled_markets,
                )
            self.last_result = result
            return result
        except Exception as e:  # noqa: BLE001 — a background poll must never kill the app
            logger.warning("settlement tick failed: %s: %s", type(e).__name__, e)
            return settlement.SettlementResult()
        finally:
            client.close()
            repo.engine.dispose()

    def _loop(self) -> None:
        # Wait first: at startup the sidecar is often still coming up, and anything
        # genuinely due will still be due one tick later.
        while not self._stop.wait(self.tick_seconds):
            self.tick()

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(
            target=self._loop, name="settlement-poller", daemon=True
        )
        self._thread.start()
        logger.info("settlement poller started (tick=%.0fs)", self.tick_seconds)

    def stop(self) -> None:
        self._stop.set()
        thread, self._thread = self._thread, None
        if thread is not None:
            thread.join(timeout=5.0)

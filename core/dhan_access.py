"""Shared pause for Dhan's paid data endpoints.

When Dhan refuses the account (no Data API plan, bad token) every further request
is refused too, and repeating them risks a block. The first refusal from any
component pauses all of them; one request is let through after each pause, so data
resumes by itself once the plan is active.
"""
from __future__ import annotations

import logging
import threading
import time

log = logging.getLogger(__name__)

PAUSE_SEC = 300.0


class DataAccess:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._until = 0.0
        self.reason = ""

    def refused(self, status: int, body: str = "") -> None:
        """Record a 401/403 from a data endpoint."""
        if "806" in body or "DH-902" in body or "not Subscribed" in body:
            reason = "Dhan Data API plan is not active"
        else:
            reason = f"Dhan refused the access token (HTTP {status})"
        with self._lock:
            first = reason != self.reason
            self.reason = reason
            self._until = time.time() + PAUSE_SEC
        if first:
            log.warning("%s: pausing data requests, retrying every %.0f min",
                        reason, PAUSE_SEC / 60)

    def ok(self) -> None:
        with self._lock:
            was, self.reason, self._until = self.reason, "", 0.0
        if was:
            log.info("Dhan data access restored")

    def paused(self) -> bool:
        return time.time() < self._until


class QuoteGate:
    """Dhan allows one market price request a second for the whole account."""

    def __init__(self, gap: float = 1.1) -> None:
        self._gap, self._next, self._lock = gap, 0.0, threading.Lock()

    def wait(self) -> None:
        with self._lock:
            turn = max(time.monotonic(), self._next)
            self._next = turn + self._gap
        time.sleep(max(0.0, turn - time.monotonic()))


data_access = DataAccess()
quote_gate = QuoteGate()

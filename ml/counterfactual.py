"""
Labels skipped signals with what the index did next.

The bot only sees results for trades it took, so training on those alone would
be biased. A skipped option buy is labelled from real 5-minute index candles:
it wins if the index moves 1.5 ATR in its favour before 1.5 ATR against it,
within 45 minutes. Running out of time counts as a loss, because the option
decays. A signal without enough candles stays unlabelled.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from ml.features import Candle, side_direction
from ml.sqlite_buffer import MLBuffer

log = logging.getLogger(__name__)
IST = ZoneInfo("Asia/Kolkata")

HORIZON_SECONDS = 45 * 60
BAR_SECONDS = 300
BARRIER_ATR = 1.5
MIN_ATR_PCT = 0.03


def label_signal(side: str, timestamp: float, atr_pct: float,
                 candles: list[Candle]) -> dict | None:
    """Outcome of an option buy made at `timestamp`, or None if it can't be known."""
    direction = side_direction(side)
    if not side.startswith("BUY") or direction == 0 or not candles:
        return None
    close = datetime.fromtimestamp(timestamp, IST).replace(
        hour=15, minute=30, second=0, microsecond=0).timestamp()
    end = min(timestamp + HORIZON_SECONDS, close)
    if candles[0].timestamp > timestamp or candles[-1].timestamp + BAR_SECONDS < end:
        return None
    bars = [c for c in candles if timestamp <= c.timestamp < end]
    if len(bars) < 3:
        return None

    entry = bars[0].open
    distance = entry * max(atr_pct, MIN_ATR_PCT) / 100 * BARRIER_ATR
    for bar in bars:
        up, down = bar.high - entry, entry - bar.low
        favour, against = (up, down) if direction > 0 else (down, up)
        if against >= distance:  # checked first: the order inside a bar is unknown
            return {"won": False, "r_multiple": -1.0}
        if favour >= distance:
            return {"won": True, "r_multiple": 1.0}
    return {"won": False,
            "r_multiple": round((bars[-1].close - entry) * direction / distance, 3)}


class CounterfactualResolver:
    def __init__(self, buffer: MLBuffer):
        self.buffer = buffer
        self._last_run = 0.0
        self._run_interval = 300

    def maybe_resolve(self, candles_by_symbol: dict[str, list[Candle]]) -> int:
        """Label what can be labelled, at most every 5 minutes."""
        now = time.time()
        if now - self._last_run < self._run_interval:
            return 0
        self._last_run = now
        return self.resolve(candles_by_symbol)

    def resolve(self, candles_by_symbol: dict[str, list[Candle]]) -> int:
        now = time.time()
        # The newest candle may still be forming
        done = {s: [c for c in cs if c.timestamp + BAR_SECONDS <= now]
                for s, cs in candles_by_symbol.items()}
        resolved = 0
        for signal in self.buffer.get_unlabelled_signals():
            result = label_signal(signal["side"], signal["timestamp"],
                                  signal["features"].get("atr_pct", 0),
                                  done.get(signal["symbol"], []))
            if result:
                self.buffer.log_counterfactual(
                    signal["id"], result["won"], result["r_multiple"])
                resolved += 1
        if resolved:
            log.info("COUNTERFACTUAL: labelled %d skipped signals from index prices", resolved)
        return resolved

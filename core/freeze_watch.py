"""Tell the user when the bot stopped running during market hours: the Mac slept, or the bot was off.

A stopped bot cannot send anything, so the alert goes out the moment it runs again.
"""
from __future__ import annotations

import json
import logging
import threading
from datetime import datetime, time, timedelta
from pathlib import Path

log = logging.getLogger(__name__)
PATH = Path(__file__).parent.parent / "data" / "freezes.json"
OPEN, CLOSE = time(9, 15), time(15, 30)
FROZEN_SEC = 60         # the main loop normally comes round every second or so
ALIVE_SEC = 15          # how often a running bot notes that it is running
LONG_GAP_MIN = 15       # a day with more missing than this is not a fair test day
QUIET_SEC = 600         # a Mac that keeps dozing off is one message, not ten


def market_overlap(start: datetime, end: datetime, is_trading_day) -> dict[str, list[datetime]]:
    """The part of start..end inside market hours, for each trading day it touches."""
    parts, day = {}, start.date()
    while day <= end.date():
        a = max(start, datetime.combine(day, OPEN, start.tzinfo))
        b = min(end, datetime.combine(day, CLOSE, start.tzinfo))
        if a < b and is_trading_day(day):
            parts[day.isoformat()] = [a, b]
        day += timedelta(days=1)
    return parts


def load(path: Path = PATH) -> dict:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def on_day(day: str, path: Path = PATH) -> dict:
    gaps = load(path).get(day, [])
    return {"times": len(gaps), "minutes": round(sum(g["seconds"] for g in gaps) / 60)}


def gap_days(path: Path = PATH) -> dict[str, int]:
    """{day: minutes missing} for the days that do not count towards the paper tests."""
    days = {d: round(sum(g["seconds"] for g in gaps) / 60) for d, gaps in load(path).items()}
    return {d: m for d, m in days.items() if m > LONG_GAP_MIN}


class FreezeWatch:
    def __init__(self, is_trading_day, notify, path: Path = PATH, alive: Path | None = None):
        """`alive` holds the last time the bot was running, so that time spent switched off counts too."""
        self.is_trading_day, self.notify, self.path, self.alive = is_trading_day, notify, path, alive
        self._last = self._read_alive()
        self._noted: datetime | None = None
        self._told: datetime | None = None
        self._pending: list[str] = []
        self._open_trades = 0

    def tick(self, now: datetime, open_trades: int = 0) -> None:
        """Called on every round of the main loop. Never raises: trading matters more."""
        last, self._last = self._last, now
        try:
            if self.alive and (not self._noted or (now - self._noted).total_seconds() >= ALIVE_SEC):
                self._noted = now
                self.alive.write_text(now.isoformat())
            if last and (now - last).total_seconds() > FROZEN_SEC:
                self._record(market_overlap(last, now, self.is_trading_day), open_trades)
            if self._pending and (not self._told or (now - self._told).total_seconds() >= QUIET_SEC):
                self._tell(now)
        except Exception as e:
            log.warning("FREEZE WATCH: %s", e)

    def _read_alive(self) -> datetime | None:
        try:
            return datetime.fromisoformat(self.alive.read_text())
        except (AttributeError, OSError, ValueError):
            return None

    def _record(self, parts: dict, open_trades: int) -> None:
        if not parts:
            return
        saved = load(self.path)
        for day, (a, b) in parts.items():
            saved.setdefault(day, []).append(
                {"from": a.isoformat(), "to": b.isoformat(), "seconds": round((b - a).total_seconds()),
                 "open_trades": open_trades})
            self._pending.append(f"{a:%d %b %H:%M:%S} to {b:%H:%M:%S}")
            log.error("BOT FROZEN: %s, %d open trades not watched", self._pending[-1], open_trades)
        self._open_trades = max(self._open_trades, open_trades)
        self.path.write_text(json.dumps(saved, indent=1))

    def _tell(self, now: datetime) -> None:
        total = on_day(now.date().isoformat(), self.path)
        text = ("BOT WAS NOT RUNNING in market hours\n" + "\n".join(self._pending[-5:])
                + f"\nToday: {total['minutes']} min in total")
        if self._open_trades:
            text += f"\nOpen trades not watched: {self._open_trades}"
        text += "\nPlug the Mac in and keep the lid open."
        self._pending, self._open_trades, self._told = [], 0, now
        threading.Thread(target=self.notify, args=(text,), daemon=True, name="freeze-alert").start()

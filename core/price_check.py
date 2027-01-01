"""After the close, compare every buy and sell of the day with Dhan's own one-minute prices.

A fill the market never traded at means the results are wrong, so it is reported the same day.
Reads the trades and never changes them; results are kept in data/price_checks.json.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

log = logging.getLogger(__name__)
IST = ZoneInfo("Asia/Kolkata")
RESULTS = Path(__file__).parent.parent / "data" / "price_checks.json"
CHECK_AT = "15:35"      # the last one-minute prices are complete by then
WORSE = 0.015           # slippage may push a fill this far past the minute's range...
BETTER = 0.002          # ...but never in the bot's favour, beyond rounding
CARRY_SEC = 10          # a fill this early in a minute may use the previous minute's price
RETRY_SEC = 300
PAUSE_SEC = 1.0         # Dhan refuses a burst of more than five requests in a second


def fill_problem(price: float, when: datetime, buying: bool, candles: dict[str, tuple]) -> str | None:
    """"" if the market traded there, a reason if it did not, None if there are no prices to compare."""
    minutes = [when] + ([when - timedelta(minutes=1)] if when.second < CARRY_SEC else [])
    seen = [candles[k] for k in (m.strftime("%H:%M") for m in minutes) if k in candles]
    if not seen:
        return None
    high, low = max(c[0] for c in seen), min(c[1] for c in seen)
    top = high * (1 + (WORSE if buying else BETTER))
    bottom = low * (1 - (BETTER if buying else WORSE))
    if bottom <= price <= top:
        return ""
    return f"{'bought' if buying else 'sold'} at {price:.2f}, but the market was {low:.2f} to {high:.2f}"


def check_day(trades: list[dict], fetch) -> dict:
    """`fetch(security_id, segment)` returns {"HH:MM": (high, low)}."""
    result = {"checked": 0, "unchecked": [], "problems": []}
    cache: dict[str, dict] = {}
    for t in trades:
        sid, symbol = str(t.get("security_id") or ""), t["symbol"]
        if not sid.isdigit():
            result["unchecked"].append(symbol)
            continue
        if sid not in cache:
            if cache:
                time.sleep(PAUSE_SEC)
            cache[sid] = fetch(sid, "BSE_FNO" if symbol.startswith(("SENSEX", "BANKEX")) else "NSE_FNO")
        long = t["direction"] == "LONG"
        found = [fill_problem(t[f"{side}_price"], datetime.fromisoformat(t[f"{side}_time"]), buying, cache[sid])
                 for side, buying in (("entry", long), ("exit", not long))]
        result["problems"] += [f"{symbol}: {p}" for p in found if p]
        if None in found:
            result["unchecked"].append(symbol)
        else:
            result["checked"] += 1
    return result


def load(path: Path = RESULTS) -> dict:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def latest(path: Path = RESULTS) -> dict:
    saved = load(path)
    return {"day": max(saved), **saved[max(saved)]} if saved else {}


class DailyPriceCheck:
    def __init__(self, get_trades, fetch, notify, path: Path = RESULTS):
        self.get_trades, self.fetch, self.notify, self.path = get_trades, fetch, notify, path
        self._next_try, self._busy = 0.0, threading.Lock()

    def tick(self, now: datetime | None = None) -> None:
        """Called by the main loop; does its work once a day, in its own thread."""
        now = now or datetime.now(IST)
        if now.strftime("%H:%M") < CHECK_AT or time.time() < self._next_try or self._busy.locked():
            return
        self._next_try = time.time() + RETRY_SEC
        threading.Thread(target=self.run, args=(now.date().isoformat(),), daemon=True, name="price-check").start()

    def run(self, day: str) -> None:
        with self._busy:
            try:
                saved = load(self.path)
                if day in saved:
                    return
                trades = self.get_trades(day)
                if not trades:
                    return
                saved[day] = r = check_day(trades, self.fetch)
                self.path.write_text(json.dumps(saved, indent=1))
            except Exception as e:
                log.warning("PRICE CHECK: could not run, trying again in %d min: %s", RETRY_SEC // 60, e)
                return
        summary = f"{r['checked']} of {len(trades)} trades compared with Dhan's prices"
        if r["problems"]:
            log.error("PRICE CHECK: %s, WRONG: %s", summary, "; ".join(r["problems"]))
            self.notify(f"PRICE CHECK: today's results are wrong\n{summary}\n" + "\n".join(r["problems"][:5]))
        else:
            log.info("PRICE CHECK: %s, no wrong prices%s", summary,
                     f" (not checked: {', '.join(r['unchecked'])})" if r["unchecked"] else "")
            if r["unchecked"]:
                self.notify(f"PRICE CHECK: {summary}\nNot checked: {', '.join(r['unchecked'][:5])}")

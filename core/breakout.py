"""A trial without orders: buy NIFTY's first breakout after 10:15 and hold it to 15:10.

It made money in both halves of 610 past days, but not by enough to rule out luck, so only new days can settle it.
`note` writes the signal down as it arrives. After the close, `price` looks up what one lot of the at-the-money option
would have made from Dhan's own one-minute prices, after charges and slippage. It never sends an order.
Judged like the second-lot test, on the first 40 and then 80 trades. Kept in data/breakout.json.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from core.cost_engine import leg_charges
from core.second_lot import verdict

log = logging.getLogger(__name__)
IST = ZoneInfo("Asia/Kolkata")
RESULTS = Path(__file__).parent.parent / "data" / "breakout.json"
INDEX, STEP = "NIFTY", 50
START, SELL_AT, PRICE_AT = "10:15", "15:10", "15:45"
RETRY_SEC = 300


def load(path: Path = RESULTS) -> dict:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def summary(path: Path = RESULTS, skip=()) -> dict:
    """`skip`: days the bot was off too long to have seen the first breakout."""
    saved = {d: t for d, t in load(path).items() if d not in skip}
    nets = [saved[d]["net"] for d in sorted(saved) if saved[d].get("net") is not None]
    return {"trades": [{"day": d, **saved[d]} for d in sorted(saved, reverse=True)[:60]], "total": round(sum(nets), 2),
            "won": sum(n > 0 for n in nets), "verdict": verdict(nets)}


class BreakoutTrial:
    def __init__(self, is_trading_day, contract, opens, path: Path = RESULTS):
        """`contract(index, day, strike, "CE"/"PE")` returns (security id, lot, expiry) or None.
        `opens(security_id, day)` returns {"HH:MM": opening price of that minute}."""
        self.is_trading_day, self.contract, self.opens, self.path = is_trading_day, contract, opens, path
        self._next_try, self._busy = 0.0, threading.Lock()

    def _save(self, saved: dict) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(saved, indent=1))
        tmp.replace(self.path)

    def note(self, payload: dict, now: datetime | None = None) -> None:
        """Never raises: real trading must not depend on it."""
        try:
            now = now or datetime.now(IST)
            day = now.date().isoformat()
            if (payload.get("symbol") != INDEX or payload.get("side") not in ("BUY_CE", "BUY_PE")
                    or payload.get("signal_type") not in (None, "TREND") or not payload.get("orb_breakout")
                    or not START <= now.strftime("%H:%M") < SELL_AT):
                return
            saved = load(self.path)
            if day in saved:
                return
            strike = int(round(float(payload["close"]) / STEP) * STEP)
            kind = payload["side"][-2:]
            found = self.contract(INDEX, now.date(), strike, kind)
            if not found:
                log.warning("BREAKOUT TRIAL: no contract for %s%d%s", INDEX, strike, kind)
                return
            saved[day] = {"at": now.isoformat(timespec="seconds"), "symbol": f"{INDEX}{strike}{kind}",
                          "security_id": str(found[0]), "lot": int(found[1]), "expiry": str(found[2])}
            self._save(saved)
            log.info("BREAKOUT TRIAL: noted %s (no order sent)", saved[day]["symbol"])
        except Exception as e:
            log.warning("BREAKOUT TRIAL: signal not noted (%s: %s)", type(e).__name__, e)

    def tick(self, now: datetime | None = None) -> None:
        now = now or datetime.now(IST)
        if (now.strftime("%H:%M") < PRICE_AT or time.time() < self._next_try or self._busy.locked()
                or not self.is_trading_day(now.date())):
            return
        self._next_try = time.time() + RETRY_SEC
        threading.Thread(target=self._run, args=(now,), daemon=True, name="breakout").start()

    def _run(self, now: datetime) -> None:
        with self._busy:
            try:
                self.price(now)
            except Exception as e:
                log.warning("BREAKOUT TRIAL: no prices yet, trying again in %d min (%s)", RETRY_SEC // 60, type(e).__name__)

    def price(self, now: datetime) -> None:
        saved = load(self.path)
        for day in [d for d in sorted(saved) if d <= now.date().isoformat() and "net" not in saved[d]]:
            t = saved[day]
            opens = self.opens(t["security_id"], day)
            # the next minute's price: this minute's opening price was gone when the signal came
            at = (datetime.fromisoformat(t["at"]) + timedelta(minutes=1)).strftime("%H:%M")
            buy, sell = opens.get(at), opens.get(SELL_AT)
            if not buy or not sell:
                if day == now.date().isoformat():
                    raise RuntimeError(f"no {at} or {SELL_AT} price")
                t["net"] = None             # a past day with no prices never gets any: leave it out of the count
                self._save(saved)
                continue
            buy, sell = round(buy + max(buy * .003, .05), 2), round(max(sell - max(sell * .003, .05), .05), 2)
            net = (sell - buy) * t["lot"] - leg_charges(buy, sell, t["lot"])
            t.update(buy=buy, sell=sell, net=round(float(net), 2))
            self._save(saved)
            log.info("BREAKOUT TRIAL: %s %.2f to %.2f, %+.0f after costs (no order was sent)", t["symbol"], buy, sell, net)

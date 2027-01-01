"""
Second lot: a paper experiment that runs beside every option buy.

When the bot buys an option, this notes one extra lot at the same fill and keeps
it after the bot sells: until the square-off time, or until it has lost
`stop_pct` of its premium. Each pair answers one question: for one lot, was the
bot's exit better than holding on?

It is a notebook, not a trader. It never sends an order and never touches the
wallet, the risk limits, the trades table or the ML data, so it cannot change
what the bot does.

The pass mark is fixed here, before any result exists. The verdict is read only
after 40 and 80 trading days, each on exactly those first days, so a lucky week
cannot end the experiment early. A different stop or exit time is a different
rule and starts again from day one.
"""
from __future__ import annotations

import logging
import random
import sqlite3
import threading
from contextlib import closing
from datetime import datetime, timedelta
from functools import lru_cache, wraps
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from core.cost_engine import leg_charges

log = logging.getLogger(__name__)
IST = ZoneInfo("Asia/Kolkata")
DB_PATH = Path(__file__).parent.parent / "data" / "second_lot.db"

LOOKS = (40, 80)            # trading days at which the verdict is read
PASS_CHANCE = 0.975         # 5% error split over the two looks
STALE = timedelta(minutes=15)
TICK_SECONDS = 5
MARKET_CLOSE = "15:30"
EXPIRY_DAY_EXIT = "14:00"   # the bot's own rule for options expiring today

_SCHEMA = """
CREATE TABLE IF NOT EXISTS pairs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rule TEXT NOT NULL,
    source TEXT NOT NULL,              -- 'paper' counts; 'replay' never does
    day TEXT NOT NULL,
    symbol TEXT NOT NULL,
    security_id TEXT NOT NULL,
    segment TEXT NOT NULL,
    expiry TEXT,
    qty INTEGER NOT NULL,              -- one lot, for both sides of the pair
    entry REAL NOT NULL,
    entry_time TEXT NOT NULL,
    last REAL NOT NULL,
    last_change TEXT NOT NULL,         -- when the price last moved
    low REAL NOT NULL,
    bot_total INTEGER NOT NULL,        -- quantity the bot bought
    bot_sold INTEGER NOT NULL DEFAULT 0,
    bot_value REAL NOT NULL DEFAULT 0,
    bot_exit_time TEXT, bot_reason TEXT, bot_pnl REAL,
    held_exit REAL, held_exit_time TEXT, held_reason TEXT, held_pnl REAL,
    state TEXT NOT NULL DEFAULT 'open',  -- open, done, void
    void_reason TEXT
);
CREATE INDEX IF NOT EXISTS idx_pairs ON pairs(rule, source, state);
"""


def _never_break_trading(fn):
    @wraps(fn)
    def safe(self, *a, **kw):
        try:
            return fn(self, *a, **kw)
        except Exception as e:
            log.warning("SECOND LOT: %s failed (trading is unaffected): %s", fn.__name__, e)
            return None
    return safe


@lru_cache(maxsize=16)
def chance_better(diffs: tuple[float, ...], rounds: int = 4000) -> float:
    """Share of resampled histories (whole days, drawn with replacement) that end above zero."""
    if len(diffs) < 2:
        return 0.0
    rng = random.Random(7)
    return sum(sum(rng.choices(diffs, k=len(diffs))) > 0 for _ in range(rounds)) / rounds


def verdict(diffs: list[float]) -> dict:
    """`diffs`: held minus bot, one number per trading day, oldest first."""
    for look in LOOKS:
        if len(diffs) < look:
            return {"state": "collecting", "days": len(diffs), "next_look": look}
        seen = diffs[:look]
        chance = chance_better(tuple(seen))
        without_best = sum(seen) - max(seen)
        result = {"days": len(diffs), "judged_on": look, "chance": round(chance, 3),
                  "without_best_day": round(without_best, 2)}
        if chance >= PASS_CHANCE and without_best > 0:
            return {**result, "state": "passed"}
        if sum(seen) <= 0 or look == LOOKS[-1]:
            return {**result, "state": "failed"}
    raise AssertionError("unreachable")


class SecondLot:
    def __init__(self, broker=None, live_feed=None, *, stop_pct: float = 50.0,
                 hold_until: str = "15:10", lots: dict[str, int] | None = None,
                 max_daily_loss: float = 0, notify=None, count_from: str = "",
                 db_path: str | Path | None = None, source: str = "paper",
                 lot_of=None, gap_days=None):
        if not 0 < stop_pct <= 100:
            raise ValueError("second_lot.stop_pct must be above 0 and at most 100")
        datetime.strptime(hold_until, "%H:%M")
        self.broker, self.live_feed, self.notify = broker, live_feed, notify
        self.count_from = str(count_from)     # earlier days stay on record but are not judged
        self.stop_pct, self.hold_until, self.lots = float(stop_pct), hold_until, lots or {}
        self.max_daily_loss, self.source = max_daily_loss, source
        self.gap_days = gap_days      # days the bot was off too long to be a fair test
        self.lot_of = lot_of          # lot of one contract: it can differ between expiries
        self.rule = f"stop{self.stop_pct:g}-until{hold_until}"
        self._db = str(db_path or DB_PATH)
        self._lock = threading.RLock()
        self._next_tick = datetime.min.replace(tzinfo=IST)
        self._next_save = self._next_tick
        self._told = None
        Path(self._db).parent.mkdir(parents=True, exist_ok=True)
        with closing(self._conn()) as c, c:
            c.executescript(_SCHEMA)
        self._open = {r["id"]: r for r in self._rows("state='open'")}

    # ── storage ────────────────────────────────────────────────────────
    def _conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(self._db, timeout=5)
        c.row_factory = sqlite3.Row
        return c

    def _rows(self, where: str = "1") -> list[dict]:
        with closing(self._conn()) as c:
            return [dict(r) for r in c.execute(
                f"SELECT * FROM pairs WHERE rule=? AND source=? AND {where} ORDER BY entry_time, id",
                (self.rule, self.source))]

    def _save(self, *pairs: dict) -> None:
        with closing(self._conn()) as c, c:
            for p in pairs:
                cols = [k for k in p if k != "id"]
                c.execute(f"UPDATE pairs SET {', '.join(k + '=?' for k in cols)} WHERE id=?",
                          [p[k] for k in cols] + [p["id"]])

    # ── called by the strategy ─────────────────────────────────────────
    @_never_break_trading
    def bought(self, pos, now: datetime | None = None) -> None:
        """The bot opened `pos`. Only plain index option buys are paired."""
        if pos.direction != "LONG" or pos.is_spread or pos.asset_type != "options":
            return
        lot = self.lots.get((pos.underlying or "").upper())
        if not lot or pos.entry_price <= 0:
            return
        if self.lot_of:
            lot = self.lot_of(pos.symbol, pos.security_id, pos.exchange_segment) or lot
        now = now or datetime.now(IST)
        p = {"rule": self.rule, "source": self.source, "day": now.date().isoformat(),
             "symbol": pos.symbol, "security_id": pos.security_id,
             "segment": pos.exchange_segment, "expiry": pos.expiry, "qty": lot,
             "entry": pos.entry_price, "entry_time": pos.entry_time.isoformat(),
             "last": pos.entry_price, "last_change": now.isoformat(), "low": pos.entry_price,
             "bot_total": pos.quantity, "bot_sold": 0, "bot_value": 0.0, "bot_exit_time": None,
             "bot_reason": None, "bot_pnl": None, "held_exit": None, "held_exit_time": None,
             "held_reason": None, "held_pnl": None, "state": "open", "void_reason": None}
        with self._lock:
            with closing(self._conn()) as c, c:
                p["id"] = c.execute(
                    f"INSERT INTO pairs ({', '.join(p)}) VALUES ({', '.join('?' * len(p))})",
                    list(p.values())).lastrowid
            self._open[p["id"]] = p
        log.info("SECOND LOT: noted 1 lot of %s at %.2f (no order sent)", pos.symbol, pos.entry_price)

    @_never_break_trading
    def bot_sold(self, pos, quantity: int, price: float, reason: str,
                 now: datetime | None = None) -> None:
        """The bot sold some or all of `pos`. Scale-outs average into one exit price."""
        key = (pos.security_id, pos.entry_time.isoformat())
        with self._lock:
            p = next((p for p in self._open.values()
                      if (p["security_id"], p["entry_time"]) == key), None)
            if not p or p["bot_exit_time"]:
                return
            p["bot_sold"] += quantity
            p["bot_value"] += quantity * price
            if p["bot_sold"] >= p["bot_total"]:
                p["bot_exit_time"] = (now or datetime.now(IST)).isoformat()
                p["bot_reason"] = reason
                p["bot_pnl"] = self._net(p, p["bot_value"] / p["bot_sold"])
            self._settle(p)

    # ── called by the main loop ────────────────────────────────────────
    @_never_break_trading
    def tick(self, now: datetime | None = None) -> None:
        now = now or datetime.now(IST)
        if now < self._next_tick:
            return
        self._next_tick = now + timedelta(seconds=TICK_SECONDS)
        with self._lock:
            for p in list(self._open.values()):
                self._tick_pair(p, now)
            if self._open and now >= self._next_save:
                self._next_save = now + timedelta(seconds=30)
                self._save(*self._open.values())
        if not self._open and self._told != now.date() \
                and self.hold_until <= now.strftime("%H:%M") < MARKET_CLOSE:
            self._told = now.date()
            self._tell(now)

    def _tick_pair(self, p: dict, now: datetime) -> None:
        clock = now.strftime("%H:%M")
        if p["day"] != now.date().isoformat() or clock >= MARKET_CLOSE:
            return self._void(p, "The bot was not running at the exit time")
        if p["held_exit"] is not None:
            return                            # waiting for the bot to sell its own lot
        price = self._price(p)
        if price > 0 and price != p["last"]:
            p["last"], p["last_change"] = price, now.isoformat()
            p["low"] = min(p["low"], price)
        due = min(self.hold_until, EXPIRY_DAY_EXIT) if p["expiry"] == p["day"] else self.hold_until
        if clock >= due:
            if now - datetime.fromisoformat(p["last_change"]) > STALE:
                return self._void(p, "The price feed was stuck")
            return self._sell(p, now, "HELD_TO_CLOSE")
        if p["last"] <= p["entry"] * (1 - self.stop_pct / 100):
            self._sell(p, now, "WIDE_STOP")

    def _price(self, p: dict) -> float:
        for src in (self.live_feed, self.broker):
            if src is None:
                continue
            try:
                price = src.get_ltp(p["security_id"], p["segment"])
            except Exception:
                continue
            if isinstance(price, (int, float)) and price > 0:
                return float(price)
        return 0.0

    def _fill(self, p: dict) -> float:
        """Same slippage model the paper broker applies to the bot's own exits."""
        try:
            order = SimpleNamespace(security_id=p["security_id"], transaction_type="SELL", price=p["last"])
            slip = self.broker.slippage_model.estimate(self.broker._build_slip_ctx(order))
        except AttributeError:
            slip = -max(p["last"] * 0.003, 0.05)
        return max(round(p["last"] + slip, 2), 0.05)

    def _sell(self, p: dict, now: datetime, reason: str) -> None:
        p["held_exit"], p["held_exit_time"], p["held_reason"] = self._fill(p), now.isoformat(), reason
        p["held_pnl"] = self._net(p, p["held_exit"])
        self._settle(p)

    @staticmethod
    def _net(p: dict, exit_price: float) -> float:
        return round((exit_price - p["entry"]) * p["qty"]
                     - leg_charges(p["entry"], exit_price, p["qty"]), 2)

    def _settle(self, p: dict) -> None:
        if p["bot_pnl"] is not None and p["held_pnl"] is not None:
            p["state"] = "done"
            self._open.pop(p["id"], None)
            log.info("SECOND LOT: %s bot %+.0f, held %+.0f (%s)",
                     p["symbol"], p["bot_pnl"], p["held_pnl"], p["held_reason"])
        self._save(p)

    def _void(self, p: dict, why: str) -> None:
        p["state"], p["void_reason"] = "void", why
        self._open.pop(p["id"], None)
        self._save(p)
        log.warning("SECOND LOT: %s not counted. %s", p["symbol"], why)

    def _tell(self, now: datetime) -> None:
        if not self.notify:
            return
        s = self.summary(now)
        today = next((d for d in s["days"] if d["day"] == now.date().isoformat()), None)
        if today:
            v = s["verdict"]
            line = {"collecting": f"Day {v['days']} of {v.get('next_look')}. Too early to act on.",
                    "passed": "The test has PASSED. See the dashboard.",
                    "failed": "The test has FAILED. Keep the bot's own exits."}[v["state"]]
            self.notify(f"SECOND LOT (paper)\nBot's exit: Rs {today['bot']:+,.0f}\n"
                        f"Held on: Rs {today['held']:+,.0f}\n{line}")

    # ── read by the dashboard ──────────────────────────────────────────
    def summary(self, now: datetime | None = None) -> dict:
        saved = self._rows()
        counted = [r for r in saved if r["day"] >= self.count_from]
        gaps = self.gap_days() if self.gap_days else {}
        rows = [r for r in counted if r["day"] not in gaps]
        done = [r for r in rows if r["state"] == "done"]
        days: dict[str, dict] = {}
        for r in done:
            d = days.setdefault(r["day"], {"day": r["day"], "bot": 0.0, "held": 0.0, "pairs": 0})
            d["bot"] += r["bot_pnl"]
            d["held"] += r["held_pnl"]
            d["pairs"] += 1
        # a day still in progress must not count as a finished day
        busy = {r["day"] for r in rows if r["state"] == "open"}
        listed = [{**d, "bot": round(d["bot"], 2), "held": round(d["held"], 2),
                   "diff": round(d["held"] - d["bot"], 2)}
                  for k, d in sorted(days.items()) if k not in busy]
        return {
            "rule": {"stop_pct": self.stop_pct, "hold_until": self.hold_until, "id": self.rule},
            "looks": LOOKS, "pass_chance": PASS_CHANCE,
            "verdict": verdict([d["diff"] for d in listed]),
            "days": listed,
            "pairs": saved[::-1][:200], "count_from": self.count_from,
            "left_out": [{"day": d, "minutes": gaps[d]} for d in sorted({r["day"] for r in counted} & set(gaps))],
            "void": sum(r["state"] == "void" for r in rows),
            "totals": {"pairs": len(done), "bot": round(sum(r["bot_pnl"] for r in done), 2),
                       "held": round(sum(r["held_pnl"] for r in done), 2)},
            "stopped_out": sum(r["held_reason"] == "WIDE_STOP" for r in done),
            "extra_capital": round(self._peak_cost(rows), 2),
            # with both lots real, days on which the bot would have hit its daily loss limit
            "limit_days": [d["day"] for d in listed
                           if self.max_daily_loss and d["bot"] + d["held"] <= -self.max_daily_loss],
        }

    @staticmethod
    def _peak_cost(rows: list[dict]) -> float:
        """Most premium the second lots tied up at one moment."""
        events = []
        for r in rows:
            cost = r["entry"] * r["qty"]
            events.append((r["entry_time"], 1, cost))
            if r["held_exit_time"]:
                events.append((r["held_exit_time"], 0, -cost))
        now = peak = 0.0
        for _, _, cost in sorted(events):   # at the same instant, sales (0) free cash first
            now += cost
            peak = max(peak, now)
        return peak

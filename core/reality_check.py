"""Would the paper results survive real money?

Takes every saved paper trade and changes only what paper trading hides:
  1. the quantity, when it is not a whole number of lots (an exchange refuses it)
  2. charges, on trades saved before the bot booked them
  3. the bid-ask spread on exits booked at the last traded price

Entries already carry the paper broker's slippage, so they are left alone. The
spread comes from the option quotes the bot records every few minutes.
Reads the databases only; it never writes to them.
"""
from __future__ import annotations

import re
import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from statistics import median

from core.cost_engine import leg_charges

NEED_DAYS = 40            # same bar as the second-lot experiment
QUOTE_WINDOW_MIN = 10     # a quote further away than this does not count
HEDGE_WIDTH = {"NIFTY": 100, "BANKNIFTY": 300, "SENSEX": 200}
CLEAN_FROM = "2026-12-29"       # day 1 of the 40: lot sizes and buy prices before this had bugs, since fixed
SENSEX_25_FROM = "2027-01-01"   # first day the nearest SENSEX expiry (7 Jan) has a lot of 25
_LEG = re.compile(r"(BANKNIFTY|NIFTY|SENSEX)(\d+)(CE|PE)")


@dataclass
class Checked:
    id: int
    symbol: str
    kind: str              # "Bought options" or "Spreads"
    day: str
    quantity: int
    lots_ok: bool
    shown: float           # what the bot reported
    resize: float          # change from trading a legal quantity
    charges: float
    spread: float
    quoted: bool           # False: spread is a typical one, not this trade's own

    @property
    def real(self) -> float:
        return round(self.shown + self.resize - self.charges - self.spread, 2)


@dataclass
class Report:
    trades: list[Checked]
    checks: list[tuple[str, bool | None, str]] = field(default_factory=list)

    def total(self, name: str) -> float:
        return round(sum(getattr(t, name) for t in self.trades), 2)

    def by(self, name: str) -> dict[str, float]:
        out: dict[str, float] = defaultdict(float)
        for t in self.trades:
            out[getattr(t, name)] += t.real
        return {k: round(v, 2) for k, v in out.items()}

    @property
    def ready(self) -> bool:
        return bool(self.trades) and all(ok is not False for _, ok, _ in self.checks)


def _connect(path: Path) -> sqlite3.Connection:
    con = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    return con


class Quotes:
    def __init__(self, con: sqlite3.Connection | None):
        self.con = con
        self._typical: dict[str, float] = {}

    def near(self, index: str, strike: float, kind: str, when: datetime) -> sqlite3.Row | None:
        if not self.con:
            return None
        lo, hi = (when + timedelta(minutes=m) for m in (-QUOTE_WINDOW_MIN, QUOTE_WINDOW_MIN))
        rows = self.con.execute(
            "SELECT timestamp, bid, ask FROM strike_snapshots WHERE underlying=? AND strike=? "
            "AND option_type=? AND timestamp BETWEEN ? AND ? AND bid>0 AND ask>=bid",
            (index, strike, kind, lo.isoformat(), hi.isoformat())).fetchall()
        return min(rows, key=lambda r: abs(datetime.fromisoformat(r["timestamp"]) - when), default=None)

    def typical(self, index: str) -> float:
        """Median half-spread for an index, as a share of the price."""
        if index not in self._typical:
            rows = self.con.execute(
                "SELECT (ask-bid)/(ask+bid) h FROM strike_snapshots WHERE underlying=? "
                "AND bid>0 AND ask>=bid AND ltp>20 ORDER BY id DESC LIMIT 20000",
                (index,)).fetchall() if self.con else []
            self._typical[index] = median(r["h"] for r in rows) if rows else 0.005
        return self._typical[index]


def check_trade(t: dict, lots: dict[str, int], quotes: Quotes) -> Checked | None:
    legs = _LEG.findall(t["symbol"])
    if not legs:
        return None                                   # not an index option
    index, strike, kind = legs[0]
    lot = 25 if index == "SENSEX" and t["entry_time"][:10] >= SENSEX_25_FROM else lots[index]
    spread_trade = t["direction"] == "SHORT_SPREAD" or t["strategy"] == "omega_spread"
    if spread_trade and len(legs) == 1:               # older rows saved only the sold leg
        width = HEDGE_WIDTH[index] * (1 if kind == "CE" else -1)
        legs.append((index, str(int(strike) + width), kind))
    leaving = datetime.fromisoformat(t["exit_time"])
    had = t["quantity"]
    qty = max(1, round(had / lot)) * lot              # nearest quantity an exchange takes
    booked = t.get("charges") is not None
    shown = t["pnl"]
    gross = (shown + (t["charges"] or 0)) * qty / had

    charges = cost = 0.0
    quoted = True
    for n, (_, leg_strike, _) in enumerate(legs):
        entering = quotes.near(index, float(leg_strike), kind, datetime.fromisoformat(t["entry_time"]))
        quote = quotes.near(index, float(leg_strike), kind, leaving)
        half = (quote["ask"] - quote["bid"]) / (quote["ask"] + quote["bid"]) if quote else quotes.typical(index)
        quoted &= quote is not None
        if n == 0:
            opened, closed = t["entry_price"], t["exit_price"]
        else:
            opened = (entering["bid"] + entering["ask"]) / 2 if entering else t["entry_price"] * 0.7
            closed = max(0.05, opened + gross / qty - (t["entry_price"] - t["exit_price"]))
        charges += leg_charges(opened, closed, qty, is_long=(n == 1 or t["direction"] == "LONG"))
        if not booked:                                # newer trades book the slipped fill
            cost += closed * half * qty
    return Checked(
        id=t["id"], symbol=t["symbol"], kind="Spreads" if spread_trade else "Bought options",
        day=t["entry_time"][:10], quantity=had, lots_ok=had % lot == 0, shown=round(shown, 2),
        resize=round(gross - (shown + (t["charges"] or 0)), 2),
        charges=round(charges - (t["charges"] or 0), 2), spread=round(cost, 2), quoted=quoted)


def run(trades_db: Path, quotes_db: Path, lots: dict[str, int], gaps=()) -> Report:
    """`gaps`: days the bot was off too long. Their money still counts, the day does not."""
    con = _connect(trades_db)
    rows = [dict(r) for r in con.execute("SELECT * FROM trades ORDER BY id")]
    con.close()
    qcon = _connect(quotes_db) if quotes_db.exists() else None
    try:
        quotes = Quotes(qcon)
        report = Report([c for c in (check_trade(r, lots, quotes) for r in rows) if c])
    finally:
        if qcon:
            qcon.close()
    report.checks = _checks(report, gaps)
    return report


def _checks(r: Report, gaps=()) -> list[tuple[str, bool | None, str]]:
    if not r.trades:
        return [("There are trades to check", False, "No index option trades are saved yet")]
    r = Report([t for t in r.trades if t.day >= CLEAN_FROM])     # older results had bugs in them
    n, days = len(r.trades), r.by("day")
    if not n:
        return [("There are trades to check", False, f"The {NEED_DAYS} days start on {CLEAN_FROM}")]
    bad = sum(not t.lots_ok for t in r.trades)
    real, best = r.total("real"), max(days.values())
    quoted = sum(t.quoted for t in r.trades)
    full = [d for d in days if d not in gaps]
    rs = lambda v: f"{'-' if v < 0 else ''}₹{abs(v):,.0f}"
    return [
        ("The exchange would accept every order", bad == 0,
         f"{bad} of {n} trades were not a whole number of lots" if bad else f"All {n} were whole lots"),
        ("It makes money after every cost", real > 0, f"{rs(real)} after charges and spreads"),
        ("It doesn't depend on one good day", real - max(best, 0) > 0,
         f"Without the best day: {rs(real - max(best, 0))}"),
        (f"At least {NEED_DAYS} trading days", len(full) >= NEED_DAYS,
         f"{len(full)} so far" + (f", {len(days) - len(full)} left out because the bot was off too long" if len(full) < len(days) else "")),
        ("Real quotes cover the trades", quoted / n >= 0.9,
         f"{quoted} of {n} trades have a quote within {QUOTE_WINDOW_MIN} minutes of the exit"),
        ("Orders come from your registered static IP", None,
         "Check this with Dhan yourself; it can't be tested from here"),
    ]

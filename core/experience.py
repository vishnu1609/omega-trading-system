"""The bot's experience: before judging a trade, look up the most similar ones it has seen.

Memory starts with five years of the bot's own rules replayed on real option prices (scripts/build_experience.py)
and grows with every trade the bot closes. When a trade opens, `opened` finds the 50 most similar earlier trades and
notes what they made. After the close, `homework` marks the day's notes, adds the day's trades to memory and grades
itself again over everything it knows, always using only what it would have known that morning.

Advice only: nothing in the trading code reads it. Kept in data/experience.db.
"""
from __future__ import annotations

import json
import logging
import math
import sqlite3
import threading
import time
from contextlib import closing
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

log = logging.getLogger(__name__)
IST = ZoneInfo("Asia/Kolkata")
DB_PATH = Path(__file__).parent.parent / "data" / "experience.db"

NEIGHBOURS = 50
MIN_CASES = 500             # no opinion before this many trades are in memory
HOMEWORK_AT = "15:45"
RETRY_SEC = 300
LOOK = 200                  # live notes needed before they are judged

FEATURES = ("minute", "adx", "choppiness", "atr_pct", "india_vix", "volume_ratio", "score", "bb_squeeze",
            "orb_breakout", "ema_aligned", "regime_aligned", "ensemble_score",
            # the rest are turned so that a higher number always favours the side bought
            "rsi", "vwap_distance", "vwap_band", "momentum", "close_in_bar", "supertrend", "factors")


def features(payload: dict, minute: int) -> list[float]:
    """The situation a signal was fired in. Anything missing is NaN and counts as average."""
    def num(key: str) -> float:
        try:
            return float(payload[key])
        except (KeyError, TypeError, ValueError):
            return math.nan
    way = 1 if payload.get("side") == "BUY_CE" else -1
    close = num("close")
    trend = {"BULLISH": 1.0, "BEARISH": -1.0}.get(payload.get("supertrend_dir"), math.nan)
    return [float(minute), num("adx"), num("choppiness"), num("atr") / close * 100 if close else math.nan,
            num("india_vix"), num("volume_ratio"), num("score"), num("bb_squeeze"), num("orb_breakout"),
            num("ema_aligned"), num("regime_aligned"), num("ensemble_score"),
            way * (num("rsi") - 50), way * num("vwap_distance_pct"), way * (num("vwap_band_position") - 50),
            way * num("momentum_spread"), way * (num("ibs") - 0.5), way * trend,
            way * (num("bull_factors") - num("bear_factors"))]


def nearest(known: np.ndarray, asked: np.ndarray, k: int = NEIGHBOURS) -> np.ndarray:
    """Row numbers in `known` of the k situations most like each row of `asked`, closest first."""
    with np.errstate(all="ignore"):
        seen = np.isfinite(known)
        count = np.maximum(seen.sum(0), 1)
        mean = np.where(seen, known, 0).sum(0) / count
        spread = np.sqrt((np.where(seen, known - mean, 0) ** 2).sum(0) / count)
    spread[spread < 1e-9] = 1
    a, b = ((np.clip(np.nan_to_num((m - mean) / spread, nan=0.0), -4, 4)) for m in (known, asked))
    gap = (b ** 2).sum(1)[:, None] - 2 * b @ a.T + (a ** 2).sum(1)
    return np.argsort(gap, axis=1, kind="stable")[:, :k]


def walk_forward(days: list[str], x: np.ndarray, returns: np.ndarray) -> np.ndarray:
    """What memory would have expected of each trade, knowing only the days before it. Input in date order."""
    day, out = np.array(days), np.full(len(days), np.nan)
    for d in np.unique(day):
        start, end = np.searchsorted(day, [d, d + "~"])
        if start >= MIN_CASES:
            out[start:end] = returns[:start][nearest(x[:start], x[start:end])].mean(1)
    return out


def _range(by_day: list[tuple[float, int, float, int]]) -> list[float]:
    """95% range of (take average - skip average), and of the take average, resampling whole days."""
    a = np.array(by_day, float)
    draw = np.random.default_rng(1).integers(0, len(a), (3000, len(a)))
    s = a[draw].sum(1)
    with np.errstate(all="ignore"):
        take, skip = s[:, 0] / s[:, 1], s[:, 2] / s[:, 3]
    return [round(float(v), 1) for v in (*np.nanpercentile(take - skip, [2.5, 97.5]), *np.nanpercentile(take, [2.5, 97.5]))]


def grade(days: list[str], expected: np.ndarray, net: np.ndarray) -> dict:
    """Did trades memory liked do better than trades it did not?"""
    ok = np.isfinite(expected)
    day, e, n = np.array(days)[ok], expected[ok], net[ok]
    take = e > 0
    if not take.any() or take.all():
        return {"state": "collecting", "take": int(take.sum()), "skip": int((~take).sum())}
    rows = [(n[m & take].sum(), (m & take).sum(), n[m & ~take].sum(), (m & ~take).sum())
            for m in (day == d for d in np.unique(day))]
    lo, hi, tlo, thi = _range(rows)
    state = "strong" if lo > 0 and tlo > 0 else "useful" if lo > 0 else "unproven"
    return {"state": state, "take": int(take.sum()), "skip": int((~take).sum()),
            "take_avg": round(float(n[take].mean()), 1), "skip_avg": round(float(n[~take].mean()), 1),
            "take_win": round(float((n[take] > 0).mean()), 3), "skip_win": round(float((n[~take] > 0).mean()), 3),
            "gap_range": [lo, hi], "take_range": [tlo, thi], "from": str(day[0]), "to": str(day[-1])}


_SCHEMA = """
CREATE TABLE IF NOT EXISTS cases (      -- finished trades it can learn from
    source TEXT NOT NULL,               -- 'past' (replayed) or 'live'
    day TEXT NOT NULL, entry_time TEXT NOT NULL, symbol TEXT NOT NULL,
    x TEXT NOT NULL, ret REAL NOT NULL, net REAL NOT NULL,
    PRIMARY KEY (source, entry_time, symbol)
);
CREATE TABLE IF NOT EXISTS notes (      -- what memory said when a live trade opened; never rewritten
    day TEXT NOT NULL, entry_time TEXT NOT NULL, symbol TEXT NOT NULL,
    x TEXT NOT NULL, expected REAL, win REAL, similar TEXT, ret REAL, net REAL,
    PRIMARY KEY (entry_time, symbol)
);
CREATE TABLE IF NOT EXISTS homework (day TEXT PRIMARY KEY, done_at TEXT NOT NULL, report TEXT NOT NULL);
"""


def _open(path: Path) -> sqlite3.Connection:
    c = sqlite3.connect(path, timeout=5)
    c.row_factory = sqlite3.Row
    return c


def _pack(x: list[float]) -> str:
    return json.dumps([round(v, 5) if math.isfinite(v) else None for v in x])


def _unpack(rows: list[sqlite3.Row]) -> np.ndarray:
    return np.array([json.loads(r["x"]) for r in rows], float).reshape(len(rows), len(FEATURES))


def add_cases(path: Path, rows: list[tuple]) -> None:
    """Rows of (source, day, entry_time, symbol, features, return, net rupees). Known trades are left alone."""
    with closing(_open(path)) as c, c:
        c.executescript(_SCHEMA)
        c.executemany("INSERT OR IGNORE INTO cases VALUES (?,?,?,?,?,?,?)",
                      [(s, d, t, n, _pack(x), float(r), float(p)) for s, d, t, n, x, r, p in rows])


class Experience:
    def __init__(self, is_trading_day, get_trades, path: Path = DB_PATH):
        """`get_trades(day)` returns that day's closed trades from the trades table."""
        self.is_trading_day, self.get_trades, self.path = is_trading_day, get_trades, Path(path)
        self._next_try, self._busy = 0.0, threading.Lock()
        add_cases(self.path, [])
        self._load()

    def _load(self) -> None:
        with closing(_open(self.path)) as c:
            rows = c.execute("SELECT * FROM cases ORDER BY day, entry_time").fetchall()
        self._memory = (rows, _unpack(rows), np.array([r["ret"] for r in rows], float))

    # ── when a trade opens ─────────────────────────────────────────────
    def opened(self, pos, payload: dict) -> None:
        """Note what the most similar earlier trades made. Never raises: a trade must not depend on it."""
        try:
            if pos.direction != "LONG" or pos.is_spread or pos.asset_type != "options":
                return
            when = pos.entry_time
            day = when.date().isoformat()
            x = features(payload, when.hour * 60 + when.minute - 555)
            rows, known, returns = self._memory
            earlier = sum(r["day"] < day for r in rows)
            expected = win = None
            similar: list[dict] = []
            if earlier >= MIN_CASES:
                near = nearest(known[:earlier], np.array([x], float))[0]
                expected, win = float(returns[near].mean()), float((returns[near] > 0).mean())
                similar = [{k: rows[i][k] for k in ("day", "symbol", "ret", "source")} for i in near[:3]]
            with closing(_open(self.path)) as c, c:
                c.execute("INSERT OR IGNORE INTO notes VALUES (?,?,?,?,?,?,?,NULL,NULL)",
                          (day, when.isoformat(), pos.symbol, _pack(x), expected, win, json.dumps(similar)))
            if expected is not None:
                log.info("EXPERIENCE (advice only): %s looks like %d earlier trades that made %+.1f%% on average, %.0f%% won",
                         pos.symbol, NEIGHBOURS, expected * 100, win * 100)
        except Exception as e:
            log.warning("EXPERIENCE: no note for this trade (%s: %s)", type(e).__name__, e)

    # ── after the close ────────────────────────────────────────────────
    def tick(self, now: datetime | None = None) -> None:
        """Called by the main loop; the work is done in its own thread."""
        now = now or datetime.now(IST)
        if (now.strftime("%H:%M") < HOMEWORK_AT or time.time() < self._next_try or self._busy.locked()
                or not self.is_trading_day(now.date())):
            return
        self._next_try = time.time() + RETRY_SEC
        threading.Thread(target=self._run, args=(now,), daemon=True, name="homework").start()

    def _run(self, now: datetime) -> None:
        with self._busy:
            try:
                self.homework(now)
            except Exception as e:
                log.warning("HOMEWORK: failed, trying again in %d min (%s: %s)", RETRY_SEC // 60, type(e).__name__, e)

    def homework(self, now: datetime) -> None:
        today = now.date().isoformat()
        with closing(_open(self.path)) as c:
            if c.execute("SELECT 1 FROM homework WHERE day=?", (today,)).fetchone():
                return
            waiting = c.execute("SELECT * FROM notes WHERE ret IS NULL AND day<=?", (today,)).fetchall()
        by_day = {d: self.get_trades(d) for d in {w["day"] for w in waiting}}
        new, marks = [], []
        for w in waiting:
            parts = [t for t in by_day[w["day"]] if t["symbol"] == w["symbol"] and t["entry_time"] == w["entry_time"]]
            used = sum(t["entry_price"] * t["quantity"] for t in parts)
            if used <= 0:
                continue                # still open, or never booked
            net = sum(t["pnl"] for t in parts)
            marks.append((net / used, net, w["entry_time"], w["symbol"]))
            new.append(("live", w["day"], w["entry_time"], w["symbol"],
                        [math.nan if v is None else v for v in json.loads(w["x"])], net / used, net))
        add_cases(self.path, new)
        self._load()
        rows, x, returns = self._memory
        days = [r["day"] for r in rows]
        practice = grade(days, walk_forward(days, x, returns), np.array([r["net"] for r in rows], float))
        report = {"learned": len(new), "cases": len(rows), "practice": practice}
        with closing(_open(self.path)) as c, c:
            c.executemany("UPDATE notes SET ret=?, net=? WHERE entry_time=? AND symbol=?", marks)
            c.execute("INSERT INTO homework VALUES (?,?,?)", (today, now.isoformat(timespec="seconds"), json.dumps(report)))
        log.info("HOMEWORK: learned from %d new trades, %d in memory. Practice over all of them: %s",
                 len(new), len(rows), practice["state"])


def summary(path: Path = DB_PATH) -> dict:
    """Everything the dashboard shows. Read only."""
    if not Path(path).exists():
        return {"cases": {"past": 0, "live": 0}, "notes": [], "homework": None, "live": {"state": "collecting"}, "look": LOOK}
    with closing(_open(path)) as c:
        cases = {"past": 0, "live": 0, **dict(c.execute("SELECT source, count(*) FROM cases GROUP BY source").fetchall())}
        span = c.execute("SELECT min(day), max(day), count(DISTINCT day) FROM cases").fetchone()
        notes = [dict(r) for r in c.execute("SELECT day, entry_time, symbol, expected, win, similar, ret, net FROM notes "
                                            "ORDER BY entry_time DESC")]
        last = c.execute("SELECT * FROM homework ORDER BY day DESC LIMIT 1").fetchone()
    for note in notes:
        note["similar"] = json.loads(note["similar"] or "[]")
    done = [r for r in reversed(notes) if r["ret"] is not None and r["expected"] is not None][:LOOK]
    live = {"state": "collecting"}
    if done:
        live = grade([r["day"] for r in done], np.array([r["expected"] for r in done]), np.array([r["net"] for r in done]))
        if len(done) < LOOK:            # a verdict before the count is full would just be the luck so far
            live = {**live, "state": "collecting"}
    live["done"] = len(done)
    return {"cases": cases, "from": span[0], "to": span[1], "days": span[2], "notes": notes[:40], "live": live, "look": LOOK,
            "homework": {"day": last["day"], "done_at": last["done_at"], **json.loads(last["report"])} if last else None}

"""
Practice run for the second-lot experiment.

Feeds the bot's past option buys and the option prices it recorded through the
same code that runs live. Results are stored as 'replay' and never count
towards the 40 days: these days gave us the idea, so they cannot also prove it.

    python scripts/second_lot_replay.py            store the practice run
    python scripts/second_lot_replay.py --stops    also compare other stop levels
"""
import json
import re
import sqlite3
import sys
import tempfile
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import yaml

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))
from core.position_manager import Position  # noqa: E402
from core.second_lot import DB_PATH, SecondLot  # noqa: E402


def read(name):
    return sqlite3.connect(f"{(ROOT / 'data' / name).as_uri()}?mode=ro", uri=True)


def load():
    trades = []
    for row in read("omega.db").execute(
            "SELECT symbol, quantity, entry_price, exit_price, entry_time, exit_time, exit_reason "
            "FROM trades WHERE direction='LONG' AND symbol NOT LIKE '%/%' ORDER BY entry_time"):
        m = re.fullmatch(r"([A-Z]+?)(\d+)(CE|PE)", row[0])
        if m:
            trades.append((*m.groups(), *row))
    days = {t[7][:10] for t in trades}
    want = defaultdict(set)
    for u, k, side, *_, entry_time, _exit, _why in trades:
        want[(entry_time[:10], u)].add((float(k), side.lower()))
    snaps = []
    db = read("chain_history.db")
    for d in sorted(days):
        for ts, u, expiry, js in db.execute(
                "SELECT timestamp, underlying, expiry, snapshot_json FROM chain_snapshots "
                "WHERE timestamp >= ? AND timestamp < ? ORDER BY id", (d, d + "~")):
            legs = want.get((d, u))
            if not legs:
                continue
            chain = {float(k): v for k, v in json.loads(js).items()}
            snaps.append((datetime.fromisoformat(ts), u, expiry, {
                f"{u}{int(k)}{s.upper()}": (chain.get(k, {}).get(s) or {}).get("last_price", 0) for k, s in legs}))
    return trades, snaps


class Prices(dict):
    def get_ltp(self, symbol, _segment):
        return self.get(symbol, 0.0)


def play(trades, snaps, stop, db_path, cfg, lots):
    prices = Prices()
    book = SecondLot(None, prices, stop_pct=stop, hold_until=cfg["session"]["square_off_time"], lots=lots,
                     max_daily_loss=cfg["risk"]["max_daily_loss"], db_path=db_path, source="replay")
    expiry = {(ts.date(), u): e for ts, u, e, _ in snaps}
    events = [(ts, 0, p) for ts, _, _, p in snaps]
    for u, k, side, sym, qty, entry, exit_, t0, t1, why in trades:
        t0, t1 = datetime.fromisoformat(t0), datetime.fromisoformat(t1)
        pos = Position(symbol=sym, security_id=sym, exchange_segment="", option_type=side, direction="LONG",
                       quantity=qty, entry_price=entry, underlying=u, expiry=expiry.get((t0.date(), u), ""),
                       entry_time=t0)
        events += [(t0, 1, pos), (t1, 2, (pos, qty, exit_, why))]
    for ts, kind, x in sorted(events, key=lambda e: (e[0], e[1])):
        if kind == 0:
            prices.update({s: p for s, p in x.items() if p > 0})
            book._next_tick = ts          # snapshots seconds apart must each be seen
            book.tick(ts)
        elif kind == 1:
            book.bought(x, ts)
        else:
            book.bot_sold(*x, ts)
    return book.summary()


def main():
    cfg = yaml.safe_load((ROOT / "config" / "settings.yaml").read_text())
    ins = yaml.safe_load((ROOT / "config" / "instruments.yaml").read_text())["instruments"]
    lots = {k: v["lot_size"] for k, v in ins.items() if v.get("lot_size")}
    trades, snaps = load()
    SecondLot(db_path=DB_PATH)            # makes the table on first use
    with sqlite3.connect(DB_PATH) as c:
        c.execute("DELETE FROM pairs WHERE source='replay'")
    stop = cfg["second_lot"]["stop_pct"]
    s = play(trades, snaps, stop, DB_PATH, cfg, lots)
    print(f"Stop {stop}%: {s['totals']}, not counted {s['void']}, stopped out {s['stopped_out']}, "
          f"extra capital Rs {s['extra_capital']:,.0f}, limit days {s['limit_days']}")
    for d in s["days"]:
        print(f"  {d['day']}  {d['pairs']:>2} pairs  bot {d['bot']:>10,.0f}  held {d['held']:>10,.0f}  diff {d['diff']:>10,.0f}")
    if "--stops" in sys.argv:
        with tempfile.TemporaryDirectory() as tmp:
            for alt in (20, 30, 40, 50, 60, 70, 100):
                t = play(trades, snaps, alt, Path(tmp) / f"{alt}.db", cfg, lots)
                print(f"  stop {alt:>3}%  held {t['totals']['held']:>10,.0f}  stopped {t['stopped_out']:>2}  "
                      + "  ".join(f"{d['diff']:>9,.0f}" for d in t["days"]))


if __name__ == "__main__":
    main()

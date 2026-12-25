"""The real-money check must add up."""
import sqlite3

import pytest

from core.cost_engine import leg_charges
from core.reality_check import run

LOTS = {"NIFTY": 65, "BANKNIFTY": 30, "SENSEX": 20}


def books(tmp_path, trades, quotes):
    t, q = tmp_path / "t.db", tmp_path / "q.db"
    con = sqlite3.connect(t)
    con.execute("CREATE TABLE trades(id INTEGER PRIMARY KEY, symbol, direction, option_type, quantity, "
                "entry_price, exit_price, pnl, entry_time, exit_time, strategy, charges)")
    con.executemany("INSERT INTO trades VALUES(NULL,?,?,?,?,?,?,?,?,?,?,?)", trades)
    con.commit()
    con = sqlite3.connect(q)
    con.execute("CREATE TABLE strike_snapshots(id INTEGER PRIMARY KEY, timestamp, underlying, strike, "
                "option_type, ltp, bid, ask)")
    con.executemany("INSERT INTO strike_snapshots VALUES(NULL,?,?,?,?,?,?,?)", quotes)
    con.commit()
    return t, q


IN, OUT = "2026-11-20T10:00:00+05:30", "2026-11-20T10:10:00+05:30"


def test_bought_option_by_hand(tmp_path):
    # 30 units shown +300; one legal lot is 65, so +650; the exit at 110 loses half of a 108-112 spread
    t, q = books(tmp_path, [("NIFTY26000CE", "LONG", "CE", 30, 100.0, 110.0, 300.0, IN, OUT, "omega_complete", None)],
                 [("2026-11-20T10:11:00+05:30", "NIFTY", 26000.0, "CE", 110, 108, 112)])
    c = run(t, q, LOTS).trades[0]
    assert (c.shown, c.resize, c.spread, c.lots_ok, c.quoted) == (300, 350, 130, False, True)
    assert c.charges == leg_charges(100, 110, 65)
    assert c.real == pytest.approx(300 + 350 - 130 - c.charges, abs=0.01)


def test_trades_with_booked_charges_are_not_charged_twice(tmp_path):
    paid = leg_charges(100, 110, 65)
    t, q = books(tmp_path, [("NIFTY26000CE", "LONG", "CE", 65, 100.0, 110.0, 650 - paid, IN, OUT, "omega_complete", paid)], [])
    c = run(t, q, LOTS).trades[0]
    assert (c.resize, c.charges, c.spread) == (0, 0, 0)
    assert c.real == pytest.approx(650 - paid, abs=0.01)


def test_spread_pays_charges_and_spread_on_both_legs(tmp_path):
    # sold 100->90, hedge 50->45: +10 -5 = +5 a unit, 325 on 65
    quotes = [(ts, "NIFTY", k, "CE", m, m - 1, m + 1) for ts, k, m in
              [(IN, 26100.0, 50), (OUT, 26000.0, 90), (OUT, 26100.0, 45)]]
    t, q = books(tmp_path, [("NIFTY26000CE/NIFTY26100CE", "SHORT_SPREAD", "CE", 65, 100.0, 90.0, 325.0, IN, OUT, "omega_spread", None)], quotes)
    c = run(t, q, LOTS).trades[0]
    assert c.spread == pytest.approx(2 * 65, abs=0.01)
    assert c.charges == pytest.approx(leg_charges(100, 90, 65, is_long=False) + leg_charges(50, 45, 65), abs=0.01)


def test_ready_only_when_every_check_passes(tmp_path):
    def trades(days, pnl=6500.0, qty=65, year=2027):
        return [("NIFTY26000CE", "LONG", "CE", qty, 100.0, 200.0, pnl, f"{year}-{m:02}-{d:02}T10:00:00+05:30",
                 f"{year}-{m:02}-{d:02}T10:10:00+05:30", "omega_complete", 0.0)
                for m, d in [(1 + i // 20, 1 + i % 20) for i in range(days)]]
    def quotes(ts):
        return [(x[8], "NIFTY", 26000.0, "CE", 200, 199, 201) for x in ts]
    for i, (ts, want) in enumerate([(trades(40), True), (trades(39), False), (trades(40, -100.0), False),
                                    (trades(40, qty=30), False), ([], False),
                                    # wrong lots from before the fix do not count against it, or for it
                                    (trades(3, qty=30, year=2026) + trades(40), True),
                                    (trades(40, year=2026), False)]):
        folder = tmp_path / str(i)
        folder.mkdir()
        assert run(*books(folder, ts, quotes(ts)), LOTS).ready is want


def test_sensex_trades_are_judged_by_the_lot_of_their_day(tmp_path):
    def trade(day, qty):
        return ("SENSEX85000CE", "LONG", "CE", qty, 100.0, 110.0, 10.0 * qty, f"{day}T10:00:00+05:30",
                f"{day}T10:10:00+05:30", "omega_complete", 0.0)
    t, q = books(tmp_path, [trade("2026-12-31", 20), trade("2026-12-31", 25),
                            trade("2027-01-01", 20), trade("2027-01-01", 25)], [])
    assert [c.lots_ok for c in run(t, q, LOTS).trades] == [True, False, False, True]

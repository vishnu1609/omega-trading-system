"""Faults that would spoil the 40-day paper run."""
import json
import threading
import time
from datetime import date, datetime
from types import SimpleNamespace

import pytest

import core.broker_dhan as bd
import utils.market_calendar as mc
from core.broker_dhan import DhanBroker
from core.broker_paper import PaperBroker
from core.database import OmegaDB
from core.dhan_access import QuoteGate
from core.price_check import DailyPriceCheck, check_day, fill_problem
from core.second_lot import SecondLot

DAY = "2026-12-28"
CANDLES = {"09:37": (390.0, 370.0), "09:38": (383.75, 330.70), "09:46": (367.65, 330.15)}


def at(clock):
    return f"{DAY}T{clock}+05:30"


def trade(entry=375.0, exit_=360.0, **kw):
    return {"symbol": "BANKNIFTY62700CE", "direction": "LONG", "security_id": "59931", "entry_price": entry,
            "exit_price": exit_, "entry_time": at("09:38:19"), "exit_time": at("09:46:19"), **kw}


@pytest.mark.parametrize("price,clock,buying,ok", [
    (300.60, "09:38:19", True, False),     # the real fault of 28 Dec
    (375.20, "09:38:19", True, True),
    (386.00, "09:38:19", True, True),      # a little slippage above the range
    (386.00, "09:38:19", False, False),    # selling above the range is too good to be true
    (327.00, "09:38:19", False, True),
    (389.00, "09:38:04", False, True),     # price from the end of the minute before
])
def test_fill_must_be_a_price_the_market_traded_at(price, clock, buying, ok):
    assert (fill_problem(price, datetime.fromisoformat(at(clock)), buying, CANDLES) == "") is ok


def test_day_is_checked_trade_by_trade():
    asked = []

    def fetch(sid, segment):
        asked.append((sid, segment))
        return CANDLES if sid == "59931" else {}
    r = check_day([trade(), trade(entry=300.6), trade(security_id=None, symbol="NIFTY1CE"),
                   trade(security_id="8", symbol="SENSEX82100CE")], fetch)
    assert r["checked"] == 2 and r["unchecked"] == ["NIFTY1CE", "SENSEX82100CE"]
    assert len(r["problems"]) == 1 and "300.60" in r["problems"][0]
    assert asked == [("59931", "NSE_FNO"), ("8", "BSE_FNO")]


def test_wrong_prices_are_reported_once_and_a_failed_check_is_retried(tmp_path):
    said, path = [], tmp_path / "p.json"

    def down(*_):
        raise RuntimeError("Dhan is down")
    check = DailyPriceCheck(lambda day: [trade(entry=300.6)], down, said.append, path)
    check.run(DAY)
    assert not said and not path.exists()
    check.fetch = lambda *_: CANDLES
    check.run(DAY)
    check.run(DAY)
    assert len(said) == 1 and "300.60" in said[0]
    assert json.loads(path.read_text())[DAY]["problems"]


def test_a_day_with_many_contracts_stays_under_dhans_rate_limit(monkeypatch):
    """1 Jan 2027: six contracts asked for at once, and the sixth was refused every time."""
    clock, asked = [0.0], []
    monkeypatch.setattr("core.price_check.time.sleep", lambda s: clock.__setitem__(0, clock[0] + s))

    def fetch(sid, _segment):
        asked.append(clock[0])
        if sum(t > clock[0] - 1 for t in asked) > 5:
            raise RuntimeError("DH-904: API rate limit exceeded")
        return CANDLES
    assert check_day([trade(security_id=str(i)) for i in range(12)], fetch)["checked"] == 12


def test_check_waits_for_the_close(tmp_path):
    ran = threading.Event()
    check = DailyPriceCheck(lambda day: ran.set() or [], None, None, tmp_path / "p.json")
    check.tick(datetime.fromisoformat(at("15:34:59")))
    assert not ran.wait(0.1)
    check.tick(datetime.fromisoformat(at("15:35:00")))
    assert ran.wait(2)


def test_price_requests_share_one_queue(monkeypatch):
    gate, times = QuoteGate(0.1), []

    def ask():
        gate.wait()
        times.append(time.monotonic())
    threads = [threading.Thread(target=ask) for _ in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    times.sort()
    assert all(b - a > 0.08 for a, b in zip(times, times[1:]))
    used = []
    monkeypatch.setattr(bd, "quote_gate", SimpleNamespace(wait=lambda: used.append(1)))
    broker = DhanBroker("1", "x")
    monkeypatch.setattr(broker, "_request", lambda *a: {"data": {"NSE_FNO": {"5": {"last_price": 9.5}}}})
    assert broker.get_ltp("5", "NSE_FNO") == 9.5 and used == [1]


def test_paper_broker_reads_the_live_feed_before_asking_dhan():
    b = PaperBroker()
    b.live_feed = SimpleNamespace(get_ltp=lambda *_: 101.0)
    b.data_broker = SimpleNamespace(get_ltp=lambda *_: pytest.fail("asked Dhan"))
    assert b.get_ltp("5", "NSE_FNO") == 101.0


def test_moved_stop_is_saved(tmp_path):
    db = OmegaDB(tmp_path / "t.db")
    db.upsert_position("5", symbol="NIFTY1CE", exchange_segment="NSE_FNO", direction="LONG", quantity=65,
                       entry_price=100.0, sl_price=92.0, entry_time=at("10:00:00"))
    db.update_position("5", sl_price=108.0, trail_sl=108.0, dynamic_level=2)
    row, = db.get_positions()
    assert (row["sl_price"], row["trail_sl"], row["dynamic_level"], row["symbol"]) == (108.0, 108.0, 2, "NIFTY1CE")


def test_trades_remember_their_contract(tmp_path):
    db = OmegaDB(tmp_path / "t.db")
    db.record_trade("NIFTY1CE", "LONG", "CE", 65, 100.0, 110.0, 600.0, at("10:00:00"), at("10:10:00"),
                    "TRAIL_SL", "omega_complete", 100_600.0, security_id="63920", charges=50.0)
    row, = db.get_trades()
    assert (row["security_id"], row["charges"], row["regime_aligned"]) == ("63920", 50.0, 1)


def test_2027_holidays_and_nse_corrections(tmp_path, monkeypatch):
    monkeypatch.setattr(mc, "_fetch_nse_holidays", lambda: None)
    c = mc.MarketCalendar(str(tmp_path))
    assert not c.is_trading_day(date(2027, 1, 26)) and c.is_trading_day(date(2027, 1, 27))
    assert c.next_trading_day(date(2027, 4, 13)) == date(2027, 4, 16)
    # NSE moves Holi: the old date must open again, other years stay
    monkeypatch.setattr(mc, "_fetch_nse_holidays", lambda: {date(2027, 3, 23): "Holi"})
    assert c.refresh()
    assert c.is_trading_day(date(2027, 3, 22)) and not c.is_trading_day(date(2027, 3, 23))
    assert not c.is_trading_day(date(2026, 12, 25))


def test_forty_days_start_when_told(tmp_path):
    db = tmp_path / "s.db"
    book = SecondLot(db_path=db)
    row = {"rule": book.rule, "source": "paper", "symbol": "X", "security_id": "1", "segment": "NSE_FNO", "qty": 65,
           "entry": 100, "last": 1, "last_change": "x", "low": 1, "bot_total": 65, "bot_pnl": 5, "held_pnl": 9,
           "state": "done"}
    with book._conn() as c:
        for day in (DAY, "2026-12-29"):
            r = {**row, "day": day, "entry_time": f"{day}T10:00:00+05:30"}
            c.execute(f"INSERT INTO pairs ({','.join(r)}) VALUES ({','.join('?' * len(r))})", list(r.values()))
    s = SecondLot(db_path=db, count_from="2026-12-29").summary()
    assert s["verdict"]["days"] == 1 and s["totals"]["pairs"] == 1
    assert len(s["pairs"]) == 2            # still on record
    assert SecondLot(db_path=db).summary()["verdict"]["days"] == 2


def test_live_mode_is_locked(monkeypatch, tmp_path):
    import main
    monkeypatch.setattr("sys.argv", ["main.py", "--live"])
    monkeypatch.setattr(main, "load_config", lambda: ({}, {}))
    monkeypatch.setattr(main, "__file__", str(tmp_path / "main.py"))
    with pytest.raises(SystemExit, match="locked"):
        main.main()

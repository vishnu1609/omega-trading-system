"""Orders must be sizes an exchange accepts."""
from datetime import date
from types import SimpleNamespace

import pytest

import core.instrument_master as im_mod
from core.broker_base import Order, OrderType, ProductType, TransactionType
from core.broker_paper import PaperBroker
from core.instrument_master import InstrumentMaster
from core.option_chain import OptionChainResolver
from tests.test_straddle import env  # noqa: F401

HEAD = ("SEM_EXM_EXCH_ID,SEM_SEGMENT,SEM_SMST_SECURITY_ID,SEM_INSTRUMENT_NAME,SEM_TRADING_SYMBOL,"
        "SEM_LOT_UNITS,SEM_CUSTOM_SYMBOL,SEM_EXPIRY_DATE,SEM_STRIKE_PRICE,SEM_OPTION_TYPE,SEM_TICK_SIZE")
ROWS = [  # BANKNIFTY first, as in the real file: that order is what exposed the bug
    "NSE,D,1,OPTIDX,BANKNIFTY-Dec2026-60000-CE,30.0,BANKNIFTY 29 DEC 60000 CALL,2026-12-29 14:30:00,60000,CE,5",
    "NSE,D,2,OPTIDX,NIFTYNXT50-Dec2026-81600-CE,25.0,NIFTYNXT50 29 DEC 81600 CALL,2026-12-29 14:30:00,81600,CE,5",
    "NSE,D,1001,OPTIDX,NIFTY-Dec2026-26000-CE,65.0,NIFTY 29 DEC 26000 CALL,2026-12-29 14:30:00,26000,CE,5",
    "BSE,D,4,OPTIDX,SENSEX-Jan2027-85000-CE,25.0,SENSEX 07 JAN 85000 CALL,2027-01-07 15:30:00,85000,CE,5",
    "BSE,D,5,OPTIDX,SENSEX-Dec2026-85000-CE,20.0,SENSEX 31 DEC 85000 CALL,2026-12-31 15:30:00,85000,CE,5",
    "NSE,E,1001,EQUITY,SOMESTOCK,1.0,SOMESTOCK,,0,XX,5",   # same id, different segment
]


@pytest.fixture
def master(tmp_path, monkeypatch):
    class Day(date):
        current = date(2026, 12, 28)

        @classmethod
        def today(cls):
            return cls.current
    monkeypatch.setattr(im_mod, "date", Day)
    f = tmp_path / "m.csv"
    f.write_text("\n".join([HEAD, *ROWS]))
    m = InstrumentMaster()
    m._parse_csv(f)
    m.Day = Day
    return m


def resolver(master, expiry=""):
    r = OptionChainResolver(instrument_master=master)
    r.get_nearest_expiry = lambda u: expiry
    return r


def test_nifty_does_not_take_another_index_lot(master):
    r = resolver(master)
    assert [r.resolve_lot_size(u, 1) for u in ("NIFTY", "BANKNIFTY", "NIFTYNXT50")] == [65, 30, 25]
    assert r.resolve_lot_size("UNKNOWN", 7) == 7


def test_sensex_lot_follows_the_expiry(master):
    assert resolver(master, "2026-12-31").resolve_lot_size("SENSEX", 20) == 20
    assert resolver(master, "2027-01-07").resolve_lot_size("SENSEX", 20) == 25
    master.Day.current = date(2027, 1, 1)
    assert resolver(master).resolve_lot_size("SENSEX", 20) == 25


def order(sid, qty, side=TransactionType.BUY, seg="NSE_FNO"):
    return Order(security_id=sid, exchange_segment=seg, transaction_type=side, quantity=qty,
                 order_type=OrderType.LIMIT, product_type=ProductType.INTRADAY, price=100.0, tag="t")


@pytest.mark.parametrize("sid,seg,qty,status", [
    ("1001", "NSE_FNO", 30, "REJECTED"), ("1001", "NSE_FNO", 65, "TRADED"),
    ("1001", "NSE_FNO", 130, "TRADED"), ("4", "BSE_FNO", 20, "REJECTED"),
    ("4", "BSE_FNO", 25, "TRADED"), ("1", "NSE_FNO", 0, "REJECTED"),
    ("999", "NSE_FNO", 30, "TRADED")])               # not in the file: nothing to judge by
def test_paper_broker_refuses_what_an_exchange_would(master, sid, seg, qty, status):
    b = PaperBroker()
    b.instrument_master = master
    assert b.place_order(order(sid, qty, seg=seg)).status == status
    assert bool(b.get_positions()) == (status == "TRADED")


def test_an_old_odd_position_can_still_be_closed(master):
    b = PaperBroker()
    b.place_order(order("1001", 30))
    b.instrument_master = master
    assert b.place_order(order("1001", 30, TransactionType.SELL)).status == "TRADED"


def test_rejected_entry_opens_nothing(env, master):  # noqa: F811
    env.broker.instrument_master = master
    sig = SimpleNamespace(tag="x", direction="LONG", price=100.0, security_id="1001", side="BUY_CE",
                          exchange_segment="NSE_FNO", quantity=30, symbol="NIFTY26000CE")
    risk = SimpleNamespace(allow_new_trade=lambda instrument="": True, last_reason="")
    assert env.s.om.place_entry(sig, risk) is None
    sig.quantity = 65
    assert env.s.om.place_entry(sig, risk).status == "TRADED"


def test_partial_exit_uses_the_right_index_lot(env, master):  # noqa: F811
    env.s.instruments = {"NIFTY": {"lot_size": 65}, "BANKNIFTY": {"lot_size": 30}, "SENSEX": {"lot_size": 20}}
    assert env.s._get_lot_size("BANKNIFTY60000CE") == 30
    assert env.s._get_lot_size("NIFTY26000CE") == 65
    env.s.option_chain = resolver(master)
    assert env.s._get_lot_size("SENSEX85000CE", "4", "BSE_FNO") == 25
    assert env.s._entry_lot_size("NIFTY") == 65

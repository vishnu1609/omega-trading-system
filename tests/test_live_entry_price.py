"""Every buy or sell must use a price from now, never the 5-minute-old option chain."""
import threading
import time
from types import SimpleNamespace

import pytest

from core.broker_paper import PaperBroker
from core.database import OmegaDB
from core.live_feed import LiveFeed
from core.option_chain import OptionContract
from tests.test_straddle import CE, PE, env, signal  # noqa: F401

BUY = {"symbol": "NIFTY", "side": "BUY_CE", "close": 26000.0, "sl": 25900.0, "score": 80,
       "confidence": "MEDIUM", "rsi": 50, "atr": 20.0, "asset": "options"}


class Feed:
    """Gives each price in turn, then repeats the last one."""

    def __init__(self, *prices):
        self.prices = list(prices)

    def fresh_ltp(self, *_):
        return self.prices.pop(0) if len(self.prices) > 1 else self.prices[0]

    def get_ltp(self, *_):
        return 0.0

    def subscribe(self, *_):
        pass


@pytest.fixture
def stale_chain(env, monkeypatch):  # noqa: F811
    def contract(**_):   # today's BANKNIFTY case: saved 300, really 374
        return OptionContract("NIFTY", 26000, "CE", "2027-01-28", "1001", "NSE_FNO", 300.0, 299.0, 301.0,
                              100000, 14.0, 65, "NIFTY26000CE")
    monkeypatch.setattr(env.s.option_chain, "resolve_delta_option", contract, raising=False)
    monkeypatch.setattr(env.s.option_chain, "resolve_lot_size", lambda *a, **k: 65, raising=False)
    env.broker.fresh_ltp = lambda *_: 0.0
    return env


def last_status():
    return dict(OmegaDB.get()._conn().execute("select * from signals order by id desc").fetchone())


def test_buy_uses_the_live_price_not_the_saved_one(stale_chain):
    stale_chain.s.live_feed = Feed(374.0)
    stale_chain.s.process_signal(dict(BUY))
    p, = stale_chain.pm.open_positions
    assert 374.0 < p.entry_price < 380.0
    assert p.sl_price < p.entry_price < p.tp_price


def test_the_order_is_for_the_same_size_as_the_recorded_trade(stale_chain, monkeypatch):
    """The ₹1,500 risk limit used to shrink the trade after the bigger order had already gone out."""
    import strategies.omega_complete as oc
    monkeypatch.setattr(oc, "MAX_RISK_PER_TRADE", 1.0)
    for sizer, answer in {"atr_position_size": 195, "dynamic_position_multiplier": 1.0, "vix_position_multiplier": 1.0}.items():
        monkeypatch.setattr(stale_chain.s.re, sizer, lambda *a, _x=answer, **k: _x, raising=False)
    monkeypatch.setattr(oc.datetime, "current", oc.datetime.current.replace(hour=11))   # before 10:30 it is always one lot
    stale_chain.s.live_feed = Feed(20.0)
    stale_chain.s.process_signal({**BUY, "confidence": "HIGH", "sl": 0})
    p, = stale_chain.pm.open_positions
    assert p.quantity == 65
    assert stale_chain.broker._orders[0]["quantity"] == 65


def test_order_uses_the_newest_price_if_it_moved_during_the_checks(stale_chain):
    stale_chain.s.live_feed = Feed(374.0, 390.0)
    stale_chain.s.process_signal(dict(BUY))
    assert stale_chain.broker._orders[0]["orderPrice"] == 390.0


@pytest.mark.parametrize("feed", [Feed(0.0), Feed(374.0, 0.0), None])
def test_no_live_price_means_no_trade(stale_chain, feed):
    stale_chain.s.live_feed = feed
    stale_chain.s.process_signal(dict(BUY))
    assert not stale_chain.pm.open_positions and not stale_chain.broker._orders
    assert "BLOCKED_NO_LIVE_PRICE" in str(last_status())


def test_asks_the_broker_when_the_feed_is_quiet(stale_chain):
    stale_chain.s.live_feed = Feed(0.0)
    stale_chain.broker.fresh_ltp = lambda *_: 374.0
    stale_chain.s.process_signal(dict(BUY))
    assert stale_chain.broker._orders[0]["orderPrice"] == 374.0


def test_a_failed_price_request_skips_the_trade(stale_chain):
    def refuse(*_):
        raise RuntimeError("DH-904: API rate limit exceeded")
    stale_chain.broker.fresh_ltp = refuse
    stale_chain.s.process_signal(dict(BUY))
    assert not stale_chain.broker._orders


@pytest.mark.parametrize("prices,sold", [({CE: 140.0, PE: 90.0}, 2), ({CE: 140.0}, 0)])
def test_straddle_needs_a_live_price_for_both_legs(env, prices, sold):  # noqa: F811
    env.broker.fresh_ltp = lambda sid, _: prices.get(sid, 0.0)
    env.s.process_signal(signal())
    assert {o["securityId"]: o["orderPrice"] for o in env.broker._orders} == (prices if sold else {})


@pytest.mark.parametrize("hedge,sold", [(35.0, 2), (0.0, 0)])
def test_spread_needs_a_live_price_for_both_legs(env, hedge, sold):  # noqa: F811
    def leg(sid, strike, price):
        return OptionContract("NIFTY", strike, "PE", "", sid, "NSE_FNO", price, 0, 0,
                              1000, 14.0, 65, f"NIFTY{strike}PE")
    env.s.allow_new_spreads = True
    env.s.option_chain.resolve_spread_pair = lambda **k: (leg("1", 25850, 60.0), leg("2", 25750, 30.0))
    env.broker.fresh_ltp = lambda sid, _: {"1": 62.0, "2": hedge}[sid]
    env.s._handle_spread_entry({"symbol": "NIFTY", "side": "SELL_PE_SPREAD", "close": 26000.0,
                                "confidence": "MEDIUM", "score": 60})
    assert len(env.broker._orders) == sold


def feed():
    f = LiveFeed("x", "y")
    f._running = True
    return f


def tick(f, price):
    f._process_ws_tick({"security_id": 1001, "exchange_segment": 2, "LTP": str(price)})


def test_feed_never_calls_an_old_price_fresh():
    f = feed()
    tick(f, 300.0)
    assert f.fresh_ltp("1001", "NSE_FNO", wait=0) == 300.0
    f._ltp_at["NSE_FNO:1001"] -= 10
    assert f.fresh_ltp("1001", "NSE_FNO", wait=0.1) == 0.0
    assert f.get_ltp("1001", "NSE_FNO") == 300.0      # exits read prices as before


def test_feed_subscribes_and_waits_for_the_first_price():
    f = feed()
    threading.Timer(0.2, tick, (f, 374.0)).start()
    began = time.time()
    assert f.fresh_ltp("1001", "NSE_FNO") == 374.0
    assert time.time() - began < 2
    assert (2, "1001", 15) in f._subscribed


def test_paper_broker_asks_dhan_now_and_not_its_cache():
    b = PaperBroker()
    b._ltp_cache["NSE_FNO:1001"], b._ltp_ts["NSE_FNO:1001"] = 300.0, time.time()
    assert b.fresh_ltp("1001", "NSE_FNO") == 0.0
    b.data_broker = SimpleNamespace(get_ltp=lambda *_: 374.0)
    assert b.fresh_ltp("1001", "NSE_FNO") == 374.0
    b._rate_limited_until = time.time() + 60
    assert b.fresh_ltp("1001", "NSE_FNO") == 0.0

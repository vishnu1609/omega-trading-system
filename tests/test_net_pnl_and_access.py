"""Net P&L booking, spread funds check and the shared pause on Dhan refusals."""
import logging
from types import SimpleNamespace

import pytest

import core.dhan_access as da
from core.analytics import _trade_cost
from core.cost_engine import leg_charges
from core.database import OmegaDB
from core.live_feed import LiveFeed
from core.option_chain import OptionChainResolver
from core.position_manager import Position
from core.signal_generator import SignalGenerator
from tests.test_straddle import Clock, env  # noqa: F401

NO_PLAN = '{"data":{"806":"Data APIs not Subscribed"},"status":"failed"}'


@pytest.fixture(autouse=True)
def fresh_access():
    da.data_access.ok()
    yield
    da.data_access.ok()


def reply(status, text="", body=None):
    return SimpleNamespace(status_code=status, text=text, json=lambda: body or {})


def test_charges_match_hand_calculation():
    # buy 100, sell 110, 65 qty: Rs 40 brokerage, 0.15% STT on the sale, 18% GST
    turnover = 210 * 65
    txn = turnover * 0.0003553
    want = 40 + 7150 * 0.0015 + txn + turnover * 1e-6 + 6500 * 0.00003 + (40 + txn) * 0.18
    assert leg_charges(100, 110, 65) == pytest.approx(want, abs=0.02)
    # a short is sold first, so STT applies to the entry
    assert leg_charges(110, 100, 65, is_long=False) == leg_charges(100, 110, 65)
    assert leg_charges(100, 110, 0) == 0


@pytest.mark.parametrize("direction,exit_txn", [("LONG", "SELL"), ("SHORT", "BUY")])
def test_exit_books_the_fill_and_charges(env, direction, exit_txn):  # noqa: F811
    env.pm.add_position(Position(
        symbol="NIFTY26000CE", security_id="1001", exchange_segment="NSE_FNO",
        option_type="CE", direction=direction, quantity=65, entry_price=100.0,
        strategy="omega_complete", entry_time=Clock.current))
    env.wallet.deduct_margin(6500, "x")
    env.s._exit_position(env.pm.get_position("1001"), 100.0, "TRAIL_SL")
    order, trade = env.broker._orders[-1], env.pm.closed_trades[-1]
    assert order["transactionType"] == exit_txn and order["orderPrice"] == 100.0
    assert trade.exit_price == order["fillPrice"] != 100.0
    slip = abs(order["fillPrice"] - 100.0) * 65
    assert trade.pnl == pytest.approx(-slip - trade.charges, abs=0.02)
    assert env.wallet.balance == pytest.approx(100_000 + trade.pnl)
    assert OmegaDB.get().get_trades()[0]["charges"] == trade.charges


def test_costs_are_not_deducted_twice():
    t = {"entry_price": 100, "quantity": 65, "direction": "LONG"}
    assert _trade_cost(t) > 0
    assert _trade_cost({**t, "charges": 60.0}) == 0


def test_spread_without_funds_sends_no_orders(env):  # noqa: F811
    leg = lambda sid, k, p: SimpleNamespace(  # noqa: E731
        security_id=sid, strike=k, mid_price=p, bid=p, ask=p, oi=1000, expiry="",
        exchange_segment="NSE_FNO", trade_symbol=f"NIFTY{k}PE", iv=14.0, underlying="NIFTY", ltp=p)
    env.s.option_chain.resolve_spread_pair = lambda **k: (leg("1", 25850, 60.0), leg("2", 25750, 30.0))
    payload = {"symbol": "NIFTY", "side": "SELL_PE_SPREAD", "close": 26000.0,
               "confidence": "MEDIUM", "score": 60}
    env.wallet._balance = 1000
    env.s._handle_spread_entry(dict(payload))
    assert not env.broker._orders and not env.pm.open_positions
    env.wallet._balance = 100_000
    env.s._handle_spread_entry(dict(payload))
    assert len(env.broker._orders) == 2 and len(env.pm.open_positions) == 1


def test_one_refusal_pauses_every_component(monkeypatch, caplog):
    calls = []

    def refuse(*a, **k):
        calls.append(a)
        return reply(401, NO_PLAN)
    chain, sg = OptionChainResolver("t", "c"), SignalGenerator(instruments={}, poll_interval=60)
    sg.access_token = "t"
    monkeypatch.setattr(chain._session, "post", refuse)
    monkeypatch.setattr(sg._session, "post", refuse)
    monkeypatch.setattr(sg, "_fetch_yahoo", lambda s: [])
    with caplog.at_level(logging.WARNING):
        assert chain.get_expiry_list("NIFTY") == []
        for _ in range(5):
            chain.get_expiry_list("NIFTY")
            sg.fetch_candles("NIFTY")
    assert len(calls) == 1
    assert da.data_access.reason == "Dhan Data API plan is not active"
    assert LiveFeed("c", "t").get_health_metrics()["data_access"] == da.data_access.reason

    # after the pause a request goes out, and success clears the state
    now = da.time.time()
    monkeypatch.setattr(da, "time", SimpleNamespace(time=lambda: now + da.PAUSE_SEC + 1))
    monkeypatch.setattr(chain._session, "post", lambda *a, **k: reply(200, body={"data": ["2026-12-29"]}))
    assert chain.get_expiry_list("NIFTY") == ["2026-12-29"]
    assert not da.data_access.reason and not da.data_access.paused()


def test_bad_token_is_not_reported_as_a_missing_plan():
    da.data_access.refused(401, '{"errorCode":"DH-901"}')
    assert "token" in da.data_access.reason


def test_new_token_ends_the_pause():
    da.data_access.refused(401, NO_PLAN)
    OptionChainResolver("t", "c").update_token("new")
    assert not da.data_access.paused()


def test_paused_spreads_are_recorded_but_not_traded(env, monkeypatch):  # noqa: F811
    entered = []
    monkeypatch.setattr(env.s, "_handle_spread_entry", entered.append)
    payload = {"symbol": "NIFTY", "side": "SELL_PE_SPREAD", "close": 26000.0,
               "confidence": "MEDIUM", "score": 60}
    env.s.allow_new_spreads = False
    env.s.process_signal(dict(payload))
    assert not entered
    env.s.process_signal({"symbol": "NIFTY", "side": "SELL_STRADDLE", "close": 26000.0, "score": 60,
                          "confidence": "MEDIUM", "volatility_regime": "CHOPPY"})
    assert len(env.pm.open_positions) == 2  # only spreads are paused
    env.s.allow_new_spreads = True
    env.s.process_signal(dict(payload))
    assert len(entered) == 1


@pytest.mark.parametrize("side", ["BUY_CE", "BUY_PE"])
def test_morning_call_and_put_signals_open_a_trade(env, monkeypatch, side):  # noqa: F811
    # before 13:30 the instrument name was never set, so every call/put crashed
    kind = side[-2:]
    chain = env.s.option_chain
    contract = SimpleNamespace(
        security_id="1001", strike=26000, option_type=kind, mid_price=200.0, ltp=200.0, bid=199.9,
        ask=200.1, oi=1000, iv=14.0, expiry="", underlying="NIFTY", lot_size=65,
        exchange_segment="NSE_FNO", trade_symbol=f"NIFTY26000{kind}")
    monkeypatch.setattr(chain, "resolve_delta_option", lambda **k: contract, raising=False)
    monkeypatch.setattr(chain, "resolve_lot_size", lambda n, fallback=65: 65, raising=False)
    assert Clock.current.hour < 13
    env.s.process_signal({"symbol": "NIFTY", "side": side, "close": 26000.0, "sl": 25900.0, "score": 80,
                          "confidence": "MEDIUM", "rsi": 50, "atr": 20.0, "asset": "options"})
    assert [p.option_type for p in env.pm.open_positions] == [kind]

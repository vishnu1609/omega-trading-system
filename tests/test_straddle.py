"""Straddle and failed-spread paths, run through the real strategy against PaperBroker."""
from dataclasses import replace
from datetime import datetime as real_datetime
from types import SimpleNamespace
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pytest

import core.position_manager as pm_mod
import core.risk_engine as re_mod
import strategies.omega_complete as oc
from core.broker_paper import PaperBroker
from core.database import OmegaDB
from core.guardrails import Guardrails
from core.option_chain import OptionContract
from core.order_manager import OrderManager
from core.position_manager import Position, PositionManager
from core.risk_engine import RiskEngine
from core.wallet import Wallet

IST = ZoneInfo("Asia/Kolkata")
CE, PE = "1001", "1002"


class Clock(real_datetime):
    current = real_datetime(2026, 12, 24, 10, 0, tzinfo=IST)

    @classmethod
    def now(cls, tz=None):
        return cls.current


class FakeBroker(PaperBroker):
    def __init__(self):
        super().__init__()
        self.prices = {}
        self.fail_sids = set()

    def get_ltp(self, security_id, exchange_segment):
        return self.prices.get(security_id, 0.0)

    def fresh_ltp(self, security_id, exchange_segment):
        return {CE: 110.0, PE: 100.0, "1": 60.0, "2": 30.0, "2001": 100.0}.get(security_id, 60.0)

    def place_order(self, order):
        if order.security_id in self.fail_sids:
            raise oc_auth_error()
        return super().place_order(order)


def oc_auth_error():
    from core.broker_base import BrokerAuthError
    return BrokerAuthError("simulated")


class FakeChain:
    def resolve_atm_option(self, underlying, underlying_price, option_type="CE", **kw):
        sid, ltp = (CE, 110.0) if option_type == "CE" else (PE, 100.0)
        return OptionContract(
            underlying=underlying, strike=26000, option_type=option_type,
            expiry="2027-01-28", security_id=sid, exchange_segment="NSE_FNO",
            ltp=ltp, bid=0, ask=0, oi=100000, iv=14.0, lot_size=65,
            trade_symbol=f"NIFTY26000{option_type}")


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(pm_mod, "POSITIONS_FILE", str(tmp_path / "positions.json"))
    monkeypatch.setattr(OmegaDB, "_instance", OmegaDB(tmp_path / "test.db"))
    monkeypatch.setattr(oc, "OmegaMLEngine", None)
    monkeypatch.setattr(oc, "datetime", Clock)
    monkeypatch.setattr(re_mod, "datetime", Clock)
    monkeypatch.setattr(pm_mod, "datetime", Clock)
    Clock.current = real_datetime(2026, 12, 24, 10, 0, tzinfo=IST)

    broker, pm, tg = FakeBroker(), PositionManager(), MagicMock()
    risk = RiskEngine(position_manager=pm, broker=broker,
                      max_concurrent_positions=6, max_daily_trades=20)
    wallet = Wallet(starting_capital=100_000.0)
    strat = oc.OmegaStrategy(
        broker=broker, order_manager=OrderManager(broker=broker, telegram=tg),
        position_manager=pm, risk_engine=risk, instrument_selector=MagicMock(),
        telegram=tg, instruments_config={"NIFTY": {"lot_size": 65, "strike_step": 50}},
        mode="paper", guardrails=Guardrails(capital=100_000), wallet=wallet)
    strat.option_chain = FakeChain()
    strat._day_context = {"vix": {"vix": 15.0}}
    return SimpleNamespace(s=strat, pm=pm, broker=broker, wallet=wallet)


def signal(**kw):
    return {"symbol": "NIFTY", "side": "SELL_STRADDLE", "close": 26000.0,
            "volatility_regime": "CHOPPY", "confidence": "MEDIUM", "score": 60, **kw}


def open_straddle(env):
    env.s.process_signal(signal())
    assert set(env.pm._open) == {CE, PE}


def reasons(env):
    return [t.exit_reason for t in env.pm.closed_trades]


def test_entry_opens_both_short_legs_using_day_context_vix(env):
    open_straddle(env)
    assert all(p.direction == "SHORT" and p.quantity == 65 for p in env.pm.open_positions)


@pytest.mark.parametrize("vix", [0, 12.9, 18.1])
def test_vix_outside_band_blocks(env, vix):
    env.s._day_context = {"vix": {"vix": vix}}
    env.s.process_signal(signal())
    assert not env.pm.open_positions


@pytest.mark.parametrize("regime", ["TRENDING", "HIGH_VOL", None])
def test_non_choppy_regime_blocks(env, regime):
    env.s.process_signal(signal(volatility_regime=regime))
    assert not env.pm.open_positions


def test_outside_entry_window_blocks(env):
    Clock.current = Clock.current.replace(hour=11)
    env.s.process_signal(signal())
    assert not env.pm.open_positions


def test_live_mode_blocks_naked_straddle(env):
    env.s.mode = "live"
    env.s.process_signal(signal())
    assert not env.broker._orders


def test_second_straddle_on_same_contracts_blocked(env):
    open_straddle(env)
    env.s.process_signal(signal())
    assert len(env.broker._orders) == 2


def test_risk_cap_blocks_expensive_straddle(env):
    env.s.guardrails.capital = 50_000
    env.s.process_signal(signal())
    assert not env.broker._orders


def test_insufficient_funds_places_no_orders(env):
    env.wallet._balance = 1000
    env.s.process_signal(signal())
    assert not env.broker._orders


def test_pe_leg_failure_unwinds_ce(env):
    env.broker.fail_sids = {PE}
    env.s.process_signal(signal())
    assert not env.pm.open_positions
    assert all(p.net_quantity == 0 for p in env.broker.get_positions())
    assert env.wallet.in_trade == 0


@pytest.mark.parametrize("option_type", ["CE", "PE"])
def test_credit_spread_hedge_failure_unwinds_sold_leg(env, option_type):
    chain = env.s.option_chain
    sell = chain.resolve_atm_option("NIFTY", 26000, option_type)
    hedge = replace(sell, security_id="1003", strike=26100, ltp=60.0,
                    trade_symbol=f"NIFTY26100{option_type}")
    chain.resolve_spread_pair = lambda **kw: (sell, hedge)
    env.broker.fail_sids = {"1003"}
    env.s.process_signal(signal(side=f"SELL_{option_type}_SPREAD", confidence="LOW"))
    assert [o["transactionType"] for o in env.broker._orders] == ["SELL", "BUY"]
    assert all(p.net_quantity == 0 for p in env.broker.get_positions())
    assert not env.pm.open_positions


def test_flat_prices_hold_both_legs(env):
    open_straddle(env)
    env.broker.prices = {CE: 110.0, PE: 100.0}
    env.s.monitor_positions()
    assert len(env.pm.open_positions) == 2


def test_leg_stop_closes_only_that_leg_then_other_runs(env):
    open_straddle(env)
    env.broker.prices = {CE: 170.0, PE: 70.0}
    env.s.monitor_positions()
    assert set(env.pm._open) == {PE}
    assert reasons(env) == ["STRADDLE_LEG_SL"]
    env.s.monitor_positions()
    assert set(env.pm._open) == {PE}


def test_combined_target_closes_each_leg_once(env):
    open_straddle(env)
    env.broker.prices = {CE: 37.0, PE: 34.0}
    env.s.monitor_positions()
    assert not env.pm.open_positions
    assert reasons(env) == ["STRADDLE_COMBINED_TP"] * 2
    assert len(env.broker._orders) == 4
    assert all(p.net_quantity == 0 for p in env.broker.get_positions())


def test_end_of_day_closes_both_and_wallet_balances(env):
    open_straddle(env)
    assert env.wallet.in_trade == pytest.approx(
        sum(p.entry_price * p.quantity for p in env.pm.open_positions), abs=0.01)
    Clock.current = Clock.current.replace(hour=15)
    env.broker.prices = {CE: 100.0, PE: 90.0}
    env.s.monitor_positions()
    assert reasons(env) == ["STRADDLE_EOD"] * 2
    assert env.wallet.in_trade == pytest.approx(0, abs=0.01)
    assert env.wallet.balance == pytest.approx(
        100_000 + sum(t.pnl for t in env.pm.closed_trades), abs=0.02)


def test_combined_target_survives_restart(env):
    open_straddle(env)
    env.pm.save_state()
    restored = PositionManager()
    assert restored.load_state() == 2
    env.s.pm = restored
    env.broker.prices = {CE: 37.0, PE: 34.0}
    env.s.monitor_positions()
    assert reasons(SimpleNamespace(pm=restored)) == ["STRADDLE_COMBINED_TP"] * 2


def test_straddle_does_not_stop_other_positions_being_monitored(env):
    open_straddle(env)
    env.pm.add_position(Position(
        symbol="NIFTY25000PE", security_id="2001", exchange_segment="NSE_FNO",
        option_type="PE", direction="LONG", quantity=65, entry_price=100.0,
        sl_price=80.0, trail_sl=80.0, peak_price=100.0, strategy="omega_complete",
        entry_time=Clock.current.replace(hour=9, minute=30)))
    env.broker.prices = {CE: 110.0, PE: 100.0, "2001": 50.0}
    env.s.monitor_positions()
    assert "2001" not in env.pm._open

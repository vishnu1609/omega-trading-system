"""The 10:15 breakout trial sends no orders, and the loss and trade limits survive a restart."""
from datetime import date, datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from core.breakout import BreakoutTrial, load, summary
from core.cost_engine import leg_charges
from core.instrument_master import InstrumentMaster
from core.position_manager import PositionManager
from core.risk_engine import RiskEngine

IST = ZoneInfo("Asia/Kolkata")
DAY = "2027-01-04"
SIGNAL = {"symbol": "NIFTY", "side": "BUY_PE", "close": 25231.0, "orb_breakout": True}


def at(clock, day=DAY):
    return datetime.fromisoformat(f"{day}T{clock}+05:30")


@pytest.fixture
def trial(tmp_path):
    asked = []
    t = BreakoutTrial(lambda d: d.weekday() < 5, lambda *a: asked.append(a) or ("77", 65, date(2027, 1, 5)),
                      lambda sid, day: {"10:31": 100.0, "15:10": 150.0}, tmp_path / "b.json")
    t.asked = asked
    return t


@pytest.mark.parametrize("change,clock,kept", [
    ({}, "10:30:20", True), ({}, "10:14:59", False), ({}, "15:10:00", False),
    ({"symbol": "BANKNIFTY"}, "10:30:20", False), ({"orb_breakout": False}, "10:30:20", False),
    ({"side": "EXIT"}, "10:30:20", False), ({"signal_type": "MEAN_REVERSION"}, "10:30:20", False)])
def test_only_the_rule_that_was_tested(trial, change, clock, kept):
    trial.note({**SIGNAL, **change}, at(clock))
    assert bool(load(trial.path)) is kept


def test_first_signal_of_the_day_is_priced_after_the_close(trial):
    trial.note(SIGNAL, at("10:30:20"))
    trial.note({**SIGNAL, "side": "BUY_CE"}, at("11:00:00"))
    assert trial.asked == [("NIFTY", date(2027, 1, 4), 25250, "PE")]
    trial.price(at("15:45:00"))
    got = summary(trial.path)
    row = got["trades"][0]
    assert (row["symbol"], row["buy"], row["sell"]) == ("NIFTY25250PE", 100.3, 149.55)       # the minute after, slippage both ways
    assert row["net"] == pytest.approx((149.55 - 100.3) * 65 - leg_charges(100.3, 149.55, 65), abs=.01)
    assert got["won"] == 1 and got["verdict"]["state"] == "collecting" and got["verdict"]["days"] == 1


def test_missing_prices_wait_today_and_are_dropped_later(trial):
    trial.note(SIGNAL, at("10:30:20"))
    trial.opens = lambda *_: {}
    with pytest.raises(RuntimeError):
        trial.price(at("15:45:00"))
    trial.price(at("15:45:00", "2027-01-05"))
    assert summary(trial.path)["verdict"]["days"] == 0 and load(trial.path)[DAY]["net"] is None


def test_a_broken_trial_never_reaches_trading(trial):
    trial.contract = None
    trial.note(SIGNAL, at("10:30:20"))
    trial.note({}, None)


def test_contract_is_the_nearest_expiry_of_that_index():
    m = InstrumentMaster.__new__(InstrumentMaster)

    def opt(sid, name, expiry):
        return SimpleNamespace(security_id=sid, trading_symbol=f"{name}-x", expiry_date=expiry, option_type="PE", strike_price=25250.0, lot_size=65)
    m._options = {i: o for i, o in enumerate([opt("old", "NIFTY", date(2026, 12, 29)), opt("next", "NIFTY", date(2027, 1, 12)),
                                              opt("near", "NIFTY", date(2027, 1, 5)), opt("bank", "BANKNIFTY", date(2027, 1, 4))])}
    assert m.option_on("NIFTY", date(2027, 1, 4), 25250, "PE") == ("near", 65, date(2027, 1, 5))
    assert m.option_on("NIFTY", date(2027, 1, 4), 99999, "PE") is None


# ── limits ─────────────────────────────────────────────────────────────
def trade(day, pnl, clock="10:00:00", symbol="A"):
    return {"symbol": symbol, "entry_time": at(clock, day).isoformat(), "exit_time": at("11:00:00", day).isoformat(), "pnl": pnl}


@pytest.fixture
def risk(tmp_path, monkeypatch):
    monkeypatch.setattr("core.position_manager.POSITIONS_FILE", str(tmp_path / "p.json"))
    return RiskEngine(PositionManager(), max_daily_loss=5000, max_daily_trades=3, mode="paper")


NOW = datetime(2027, 1, 6, 11, 30, tzinfo=IST)        # a Wednesday


def test_weekly_loss_still_stops_trading_after_a_restart(risk):
    risk.restore([trade("2027-01-04", -6000), trade("2027-01-05", -4000), trade("2027-01-01", -9000)], NOW)
    assert not risk._run_gates(NOW, 0, "", "", 0, 0, 0) and "Weekly loss" in risk.last_reason
    risk.restore([trade("2027-01-04", -6000), trade("2027-01-01", -9000)], NOW)       # last week does not count
    assert risk._run_gates(NOW, 0, "", "", 0, 0, 0), risk.last_reason


def test_daily_trade_limit_is_enforced_and_survives_a_restart(risk):
    two = [trade("2027-01-06", 10), trade("2027-01-06", 10), trade("2027-01-06", 5, "10:30:00")]   # the first was sold in two parts
    risk.restore(two, NOW)
    assert risk.get_risk_metrics()["trades_today"] == 2 and risk._run_gates(NOW, 0, "", "", 0, 0, 0)
    risk.record_trade_taken()
    assert not risk._run_gates(NOW, 0, "", "", 0, 0, 0) and "Daily trade limit" in risk.last_reason

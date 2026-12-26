"""Spreads close whole, and the option-chain filters record without blocking."""
import json
from types import SimpleNamespace

import pytest

import core.guardrails as gr
from core.database import OmegaDB
from core.guardrails import Guardrails
from core.position_manager import Position
from tests.test_straddle import Clock, env  # noqa: F401


def test_spread_is_never_part_closed(env, monkeypatch):  # noqa: F811
    env.pm.add_position(Position(
        symbol="NIFTY26000CE", security_id="1001", exchange_segment="NSE_FNO", option_type="CE",
        direction="SHORT", quantity=130, original_quantity=130, entry_price=100.0, sl_price=165.0,
        trail_sl=165.0, tp_price=45.0, peak_price=100.0, strategy="omega_spread", confidence="MEDIUM",
        entry_time=Clock.current, expiry="2027-01-28", underlying="NIFTY", strike=26000,
        is_spread=True, hedge_security_id="1002", hedge_trade_symbol="NIFTY26100CE",
        hedge_entry_price=60.0, hedge_current_price=60.0, net_credit=40.0, max_loss=60.0))
    part = []
    monkeypatch.setattr(env.s, "_partial_exit", lambda *a: part.append(a))
    env.broker.prices = {"1001": 85.0, "1002": 50.0}       # sold leg +15%: past the first target
    env.s.monitor_positions()
    assert not part
    assert env.pm.get_position("1001").quantity == 130


@pytest.mark.parametrize("side,pcr,blocks", [
    ("BUY_CE", 0.6, True), ("BUY_PE", 0.6, False), ("BUY_CE", 1.5, False), ("BUY_PE", 1.5, True)])
def test_put_call_filter_knows_calls_from_puts(side, pcr, blocks):
    assert (not Guardrails(capital=100_000).check_pcr_filter(pcr, "LONG", f"NIFTY {side}")) is blocks


@pytest.mark.parametrize("expiry,blocks", [("2026-12-24", True), ("2026-12-29", False)])
def test_max_pain_uses_the_real_expiry(monkeypatch, expiry, blocks):
    monkeypatch.setattr(gr, "datetime", Clock)
    for name in ("NIFTY", "BANKNIFTY", "SENSEX"):
        check = Guardrails(capital=100_000).check_max_pain_filter(name, 26000.0, 26050, 14.0, expiry)
        assert (not check) is blocks


@pytest.mark.parametrize("broken", [False, True])
def test_filters_note_but_do_not_block(env, monkeypatch, broken):  # noqa: F811
    chain = env.s.option_chain
    contract = SimpleNamespace(
        security_id="1001", strike=26000, option_type="CE", mid_price=200.0, ltp=200.0, bid=199.9,
        ask=200.1, oi=1000, iv=14.0, expiry="", underlying="NIFTY", lot_size=65,
        exchange_segment="NSE_FNO", trade_symbol="NIFTY26000CE")

    def pcr(*a):
        if broken:
            raise RuntimeError("chain down")
        return 0.5
    for name, value in {"resolve_delta_option": lambda **k: contract, "resolve_lot_size": lambda *a, **k: 65,
                        "get_nearest_expiry": lambda n: "2026-12-29", "compute_pcr": pcr,
                        "compute_max_pain": lambda *a, **k: 26000}.items():
        monkeypatch.setattr(chain, name, value, raising=False)
    env.s.process_signal({"symbol": "NIFTY", "side": "BUY_CE", "close": 26000.0, "sl": 25900.0, "score": 80,
                          "confidence": "MEDIUM", "rsi": 50, "atr": 20.0, "asset": "options"})
    assert len(env.pm.open_positions) == 1
    row = OmegaDB.get()._conn().execute("select details from signals order by id desc").fetchone()
    noted = json.loads(row[0])["chain_filters"]
    assert noted == ({} if broken else {"pcr": 0.5, "max_pain": 26000, "would_block": ["PCR"]})

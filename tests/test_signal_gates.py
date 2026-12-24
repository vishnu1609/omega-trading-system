"""Volume filter and sideways-market score gate in SignalGenerator."""
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

import core.signal_generator as sgmod
from core.signal_generator import IST, Candle, SignalGenerator


def _candles(volumes, up=True):
    """Steady trend with small pullbacks: enough factors agree for a directional entry."""
    out, price = [], 25000.0
    start = datetime(2026, 12, 24, 9, 15, tzinfo=IST) - timedelta(minutes=5 * 40)
    for k, vol in enumerate(volumes):
        step = (-6.0 if k % 4 == 3 else 9.0) * (1 if up else -1)
        o, price = price, price + step
        out.append(Candle(timestamp=start + timedelta(minutes=5 * k), open=o,
                          high=max(o, price) + 3, low=min(o, price) - 3,
                          close=price, volume=vol))
    return out


@pytest.fixture
def make(monkeypatch):
    def _make(regime="TRANSITIONAL", score=80.0):
        sg = SignalGenerator(instruments={"NIFTY": {"exchange": "NSE"}}, poll_interval=60)
        sg.guardrails = None
        sg.chop_threshold = 101
        monkeypatch.setattr(sg, "_fetch_india_vix", lambda: 15.0)

        def classify(inst, *a, **k):
            sg._regime_state[inst] = SimpleNamespace(
                regime=regime, confidence=0.9, composite_score=0.4)
            return "TRENDING"
        monkeypatch.setattr(sg, "_classify_volatility_regime", classify)

        real = sgmod.score_signal

        def scored(**kw):
            res = real(**kw)
            return SimpleNamespace(**{
                n: getattr(res, n) for n in dir(res) if n.endswith("_score") or n == "confidence"
            } | {"total_score": score})
        monkeypatch.setattr(sgmod, "score_signal", scored)
        monkeypatch.setattr(sgmod, "format_score_report", lambda s: "")
        return sg
    return _make


@pytest.mark.parametrize("up,side", [(True, "BUY_CE"), (False, "BUY_PE")])
def test_feed_without_volume_does_not_block(make, up, side):
    sig = make().generate_signals("NIFTY", _candles([0] * 80, up))
    assert sig and sig["side"] == side


def test_real_low_volume_still_blocks(make):
    assert make().generate_signals("NIFTY", _candles([1000] * 79 + [5])) is None


def test_normal_volume_passes(make):
    assert make().generate_signals("NIFTY", _candles([1000] * 80))["side"] == "BUY_CE"


@pytest.mark.parametrize("regime", ["RANGING", "CHOPPY"])
@pytest.mark.parametrize("up", [True, False])
def test_weak_signal_blocked_in_sideways_market_without_side_effects(make, regime, up):
    sg = make(regime, score=60.0)
    assert sg.generate_signals("NIFTY", _candles([1000] * 80, up)) is None
    assert sg._trade_dir.get("NIFTY", 0) == 0
    assert "NIFTY" not in sg._last_signal
    assert "NIFTY" not in sg._signal_time
    assert not sg._signal_repeat_count


@pytest.mark.parametrize("up,side", [(True, "BUY_CE"), (False, "BUY_PE")])
def test_strong_signal_passes_in_sideways_market(make, up, side):
    sg = make("RANGING", score=95.0)
    sig = sg.generate_signals("NIFTY", _candles([1000] * 80, up))
    assert sig["side"] == side and sig["score"] >= 65
    assert sg._signal_repeat_count == {f"NIFTY_{side}": 1}


def test_gate_only_applies_to_sideways_markets(make):
    assert make("TRANSITIONAL", score=60.0).generate_signals(
        "NIFTY", _candles([1000] * 80))["side"] == "BUY_CE"

"""Experience: learns only from earlier days, never rewrites a note, and can never disturb a trade."""
import json
import math
from datetime import datetime
from types import SimpleNamespace

import numpy as np
import pytest

import core.experience as ex
from core.experience import Experience, add_cases, features, grade, nearest, summary, walk_forward

DAY = "2027-01-04"
SIGNAL = {"symbol": "NIFTY", "side": "BUY_CE", "close": 25000.0, "atr": 25.0, "adx": 30, "rsi": 65, "choppiness": 40,
          "vwap_distance_pct": 0.2, "vwap_band_position": 80, "momentum_spread": 0.05, "ibs": 0.9, "score": 70,
          "supertrend_dir": "BULLISH", "bull_factors": 5, "bear_factors": 2, "india_vix": 14, "volume_ratio": 1,
          "bb_squeeze": False, "orb_breakout": True, "ema_aligned": True, "regime_aligned": True, "ensemble_score": 0.6}


def at(clock, day=DAY):
    return datetime.fromisoformat(f"{day}T{clock}:00+05:30")


def pos(clock="10:00", day=DAY, **kw):
    return SimpleNamespace(**{"direction": "LONG", "is_spread": False, "asset_type": "options", "symbol": "NIFTY25000CE",
                              "entry_time": at(clock, day), **kw})


def booked(entry=100.0, qty=65, pnl=650.0, clock="10:00", day=DAY):
    return {"symbol": "NIFTY25000CE", "entry_time": at(clock, day).isoformat(), "entry_price": entry, "quantity": qty, "pnl": pnl}


@pytest.fixture
def bot(tmp_path, monkeypatch):
    monkeypatch.setattr(ex, "MIN_CASES", 60)
    path, trades = tmp_path / "e.db", {}
    good = features(SIGNAL, 45)
    bad = features({**SIGNAL, "rsi": 20, "adx": 10, "supertrend_dir": "BEARISH", "score": 35, "choppiness": 70}, 300)
    add_cases(path, [("past", f"2026-{m:02d}-{d:02d}", f"2026-{m:02d}-{d:02d}T{h}", "A", x, r, r * 1000)
                     for m in (10, 11) for d in range(1, 29) for h, x, r in (("10", good, .1), ("14", bad, -.2))])
    b = Experience(lambda d: d.weekday() < 5, lambda day: trades.get(day, []), path)
    b.trades = trades
    return b


def test_a_put_in_a_fall_looks_like_a_call_in_a_rise():
    fall = {**SIGNAL, "side": "BUY_PE", "rsi": 35, "vwap_distance_pct": -0.2, "vwap_band_position": 20, "momentum_spread": -0.05,
            "ibs": 0.1, "supertrend_dir": "BEARISH", "bull_factors": 2, "bear_factors": 5}
    assert features(fall, 45) == pytest.approx(features(SIGNAL, 45))
    assert len(features({}, 1)) == len(ex.FEATURES) and math.isnan(features({}, 1)[1])


def test_nearest_ignores_scale_and_survives_missing_values():
    known = np.array([[1, 1e6], [2, 2e6], [9, 9e6], [np.nan, np.nan]])
    assert nearest(known, np.array([[2.1, 2.1e6]]), 1)[0][0] == 1
    assert len(nearest(known, np.array([[np.nan, np.nan]]), 50)[0]) == 4


def test_it_never_uses_the_same_day_or_later(monkeypatch):
    monkeypatch.setattr(ex, "MIN_CASES", 2)
    days = ["2026-01-01"] * 2 + ["2026-01-02"] * 2 + ["2026-01-03"]
    x = np.zeros((5, len(ex.FEATURES)))
    got = walk_forward(days, x, np.array([1.0, 3.0, 100.0, 100.0, 999.0]))
    assert np.isnan(got[:2]).all() and got[2:4] == pytest.approx([2, 2]) and got[4] == pytest.approx(51)


def test_luck_is_not_called_useful_and_a_real_edge_is():
    rng = np.random.default_rng(3)
    days = [f"d{i // 5:03d}" for i in range(1000)]
    noise = [grade(days, rng.normal(size=1000), rng.normal(0, 1000, 1000))["state"] for _ in range(40)]
    assert noise.count("unproven") >= 36
    want = rng.normal(size=1000)
    assert grade(days, want, np.where(want > 0, 400, -400) + rng.normal(0, 1000, 1000))["state"] == "strong"


def test_a_trade_is_noted_then_learned_from_once(bot):
    bot.opened(pos(), SIGNAL)
    note = summary(bot.path)["notes"][0]
    assert note["expected"] == pytest.approx(.1) and note["win"] == 1 and len(note["similar"]) == 3 and note["ret"] is None
    bot.opened(pos(), {**SIGNAL, "rsi": 1})                          # a note is never rewritten
    assert summary(bot.path)["notes"] == [note]
    bot.trades[DAY] = [booked(pnl=300), booked(pnl=350)]             # sold in two parts
    bot.homework(at("15:45"))
    bot.homework(at("15:50"))
    s = summary(bot.path)
    assert s["cases"] == {"past": 112, "live": 1} and s["homework"]["learned"] == 1 and s["live"]["done"] == 1
    assert s["notes"][0]["net"] == 650 and s["notes"][0]["ret"] == pytest.approx(650 / 13000)
    assert s["homework"]["practice"]["take"] > 0 and s["homework"]["practice"]["take_avg"] == pytest.approx((22 * 100 + 650) / 23, abs=.1)
    assert s["live"]["state"] == "collecting"


def test_a_missed_evening_is_caught_up(bot):
    bot.opened(pos(), SIGNAL)
    bot.trades[DAY] = [booked()]
    bot.homework(at("15:45", "2027-01-05"))
    assert summary(bot.path)["cases"]["live"] == 1


def test_only_plain_option_buys_and_it_never_raises(bot, tmp_path):
    bot.opened(pos(is_spread=True), SIGNAL)
    bot.opened(pos(asset_type="equity"), SIGNAL)
    assert summary(bot.path)["notes"] == []
    bot.path = tmp_path / "no" / "such.db"
    bot.opened(pos(), SIGNAL)
    bot.opened(SimpleNamespace(), None)


def test_homework_waits_for_the_close_and_skips_holidays(bot, monkeypatch):
    ran = []
    monkeypatch.setattr(ex.threading, "Thread", lambda **kw: SimpleNamespace(start=lambda: ran.append(kw["args"][0])))
    bot.tick(at("15:44"))
    bot.tick(at("16:00", "2027-01-03"))
    assert ran == []
    bot.tick(at("15:45"))
    bot.tick(at("15:46"))
    assert ran == [at("15:45")]


def test_without_a_memory_it_says_nothing(tmp_path):
    b = Experience(lambda d: True, lambda day: [], tmp_path / "e.db")
    b.opened(pos(), SIGNAL)
    assert summary(b.path)["notes"][0]["expected"] is None
    b.homework(at("15:45"))
    assert summary(b.path)["homework"]["practice"]["state"] == "collecting"
    assert summary(tmp_path / "none.db")["homework"] is None
    json.dumps(summary(b.path), allow_nan=False)

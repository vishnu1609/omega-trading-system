"""The second-lot experiment: what it records, what it refuses to count, and that it never trades."""
from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
import yaml

import core.second_lot as sl
from core.cost_engine import leg_charges
from core.position_manager import Position
from core.second_lot import SecondLot, verdict
from tests.test_straddle import Clock, env  # noqa: F401

IST = ZoneInfo("Asia/Kolkata")
T0 = datetime(2026, 12, 28, 10, 0, tzinfo=IST)
LOTS = {"NIFTY": 65, "BANKNIFTY": 30, "SENSEX": 20}


class Feed:
    price = 100.0

    def get_ltp(self, *_):
        return self.price


def at(clock, day=0):
    h, m = map(int, clock.split(":"))
    return T0.replace(hour=h, minute=m) + timedelta(days=day)


def pos(when=T0, **kw):
    return Position(**{**dict(
        symbol="NIFTY26000CE", security_id="1001", exchange_segment="NSE_FNO", option_type="CE",
        direction="LONG", quantity=65, entry_price=100.0, underlying="NIFTY",
        expiry="2027-01-05", entry_time=when), **kw})


@pytest.fixture
def lab(tmp_path):
    feed, said = Feed(), []
    book = SecondLot(None, feed, lots=LOTS, db_path=tmp_path / "s.db", notify=said.append,
                     max_daily_loss=5000)
    return SimpleNamespace(book=book, feed=feed, said=said, path=tmp_path / "s.db")


def walk(lab, steps, day=0):
    for clock, price in steps:
        lab.feed.price = price
        lab.book.tick(at(clock, day))


def only(lab):
    rows = lab.book.summary()["pairs"]
    assert len(rows) == 1
    return rows[0]


def test_holds_after_the_bot_sells_and_books_both_sides(lab):
    p = pos()
    lab.book.bought(p, T0)
    lab.book.bot_sold(p, 65, 105.0, "TRAIL_SL", at("10:08"))
    walk(lab, [("11:00", 130.0), ("15:09", 200.0)])
    assert only(lab)["state"] == "open"
    walk(lab, [("15:10", 201.0)])
    r = only(lab)
    assert (r["state"], r["held_reason"], r["bot_reason"]) == ("done", "HELD_TO_CLOSE", "TRAIL_SL")
    assert r["held_exit"] < 201.0                                    # slippage
    assert r["bot_pnl"] == pytest.approx(5 * 65 - leg_charges(100, 105, 65), abs=.01)
    assert r["held_pnl"] == pytest.approx((r["held_exit"] - 100) * 65 - leg_charges(100, r["held_exit"], 65), abs=.01)


def test_wide_stop_sells_at_the_price_seen_not_the_stop_level(lab):
    lab.book.bought(pos(), T0)
    walk(lab, [("11:00", 50.05)])
    assert only(lab)["held_exit"] is None
    walk(lab, [("11:05", 38.0), ("11:06", 90.0)])
    r = only(lab)
    assert r["held_reason"] == "WIDE_STOP" and r["held_exit"] < 38.0 and r["state"] == "open"


def test_expiring_option_leaves_at_two(lab):
    lab.book.bought(pos(expiry="2026-12-28"), T0)
    walk(lab, [("13:59", 80.0)])
    assert only(lab)["held_exit"] is None
    walk(lab, [("14:00", 81.0)])
    assert only(lab)["held_reason"] == "HELD_TO_CLOSE"


def test_scaled_exit_is_averaged_and_scored_per_lot(lab):
    p = pos(quantity=195)
    lab.book.bought(p, T0)
    lab.book.bot_sold(p, 65, 120.0, "PARTIAL_TP", at("10:05"))
    assert only(lab)["bot_pnl"] is None
    lab.book.bot_sold(p, 130, 90.0, "TRAIL_SL", at("10:10"))
    assert only(lab)["qty"] == 65
    assert only(lab)["bot_pnl"] == pytest.approx(-leg_charges(100, 100, 65), abs=.01)


@pytest.mark.parametrize("kw", [
    {"direction": "SHORT"}, {"is_spread": True}, {"asset_type": "stock_options"}, {"underlying": "RELIANCE"}])
def test_only_index_option_buys_are_paired(lab, kw):
    lab.book.bought(pos(**kw), T0)
    assert lab.book.summary()["pairs"] == []


def test_banknifty_uses_its_own_lot(lab):
    lab.book.bought(pos(underlying="BANKNIFTY", symbol="BANKNIFTY60000CE", quantity=60), T0)
    assert only(lab)["qty"] == 30


def test_stuck_feed_is_not_counted(lab):
    p = pos()
    lab.book.bought(p, T0)
    lab.book.bot_sold(p, 65, 105.0, "TRAIL_SL", at("10:08"))
    walk(lab, [("11:00", 130.0), ("12:00", 130.0), ("15:10", 130.0)])
    s = lab.book.summary()
    assert s["void"] == 1 and s["days"] == [] and "stuck" in s["pairs"][0]["void_reason"]


@pytest.mark.parametrize("when", [("15:31", 0), ("09:20", 1)])
def test_missing_the_exit_is_not_counted(lab, when):
    lab.book.bought(pos(), T0)
    walk(lab, [("11:00", 130.0)])
    walk(lab, [(when[0], 500.0)], day=when[1])
    assert only(lab)["state"] == "void"


def test_restart_picks_up_open_pairs(lab):
    p = pos()
    lab.book.bought(p, T0)
    again = SecondLot(None, lab.feed, lots=LOTS, db_path=lab.path)
    again.bot_sold(p, 65, 105.0, "TRAIL_SL", at("10:08"))
    lab.feed.price = 140.0
    again.tick(at("15:10"))
    assert again.summary()["verdict"] == {"state": "collecting", "days": 1, "next_look": 40}


def test_same_contract_bought_twice_makes_two_pairs(lab):
    a, b = pos(), pos(when=at("11:00"))
    lab.book.bought(a, T0)
    lab.book.bot_sold(a, 65, 105.0, "TRAIL_SL", at("10:08"))
    lab.book.bought(b, at("11:00"))
    lab.book.bot_sold(b, 65, 90.0, "TRAIL_SL", at("11:08"))
    walk(lab, [("15:10", 120.0)])
    s = lab.book.summary()
    assert s["totals"]["pairs"] == 2 and len(s["days"]) == 1
    assert s["extra_capital"] == pytest.approx(2 * 6500)


def test_changing_the_rule_starts_again_and_replay_never_counts(lab):
    p = pos()
    for kw in ({}, {"source": "replay"}):
        book = SecondLot(None, lab.feed, lots=LOTS, db_path=lab.path, **kw)
        book.bought(p, T0)
        book.bot_sold(p, 65, 105.0, "TRAIL_SL", at("10:08"))
        lab.feed.price = 140.0
        book.tick(at("15:10"))
    assert SecondLot(db_path=lab.path).summary()["totals"]["pairs"] == 1
    assert SecondLot(db_path=lab.path, stop_pct=40).summary()["totals"]["pairs"] == 0


def test_one_message_a_day(lab):
    p = pos()
    lab.book.bought(p, T0)
    lab.book.bot_sold(p, 65, 105.0, "TRAIL_SL", at("10:08"))
    walk(lab, [("12:00", 120.0), ("15:10", 140.0), ("15:11", 141.0), ("15:20", 142.0)])
    assert len(lab.said) == 1 and "Day 1 of 40" in lab.said[0]


def test_an_unfinished_day_is_not_a_day_yet(lab):
    a, b = pos(), pos(security_id="1002")
    for p in (a, b):
        lab.book.bought(p, T0)
    lab.book.bot_sold(a, 65, 105.0, "TRAIL_SL", at("10:08"))
    walk(lab, [("10:30", 40.0)])
    assert lab.book.summary()["verdict"]["days"] == 0


def test_a_broken_notebook_cannot_break_trading(lab, monkeypatch):
    monkeypatch.setattr(lab.book, "_conn", lambda: 1 / 0)
    lab.book.bought(pos(), T0)
    lab.book.bot_sold(pos(), 65, 1.0, "X", T0)
    lab.book.tick(T0)


# ── the verdict ────────────────────────────────────────────────────────
def test_verdict_waits_for_forty_days():
    assert verdict([9999.0] * 39)["state"] == "collecting"
    assert verdict([500.0] * 40)["state"] == "passed"
    assert verdict([-100.0] * 40)["state"] == "failed"


def test_one_jackpot_day_cannot_pass():
    days = [-100.0] * 79 + [50_000.0]
    assert verdict([50_000.0] + [-100.0] * 39)["state"] == "collecting"   # profitable, unproven
    assert verdict(days)["state"] == "failed"


def test_verdict_is_final_once_read():
    passed = [500.0] * 40
    assert verdict(passed + [-9000.0] * 60)["state"] == "passed"
    assert verdict([-100.0] * 40 + [9000.0] * 60)["state"] == "failed"


def test_pure_luck_rarely_passes():
    import random
    rng = random.Random(3)
    runs = [verdict([rng.gauss(0, 1000) for _ in range(80)])["state"] for _ in range(150)]
    assert runs.count("passed") / len(runs) <= 0.09


def test_the_lot_comes_from_the_contract_bought(tmp_path):
    """SENSEX is 20 up to 31 Dec 2026 and 25 after it, while the bot keeps running."""
    lots = {("8321", "BSE_FNO"): 25}
    book = SecondLot(None, Feed(), lots=LOTS, db_path=tmp_path / "s.db",
                     lot_of=lambda _symbol, sid, seg: lots.get((sid, seg), 0))
    for sid in ("8321", "8215"):        # the second is not in the contract file
        book.bought(pos(symbol="SENSEX82100CE", security_id=sid, exchange_segment="BSE_FNO",
                        underlying="SENSEX", quantity=25), T0)
    assert {r["security_id"]: r["qty"] for r in book.summary()["pairs"]} == {"8321": 25, "8215": 20}


# ── wired into the real strategy ───────────────────────────────────────
@pytest.mark.parametrize("on", [False, True])
def test_strategy_feeds_it_without_changing_the_trade(env, tmp_path, on):  # noqa: F811
    p = pos(when=Clock.current, quantity=195)
    book = SecondLot(env.broker, None, lots=LOTS, db_path=tmp_path / "s.db")
    book.bought(p, Clock.current)
    env.s.second_lot = book if on else None
    env.pm.add_position(p)
    env.wallet.deduct_margin(19500, "x")
    env.s._partial_exit(p, 65, 120.0)
    env.s._exit_position(p, 90.0, "TRAIL_SL")
    orders = env.broker._orders
    assert [o["quantity"] for o in orders] == [65, 130]          # the same orders either way
    assert env.wallet.balance == pytest.approx(100_000 + env.pm.realised_pnl)
    r = book.summary()["pairs"][0]
    if on:
        assert r["bot_value"] == pytest.approx(65 * orders[0]["fillPrice"] + 130 * orders[1]["fillPrice"])
        assert r["bot_reason"] == "TRAIL_SL"
    else:
        assert r["bot_sold"] == 0


@pytest.mark.parametrize("funds,noted", [(100_000, 1), (1_000, 0)])
def test_a_real_buy_signal_is_noted_only_if_the_trade_stands(env, tmp_path, funds, noted):  # noqa: F811
    book = env.s.second_lot = SecondLot(env.broker, None, lots=LOTS, db_path=tmp_path / "s.db")
    env.wallet._balance = funds
    env.s.option_chain.resolve_lot_size = lambda *_a, **_k: 65
    env.s.process_signal({"symbol": "NIFTY", "side": "BUY_CE", "close": 26000.0, "sl": 25900.0,
                          "volatility_regime": "TRENDING", "confidence": "HIGH", "score": 90, "atr": 40.0})
    assert len(env.pm.open_positions) == noted
    rows = book.summary()["pairs"]
    assert len(rows) == noted
    if noted:
        p = env.pm.open_positions[0]
        assert (rows[0]["entry"], rows[0]["qty"], rows[0]["bot_total"]) == (p.entry_price, 65, p.quantity)


def test_settings_match_the_session():
    cfg = yaml.safe_load(open("config/settings.yaml"))
    assert cfg["second_lot"]["enabled"] and 0 < cfg["second_lot"]["stop_pct"] <= 100
    assert cfg["session"]["square_off_time"] < sl.MARKET_CLOSE


def test_dashboard_serves_it_with_the_bot_stopped(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    import webhook.dashboard as dash
    monkeypatch.setattr(sl, "DB_PATH", tmp_path / "s.db")
    monkeypatch.setattr(dash, "_bot", {})
    app = FastAPI()
    app.include_router(dash.router)
    d = TestClient(app).get("/api/second_lot").json()
    assert d["running"] is False and d["verdict"]["state"] == "collecting" and d["replay"]["days"] == []


@pytest.mark.parametrize("on", [False, True])
def test_experience_notes_a_real_buy_without_changing_it(env, tmp_path, on):  # noqa: F811
    from core.experience import Experience, summary
    path = tmp_path / "e.db"
    memory = Experience(lambda d: True, lambda day: [], path)
    env.s.experience = memory if on else None
    env.s.option_chain.resolve_lot_size = lambda *_a, **_k: 65
    env.s.process_signal({"symbol": "NIFTY", "side": "BUY_CE", "close": 26000.0, "sl": 25900.0,
                          "volatility_regime": "TRENDING", "confidence": "HIGH", "score": 90, "atr": 40.0})
    p = env.pm.open_positions[0]
    assert (len(env.pm.open_positions), p.quantity % 65) == (1, 0)
    assert [n["entry_time"] for n in summary(path)["notes"]] == ([p.entry_time.isoformat()] if on else [])

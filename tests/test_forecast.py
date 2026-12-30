"""The morning forecast: made before the open, scored after the close, never touches trading."""
import json
import re
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

import core.forecast as fc
from core.broker_dhan import DhanBroker

IST = fc.IST
DAY = "2026-12-31"


def at(clock, day=DAY):
    return datetime.fromisoformat(f"{day}T{clock}:00+05:30").astimezone(IST)


def bars(sid, a, b):
    if a == DAY:
        return {(DAY, "09:30"): (100, 101, 99, 100), (DAY, "15:10"): (101, 101, 100, 100)}
    return {("2026-12-29", "09:15"): (1, 999, 1, 1), ("2026-12-30", "09:15"): (100, 110, 95, 104),
            ("2026-12-30", "15:29"): (104, 108, 90, 106)}


@pytest.fixture
def f(tmp_path, monkeypatch):
    monkeypatch.setattr(fc, "get_headlines", lambda now: [{"title": "Nifty rallies", "source": "x", "at": now.isoformat()}])
    monkeypatch.setattr(fc, "get_markets", lambda now: {"S&P 500 futures": {"price": 1, "change_pct": 9.0}})
    return fc.MorningForecast(lambda d: d.weekday() < 5, bars, path=tmp_path / "f.json")


def test_made_once_then_scored(f):
    f.make(at("09:05"), clock=lambda: at("09:06"))
    first = f.path.read_text()
    f.make(at("09:09"), clock=lambda: at("09:10"))
    assert f.path.read_text() == first                      # never rewritten
    d = json.loads(first)[DAY]
    assert d["by"]["formula"]["up"]["NIFTY"] == 0.55 and "muse" not in d["by"]
    assert d["levels"]["NIFTY"] == {"day": "2026-12-30", "high": 110, "low": 90, "close": 106,
                                    "pivot": 102.0, "resistance": 114.0, "support": 94.0}
    f.score(at("15:36"))
    s = fc.summary(f.path)
    assert s["days"][0]["moves"]["NIFTY"] == 1.0
    assert s["record"]["formula"]["calls"] == s["record"]["formula"]["right"] == 1


def test_late_forecast_is_thrown_away(f):
    f.make(at("09:14"), clock=lambda: at("09:15"))
    assert fc.load(f.path) == {}


def test_missing_prices_are_not_scored(f):
    f.make(at("09:05"), clock=lambda: at("09:06"))
    f.index_bars = lambda *a: {}
    with pytest.raises(RuntimeError):
        f.score(at("15:36"))
    assert "moves" not in fc.load(f.path)[DAY]


@pytest.mark.parametrize("clock,day,job", [("09:04", DAY, None), ("09:05", DAY, "make"), ("09:14", DAY, "make"),
                                           ("09:15", DAY, None), ("12:00", DAY, None), ("15:36", DAY, "score"),
                                           ("09:05", "2027-01-02", None)])
def test_runs_only_at_its_times(f, monkeypatch, clock, day, job):
    ran = []
    monkeypatch.setattr(fc.threading, "Thread", lambda target, args, **k: SimpleNamespace(
        start=lambda: ran.append(args[0].__name__)))
    f.tick(at(clock, day))
    f.tick(at(clock, day))                                  # the second look waits for the retry gap
    assert ran == ([job] if job else [])


def test_muse_failure_keeps_the_formula_and_hides_the_key(f, monkeypatch, caplog):
    f._api_key = "sk-very-secret"
    monkeypatch.setattr(fc.requests, "post", lambda *a, **k: (_ for _ in ()).throw(fc.requests.Timeout("sk-very-secret")))
    f.make(at("09:05"), clock=lambda: at("09:07"))
    d = fc.load(f.path)[DAY]
    assert list(d["by"]) == ["formula"] and d["note"]
    assert "secret" not in caplog.text + f.path.read_text()


@pytest.mark.parametrize("odds,ok", [(0.6, True), (1.4, False)])
def test_muse_odds_are_checked(monkeypatch, odds, ok):
    body = {**dict.fromkeys(fc.INDICES, odds), "reason": "r", "events": []}
    monkeypatch.setattr(fc.requests, "post", lambda *a, **k: SimpleNamespace(
        status_code=200, json=lambda: {"choices": [{"message": {"content": json.dumps(body)}}]}))
    if ok:
        assert fc.ask_muse("k", "m", {})["up"]["NIFTY"] == odds
    else:
        with pytest.raises(ValueError):
            fc.ask_muse("k", "m", {})


def test_feed_drops_old_and_future_headlines():
    item = "<item><title>{}</title><pubDate>{}</pubDate></item>"
    xml = "<rss>" + item.format("Now", "Thu, 31 Dec 2026 03:00:00 GMT") + item.format("Old", "Tue, 29 Dec 2026 03:00:00 GMT") \
        + item.format("Later", "Thu, 31 Dec 2026 09:00:00 GMT") + item.format("Bad", "soon") + "</rss>"
    assert [h["title"] for h in fc.read_feed(xml.encode(), "x", at("09:05"))] == ["Now"]


def test_formula_stays_near_even():
    wild = {k: {"price": 1, "change_pct": 50.0 * v[1]} for k, v in fc.MARKETS.items()}
    up = fc.formula([{"title": "Record high, stocks surge"}] * 5, wild)["up"]["NIFTY"]
    assert up == 0.55
    assert fc.formula([], {})["up"]["NIFTY"] == 0.5


def test_verdict_needs_27_of_first_40():
    def days(right, n=45):
        return {f"d{i:03}": {"by": {"formula": {"up": {"NIFTY": 0.52}}}, "moves": {"NIFTY": 1 if i < right else -1}}
                for i in range(n)}
    assert fc.record(days(27))["formula"]["state"] == "passed"
    assert fc.record(days(26))["formula"]["state"] == "failed"
    assert fc.record(days(27, 39))["formula"]["state"] == "collecting"


def test_index_bars_reads_dhan_reply(monkeypatch):
    b = DhanBroker.__new__(DhanBroker)
    sent = {}
    monkeypatch.setattr(b, "_request", lambda m, p, body: sent.update(body) or {
        "timestamp": [at("09:30").timestamp()], "open": [1], "high": [2], "low": [0], "close": [1.5]}, raising=False)
    assert b.index_bars("13", DAY, "2027-01-01") == {(DAY, "09:30"): (1, 2, 0, 1.5)}
    assert sent["instrument"] == "INDEX"


def test_trading_code_never_reads_the_forecast():
    root = Path(fc.__file__).parent.parent
    users = [p.relative_to(root).as_posix() for d in ("core", "strategies", "ml", "webhook") for p in (root / d).glob("*.py")
             if re.search(r"\bforecasts?(\.json)?\b", p.read_text(), re.I) and p.name != "forecast.py"]
    assert users == ["webhook/dashboard.py"]

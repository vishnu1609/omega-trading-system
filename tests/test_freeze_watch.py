"""The user is told when the bot froze in market hours; learned memory rules only leave notes."""
import logging
import time
from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from core.freeze_watch import FreezeWatch, load, on_day
from strategies.omega_complete import OmegaStrategy

IST = ZoneInfo("Asia/Kolkata")


def at(clock, day="2026-12-29"):
    return datetime.fromisoformat(f"{day}T{clock}+05:30").astimezone(IST)


@pytest.fixture
def watch(tmp_path):
    said = []
    w = FreezeWatch(lambda d: d.weekday() < 5 and d.isoformat() != "2026-12-25", said.append, tmp_path / "f.json")
    w.said = said
    return w


def settle():
    time.sleep(0.05)


def test_todays_real_sleep_is_reported(watch):
    for clock, held in (("09:06:48", 0), ("09:22:19", 0), ("09:22:24", 0), ("09:36:11", 0),
                        ("09:36:25", 1), ("09:51:36", 1), ("09:51:56", 1), ("09:54:48", 1)):
        watch.tick(at(clock), held)
    settle()
    assert on_day("2026-12-29", watch.path) == {"times": 4, "minutes": 39}   # from 09:15, not 09:06
    assert "29 Dec 09:15:00 to 09:22:19" in watch.said[0]
    assert "Open trades not watched: 1" in watch.said[-1]


def test_a_dozing_mac_is_not_ten_messages(watch):
    now = at("10:00:00")
    for _ in range(6):
        watch.tick(now)
        now += timedelta(seconds=90)
    settle()
    assert len(watch.said) == 1
    for _ in range(12):                    # awake again: the rest is sent once the quiet time is over
        watch.tick(now)
        now += timedelta(seconds=30)
    settle()
    assert len(watch.said) == 2


@pytest.mark.parametrize("start,end", [
    (at("10:00:00"), at("10:00:45")),                                  # one slow round
    (at("15:30:00"), at("09:15:00", "2026-12-30")),                    # overnight
    (at("15:40:00", "2026-12-24"), at("09:00:00", "2026-12-28")),      # Christmas and a weekend
])
def test_silence_outside_a_real_freeze(watch, start, end):
    watch.tick(start)
    watch.tick(end)
    settle()
    assert not watch.said and not load(watch.path)


def test_an_alert_problem_never_reaches_the_trading_loop(watch, tmp_path):
    watch.path = tmp_path / "missing" / "f.json"
    watch.tick(at("10:00:00"))
    watch.tick(at("10:10:00"))


def test_memory_rules_only_leave_a_note(caplog):
    memory = SimpleNamespace(should_block=lambda **k: (True, "Blocked by pattern: X"),
                             get_score_adjustment=lambda **k: (-40.0, ["Price BELOW VWAP"]))
    bot, payload = OmegaStrategy.__new__(OmegaStrategy), {"symbol": "NIFTY", "side": "BUY_PE", "score": 60}
    bot.memory = memory
    with caplog.at_level(logging.INFO):
        assert bot._note_memory(payload, "omega_complete") is None
    assert payload["score"] == 60
    assert "not blocking" in caplog.text and "-15.0 score" in caplog.text

"""Muse leaves an opinion on open trades and can never change one."""
import json
import threading
from unittest.mock import MagicMock

import pytest
import requests

import ml.muse as muse_mod
from ml.muse import MuseAdvisor
from tests.test_ml_learning import candles, engine, memory, ml_env  # noqa: F401
from tests.test_straddle import CE, PE, env, open_straddle, signal  # noqa: F401

KEY = "LLM_1_test"


def reply(content, status=200):
    body = {"choices": [{"message": {"content": content}}]}
    return MagicMock(status_code=status, json=lambda: body)


def answer(take=False, p=0.4, reason="Range bound."):
    return reply(json.dumps({"take_trade": take, "win_probability": p, "reason": reason}))


@pytest.fixture
def post(monkeypatch):
    mock = MagicMock(return_value=answer())
    monkeypatch.setattr(muse_mod.requests, "post", mock)
    return mock


@pytest.fixture
def bot(ml_env):  # noqa: F811
    ml_env.muse = ml_env.s.muse = MuseAdvisor(ml_env.ml.buffer, KEY)
    return ml_env


def wait():
    for t in threading.enumerate():
        if t.name == "muse":
            t.join(5)


def test_opinion_is_saved_and_trade_untouched(bot, post):
    open_straddle(bot)
    before = [(p.security_id, p.quantity, p.sl_price, p.tp_price) for p in bot.pm.open_positions]
    wait()
    last = bot.muse.status()["last"]
    assert (last["take"], last["p_win"], last["reason"]) == (False, 0.4, "Range bound.")
    assert before == [(p.security_id, p.quantity, p.sl_price, p.tp_price) for p in bot.pm.open_positions]
    for pos in list(bot.pm.open_positions):
        bot.s._exit_position(pos, pos.entry_price - 10, "TEST")
    assert bot.muse.status()["shadow"]["advised_skip"]["trades"] == 1


def test_slow_answer_does_not_delay_the_trade(bot, post):
    release = threading.Event()
    post.side_effect = lambda *a, **kw: release.wait(5) and answer()
    open_straddle(bot)
    assert bot.muse.status()["last"] is None
    release.set()
    wait()
    assert bot.muse.status()["last"]


def test_nothing_private_is_sent(bot, post):
    open_straddle(bot)
    wait()
    sent = json.dumps(post.call_args.kwargs["json"])
    question = json.loads(post.call_args.kwargs["json"]["messages"][1]["content"])
    assert set(question) <= {*muse_mod.FIELDS, "time_ist", "recent_closes"}
    assert len(question["recent_closes"]) == 24 and KEY not in sent


@pytest.mark.parametrize("result", [
    reply("", 401), reply("not json"), reply('{"take_trade": "no", "win_probability": 0.5, "reason": ""}'),
    answer(p=40), requests.ConnectionError("down")])
def test_failures_are_reported_and_trade_stays_open(bot, post, caplog, result):
    post.side_effect = [result]
    open_straddle(bot)
    wait()
    status = bot.muse.status()
    assert status["last_error"] and status["last"] is None and len(bot.pm.open_positions) == 2
    assert KEY not in caplog.text and KEY not in json.dumps(status)


def test_no_key_means_no_calls(bot, post):
    bot.s.muse = MuseAdvisor(bot.ml.buffer, "")
    open_straddle(bot)
    assert not post.called and bot.s.muse.status()["connected"] is False


def test_skipped_signals_are_not_sent(bot, post):
    bot.s._day_context = {"vix": {"vix": 25.0}}
    bot.s.process_signal(signal())
    assert not post.called


def test_daily_limit(bot, post):
    bot.muse.max_calls_per_day = 2
    threads = [bot.muse.review(1, signal(), []) for _ in range(3)]
    wait()
    assert threads[2] is None and post.call_count == 2

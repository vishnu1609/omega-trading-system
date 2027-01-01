"""The bot is started again after a crash or a hang, and days it was off too long do not count."""
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from core.breakout import summary
from core.freeze_watch import FreezeWatch, gap_days, load
from scripts.keep_running import HUNG_POLLS, Keeper

IST = ZoneInfo("Asia/Kolkata")


@pytest.fixture
def keep(tmp_path):
    runs = tmp_path / "runs"

    def make(script, **kw):
        code = f"import pathlib,sys,time,os,signal\np=pathlib.Path({str(runs)!r})\nn=len(p.read_text()) if p.exists() else 0\np.write_text('x'*(n+1))\n{script}"
        k = Keeper([sys.executable, "-c", code], lambda m: k.said.append(m), tmp_path / "alive", tmp_path / "out", **kw)
        k.said, k.runs = [], lambda: len(runs.read_text())
        return k
    return make


def quick(_):
    import time
    time.sleep(.01)


@pytest.mark.parametrize("end", ["sys.exit(1)", "os.kill(os.getpid(), signal.SIGKILL)", "1/0"])
def test_crash_is_restarted_and_told_once(keep, end):
    k = keep(f"if n<2: {end}", sleep=quick)
    k.run()                                       # the third start ends normally, so the keeper stops too
    assert k.runs() == 3 and len(k.said) == 1 and "CRASHED" in k.said[0]


@pytest.mark.parametrize("end", ["sys.exit(0)", "os.kill(os.getpid(), signal.SIGTERM)"])
def test_stopping_the_bot_on_purpose_stays_stopped(keep, end):
    k = keep(end, sleep=quick)
    k.run()
    assert k.runs() == 1 and not k.said


def test_a_hung_bot_is_restarted(keep):
    k = keep("if n<1: time.sleep(60)", sleep=quick)
    k.run()
    assert k.runs() == 2 and "STOPPED RESPONDING" in k.said[0]


def test_a_bot_that_keeps_beating_is_left_alone(keep, tmp_path):
    beats = iter(range(10**6))

    def sleep(_):
        quick(_)
        n = next(beats)
        (tmp_path / "alive").write_text(str(n // 20))     # a beat now and then
        if n > HUNG_POLLS * 3:
            k.stop()
    k = keep("time.sleep(60)", sleep=sleep)
    k.run()
    assert k.runs() == 1 and not k.said


# ── days that do not count ─────────────────────────────────────────────
def at(text):
    return datetime.fromisoformat(text).replace(tzinfo=IST)


def start(tmp_path):
    return FreezeWatch(lambda d: d.weekday() < 5, lambda m: None, tmp_path / "f.json", tmp_path / "alive")


def test_time_switched_off_counts_as_missing(tmp_path):
    start(tmp_path).tick(at("2027-01-04T11:00:00"))
    start(tmp_path).tick(at("2027-01-05T09:25:00"))        # a new process the next morning
    assert gap_days(tmp_path / "f.json") == {"2027-01-04": 270}
    assert "2027-01-05" in load(tmp_path / "f.json")        # 10 minutes: on record, but the day counts


def test_a_quick_restart_is_not_a_gap(tmp_path):
    start(tmp_path).tick(at("2027-01-04T11:00:00"))
    start(tmp_path).tick(at("2027-01-04T11:00:45"))
    assert not load(tmp_path / "f.json")


def test_breakout_trial_leaves_gap_days_out(tmp_path):
    f = tmp_path / "b.json"
    f.write_text('{"2027-01-04": {"net": 5}, "2027-01-05": {"net": 7}}')
    assert summary(f, skip={"2027-01-04": 270})["verdict"]["days"] == 1

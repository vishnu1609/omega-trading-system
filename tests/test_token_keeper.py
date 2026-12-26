"""The Dhan token must stay valid without anyone touching it, and never leak."""
import base64
import json
import logging
import stat
import threading
import time
from types import SimpleNamespace

import pytest
import requests

import core.token_keeper as tk

HOUR = 3600


def token(hours, name="t"):
    body = base64.urlsafe_b64encode(json.dumps({"exp": time.time() + hours * HOUR, "n": name}).encode())
    return f"eyJ.{body.decode().rstrip('=')}.secretsig"


@pytest.fixture
def setup(tmp_path, monkeypatch):
    class S:
        env = tmp_path / ".env"
        applied, alerts, calls = [], [], []
        reply = (500, {})

        def make(self, tok):
            self.env.write_text(f"# mine\nA=1\nDHAN_ACCESS_TOKEN={tok}\nB='x=y'\n")
            monkeypatch.setenv(tk.KEY, tok)
            return tk.TokenKeeper(self.env, self.applied.append, self.alerts.append)
    s = S()
    s.applied, s.alerts, s.calls = [], [], []
    monkeypatch.setenv("DHAN_CLIENT_ID", "42")

    def get(url, headers, timeout):
        s.calls.append((url, headers))
        if isinstance(s.reply, Exception):
            raise s.reply
        r = requests.Response()
        r.status_code, r._content = s.reply[0], json.dumps(s.reply[1]).encode()
        return r
    monkeypatch.setattr(tk.requests, "get", get)
    return s


def test_renews_early_saves_and_hands_it_over(setup):
    old, new = token(11), token(24, "new")
    setup.reply = (200, {"accessToken": new})
    k = setup.make(old)
    k.check()
    assert setup.calls == [(tk.RENEW_URL, {"access-token": old, "dhanClientId": "42"})]
    assert setup.applied == [new] and tk.os.environ[tk.KEY] == new
    assert setup.env.read_text() == f"# mine\nA=1\nDHAN_ACCESS_TOKEN={new}\nB='x=y'\n"
    assert stat.S_IMODE(setup.env.stat().st_mode) == 0o600
    k.check()
    assert len(setup.calls) == 1 and not setup.alerts


def test_leaves_a_fresh_token_alone(setup):
    setup.make(token(13)).check()
    assert not setup.calls and not setup.applied


def test_failed_renewal_keeps_the_old_token_and_waits(setup, monkeypatch):
    k = setup.make(token(11))
    before = setup.env.read_text()
    for reply in [(500, {}), (502, {}), (429, {}), requests.ConnectionError("x")]:
        setup.reply, k._next_try = reply, 0
        k.check()
        k.check()                     # too soon: no second request
    assert len(setup.calls) == 4
    assert not setup.applied and not setup.alerts and setup.env.read_text() == before


@pytest.mark.parametrize("wrap", [
    lambda t: {"accessToken": t}, lambda t: {"token": t}, lambda t: {"data": {"access_token": t}},
    lambda t: [{"x": 1, "y": None, "jwt": t}], lambda t: t])
def test_a_new_token_is_never_thrown_away(setup, wrap):
    # renewing cancels the old token, so even one that ends sooner must be kept
    for hours in (24, 5):
        setup.applied.clear()
        new = token(hours, "new")
        setup.reply = (200, wrap(new))
        k = setup.make(token(11))
        k.check()
        k.check()                     # a short one is not renewed again straight away
        assert setup.applied == [new] and new in setup.env.read_text() and not setup.alerts


def test_an_unreadable_answer_is_kept_and_reported(setup, caplog):
    setup.reply = (200, {"odd": "opaque-new-token"})
    k = setup.make(token(11))
    k.check()
    kept = setup.env.with_name(".dhan_renewal")
    assert "opaque-new-token" in kept.read_text() and stat.S_IMODE(kept.stat().st_mode) == 0o600
    assert len(setup.alerts) == 1 and "opaque" not in caplog.text


def test_a_cancelled_token_is_reported_at_once(setup):
    setup.reply = (400, {"errorCode": "DH-906"})
    k = setup.make(token(11))
    k.check()
    k._next_try = 0
    k.check()
    assert len(setup.alerts) == 1


def test_warns_once_when_it_is_nearly_too_late(setup):
    k = setup.make(token(2))
    k.check()
    k._next_try = 0
    k.check()
    assert len(setup.calls) == 2 and len(setup.alerts) == 1


def test_expired_token_asks_for_a_paste_then_takes_it(setup):
    k = setup.make(token(-1))
    k.check()
    k.check()
    assert not setup.calls and len(setup.alerts) == 1      # an expired one can't be renewed
    good = token(24)
    for half in ("", good.split(".")[0], good.rsplit(".", 1)[0], token(-2)):
        setup.env.write_text(f"{tk.KEY}={half}\n")
        k.check()
        assert not setup.applied
    setup.env.write_text(f'{tk.KEY} = "{good}"\n')
    k.check()
    assert setup.applied == [good]


def test_the_token_never_reaches_the_log_or_an_alert(setup, caplog):
    caplog.set_level(logging.DEBUG)
    t = token(2)
    setup.reply = requests.ConnectionError(f"bad header {t}")
    setup.make(t).check()
    setup.reply = (200, {"accessToken": token(24)})
    setup.make(t).check()
    assert "secretsig" not in caplog.text + "".join(setup.alerts)


def test_every_part_of_the_bot_can_take_a_new_token(monkeypatch):
    from core.broker_dhan import DhanBroker
    from core.live_feed import LiveFeed
    from core.option_chain import OptionChainResolver
    from core.signal_generator import SignalGenerator
    parts = [DhanBroker("1", "old"), OptionChainResolver("old", "1"), SignalGenerator({}, "old")]
    for p in parts:
        p.update_token("new")
        session = getattr(p, "_client", None) or p._session
        assert session.headers["access-token"] == "new"
    feed = LiveFeed("1", "old")
    hang = threading.Event()
    feed._ws_feed = SimpleNamespace(close_connection=lambda: hang.wait(20))
    start = time.time()
    feed.update_token("new")
    hang.set()
    assert time.time() - start < 5
    assert feed._token == "new"

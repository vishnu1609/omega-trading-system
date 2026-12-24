"""Dashboard endpoints, partial-exit bookkeeping, and analytics maths."""
import csv
import io

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import webhook.dashboard as dash
from core.analytics import (compute_performance, compute_transaction_costs,
                            deflated_sharpe_ratio, load_trades)
from core.database import OmegaDB
from core.position_manager import Position
from strategies.omega_complete import SPREAD_CONFIG
from tests.test_straddle import Clock, env  # noqa: F401


@pytest.fixture
def client(env, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(dash, "STATE_FILE", tmp_path / "state.json")
    monkeypatch.setattr(dash, "_bot", {"pm": env.pm, "strategy": env.s})
    app = FastAPI()
    app.include_router(dash.router)
    return TestClient(app, headers={"X-CSRF-Token": dash._CSRF_TOKEN})


def add_long(env, qty=195):  # noqa: F811
    env.pm.add_position(Position(
        symbol="NIFTY26000CE", security_id="1001", exchange_segment="NSE_FNO",
        option_type="CE", direction="LONG", quantity=qty, entry_price=100.0,
        strategy="omega_complete", entry_time=Clock.current))
    env.wallet.deduct_margin(100.0 * qty, "NIFTY26000CE")
    return env.pm.get_position("1001")


def test_partial_exit_is_saved_and_reconciles(env, client):  # noqa: F811
    pos = add_long(env)
    env.s._partial_exit(pos, 65, 120.0)
    env.s._exit_position(pos, 90.0, "TRAIL_SL")
    rows = OmegaDB.get().get_trades()
    for r in rows:
        gross = (r["exit_price"] - r["entry_price"]) * r["quantity"]
        assert r["charges"] > 47 and r["pnl"] == pytest.approx(gross - r["charges"], abs=0.02)
    assert env.pm.realised_pnl == pytest.approx(sum(r["pnl"] for r in rows))
    assert env.wallet.balance == pytest.approx(100_000 + env.pm.realised_pnl)
    perf = client.get("/api/performance").json()
    assert perf["summary"]["positions"] == 1
    assert perf["reconciliation"]["unsaved"] == 0
    assert env.wallet.in_trade == 0


def test_manual_spread_close_exits_both_legs_and_frees_margin(env, client):  # noqa: F811
    env.wallet.deduct_spread_margin(80.0, 65, "NIFTY26000CE")
    env.pm.add_position(Position(
        symbol="NIFTY26000CE", security_id="1001", exchange_segment="NSE_FNO",
        option_type="CE", direction="SHORT", quantity=65, entry_price=60.0,
        is_spread=True, hedge_security_id="1003", hedge_trade_symbol="NIFTY26100CE",
        hedge_entry_price=40.0, net_credit=20.0, max_loss=80.0, strategy="omega_spread"))
    env.broker.prices = {"1001": 50.0, "1003": 35.0}
    body = client.post("/api/close_position", json={"security_id": "1001"}).json()
    assert body["ok"] and 0 < body["pnl"] < 325.0 - 94  # after slippage and four orders' charges
    assert [(o["securityId"], o["transactionType"]) for o in env.broker._orders] == [
        ("1001", "BUY"), ("1003", "SELL")]
    assert env.wallet.in_trade == 0
    assert not env.pm.open_positions


def test_close_all_and_csrf(env, client):  # noqa: F811
    add_long(env)
    assert client.post("/api/close_all", json={}, headers={"X-CSRF-Token": "bad"}).status_code == 403
    assert len(client.post("/api/close_all", json={}).json()["closed"]) == 1
    assert not env.pm.open_positions


def test_page_and_csv(env, client):  # noqa: F811
    page = client.get("/").text
    assert dash._CSRF_TOKEN in page and "__CSRF_TOKEN__" not in page
    pos = add_long(env, 65)
    env.s._exit_position(pos, 110.0, "TRAIL_SL")
    rows = list(csv.DictReader(io.StringIO(client.get("/api/export_csv").text)))
    assert rows[0]["symbol"] == "NIFTY26000CE" and 0 < float(rows[0]["pnl"]) < 650 - 47


def test_performance_with_no_trades():
    perf = compute_performance([], 100_000, 100_000)
    assert perf["summary"]["edge_probability"] is None
    assert perf["reconciliation"]["wallet_pnl"] == 0


def test_partial_and_final_exit_both_survive_dedup(monkeypatch):
    rows = [{"entry_time": "a", "exit_time": x} for x in ("b", "c")]
    monkeypatch.setattr("core.analytics._load_memory_trades", lambda: rows[1:])
    monkeypatch.setattr("core.analytics._load_db_trades", lambda: rows)
    assert len(load_trades()) == 2


def test_deflated_sharpe():
    # One trial and a zero Sharpe is a coin flip; more trials must lower it
    assert deflated_sharpe_ratio(0.0, 1, 100) == 0.5
    assert deflated_sharpe_ratio(0.2, 1, 100) > deflated_sharpe_ratio(0.2, 20, 100)
    assert deflated_sharpe_ratio(0.3, 5, 200) > 0.95
    assert deflated_sharpe_ratio(-0.1, 5, 50) < 0.05


def test_costs_charge_brokerage_on_entry_and_exit():
    assert compute_transaction_costs(100, 65)["brokerage"] == 40
    assert compute_transaction_costs(100, 65, n_legs=2)["brokerage"] == 80


def test_nifty_spread_is_100_points_and_fits_risk_cap(env):  # noqa: F811
    cfg = SPREAD_CONFIG["NIFTY"]
    assert (cfg["hedge_otm"] - cfg["sell_otm"]) * 50 == cfg["width_target"] == 100
    assert env.s.guardrails.check_spread_risk(100 - cfg["MIN_CREDIT"], 65, 65)


def test_dashboard_is_limited_to_this_computer():
    from pathlib import Path

    import yaml
    root = Path(__file__).parent.parent
    assert yaml.safe_load((root / "config/settings.yaml").read_text())["webhook"]["host"] == "127.0.0.1"
    ports = yaml.safe_load((root / "docker-compose.yml").read_text())["services"]["omega"]["ports"]
    assert all(p.startswith("127.0.0.1:") for p in ports)


def test_next_session_skips_holiday_and_weekend(monkeypatch):
    from datetime import datetime

    class Now(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 24, 16, 0, tzinfo=tz)

    class Calendar:
        def is_trading_day(self, d):
            return d.isoformat() != "2026-12-25"

    monkeypatch.setattr(dash, "datetime", Now)
    monkeypatch.setattr(dash, "_bot", {"calendar": Calendar()})
    assert dash._next_session() == "2026-12-28"

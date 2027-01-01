"""
OTC Dashboard — Omega Trading Company Web UI

Client-side SPA served at /dashboard on port 8000.
Fetches /api/state every second for live updates.
The page itself is dashboard.html, next to this file.
"""
from __future__ import annotations

import json
import secrets
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse

from core import freeze_watch, price_check

IST = ZoneInfo("Asia/Kolkata")
router = APIRouter()

_CSRF_TOKEN = secrets.token_hex(32)


def _check_csrf(request: Request):
    token = request.headers.get("X-CSRF-Token", "")
    if not secrets.compare_digest(token, _CSRF_TOKEN):
        raise HTTPException(status_code=403, detail="Invalid CSRF token")

STATE_FILE = Path(__file__).parent.parent / "data" / "dashboard_state.json"


def _read_state() -> dict:
    try:
        if STATE_FILE.exists():
            return json.loads(STATE_FILE.read_text())
    except Exception:
        pass
    return {}


def _write_state(data: dict):
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    for _ in range(3):
        try:
            tmp.write_text(json.dumps(data, default=str))
            tmp.replace(STATE_FILE)
            return
        except (FileNotFoundError, OSError):
            pass
    try:
        STATE_FILE.write_text(json.dumps(data, default=str))
    except Exception:
        pass


def update_state(system: str = "indices", **kwargs):
    state = _read_state()
    if system not in state:
        state[system] = {}
    state[system].update(kwargs)
    state[system]["last_update"] = datetime.now(IST).isoformat()
    _write_state(state)


def _stats(closed: list[dict]) -> dict:
    if not closed:
        return {"sharpe": 0, "max_dd": 0, "avg_win": 0,
                "avg_loss": 0, "rr_ratio": 0, "best_streak": 0,
                "worst_streak": 0, "current_streak": 0, "streak_type": "",
                "profit_factor": 0, "expectancy": 0}

    pnls = [t.get("pnl", 0) for t in closed]
    wins = [p for p in pnls if p >= 0]
    losses = [p for p in pnls if p < 0]
    avg_win = sum(wins) / len(wins) if wins else 0
    avg_loss = abs(sum(losses) / len(losses)) if losses else 0
    rr = avg_win / avg_loss if avg_loss > 0 else 0
    mean = sum(pnls) / len(pnls)
    var = sum((p - mean) ** 2 for p in pnls) / len(pnls) if len(pnls) > 1 else 0
    std = var ** 0.5
    sharpe = mean / std if std > 0 else 0

    cum = peak = dd = 0.0
    for p in pnls:
        cum += p
        peak = max(peak, cum)
        dd = max(dd, peak - cum)

    gp = sum(wins) if wins else 0
    gl = abs(sum(losses)) if losses else 0
    pf = gp / gl if gl > 0 else 0

    best_s = worst_s = run = 0
    last = None
    for p in pnls:
        s = "W" if p >= 0 else "L"
        run = run + 1 if s == last else 1
        last = s
        if s == "W":
            best_s = max(best_s, run)
        else:
            worst_s = max(worst_s, run)

    return {"sharpe": round(sharpe, 2), "max_dd": round(dd),
            "avg_win": round(avg_win), "avg_loss": round(avg_loss), "rr_ratio": round(rr, 2),
            "best_streak": best_s, "worst_streak": worst_s, "current_streak": run,
            "streak_type": last or "", "profit_factor": round(pf, 2), "expectancy": round(mean)}


_bot: dict = {}


def register_bot(**refs):
    """Called by main.py to give dashboard access to strategy/pm/broker."""
    _bot.update(refs)


def _get_ml_info() -> dict:
    strategy = _bot.get("strategy")
    if not strategy or not hasattr(strategy, "ml_engine") or not strategy.ml_engine:
        return {}
    try:
        muse = getattr(strategy, "muse", None)
        return {**strategy.ml_engine.get_model_stats(), "muse": muse.status() if muse else None}
    except Exception:
        return {}


def _market_status() -> str:
    now = datetime.now(IST)
    calendar = _bot.get("calendar")
    if now.weekday() >= 5 or (calendar and not calendar.is_trading_day(now.date())):
        return "CLOSED"
    t = now.hour * 60 + now.minute
    if t < 555:
        return "PRE-MARKET"
    if t < 915:
        return "OPEN"
    if t < 930:
        return "CLOSING"
    return "CLOSED"


def _next_session() -> str:
    """Date of the current or next trading session."""
    now = datetime.now(IST)
    day = now.date()
    if now.hour * 60 + now.minute >= 930:
        day += timedelta(days=1)
    calendar = _bot.get("calendar")
    while day.weekday() >= 5 or (calendar and not calendar.is_trading_day(day)):
        day += timedelta(days=1)
    return day.isoformat()


def _current_token() -> str:
    import os
    return os.environ.get("DHAN_ACCESS_TOKEN", "")


def _token_hours_remaining() -> float:
    import base64 as _b64, os as _os, time as _time
    tok = _os.environ.get("DHAN_ACCESS_TOKEN", "")
    if not tok:
        return -1
    try:
        payload = tok.split(".")[1]
        payload += "=" * (4 - len(payload) % 4)
        data = json.loads(_b64.urlsafe_b64decode(payload))
        exp = int(data.get("exp", 0))
        return (exp - _time.time()) / 3600
    except Exception:
        return -1


@router.get("/health")
async def health():
    return {"status": "ok"}


@router.get("/api/state")
async def api_state():
    state = _read_state()
    idx = state.get("indices", {})
    closed = idx.get("closed_trades", [])
    positions = idx.get("positions", [])
    stats = _stats(closed)
    notes = state.get("trade_notes", {})

    total_pnl = sum(t.get("pnl", 0) for t in closed)
    total_trades = len(closed)
    wins = sum(1 for t in closed if t.get("pnl", 0) >= 0)
    losses = total_trades - wins
    wr = (wins / total_trades * 100) if total_trades > 0 else 0
    unr = sum(p.get("pnl", 0) for p in positions)

    return {
        "mode": idx.get("mode", "paper").upper(),
        "watching": idx.get("watching", []),
        "started_at": idx.get("started_at", ""),
        "scan_count": idx.get("scan_count", 0),
        "last_update": idx.get("last_update", ""),
        "wallet": idx.get("wallet", {}),
        "positions": positions,
        "closed_trades": closed,
        "signals": idx.get("signals", []),
        "risk_metrics": idx.get("risk_metrics", {}),
        "stats": {
            **stats,
            "total_pnl": round(total_pnl, 2),
            "unrealised": round(unr, 2),
            "total_trades": total_trades,
            "wins": wins,
            "losses": losses,
            "win_rate": round(wr, 1),
        },
        "memory": idx.get("memory", {}),
        "market_status": _market_status(),
        "next_session": _next_session(),
        "server_time": datetime.now(IST).isoformat(),
        "token_hours_remaining": _token_hours_remaining(),
        "trade_notes": notes,
        "index_prices": idx.get("index_prices", {}),
        "feed_health": idx.get("feed_health", {}),
        "consecutive_losses": idx.get("consecutive_losses", 0),
        "loss_cooldown_remaining": idx.get("loss_cooldown_remaining", 0),
        "csrf": _CSRF_TOKEN,
        "ml": _get_ml_info(),
        "price_check": price_check.latest(),
        "frozen": freeze_watch.on_day(datetime.now(IST).date().isoformat()),
        "chain_cache": _bot["option_chain"].cache_stats() if _bot.get("option_chain") else {},
    }


def _close(pos, reason: str) -> dict:
    strategy, pm = _bot["strategy"], _bot["pm"]
    try:
        fill = strategy.close_manually(pos, reason)
    except RuntimeError as e:
        return {"symbol": pos.symbol, "ok": False, "error": str(e).capitalize()}
    trade = next((t for t in reversed(pm.closed_trades)
                  if t.symbol == pos.symbol and t.entry_time == pos.entry_time), None)
    return {"symbol": pos.symbol, "fill_price": fill, "pnl": trade.pnl if trade else 0}


@router.post("/api/close_position")
async def close_position(request: Request):
    """Manually close a single position from the dashboard."""
    _check_csrf(request)
    body = await request.json()
    reason = body.get("reason", "MANUAL_CLOSE")
    if not _bot.get("pm") or not _bot.get("strategy"):
        return {"ok": False, "error": "Bot not connected"}
    pos = _bot["pm"].get_position(body.get("security_id", ""))
    if not pos:
        return {"ok": False, "error": "Position not found"}
    return {"ok": True, "reason": reason, **_close(pos, reason)}


@router.post("/api/close_all")
async def close_all(request: Request):
    """Square off ALL open positions from the dashboard."""
    _check_csrf(request)
    if not _bot.get("pm") or not _bot.get("strategy"):
        return {"ok": False, "error": "Bot not connected"}
    results = [_close(pos, "MANUAL_SQUARE_OFF") for pos in _bot["pm"].open_positions]
    failed = [r for r in results if r.get("ok") is False]
    if failed:
        return {"ok": False, "error": "; ".join(f"{r['symbol']}: {r['error']}" for r in failed)}
    return {"ok": True, "closed": results}


@router.post("/api/modify_sl")
async def modify_sl(request: Request):
    """Manually adjust stop loss for a position."""
    _check_csrf(request)
    import logging
    log = logging.getLogger("omega.dashboard")
    body = await request.json()
    security_id = body.get("security_id", "")
    new_sl = float(body.get("new_sl", 0))

    pm = _bot.get("pm")
    broker = _bot.get("broker")

    if not pm or not broker:
        return {"ok": False, "error": "Bot not connected"}

    pos = pm._open.get(security_id)
    if not pos:
        return {"ok": False, "error": "Position not found"}
    if new_sl <= 0:
        return {"ok": False, "error": "Invalid SL price"}

    old_sl = pos.trail_sl if pos.trail_sl > 0 else pos.sl_price
    pos.sl_price = new_sl
    pos.trail_sl = new_sl

    # the main loop moves the exchange's own stop order on its next round

    log.info("MANUAL SL from dashboard: %s SL %.2f → %.2f", pos.symbol, old_sl, new_sl)
    return {"ok": True, "symbol": pos.symbol, "old_sl": old_sl, "new_sl": new_sl}


@router.post("/api/modify_tp")
async def modify_tp(request: Request):
    """Manually adjust take profit for a position."""
    _check_csrf(request)
    import logging
    log = logging.getLogger("omega.dashboard")
    body = await request.json()
    security_id = body.get("security_id", "")
    new_tp = float(body.get("new_tp", 0))

    pm = _bot.get("pm")
    if not pm:
        return {"ok": False, "error": "Bot not connected"}

    pos = pm._open.get(security_id)
    if not pos:
        return {"ok": False, "error": "Position not found"}
    if new_tp <= 0:
        return {"ok": False, "error": "Invalid TP price"}

    old_tp = getattr(pos, "tp_price", 0) or 0
    pos.tp_price = new_tp

    log.info("MANUAL TP from dashboard: %s TP %.2f → %.2f", pos.symbol, old_tp, new_tp)
    return {"ok": True, "symbol": pos.symbol, "old_tp": old_tp, "new_tp": new_tp}


@router.post("/api/add_note")
async def add_note(request: Request):
    """Add a note to a trade."""
    _check_csrf(request)
    body = await request.json()
    trade_key = body.get("trade_key", "")
    note = body.get("note", "").strip()
    if not trade_key:
        return {"ok": False, "error": "Missing trade_key"}

    state = _read_state()
    notes = state.get("trade_notes", {})
    notes[trade_key] = note
    state["trade_notes"] = notes
    _write_state(state)
    return {"ok": True, "trade_key": trade_key, "note": note}


@router.get("/api/export_csv")
def export_csv():
    """Export every saved trade as CSV."""
    import csv
    import io
    from fastapi.responses import Response
    from core.database import OmegaDB
    cols = ["symbol", "direction", "option_type", "quantity", "entry_price", "exit_price",
            "pnl", "exit_reason", "strategy", "entry_time", "exit_time", "balance_after"]
    out = io.StringIO()
    writer = csv.DictWriter(out, cols, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(reversed(OmegaDB.get().get_trades(limit=100_000)))
    return Response(content=out.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": "attachment; filename=omega_trades.csv"})


@router.get("/api/option_chain/{underlying}")
async def api_option_chain(underlying: str, expiry: str = ""):
    from core.option_chain import OptionChainResolver, UNDERLYING_MAP
    underlying = underlying.upper()
    if underlying not in UNDERLYING_MAP:
        return {"error": f"Unknown underlying: {underlying}"}
    resolver = _bot.get("_oc_resolver")
    if not resolver:
        import os
        resolver = OptionChainResolver(
            os.environ.get("DHAN_ACCESS_TOKEN", ""),
            os.environ.get("DHAN_CLIENT_ID", ""))
        _bot["_oc_resolver"] = resolver
    elif resolver._token != (token := _current_token()):
        resolver.update_token(token)
    if not expiry:
        expiry = resolver.get_nearest_expiry(underlying)
    if not expiry:
        return {"error": "No expiry found"}
    chain = resolver.fetch_chain(underlying, expiry)
    expiries = resolver.get_expiry_list(underlying)
    oc = chain.get("data", chain).get("oc", {})
    spot = chain.get("data", chain).get("last_price", 0)
    all_rows = []
    for strike_str, sides in sorted(oc.items(), key=lambda x: float(x[0])):
        try:
            s = float(strike_str)
        except (ValueError, TypeError):
            continue
        ce = sides.get("ce", {})
        pe = sides.get("pe", {})
        all_rows.append({
            "strike": s,
            "ce_ltp": ce.get("last_price", 0),
            "ce_oi": ce.get("oi", 0),
            "ce_iv": ce.get("implied_volatility", 0),
            "ce_volume": ce.get("volume", 0),
            "ce_bid": ce.get("top_bid_price", 0),
            "ce_ask": ce.get("top_ask_price", 0),
            "ce_change": ce.get("change", 0),
            "pe_ltp": pe.get("last_price", 0),
            "pe_oi": pe.get("oi", 0),
            "pe_iv": pe.get("implied_volatility", 0),
            "pe_volume": pe.get("volume", 0),
            "pe_bid": pe.get("top_bid_price", 0),
            "pe_ask": pe.get("top_ask_price", 0),
            "pe_change": pe.get("change", 0),
        })
    active_rows = [r for r in all_rows if r["ce_oi"] > 0 or r["pe_oi"] > 0]
    if not active_rows and len(expiries) >= 2 and expiry == expiries[0]:
        expiry = expiries[1]
        chain = resolver.fetch_chain(underlying, expiry)
        oc = chain.get("data", chain).get("oc", {})
        spot = chain.get("data", chain).get("last_price", 0) or spot
        all_rows = []
        for strike_str, sides in sorted(oc.items(), key=lambda x: float(x[0])):
            try:
                s = float(strike_str)
            except (ValueError, TypeError):
                continue
            ce = sides.get("ce", {})
            pe = sides.get("pe", {})
            all_rows.append({
                "strike": s,
                "ce_ltp": ce.get("last_price", 0),
                "ce_oi": ce.get("oi", 0),
                "ce_iv": ce.get("implied_volatility", 0),
                "ce_volume": ce.get("volume", 0),
                "ce_bid": ce.get("top_bid_price", 0),
                "ce_ask": ce.get("top_ask_price", 0),
                "ce_change": ce.get("change", 0),
                "pe_ltp": pe.get("last_price", 0),
                "pe_oi": pe.get("oi", 0),
                "pe_iv": pe.get("implied_volatility", 0),
                "pe_volume": pe.get("volume", 0),
                "pe_bid": pe.get("top_bid_price", 0),
                "pe_ask": pe.get("top_ask_price", 0),
                "pe_change": pe.get("change", 0),
            })
    if spot > 0:
        step = {"NIFTY": 50, "BANKNIFTY": 100, "SENSEX": 100,
                "FINNIFTY": 50, "MIDCPNIFTY": 25}.get(underlying, 100)
        atm = round(spot / step) * step
        spread = step * 20
        rows = [r for r in all_rows if abs(r["strike"] - atm) <= spread]
    else:
        atm = 0
        rows = all_rows[:40]
    return {"underlying": underlying, "expiry": expiry, "expiries": expiries,
            "spot": spot, "atm": atm, "rows": rows,
            "server_time": datetime.now(IST).isoformat()}


@router.get("/api/performance")
def api_performance():
    """All-time results from the database; /api/state only covers today."""
    from core.analytics import compute_performance
    from core.database import OmegaDB
    db = OmegaDB.get()
    rows = db.get_trades(limit=100_000)
    wallet = db.get_wallet()
    return {**compute_performance(rows, wallet.get("balance", 0), wallet.get("starting_capital", 0)),
            "trades": rows, "notes": _read_state().get("trade_notes", {})}


@router.get("/api/second_lot")
def api_second_lot():
    """The hold-one-more-lot experiment. Works with the bot stopped, from saved pairs."""
    import yaml
    from core.second_lot import SecondLot
    running = getattr(_bot.get("strategy"), "second_lot", None)
    cfg = yaml.safe_load((Path(__file__).parent.parent / "config" / "settings.yaml").read_text())
    exp = cfg.get("second_lot", {})
    args = dict(stop_pct=exp.get("stop_pct", 50), hold_until=cfg["session"]["square_off_time"],
                max_daily_loss=cfg["risk"]["max_daily_loss"])
    live = running or SecondLot(**args, count_from=exp.get("count_from", ""), gap_days=freeze_watch.gap_days)
    return {**live.summary(), "running": bool(running), "enabled": bool(exp.get("enabled")),
            "replay": SecondLot(**args, source="replay").summary()}


@router.get("/api/experience")
def api_experience():
    """What the bot remembers, its notes on live trades and its latest homework. Read only."""
    from core import breakout, experience
    return {**experience.summary(), "breakout": breakout.summary(skip=freeze_watch.gap_days())}


@router.get("/api/forecast")
def api_forecast():
    """The morning forecasts and how they turned out. Read only."""
    from core import forecast
    return forecast.summary()


@router.get("/api/reverse_engine")
async def api_reverse_engine():
    from core.reverse_engine import ReverseEngine
    sig_gen = _bot.get("sig_gen")
    engine = ReverseEngine(sig_gen)
    report = engine.run_full_analysis()
    # Load autopsy details
    autopsy_file = Path("data/autopsy_results.json")
    autopsies = []
    if autopsy_file.exists():
        import json as _j
        autopsies = _j.loads(autopsy_file.read_text())
    report["autopsies"] = autopsies
    return report


_PAGE = Path(__file__).parent / "dashboard.html"


@router.get("/", response_class=HTMLResponse)
@router.get("/dashboard", response_class=HTMLResponse)
async def dashboard():
    return HTMLResponse(content=_PAGE.read_text(encoding="utf-8").replace("__CSRF_TOKEN__", _CSRF_TOKEN))

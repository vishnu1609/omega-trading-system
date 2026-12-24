"""
Omega Trade Analytics Module
Reads trade history from omega_memory.json + omega.db, computes comprehensive stats.
"""

import json
import sqlite3
import os
import math
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from statistics import NormalDist

BASE_DIR = Path(__file__).resolve().parent.parent
MEMORY_PATH = BASE_DIR / "data" / "omega_memory.json"
DB_PATH = BASE_DIR / "data" / "omega.db"
REPORT_PATH = BASE_DIR / "logs" / "analytics_report.txt"

SCORE_BUCKETS = [(0, 40), (40, 50), (50, 60), (60, 70), (70, 200)]
SCORE_LABELS = ["0-40", "40-50", "50-60", "60-70", "70+"]


def _load_memory_trades() -> list[dict]:
    if not MEMORY_PATH.exists():
        return []
    with open(MEMORY_PATH) as f:
        data = json.load(f)
    return data.get("trades", [])


def _load_db_trades() -> list[dict]:
    if not DB_PATH.exists():
        return []
    try:
        conn = sqlite3.connect(str(DB_PATH))
        conn.row_factory = sqlite3.Row
        rows = conn.execute("SELECT * FROM trades").fetchall()
        conn.close()
        trades = []
        for r in rows:
            d = dict(r)
            # Map DB columns to memory format where missing
            d.setdefault("pnl_pct", 0)
            d.setdefault("entry_hour", _parse_hour(d.get("entry_time", "")))
            d.setdefault("entry_day", _parse_day(d.get("entry_time", "")))
            d.setdefault("hold_minutes", _calc_hold(d.get("entry_time", ""), d.get("exit_time", "")))
            d.setdefault("signal_score", 0)
            d.setdefault("signal_confidence", "UNKNOWN")
            d.setdefault("adx_value", 0)
            d.setdefault("vwap_position", "UNKNOWN")
            d.setdefault("supertrend_dir", "UNKNOWN")
            d.setdefault("volume_ratio", 1.0)
            d.setdefault("atr_value", 0)
            d.setdefault("is_win", d.get("pnl", 0) > 0)
            d.setdefault("r_multiple", 0)
            d.setdefault("volatility_regime", "UNKNOWN")
            trades.append(d)
        return trades
    except Exception:
        return []


def _parse_hour(ts: str) -> int:
    try:
        return datetime.fromisoformat(ts).hour
    except Exception:
        return 0


def _parse_day(ts: str) -> int:
    try:
        return datetime.fromisoformat(ts).weekday()
    except Exception:
        return 0


def _calc_hold(entry: str, exit_: str) -> float:
    try:
        e = datetime.fromisoformat(entry)
        x = datetime.fromisoformat(exit_)
        return (x - e).total_seconds() / 60
    except Exception:
        return 0


def _symbol_prefix(symbol: str) -> str:
    s = symbol.upper()
    if s.startswith("BANKNIFTY"):
        return "BANKNIFTY"
    if s.startswith("NIFTY"):
        return "NIFTY"
    if s.startswith("SENSEX"):
        return "SENSEX"
    return "OTHER"


def load_trades() -> list[dict]:
    """Load and deduplicate trades from memory + DB."""
    mem = _load_memory_trades()
    db = _load_db_trades()
    seen = set()
    merged = []
    for t in mem:
        key = (t.get("entry_time", ""), t.get("exit_time", ""))
        if key not in seen:
            seen.add(key)
            merged.append(t)
    for t in db:
        key = (t.get("entry_time", ""), t.get("exit_time", ""))
        if key not in seen:
            seen.add(key)
            merged.append(t)
    return merged


def _group_stats(trades: list[dict], key_fn) -> dict:
    groups = defaultdict(list)
    for t in trades:
        groups[key_fn(t)].append(t)
    result = {}
    for k, ts in sorted(groups.items(), key=lambda x: str(x[0])):
        wins = [t for t in ts if t.get("is_win")]
        total_pnl = sum(t.get("pnl", 0) for t in ts)
        result[k] = {
            "trades": len(ts),
            "win_rate": round(len(wins) / len(ts) * 100, 1) if ts else 0,
            "pnl": round(total_pnl, 2),
        }
    return result


def _score_bucket(score) -> str:
    try:
        s = float(score)
    except (TypeError, ValueError):
        return "0-40"
    for (lo, hi), label in zip(SCORE_BUCKETS, SCORE_LABELS):
        if lo <= s < hi:
            return label
    return "70+"


def compute_analytics(trades: list[dict] | None = None) -> dict:
    if trades is None:
        trades = load_trades()

    if not trades:
        return {"error": "No trades found", "total_trades": 0}

    wins = [t for t in trades if t.get("is_win")]
    losses = [t for t in trades if not t.get("is_win")]
    pnls = [t.get("pnl", 0) for t in trades]
    win_pnls = [t.get("pnl", 0) for t in wins]
    loss_pnls = [t.get("pnl", 0) for t in losses]

    total = len(trades)
    win_rate = round(len(wins) / total * 100, 1)
    avg_win = round(sum(win_pnls) / len(wins), 2) if wins else 0
    avg_loss = round(sum(loss_pnls) / len(losses), 2) if losses else 0
    gross_profit = sum(p for p in pnls if p > 0)
    gross_loss = abs(sum(p for p in pnls if p < 0))
    profit_factor = round(gross_profit / gross_loss, 2) if gross_loss > 0 else float("inf")
    expectancy = round(sum(pnls) / total, 2)

    # Max drawdown
    cumulative = 0
    peak = 0
    max_dd = 0
    for p in pnls:
        cumulative += p
        if cumulative > peak:
            peak = cumulative
        dd = peak - cumulative
        if dd > max_dd:
            max_dd = dd
    max_dd = round(max_dd, 2)

    # Sharpe-like: mean(pnl) / std(pnl)
    mean_pnl = sum(pnls) / total
    variance = sum((p - mean_pnl) ** 2 for p in pnls) / total if total > 1 else 0
    std_pnl = math.sqrt(variance)
    sharpe = round(mean_pnl / std_pnl, 3) if std_pnl > 0 else 0

    # Skewness and excess kurtosis for DSR
    skewness = 0.0
    kurtosis_excess = 0.0
    if total > 2 and std_pnl > 0:
        skewness = sum((p - mean_pnl) ** 3 for p in pnls) / (total * std_pnl ** 3)
        kurtosis_excess = sum((p - mean_pnl) ** 4 for p in pnls) / (total * std_pnl ** 4) - 3.0

    # Estimated cost impact on total P&L
    total_est_costs = round(sum(_trade_cost(t) for t in trades), 2)
    cost_adjusted_pnl = round(sum(pnls) - total_est_costs, 2)

    # Streaks
    current_streak = 0
    max_win_streak = 0
    max_loss_streak = 0
    ws = ls = 0
    for t in trades:
        if t.get("is_win"):
            ws += 1
            ls = 0
        else:
            ls += 1
            ws = 0
        max_win_streak = max(max_win_streak, ws)
        max_loss_streak = max(max_loss_streak, ls)
    # Current streak
    if trades:
        last_win = trades[-1].get("is_win")
        cs = 0
        for t in reversed(trades):
            if t.get("is_win") == last_win:
                cs += 1
            else:
                break
        current_streak = cs if last_win else -cs

    # R-multiple
    win_r = [t.get("r_multiple", 0) for t in wins if t.get("r_multiple")]
    loss_r = [t.get("r_multiple", 0) for t in losses if t.get("r_multiple")]
    avg_r_win = round(sum(win_r) / len(win_r), 2) if win_r else 0
    avg_r_loss = round(sum(loss_r) / len(loss_r), 2) if loss_r else 0

    # By exit reason
    exit_groups = defaultdict(list)
    for t in trades:
        exit_groups[t.get("exit_reason", "UNKNOWN")].append(t.get("pnl", 0))
    by_exit = {}
    for reason, pnl_list in sorted(exit_groups.items()):
        by_exit[reason] = {
            "count": len(pnl_list),
            "avg_pnl": round(sum(pnl_list) / len(pnl_list), 2),
        }

    # Deflated Sharpe: assumes 5 strategy variants tested (conservative)
    dsr = deflated_sharpe_ratio(
        observed_sharpe=sharpe,
        num_trials=5,
        num_trades=total,
        skewness=round(skewness, 3),
        kurtosis_excess=round(kurtosis_excess, 3),
    )

    return {
        "overall": {
            "total_trades": total,
            "win_rate": win_rate,
            "profit_factor": profit_factor,
            "avg_win": avg_win,
            "avg_loss": avg_loss,
            "expectancy": expectancy,
            "max_drawdown": max_dd,
            "sharpe_ratio": sharpe,
            "deflated_sharpe": dsr,
            "skewness": round(skewness, 3),
            "kurtosis_excess": round(kurtosis_excess, 3),
            "total_pnl": round(sum(pnls), 2),
            "est_total_costs": total_est_costs,
            "cost_adjusted_pnl": cost_adjusted_pnl,
        },
        "by_hour": _group_stats(trades, lambda t: t.get("entry_hour", 0)),
        "by_confidence": _group_stats(trades, lambda t: t.get("signal_confidence", "UNKNOWN")),
        "by_volatility_regime": _group_stats(trades, lambda t: t.get("volatility_regime", "UNKNOWN")),
        "by_symbol": _group_stats(trades, lambda t: _symbol_prefix(t.get("symbol", ""))),
        "by_exit_reason": by_exit,
        "by_score_bucket": _group_stats(trades, lambda t: _score_bucket(t.get("signal_score", 0))),
        "streaks": {
            "current": current_streak,
            "max_win": max_win_streak,
            "max_loss": max_loss_streak,
        },
        "r_multiple": {
            "avg_r_win": avg_r_win,
            "avg_r_loss": avg_r_loss,
        },
    }


def get_edge_summary(analytics: dict | None = None) -> dict:
    """Top 3 profitable and top 3 unprofitable filters across hour/confidence/regime."""
    if analytics is None:
        analytics = compute_analytics()

    if analytics.get("error"):
        return {"profitable": [], "unprofitable": []}

    all_filters = []
    for dim_key, dim_label in [
        ("by_hour", "hour"),
        ("by_confidence", "confidence"),
        ("by_volatility_regime", "regime"),
    ]:
        dim = analytics.get(dim_key, {})
        for val, stats in dim.items():
            if stats["trades"] >= 2:  # need at least 2 trades
                all_filters.append({
                    "filter": f"{dim_label}={val}",
                    "trades": stats["trades"],
                    "win_rate": stats["win_rate"],
                    "pnl": stats["pnl"],
                })

    by_pnl = sorted(all_filters, key=lambda x: x["pnl"], reverse=True)
    return {
        "profitable": by_pnl[:3],
        "unprofitable": by_pnl[-3:][::-1] if len(by_pnl) >= 3 else by_pnl[::-1],
    }


def generate_report(analytics: dict | None = None) -> str:
    if analytics is None:
        analytics = compute_analytics()

    if analytics.get("error"):
        return f"No trades to analyze: {analytics.get('error')}"

    o = analytics["overall"]
    lines = [
        "=" * 60,
        "  OMEGA TRADE ANALYTICS REPORT",
        f"  Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        "=" * 60,
        "",
        "--- OVERALL ---",
        f"  Total Trades:    {o['total_trades']}",
        f"  Win Rate:        {o['win_rate']}%",
        f"  Profit Factor:   {o['profit_factor']}",
        f"  Avg Win:         {o['avg_win']:+.2f}",
        f"  Avg Loss:        {o['avg_loss']:+.2f}",
        f"  Expectancy:      {o['expectancy']:+.2f} per trade",
        f"  Max Drawdown:    {o['max_drawdown']:.2f}",
        f"  Sharpe Ratio:    {o['sharpe_ratio']}",
        f"  Deflated Sharpe: {o['deflated_sharpe']:.2%} (chance the edge is not luck, >95% = good)",
        f"  Skewness:        {o['skewness']}",
        f"  Excess Kurtosis: {o['kurtosis_excess']}",
        f"  Total PnL:       {o['total_pnl']:+.2f}",
        f"  Est. Costs:      -{o['est_total_costs']:,.2f} (STT+brokerage+slippage)",
        f"  Cost-Adj PnL:    {o['cost_adjusted_pnl']:+,.2f}",
        "",
    ]

    # Streaks
    s = analytics["streaks"]
    lines += [
        "--- STREAKS ---",
        f"  Current:         {'W' if s['current'] > 0 else 'L'}{abs(s['current'])}",
        f"  Max Win Streak:  {s['max_win']}",
        f"  Max Loss Streak: {s['max_loss']}",
        "",
    ]

    # R-multiple
    r = analytics["r_multiple"]
    lines += [
        "--- R-MULTIPLE ---",
        f"  Avg R (wins):    {r['avg_r_win']:+.2f}",
        f"  Avg R (losses):  {r['avg_r_loss']:+.2f}",
        "",
    ]

    # Group tables
    def _table(title, data, extra_col=None):
        lines = [f"--- {title} ---"]
        for k, v in data.items():
            if extra_col:
                lines.append(f"  {str(k):>15s}  |  {extra_col(v)}")
            elif isinstance(v, dict) and "trades" in v:
                lines.append(f"  {str(k):>15s}  |  N={v['trades']:>3d}  WR={v['win_rate']:>5.1f}%  PnL={v['pnl']:>+10.2f}")
            elif isinstance(v, dict) and "count" in v:
                lines.append(f"  {str(k):>15s}  |  N={v['count']:>3d}  Avg PnL={v['avg_pnl']:>+10.2f}")
        lines.append("")
        return lines

    lines += _table("BY HOUR", analytics["by_hour"])
    lines += _table("BY CONFIDENCE", analytics["by_confidence"])
    lines += _table("BY VOLATILITY REGIME", analytics["by_volatility_regime"])
    lines += _table("BY SYMBOL", analytics["by_symbol"])
    lines += _table("BY EXIT REASON", analytics["by_exit_reason"])
    lines += _table("BY SCORE BUCKET", analytics["by_score_bucket"])

    # Edge summary
    edge = get_edge_summary(analytics)
    lines += ["--- EDGE SUMMARY ---", "  Top Profitable Filters:"]
    for e in edge["profitable"]:
        lines.append(f"    {e['filter']:>25s}  N={e['trades']}  WR={e['win_rate']}%  PnL={e['pnl']:+.2f}")
    lines += ["  Top Unprofitable Filters:"]
    for e in edge["unprofitable"]:
        lines.append(f"    {e['filter']:>25s}  N={e['trades']}  WR={e['win_rate']}%  PnL={e['pnl']:+.2f}")
    lines.append("")

    return "\n".join(lines)


def _trade_cost(t: dict) -> float:
    """Estimated costs still missing from a trade's P&L."""
    if t.get("charges") is not None:
        return 0.0
    legs = 2 if t.get("direction") == "SHORT_SPREAD" else 1
    return compute_transaction_costs(
        t.get("entry_price") or 0, t.get("quantity") or 0, n_legs=legs)["total"]


def compute_transaction_costs(premium: float, quantity: int, n_legs: int = 1) -> dict:
    """Estimated NSE option costs for one round trip (entry and exit).

    Every round trip has one buy and one sell per leg, so both sides' charges
    apply. `premium` is the sold leg's price; hedge-leg turnover is not included.
    """
    turnover = premium * quantity
    brokerage = 20.0 * 2 * n_legs
    stt = turnover * 0.0015  # sell side
    exchange_txn = turnover * 0.0003503 * 2
    sebi_fee = turnover * 0.000001 * 2  # Rs 10/crore
    stamp_duty = turnover * 0.00003  # buy side
    gst = (brokerage + exchange_txn + sebi_fee) * 0.18
    slippage_est = quantity * 2.0  # Rs 2/unit ATM estimate
    total = brokerage + stt + exchange_txn + sebi_fee + stamp_duty + gst + slippage_est
    return {
        "brokerage": round(brokerage, 2),
        "stt": round(stt, 2),
        "exchange_txn": round(exchange_txn, 2),
        "stamp_duty": round(stamp_duty, 2),
        "gst": round(gst, 2),
        "slippage_est": round(slippage_est, 2),
        "total": round(total, 2),
        "pct_of_turnover": round(total / turnover * 100, 2) if turnover > 0 else 0,
    }


def deflated_sharpe_ratio(
    observed_sharpe: float,
    num_trials: int,
    num_trades: int,
    skewness: float = 0.0,
    kurtosis_excess: float = 0.0,
) -> float:
    """Deflated Sharpe Ratio (Bailey & Lopez de Prado, 2014).

    Probability (0-1) that the true Sharpe beats the best one expected by luck
    from `num_trials` worthless strategies. `observed_sharpe` must be per trade,
    not annualised. The spread of Sharpes across trials is not recorded, so its
    null value, 1/(num_trades - 1), is used.
    """
    if num_trades < 3:
        return 0.0
    normal = NormalDist()
    luck = 0.0
    if num_trials > 1:
        gamma = 0.5772156649
        luck = math.sqrt(1 / (num_trades - 1)) * (
            (1 - gamma) * normal.inv_cdf(1 - 1 / num_trials)
            + gamma * normal.inv_cdf(1 - 1 / (num_trials * math.e)))
    variance = (1 - skewness * observed_sharpe
                + (kurtosis_excess + 2) / 4 * observed_sharpe ** 2)
    z = (observed_sharpe - luck) * math.sqrt(num_trades - 1) / math.sqrt(max(variance, 1e-10))
    return round(normal.cdf(z), 4)


def compute_performance(rows: list[dict], balance: float, starting_capital: float) -> dict:
    """All-time performance for the dashboard, from the trades table and wallet.

    Partial exits are separate rows, so rows sharing a symbol and entry time are
    one position. The wallet is the record of money; `reconciliation` shows how
    the saved trades add up to it, including partial exits that older versions
    credited to the wallet without saving.
    """
    rows = sorted(rows, key=lambda r: r["id"])
    positions: dict[tuple, dict] = {}
    for r in rows:
        p = positions.setdefault((r["symbol"], r["entry_time"]), {"pnl": 0.0, "cost": 0.0, **{
            k: r[k] for k in ("symbol", "direction", "entry_time")}})
        p["pnl"] += r["pnl"]
        p["cost"] += _trade_cost(r)
        p["exit_reason"] = r["exit_reason"]

    pos = list(positions.values())
    pnls = [p["pnl"] for p in pos]
    n = len(pnls)
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p < 0]
    mean = sum(pnls) / n if n else 0
    std = math.sqrt(sum((p - mean) ** 2 for p in pnls) / n) if n else 0
    skew = sum((p - mean) ** 3 for p in pnls) / (n * std ** 3) if std else 0
    kurt = sum((p - mean) ** 4 for p in pnls) / (n * std ** 4) - 3 if std else 0

    equity, unsaved, prev = [], 0.0, None
    peak = drawdown = 0.0
    for r in rows:
        after = r["balance_after"] or 0
        if after <= 0:
            continue
        if prev is None:
            prev = after - r["pnl"]
            equity.append({"time": r["entry_time"], "balance": round(prev, 2)})
            peak = prev
        unsaved += after - prev - r["pnl"]
        prev = after
        peak = max(peak, after)
        drawdown = max(drawdown, peak - after)
        equity.append({"time": r["exit_time"], "balance": after})
    saved = sum(pnls)
    before = equity[0]["balance"] - starting_capital if equity else 0.0

    def group(key):
        out: dict = {}
        for p in pos:
            g = out.setdefault(key(p), {"count": 0, "wins": 0, "pnl": 0.0})
            g["count"] += 1
            g["wins"] += p["pnl"] > 0
            g["pnl"] = round(g["pnl"] + p["pnl"], 2)
        return out

    return {
        "summary": {
            "positions": n, "wins": len(wins), "losses": len(losses),
            "win_rate": round(len(wins) / n * 100, 1) if n else 0,
            "pnl": round(saved, 2),
            "profit_factor": round(sum(wins) / -sum(losses), 2) if losses else None,
            "avg_win": round(sum(wins) / len(wins), 2) if wins else 0,
            "avg_loss": round(sum(losses) / len(losses), 2) if losses else 0,
            "expectancy": round(mean, 2),
            "max_drawdown": round(drawdown, 2),
            "sharpe_per_trade": round(mean / std, 3) if std else 0,
            "edge_probability": deflated_sharpe_ratio(
                mean / std, 5, n, skew, kurt) if std else None,
            "est_costs": round(sum(p["cost"] for p in pos), 2),
        },
        "reconciliation": {
            "wallet_pnl": round(balance - starting_capital, 2),
            "before_first_trade": round(before, 2),
            "saved_trades": round(saved, 2),
            "unsaved": round(balance - starting_capital - before - saved, 2),
        },
        "equity": equity,
        "by_day": group(lambda p: p["entry_time"][:10]),
        "by_index": group(lambda p: _symbol_prefix(p["symbol"])),
        "by_strategy": group(lambda p: "Credit spreads" if p["direction"] == "SHORT_SPREAD"
                             else "Bought options" if p["direction"] == "LONG" else "Sold options"),
        "by_reason": group(lambda p: p["exit_reason"] or "UNKNOWN"),
        "by_hour": group(lambda p: str(_parse_hour(p["entry_time"]))),
    }


if __name__ == "__main__":
    trades = load_trades()
    print(f"Loaded {len(trades)} trades")
    analytics = compute_analytics(trades)
    report = generate_report(analytics)
    print(report)

    # Save
    os.makedirs(REPORT_PATH.parent, exist_ok=True)
    with open(REPORT_PATH, "w") as f:
        f.write(report)
    print(f"Report saved to {REPORT_PATH}")

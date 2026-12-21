"""
100K Record Collector — Pull maximum historical data for ML training.

Sources (all real, no synthetic):
  1. Dhan Historical API: NIFTY/BANKNIFTY/SENSEX daily candles (5+ years)
  2. Dhan Intraday API: 5-min candles, 5 days per call, looped over 6 months
  3. Yahoo Finance: 2y hourly + max daily for all 5 indices

Labels via forward-return analysis with regime-adaptive thresholds.
Target: 100K+ real labeled samples before any augmentation.
"""
from __future__ import annotations

import json
import logging
import os
import sys
import time
import random
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

sys.path.insert(0, str(Path(__file__).parent.parent))
from ml.features import Candle, extract_features, features_to_array, FEATURE_NAMES

log = logging.getLogger(__name__)
IST = ZoneInfo("Asia/Kolkata")
DATA_DIR = Path(__file__).parent.parent / "data" / "ml"

YAHOO_TICKERS = {
    "NIFTY": "^NSEI",
    "BANKNIFTY": "^NSEBANK",
    "SENSEX": "^BSESN",
    "FINNIFTY": "NIFTY_FIN_SERVICE.NS",
    "MIDCAP": "^NSEMDCP50",
}

DHAN_INDEX_MAP = {
    "NIFTY": ("13", "IDX_I", "INDEX"),
    "BANKNIFTY": ("25", "IDX_I", "INDEX"),
    "SENSEX": ("51", "IDX_I", "INDEX"),
}

DHAN_CHART_URL = "https://api.dhan.co/v2/charts/intraday"
DHAN_HISTORICAL_URL = "https://api.dhan.co/v2/charts/historical"


def load_env() -> dict:
    env_path = Path(__file__).parent.parent / ".env"
    vals = {}
    if env_path.exists():
        for line in env_path.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                vals[k.strip()] = v.strip()
    return vals


def fetch_yahoo_candles(ticker: str, period: str = "2y",
                        interval: str = "1h") -> list[Candle]:
    try:
        import yfinance as yf
        data = yf.download(ticker, period=period, interval=interval,
                           progress=False, auto_adjust=True)
        if data.empty:
            return []
        candles = []
        for idx, row in data.iterrows():
            ts = idx.timestamp() if hasattr(idx, 'timestamp') else time.time()
            o = float(row["Open"].iloc[0]) if hasattr(row["Open"], 'iloc') else float(row["Open"])
            h = float(row["High"].iloc[0]) if hasattr(row["High"], 'iloc') else float(row["High"])
            l = float(row["Low"].iloc[0]) if hasattr(row["Low"], 'iloc') else float(row["Low"])
            c = float(row["Close"].iloc[0]) if hasattr(row["Close"], 'iloc') else float(row["Close"])
            v = float(row["Volume"].iloc[0]) if hasattr(row["Volume"], 'iloc') else float(row["Volume"])
            if o > 0 and h > 0 and l > 0 and c > 0:
                candles.append(Candle(timestamp=ts, open=o, high=h, low=l, close=c, volume=v))
        return candles
    except Exception as e:
        log.warning("Yahoo fetch failed for %s: %s", ticker, e)
        return []


def fetch_dhan_historical(security_id: str, exchange_segment: str,
                          instrument: str, access_token: str,
                          from_date: str, to_date: str) -> list[Candle]:
    """Fetch daily historical candles from Dhan (supports years of data)."""
    import requests
    headers = {
        "access-token": access_token,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    body = {
        "securityId": security_id,
        "exchangeSegment": exchange_segment,
        "instrument": instrument,
        "expiryCode": 0,
        "fromDate": from_date,
        "toDate": to_date,
    }
    try:
        resp = requests.post(DHAN_HISTORICAL_URL, json=body, headers=headers, timeout=30)
        if resp.status_code != 200:
            log.warning("Dhan historical %s: HTTP %d", security_id, resp.status_code)
            return []
        data = resp.json()
        timestamps = data.get("timestamp", [])
        opens = data.get("open", [])
        highs = data.get("high", [])
        lows = data.get("low", [])
        closes = data.get("close", [])
        volumes = data.get("volume", [])
        candles = []
        for i in range(len(timestamps)):
            candles.append(Candle(
                timestamp=timestamps[i], open=opens[i], high=highs[i],
                low=lows[i], close=closes[i],
                volume=volumes[i] if i < len(volumes) else 0,
            ))
        return candles
    except Exception as e:
        log.warning("Dhan historical fetch failed: %s", e)
        return []


def fetch_dhan_intraday_range(security_id: str, exchange_segment: str,
                               instrument: str, access_token: str,
                               months_back: int = 6) -> list[Candle]:
    """Fetch 5-min intraday candles in 5-day chunks over months."""
    import requests
    headers = {
        "access-token": access_token,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    all_candles = []
    end = datetime.now(IST)
    start = end - timedelta(days=months_back * 30)
    current = start

    while current < end:
        chunk_end = min(current + timedelta(days=5), end)
        body = {
            "securityId": security_id,
            "exchangeSegment": exchange_segment,
            "instrument": instrument,
            "fromDate": current.strftime("%Y-%m-%d"),
            "toDate": chunk_end.strftime("%Y-%m-%d"),
        }
        try:
            resp = requests.post(DHAN_CHART_URL, json=body, headers=headers, timeout=30)
            if resp.status_code == 200:
                data = resp.json()
                timestamps = data.get("timestamp", [])
                opens = data.get("open", [])
                highs = data.get("high", [])
                lows = data.get("low", [])
                closes = data.get("close", [])
                volumes = data.get("volume", [])
                for i in range(len(timestamps)):
                    all_candles.append(Candle(
                        timestamp=timestamps[i], open=opens[i], high=highs[i],
                        low=lows[i], close=closes[i],
                        volume=volumes[i] if i < len(volumes) else 0,
                    ))
            elif resp.status_code == 429:
                time.sleep(2)
                current = chunk_end
                continue
        except Exception as e:
            log.warning("Dhan intraday chunk failed: %s", e)

        current = chunk_end
        time.sleep(0.3)

    return all_candles


def label_candles(candles: list[Candle], timeframe: str = "intraday") -> list[tuple[dict, int]]:
    """Generate labeled samples from candle series.

    Uses regime-adaptive forward windows:
    - Intraday (5-min): forward 5/10/20 bars, tight thresholds
    - Hourly: forward 3/6/12 bars, medium thresholds
    - Daily: forward 3/5/10 bars, wider thresholds
    """
    if timeframe == "daily":
        forward_windows = [3, 5, 10]
        win_thresholds = [1.2, 1.8, 2.5]
        loss_threshold = 1.0
    elif timeframe == "hourly":
        forward_windows = [3, 6, 12]
        win_thresholds = [0.6, 0.9, 1.3]
        loss_threshold = 0.5
    else:
        forward_windows = [5, 10, 20]
        win_thresholds = [0.5, 0.7, 0.9]
        loss_threshold = 0.4

    max_forward = max(forward_windows)
    samples = []

    for i in range(50, len(candles) - max_forward):
        window = candles[max(0, i - 49):i + 1]
        features = extract_features(window, lookback=50)
        if not features:
            continue
        entry = candles[i].close
        if entry <= 0:
            continue

        wins = 0
        losses = 0
        best_up = 0
        worst_down = 0

        for fw, wt in zip(forward_windows, win_thresholds):
            future = candles[i + 1:i + 1 + fw]
            if not future:
                continue
            max_up = max((c.high - entry) / entry * 100 for c in future)
            max_down = max((entry - c.low) / entry * 100 for c in future)
            best_up = max(best_up, max_up)
            worst_down = max(worst_down, max_down)
            if max_up >= wt and max_up > max_down * 1.2:
                wins += 1
            elif max_down >= loss_threshold:
                losses += 1

        if wins >= 2:
            samples.append((features, 1))
        elif losses >= 2:
            samples.append((features, 0))
        elif wins == 1 and losses == 0 and best_up > 0.3:
            samples.append((features, 1))
        elif losses == 1 and wins == 0 and worst_down > 0.3:
            samples.append((features, 0))

    return samples


def _append_batch(path: Path, samples: list[tuple[dict, int]]) -> int:
    """Append samples to JSONL file (one JSON object per line) to keep RAM low."""
    with open(path, "a") as f:
        for feat, label in samples:
            f.write(json.dumps({"features": feat, "label": label}) + "\n")
    return len(samples)


def collect_100k() -> list[tuple[dict, int]]:
    """Pull 100K+ real labeled records — streams to disk to avoid OOM on small VPS."""
    env = load_env()
    token = env.get("DHAN_ACCESS_TOKEN", os.environ.get("DHAN_ACCESS_TOKEN", ""))

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    jsonl_path = DATA_DIR / "dataset_100k.jsonl"
    if jsonl_path.exists():
        jsonl_path.unlink()

    seen: set[int] = set()
    total = 0
    wins = 0

    def _process_and_save(candles: list, timeframe: str, name: str) -> int:
        nonlocal total, wins
        if not candles:
            return 0
        samples = label_candles(candles, timeframe=timeframe)
        unique = []
        for feat, label in samples:
            key = hash(tuple(sorted((k, round(v, 4)) for k, v in feat.items() if isinstance(v, (int, float)))))
            if key not in seen:
                seen.add(key)
                unique.append((feat, label))
        if unique:
            _append_batch(jsonl_path, unique)
            total += len(unique)
            wins += sum(1 for _, l in unique if l == 1)
        del candles, samples, unique
        print(f"  {name}: saved {len(samples) if 'samples' in dir() else 0} → total {total}")
        return total

    # === Source 1: Dhan Historical Daily (5 years per index) ===
    if token:
        print("\n=== Dhan Historical Daily (5 years) ===")
        now = datetime.now(IST)
        from_date = (now - timedelta(days=5 * 365)).strftime("%Y-%m-%d")
        to_date = now.strftime("%Y-%m-%d")
        for name, (sec_id, exch, inst) in DHAN_INDEX_MAP.items():
            print(f"  {name}: fetching {from_date} to {to_date}...")
            candles = fetch_dhan_historical(sec_id, exch, inst, token, from_date, to_date)
            print(f"  {name}: {len(candles)} daily candles")
            samples = label_candles(candles, timeframe="daily")
            print(f"  {name}: {len(samples)} labeled samples")
            unique = []
            for feat, label in samples:
                key = hash(tuple(sorted((k, round(v, 4)) for k, v in feat.items() if isinstance(v, (int, float)))))
                if key not in seen:
                    seen.add(key)
                    unique.append((feat, label))
            if unique:
                _append_batch(jsonl_path, unique)
                total += len(unique)
                wins += sum(1 for _, l in unique if l == 1)
            print(f"  {name}: {len(unique)} unique → running total {total}")
            del candles, samples, unique
            time.sleep(0.5)

    # === Source 2: Dhan Intraday 5-min (6 months per index) ===
    if token:
        print("\n=== Dhan Intraday 5-min (6 months) ===")
        for name, (sec_id, exch, inst) in DHAN_INDEX_MAP.items():
            print(f"  {name}: fetching 6 months of 5-min candles...")
            candles = fetch_dhan_intraday_range(sec_id, exch, inst, token, months_back=6)
            print(f"  {name}: {len(candles)} intraday candles")
            samples = label_candles(candles, timeframe="intraday")
            print(f"  {name}: {len(samples)} labeled samples")
            unique = []
            for feat, label in samples:
                key = hash(tuple(sorted((k, round(v, 4)) for k, v in feat.items() if isinstance(v, (int, float)))))
                if key not in seen:
                    seen.add(key)
                    unique.append((feat, label))
            if unique:
                _append_batch(jsonl_path, unique)
                total += len(unique)
                wins += sum(1 for _, l in unique if l == 1)
            print(f"  {name}: {len(unique)} unique → running total {total}")
            del candles, samples, unique

    # === Source 3: Yahoo Finance hourly (2y, all 5 indices) ===
    print("\n=== Yahoo Finance Hourly (2 years) ===")
    for name, ticker in YAHOO_TICKERS.items():
        print(f"  {name} ({ticker}): fetching 2y hourly...")
        candles = fetch_yahoo_candles(ticker, period="2y", interval="1h")
        print(f"  {name}: {len(candles)} hourly candles")
        samples = label_candles(candles, timeframe="hourly")
        unique = []
        for feat, label in samples:
            key = hash(tuple(sorted((k, round(v, 4)) for k, v in feat.items() if isinstance(v, (int, float)))))
            if key not in seen:
                seen.add(key)
                unique.append((feat, label))
        if unique:
            _append_batch(jsonl_path, unique)
            total += len(unique)
            wins += sum(1 for _, l in unique if l == 1)
        print(f"  {name}: {len(unique)} unique → running total {total}")
        del candles, samples, unique
        time.sleep(0.5)

    # === Source 4: Yahoo Finance daily (max history, all 5 indices) ===
    print("\n=== Yahoo Finance Daily (max history) ===")
    for name, ticker in YAHOO_TICKERS.items():
        print(f"  {name} ({ticker}): fetching max daily...")
        candles = fetch_yahoo_candles(ticker, period="max", interval="1d")
        print(f"  {name}: {len(candles)} daily candles")
        samples = label_candles(candles, timeframe="daily")
        unique = []
        for feat, label in samples:
            key = hash(tuple(sorted((k, round(v, 4)) for k, v in feat.items() if isinstance(v, (int, float)))))
            if key not in seen:
                seen.add(key)
                unique.append((feat, label))
        if unique:
            _append_batch(jsonl_path, unique)
            total += len(unique)
            wins += sum(1 for _, l in unique if l == 1)
        print(f"  {name}: {len(unique)} unique → running total {total}")
        del candles, samples, unique
        time.sleep(0.5)

    # === Source 5: Yahoo Finance 5-min (60 days, all 5 indices) ===
    print("\n=== Yahoo Finance 5-min (60 days) ===")
    for name, ticker in YAHOO_TICKERS.items():
        print(f"  {name} ({ticker}): fetching 60d 5-min...")
        candles = fetch_yahoo_candles(ticker, period="60d", interval="5m")
        print(f"  {name}: {len(candles)} 5-min candles")
        samples = label_candles(candles, timeframe="intraday")
        unique = []
        for feat, label in samples:
            key = hash(tuple(sorted((k, round(v, 4)) for k, v in feat.items() if isinstance(v, (int, float)))))
            if key not in seen:
                seen.add(key)
                unique.append((feat, label))
        if unique:
            _append_batch(jsonl_path, unique)
            total += len(unique)
            wins += sum(1 for _, l in unique if l == 1)
        print(f"  {name}: {len(unique)} unique → running total {total}")
        del candles, samples, unique
        time.sleep(0.5)

    losses = total - wins
    size_mb = jsonl_path.stat().st_size / (1024 * 1024)
    print(f"\n=== Final: {total} unique samples ({wins}W / {losses}L), {size_mb:.1f} MB ===")
    print(f"Saved: {jsonl_path}")
    return []


def save_dataset(samples: list[tuple[dict, int]], filename: str = "dataset_100k.json") -> Path:
    path = DATA_DIR / filename
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    data = [{"features": f, "label": l} for f, l in samples]
    path.write_text(json.dumps(data))
    size_mb = path.stat().st_size / (1024 * 1024)
    print(f"Saved: {path} ({len(data)} samples, {size_mb:.1f} MB)")
    return path


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    samples = collect_100k()
    save_dataset(samples)

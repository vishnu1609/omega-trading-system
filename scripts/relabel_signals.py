"""Label skipped signals from up to 60 days of 5-minute index prices, then retrain.

Run with the bot stopped:  .venv/bin/python -m scripts.relabel_signals
"""
import json
import logging

import yfinance as yf

from core.signal_generator import YAHOO_SYMBOLS
from ml.engine import OmegaMLEngine
from ml.features import Candle


def index_candles(symbol: str) -> list[Candle]:
    df = yf.Ticker(YAHOO_SYMBOLS[symbol]).history(period="60d", interval="5m")
    return [Candle(ts.timestamp(), r.Open, r.High, r.Low, r.Close, float(r.Volume))
            for ts, r in df.iterrows()]


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    engine = OmegaMLEngine()
    engine.counterfactual.resolve({s: index_candles(s) for s in ("NIFTY", "BANKNIFTY", "SENSEX")})
    engine._full_retrain()
    print(json.dumps(engine.get_model_stats(), indent=2, default=str))

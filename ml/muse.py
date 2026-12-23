"""
Second opinion from Meta's Muse model. Advisory only.

Muse is asked after a trade is already open, on a background thread, and its
answer is only stored next to the signal. It cannot open, block, size or close
a trade. No account details, balances or quantities are sent.
"""
from __future__ import annotations

import json
import logging
import threading
from datetime import datetime
from zoneinfo import ZoneInfo

import requests

from ml.sqlite_buffer import MLBuffer

log = logging.getLogger(__name__)
IST = ZoneInfo("Asia/Kolkata")

URL = "https://api.meta.ai/v1/chat/completions"
FIELDS = ("symbol", "side", "score", "confidence", "adx", "rsi", "choppiness", "atr_pct",
          "vwap_position", "supertrend_dir", "volatility_regime", "india_vix")
PROMPT = (
    "You review simulated intraday trades in Indian index options. BUY_CE and BUY_PE buy an "
    "at-the-money call or put. SELL_..._SPREAD sells a credit spread. SELL_STRADDLE sells both. "
    "Trades last minutes to hours and close the same day. From the signal and the recent 5-minute "
    "index closes, say whether you would take the trade, how likely it is to profit after costs "
    "(0 to 1), and why, in one plain sentence. Most such trades have little edge, so be calibrated."
)
SCHEMA = {
    "type": "object",
    "properties": {
        "take_trade": {"type": "boolean"},
        "win_probability": {"type": "number"},
        "reason": {"type": "string"},
    },
    "required": ["take_trade", "win_probability", "reason"],
    "additionalProperties": False,
}


class MuseAdvisor:
    def __init__(self, buffer: MLBuffer, api_key: str, model: str = "muse-spark-1.3",
                 max_calls_per_day: int = 40):
        self.buffer = buffer
        self.model = model
        self.max_calls_per_day = max_calls_per_day
        self._api_key = api_key
        self._day, self._calls = "", 0
        self._last_error = ""

    def review(self, signal_id: int | None, payload: dict, closes: list[float]) -> threading.Thread | None:
        """Ask about an open trade without waiting for the answer."""
        today = datetime.now(IST).date().isoformat()
        if today != self._day:
            self._day, self._calls = today, 0
        if not self._api_key or not signal_id or self._calls >= self.max_calls_per_day:
            return None
        self._calls += 1
        question = {k: payload[k] for k in FIELDS if k in payload}
        question["time_ist"] = datetime.now(IST).strftime("%a %H:%M")
        question["recent_closes"] = [round(c, 2) for c in closes[-24:]]
        thread = threading.Thread(target=self._ask, args=(signal_id, question),
                                  name="muse", daemon=True)
        thread.start()
        return thread

    def _ask(self, signal_id: int, question: dict) -> None:
        try:
            resp = requests.post(
                URL, timeout=60, headers={"Authorization": f"Bearer {self._api_key}"},
                json={"model": self.model, "reasoning_effort": "low", "max_completion_tokens": 4000,
                      "messages": [{"role": "system", "content": PROMPT},
                                   {"role": "user", "content": json.dumps(question, default=str)}],
                      "response_format": {"type": "json_schema", "json_schema": {
                          "name": "trade_review", "strict": True, "schema": SCHEMA}}})
            if resp.status_code != 200:
                self._fail(f"Meta returned error {resp.status_code}")
                return
            answer = json.loads(resp.json()["choices"][0]["message"]["content"])
            take, p_win = answer["take_trade"], float(answer["win_probability"])
            if not isinstance(take, bool) or not 0 <= p_win <= 1:
                self._fail("Answer was not in the expected form")
                return
            reason = str(answer["reason"])[:300]
            self.buffer.log_muse(signal_id, take, p_win, reason)
            self._last_error = ""
            log.info("MUSE (advisory): %s p_win=%.2f — %s", "take" if take else "skip", p_win, reason)
        except requests.RequestException as e:
            self._fail(f"Could not reach Meta ({type(e).__name__})")
        except Exception as e:
            self._fail(f"Answer could not be read ({type(e).__name__})")

    def _fail(self, message: str) -> None:
        self._last_error = message
        log.warning("Muse review failed: %s", message)

    def status(self) -> dict:
        return {"connected": bool(self._api_key), "model": self.model, "last_error": self._last_error,
                "calls_today": self._calls if self._day == datetime.now(IST).date().isoformat() else 0,
                "max_calls": self.max_calls_per_day,
                "last": self.buffer.last_muse(), "shadow": self.buffer.shadow_stats("muse_approved")}

"""
Omega Strategy — Confluence-Based Signal Engine

Translates the Protocol Omega Pine Script into Python.
Entry requires 3+ independent factors agreeing.

ENTRY RULES:
  BUY CE  → SuperTrend bullish + close > TEMA + ADX > threshold
            + close > EMA200 + close > VWAP  (5-factor confluence)
  BUY PE  → SuperTrend bearish + close < TEMA + ADX > threshold
            + close < EMA200 + close < VWAP

SELL CE  → Same as BUY PE direction but in range mode (ADX < sell_threshold)
SELL PE  → Same as BUY CE direction but in range mode

EXIT RULES:
  LONG exit  → price crosses below trailing stop (Chandelier exit)
  SHORT exit → price crosses above trailing stop OR regime shifts to trending

ASSUMPTION THAT COULD LOSE MONEY:
  - The backtest uses underlying index price as a proxy for option premium
    movement. In reality, option premiums are affected by IV, theta, and gamma.
    A 100-point Nifty move does NOT always equal a 100-point CE premium change.
    This overestimates P&L for far OTM strikes and underestimates for ATM.
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import re as regex

from core.cost_engine import leg_charges
from core.broker_base import BrokerBase
from core.instrument_selector import InstrumentSelector
from core.option_chain import OptionChainResolver, OptionContract
from core.order_manager import OrderManager, Signal, OrderState
from core.position_manager import Position, PositionManager
from core.risk_engine import RiskEngine
from core.signal_generator import YAHOO_SYMBOLS
from core.trade_memory import TradeMemory
from core.database import OmegaDB
from core.greeks import compute_greeks, dte_from_expiry, should_exit_spread_by_greeks
from core.wallet import Wallet
try:
    from utils.imessage_alert import IMessageAlert
except ImportError:
    IMessageAlert = None
from utils.telegram_alert import TelegramAlert
try:
    from ml.engine import OmegaMLEngine
except ImportError:
    OmegaMLEngine = None

log = logging.getLogger(__name__)

IST = ZoneInfo("Asia/Kolkata")

DYNAMIC_SLTP_LEVELS = {
    "LOW": [
        {"level": 1, "sl_pct": 7.0, "tp_pct": 6.0},
        {"level": 2, "sl_pct": 6.0, "tp_pct": 13.0},
        {"level": 3, "sl_pct": 13.0, "tp_pct": 20.0},
        {"level": 4, "sl_pct": 20.0, "tp_pct": 35.0},
    ],
    "MEDIUM": [
        {"level": 1, "sl_pct": 8.0, "tp_pct": 8.0},
        {"level": 2, "sl_pct": 8.0, "tp_pct": 16.0},
        {"level": 3, "sl_pct": 16.0, "tp_pct": 25.0},
        {"level": 4, "sl_pct": 25.0, "tp_pct": 40.0},
    ],
    "HIGH": [
        {"level": 1, "sl_pct": 10.0, "tp_pct": 10.0},
        {"level": 2, "sl_pct": 10.0, "tp_pct": 20.0},
        {"level": 3, "sl_pct": 20.0, "tp_pct": 32.0},
        {"level": 4, "sl_pct": 32.0, "tp_pct": 50.0},
    ],
}

SHORT_DYNAMIC_SLTP_LEVELS = {
    "LOW": [
        {"level": 1, "sl_pct": 6.0, "tp_pct": 5.0},
        {"level": 2, "sl_pct": 5.0, "tp_pct": 10.0},
        {"level": 3, "sl_pct": 10.0, "tp_pct": 16.0},
        {"level": 4, "sl_pct": 16.0, "tp_pct": 25.0},
    ],
    "MEDIUM": [
        {"level": 1, "sl_pct": 7.0, "tp_pct": 6.0},
        {"level": 2, "sl_pct": 6.0, "tp_pct": 12.0},
        {"level": 3, "sl_pct": 12.0, "tp_pct": 20.0},
        {"level": 4, "sl_pct": 20.0, "tp_pct": 30.0},
    ],
    "HIGH": [
        {"level": 1, "sl_pct": 8.0, "tp_pct": 8.0},
        {"level": 2, "sl_pct": 8.0, "tp_pct": 15.0},
        {"level": 3, "sl_pct": 15.0, "tp_pct": 24.0},
        {"level": 4, "sl_pct": 24.0, "tp_pct": 35.0},
    ],
}

# Per-underlying spread config: strike width, OTM steps, min credit per share
# Research: wider wings = higher net credit, better R:R
SPREAD_CONFIG = {
    "NIFTY": {"sell_otm": 3, "hedge_otm": 5, "width_target": 100, "MIN_CREDIT": 12.0, "sell_delta": 0.20},
    "BANKNIFTY": {"sell_otm": 3, "hedge_otm": 6, "width_target": 200, "MIN_CREDIT": 20.0, "sell_delta": 0.18},
    "SENSEX": {"sell_otm": 4, "hedge_otm": 8, "width_target": 200, "MIN_CREDIT": 12.0, "sell_delta": 0.20},
    "FINNIFTY": {"sell_otm": 4, "hedge_otm": 8, "width_target": 200, "MIN_CREDIT": 12.0, "sell_delta": 0.20},
}

# Spread SLTP: SL/TP as % of net credit received. Ratcheting: SL moves to old TP on level-up.
SPREAD_SLTP_LEVELS = {
    "LOW": [
        {"level": 1, "sl_pct": 50.0, "tp_pct": 40.0},
        {"level": 2, "sl_pct": 40.0, "tp_pct": 60.0},
        {"level": 3, "sl_pct": 60.0, "tp_pct": 80.0},
    ],
    "MEDIUM": [
        {"level": 1, "sl_pct": 55.0, "tp_pct": 45.0},
        {"level": 2, "sl_pct": 45.0, "tp_pct": 65.0},
        {"level": 3, "sl_pct": 65.0, "tp_pct": 85.0},
    ],
    "HIGH": [
        {"level": 1, "sl_pct": 60.0, "tp_pct": 50.0},
        {"level": 2, "sl_pct": 50.0, "tp_pct": 70.0},
        {"level": 3, "sl_pct": 70.0, "tp_pct": 90.0},
    ],
}

# Stopped straddle config — research: +₹28,863 with 50% stop vs -₹32,933 iron condor
STRADDLE_CONFIG = {
    "vix_min": 13.0,     # below 13 premium too thin
    "vix_max": 18.0,     # above 18 gamma risk too high
    "sl_pct": 50.0,      # 50% stop on each leg (best risk-adjusted per TradesViz)
    "tp_pct": 65.0,      # take profit when combined premium decays 65%
    "max_concurrent": 2,  # max straddles open at once
    "min_premium": 80.0,  # min ATM premium to bother (₹ per unit)
    "entry_window_start": 570,   # 09:30 IST (minutes from midnight)
    "entry_window_end": 630,     # 10:30 IST
}

EQUITY_DYNAMIC_SLTP_LEVELS = {
    "LOW": [
        {"level": 1, "sl_pct": 2.0, "tp_pct": 3.0},
        {"level": 2, "sl_pct": 3.0, "tp_pct": 5.5},
        {"level": 3, "sl_pct": 5.5, "tp_pct": 8.0},
        {"level": 4, "sl_pct": 8.0, "tp_pct": 12.0},
    ],
    "MEDIUM": [
        {"level": 1, "sl_pct": 2.5, "tp_pct": 4.0},
        {"level": 2, "sl_pct": 4.0, "tp_pct": 7.0},
        {"level": 3, "sl_pct": 7.0, "tp_pct": 10.0},
        {"level": 4, "sl_pct": 10.0, "tp_pct": 15.0},
    ],
    "HIGH": [
        {"level": 1, "sl_pct": 3.0, "tp_pct": 5.0},
        {"level": 2, "sl_pct": 5.0, "tp_pct": 9.0},
        {"level": 3, "sl_pct": 9.0, "tp_pct": 13.0},
        {"level": 4, "sl_pct": 13.0, "tp_pct": 18.0},
    ],
}

EQUITY_SHORT_DYNAMIC_SLTP_LEVELS = {
    "LOW": [
        {"level": 1, "sl_pct": 2.0, "tp_pct": 2.5},
        {"level": 2, "sl_pct": 2.5, "tp_pct": 5.0},
        {"level": 3, "sl_pct": 5.0, "tp_pct": 7.5},
        {"level": 4, "sl_pct": 7.5, "tp_pct": 10.0},
    ],
    "MEDIUM": [
        {"level": 1, "sl_pct": 2.5, "tp_pct": 3.5},
        {"level": 2, "sl_pct": 3.5, "tp_pct": 6.0},
        {"level": 3, "sl_pct": 6.0, "tp_pct": 9.0},
        {"level": 4, "sl_pct": 9.0, "tp_pct": 13.0},
    ],
    "HIGH": [
        {"level": 1, "sl_pct": 3.0, "tp_pct": 4.5},
        {"level": 2, "sl_pct": 4.5, "tp_pct": 8.0},
        {"level": 3, "sl_pct": 8.0, "tp_pct": 12.0},
        {"level": 4, "sl_pct": 12.0, "tp_pct": 16.0},
    ],
}

STOCK_OPTION_DYNAMIC_SLTP_LEVELS = {
    "LOW": [
        {"level": 1, "sl_pct": 7.0, "tp_pct": 6.0},
        {"level": 2, "sl_pct": 6.0, "tp_pct": 13.0},
        {"level": 3, "sl_pct": 13.0, "tp_pct": 20.0},
        {"level": 4, "sl_pct": 20.0, "tp_pct": 35.0},
    ],
    "MEDIUM": [
        {"level": 1, "sl_pct": 8.0, "tp_pct": 8.0},
        {"level": 2, "sl_pct": 8.0, "tp_pct": 16.0},
        {"level": 3, "sl_pct": 16.0, "tp_pct": 25.0},
        {"level": 4, "sl_pct": 25.0, "tp_pct": 40.0},
    ],
    "HIGH": [
        {"level": 1, "sl_pct": 10.0, "tp_pct": 10.0},
        {"level": 2, "sl_pct": 10.0, "tp_pct": 20.0},
        {"level": 3, "sl_pct": 20.0, "tp_pct": 32.0},
        {"level": 4, "sl_pct": 32.0, "tp_pct": 50.0},
    ],
}

SL_GRACE_SECONDS = 480
STOP_CHECK_SEC, STOP_RETRY_SEC = 5, 60
SAFETY_STOP_PCT = 50.0      # the exchange's stop while ours is delayed: only for a dead bot or a crash
MIN_OPTION_ATR_PCT = 5.0
MIN_EQUITY_ATR_PCT = 1.5
BREAKEVEN_PROFIT_PCT = 5.0  # aligned with 0.5R deadband — chandelier handles the rest
EQUITY_BREAKEVEN_PROFIT_PCT = 3.0
MAX_RISK_PER_TRADE = 1500.0
ATR_SL_MULTIPLIER = 1.5
ATR_SL_FLOOR = {"NIFTY": 15.0, "BANKNIFTY": 35.0, "SENSEX": 20.0, "FINNIFTY": 15.0, "BANKEX": 15.0}


class OmegaStrategy:
    """Processes webhook signals and routes through risk → order → broker."""

    def __init__(
        self,
        broker: BrokerBase,
        order_manager: OrderManager,
        position_manager: PositionManager,
        risk_engine: RiskEngine,
        instrument_selector: InstrumentSelector,
        telegram: IMessageAlert | TelegramAlert,
        instruments_config: dict,
        default_qty_lots: int = 1,
        mode: str = "paper",
        guardrails=None,
        trade_memory: TradeMemory | None = None,
        wallet: Wallet | None = None,
    ):
        self.broker = broker
        self.om = order_manager
        self.pm = position_manager
        self.re = risk_engine
        self.ins_sel = instrument_selector
        self.tg = telegram
        self.instruments = instruments_config
        self.default_qty_lots = default_qty_lots
        self.mode = mode
        self.guardrails = guardrails
        self.memory = trade_memory
        self.wallet = wallet
        self.option_chain: OptionChainResolver | None = None
        self.live_feed = None
        self.ml_engine: OmegaMLEngine | None = None
        if OmegaMLEngine:
            try:
                self.ml_engine = OmegaMLEngine(min_confidence=0.60, auto_train=True)
                log.info("ML Engine loaded: %s", self.ml_engine.get_model_stats())
            except Exception as e:
                log.warning("ML Engine init failed (trading continues without ML): %s", e)
                self.ml_engine = None
        self._signal_context: dict[str, dict] = {}
        self._underlying_cache: dict[str, tuple[float, float]] = {}
        self._consecutive_losses: int = 0
        self._exit_lock = threading.RLock()
        self._stop_check: dict[str, float] = {}
        self._stop_retry: dict[str, float] = {}
        self._stop_told: dict[str, float] = {}
        self._consecutive_wins: int = 0
        self._last_loss_time: float = 0.0
        self._symbol_loss_cooldown: dict[str, float] = {}  # underlying → timestamp of last loss
        self._recent_signal_dirs: dict[str, tuple[str, float]] = {}  # symbol → (direction, timestamp)
        self._day_context: dict = {}
        self._load_day_context()

    def _get_level_table(self, asset: str, direction: str, is_spread: bool = False) -> dict:
        """Pick the right SL/TP level table based on asset class and direction."""
        if is_spread:
            return SPREAD_SLTP_LEVELS
        if asset == "equity":
            return EQUITY_SHORT_DYNAMIC_SLTP_LEVELS if direction == "SHORT" else EQUITY_DYNAMIC_SLTP_LEVELS
        elif asset == "stock_options":
            return SHORT_DYNAMIC_SLTP_LEVELS if direction == "SHORT" else STOCK_OPTION_DYNAMIC_SLTP_LEVELS
        else:
            return SHORT_DYNAMIC_SLTP_LEVELS if direction == "SHORT" else DYNAMIC_SLTP_LEVELS

    def _load_day_context(self) -> None:
        try:
            from core.scout import load_day_context
            ctx = load_day_context()
            if ctx:
                self._day_context = ctx
                bias = ctx.get("bias", {}).get("bias", "NEUTRAL")
                vix = ctx.get("vix", {}).get("vix", 0)
                log.info("DAY CONTEXT loaded: bias=%s VIX=%.1f recs=%s",
                         bias, vix, ctx.get("recommendations", []))
            else:
                log.info("No day context found — scout hasn't run yet")
        except Exception as e:
            log.warning("Day context load failed: %s", e)

    def _record_signal_audit(self, payload: dict, status: str, reason: str = "", trade_symbol: str = "") -> None:
        payload["execution_status"] = status
        payload["status_reason"] = reason
        if trade_symbol:
            payload["resolved_symbol"] = trade_symbol
        try:
            db = OmegaDB.get()
            details = {
                "status": status,
                "reason": reason,
                "resolved_symbol": trade_symbol,
                "adx": payload.get("adx", 0),
                "rsi": payload.get("rsi", 50),
                "vwap_position": payload.get("vwap_position", ""),
                "supertrend_dir": payload.get("supertrend_dir", ""),
                "volatility_regime": payload.get("volatility_regime", "NORMAL"),
                "score_details": payload.get("score_details", {}),
                "chain_filters": payload.get("chain_filters", {}),
            }
            db.record_signal(
                symbol=payload.get("symbol", ""),
                side=payload.get("side", ""),
                strategy=payload.get("strategy", "omega_complete"),
                score=float(payload.get("score", 0)),
                confidence=payload.get("confidence", "LOW"),
                asset=payload.get("asset", "options"),
                details=details,
            )
        except Exception:
            pass
        if self.ml_engine:
            try:
                inst = self._resolve_instrument(payload.get("symbol", "")) or payload.get("symbol", "")
                payload["ml_signal_id"] = self.ml_engine.record_signal(
                    payload, status, self._ml_candles(inst))
            except Exception as e:
                log.warning("ML signal record failed: %s", e)

    def _ml_candles(self, inst_name: str) -> list:
        from ml.features import to_ml_candles
        store = getattr(getattr(self, "sig_gen", None), "_candle_store", {})
        return to_ml_candles(store.get(inst_name))

    def _record_executed(self, payload: dict, trade_symbol: str, positions: list[Position]) -> None:
        """Log the signal behind a new trade so its result can be learned from."""
        self._record_signal_audit(payload, "EXECUTED", trade_symbol=trade_symbol)
        for pos in positions:
            pos.ml_signal_id = payload.get("ml_signal_id") or 0
            if self.experience:
                self.experience.opened(pos, payload)
        muse = getattr(self, "muse", None)
        if muse:  # the trade is already open; Muse only leaves an opinion on it
            try:
                inst = self._resolve_instrument(payload["symbol"]) or payload["symbol"]
                muse.review(payload.get("ml_signal_id"), payload, [c.close for c in self._ml_candles(inst)])
            except Exception as e:
                log.warning("Muse review not started: %s", e)

    @staticmethod
    def _entry_context(payload: dict) -> dict:
        return {
            "signal_score": payload.get("score", 0),
            "signal_confidence": payload.get("confidence", "LOW"),
            "adx_value": payload.get("adx", 0),
            "vwap_position": payload.get("vwap_position", "UNKNOWN"),
            "supertrend_dir": payload.get("supertrend_dir", "UNKNOWN"),
            "volume_ratio": payload.get("volume_ratio", 1.0),
            "atr_value": payload.get("atr", 0),
            "rsi_value": payload.get("rsi", 50),
            "bb_squeeze": payload.get("bb_squeeze", False),
            "ema_aligned": payload.get("ema_aligned", False),
            "orb_breakout": payload.get("orb_breakout", False),
            "confluence_count": payload.get("bull_factors", 0) or payload.get("bear_factors", 0),
            "choppiness": payload.get("choppiness", 50),
            "volatility_regime": payload.get("volatility_regime", "NORMAL"),
            "ensemble_regime": payload.get("ensemble_regime", ""),
            "ensemble_confidence": payload.get("ensemble_confidence", 0),
            "regime_aligned": 1 if payload.get("regime_aligned", True) else 0,
        }

    def _note_memory(self, payload: dict, strategy: str) -> None:
        """Note what the learned rules would do. Never blocks: they rest on very few trades."""
        if not self.memory:
            return
        now = datetime.now(IST)
        ctx = {"symbol": payload["symbol"], "side": payload["side"], "strategy": strategy,
               "entry_hour": now.hour, "entry_day": now.weekday(),
               "adx_value": payload.get("adx", 0),
               "signal_confidence": payload.get("confidence", ""),
               "supertrend_dir": payload.get("supertrend_dir", ""),
               "vwap_position": payload.get("vwap_position", ""),
               "volatility_regime": payload.get("volatility_regime", "NORMAL")}
        blocked, reason = self.memory.should_block(**ctx)
        if blocked:
            log.info("MEMORY NOTE (not blocking): %s", reason)
        adj, reasons = self.memory.get_score_adjustment(**ctx)
        if reasons:
            log.info("MEMORY NOTE (not applied): %+.1f score — %s",
                     max(-15.0, min(15.0, adj)), "; ".join(reasons))

    def _note_chain_filters(self, payload: dict, inst_name: str | None, side: str) -> None:
        """Note what the put/call and max-pain filters would block. Never blocks."""
        if not (self.guardrails and self.option_chain and inst_name):
            return
        try:
            expiry = self.option_chain.get_nearest_expiry(inst_name)
            if not expiry:
                return
            pcr = self.option_chain.compute_pcr(inst_name, expiry)
            max_pain = self.option_chain.compute_max_pain(inst_name, expiry)
            vix = payload.get("india_vix", 0) or (self._day_context or {}).get("vix", {}).get("vix", 0)
            checks = {
                "PCR": self.guardrails.check_pcr_filter(pcr, "LONG", f"{inst_name} {side}"),
                "MAX_PAIN": self.guardrails.check_max_pain_filter(
                    inst_name, payload.get("close", 0), max_pain, india_vix=vix, expiry=expiry),
            }
            would_block = [name for name, check in checks.items() if not check]
            payload["chain_filters"] = {"pcr": pcr, "max_pain": max_pain, "would_block": would_block}
            if would_block:
                log.info("FILTER NOTE (not blocking): %s %s would be blocked by %s",
                         side, inst_name, ", ".join(would_block))
        except Exception as e:
            log.warning("Put/call and max-pain note failed: %s", e)

    def _get_underlying_ltp(self, symbol: str) -> float:
        """Extract underlying name from option symbol and fetch its price."""
        underlying = regex.sub(r'\d*(CE|PE)$', '', symbol).upper()
        if not underlying:
            return 0.0
        now = time.time()
        cached = self._underlying_cache.get(underlying)
        if cached and now - cached[1] < 15:
            return cached[0]
        yahoo_sym = YAHOO_SYMBOLS.get(underlying)
        if not yahoo_sym:
            return 0.0
        try:
            import yfinance as yf
            df = yf.download(yahoo_sym, period='1d', interval='5m', progress=False)
            if not df.empty:
                price = float(df['Close'].iloc[-1].iloc[0]) if hasattr(df['Close'].iloc[-1], 'iloc') else float(df['Close'].iloc[-1])
                self._underlying_cache[underlying] = (price, now)
                return price
        except Exception:
            pass
        return 0.0

    def process_signal(self, payload: dict) -> None:
        """Main entry point — receives a parsed webhook payload."""
        symbol = payload["symbol"]
        side = payload["side"]
        strategy = payload.get("strategy", "omega_complete")
        strike = payload.get("strike", 0)
        sl = payload.get("sl", 0)
        asset = payload.get("asset", "options")

        confidence = payload.get("confidence", "LOW")
        score = payload.get("score", 0)
        log.info("Signal received: %s %s strike=%s sl=%s asset=%s conf=%s score=%.0f",
                 side, symbol, strike, sl, asset, confidence, score)

        self.tg.signal_detected(
            symbol=symbol, side=side, score=score,
            adx=payload.get("adx", 0), strike=strike,
            premium=payload.get("entry_price", 0),
            confidence=confidence,
            regime=payload.get("vol_regime", ""),
            rsi=payload.get("rsi", 0),
            supertrend=payload.get("supertrend_direction", ""),
            vwap=payload.get("vwap_position", ""),
            choppiness=payload.get("choppiness", 0),
            atr=payload.get("atr", 0),
            close=payload.get("close", 0),
            oi=payload.get("oi", 0),
            iv=payload.get("iv", 0),
        )

        if self.breakout:
            self.breakout.note(payload)

        underlying_close = payload.get("close", 0)

        if side == "EXIT":
            self._handle_exit(symbol, strategy)
            return

        if side in ("SELL_CE_SPREAD", "SELL_PE_SPREAD"):
            if not self.allow_new_spreads:
                log.info("SPREADS PAUSED: %s %s not traded", side, symbol)
                self._record_signal_audit(payload, "BLOCKED_SPREADS_PAUSED", "new spreads are paused in settings")
                return
            self._handle_spread_entry(payload)
            return

        if side == "SELL_STRADDLE":
            self._handle_straddle_entry(payload)
            return

        # --- SELL/SHORT block: only allow BUY_CE and BUY_PE for now ---
        if side.startswith("SELL") and side not in ("SELL_CE_SPREAD", "SELL_PE_SPREAD"):
            log.info("SELL BLOCKED: naked %s %s — only BUY orders allowed (building sell strategy)", side, symbol)
            self._record_signal_audit(payload, "BLOCKED_SELL_DISABLED", "Naked sell disabled")
            return

        now_ist = datetime.now(IST)
        hour, minute = now_ist.hour, now_ist.minute
        time_minutes = hour * 60 + minute
        is_sell_entry = side.startswith("SELL")
        is_buy_option = side in ("BUY_CE", "BUY_PE")

        warmup_cutoff = 9 * 60 + 20 if self.mode == "paper" else 10 * 60
        if time_minutes < warmup_cutoff:
            log.info("WARMUP FILTER: blocking %s %s before %s IST (%02d:%02d)",
                     side, symbol, "09:30" if self.mode == "paper" else "10:00", hour, minute)
            self._record_signal_audit(payload, "BLOCKED_WARMUP", f"Before {'09:30' if self.mode == 'paper' else '10:00'} IST")
            return

        if is_sell_entry and time_minutes < 11 * 60 + 30:
            log.info("THETA FILTER: blocking SELL entry before 11:30 IST "
                     "(theta decay too slow at %02d:%02d)", hour, minute)
            return
        if is_sell_entry and time_minutes >= 12 * 60 + 30:
            score = payload.get("score", 0) + 5
            payload["score"] = score
            log.info("THETA BOOST: +5 score for SELL entry after 12:30 IST (accelerated decay)")
        late_cutoff = 14 * 60 + 30 if self.mode == "paper" else 14 * 60
        if is_buy_option and time_minutes >= late_cutoff:
            cutoff_str = "14:30" if self.mode == "paper" else "14:00"
            log.info("LATE ENTRY BLOCK: blocking %s %s after %s IST — theta crush zone", side, symbol, cutoff_str)
            self._record_signal_audit(payload, "BLOCKED_LATE_ENTRY", f"After {cutoff_str} IST")
            return

        # --- CHOPPY REGIME PENALTY: penalize directional buys in choppy markets ---
        vol_regime_early = payload.get("volatility_regime", "NORMAL")
        if is_buy_option and vol_regime_early == "CHOPPY":
            score = payload.get("score", 0) - 8
            payload["score"] = score
            log.info("CHOPPY REGIME PENALTY: %s %s — regime=%s, score -8 (now %.0f)",
                     side, symbol, vol_regime_early, score)

        # --- DAY BIAS GATE: penalize contra-bias trades ---
        if is_buy_option and self._day_context:
            day_bias = self._day_context.get("bias", {}).get("bias", "NEUTRAL")
            if day_bias == "BEARISH" and side == "BUY_CE":
                score = payload.get("score", 0) - 5
                payload["score"] = score
                log.info("BIAS PENALTY: BUY_CE in BEARISH day — score -5 (now %.0f)", score)
            elif day_bias == "BULLISH" and side == "BUY_PE":
                score = payload.get("score", 0) - 5
                payload["score"] = score
                log.info("BIAS PENALTY: BUY_PE in BULLISH day — score -5 (now %.0f)", score)
            elif day_bias == day_bias and side in ("BUY_CE", "BUY_PE"):
                is_pro_bias = (day_bias == "BULLISH" and side == "BUY_CE") or (day_bias == "BEARISH" and side == "BUY_PE")
                if is_pro_bias:
                    score = payload.get("score", 0) + 3
                    payload["score"] = score
                    log.info("BIAS BONUS: %s aligned with %s day — score +3 (now %.0f)", side, day_bias, score)

        # --- PER-UNDERLYING COOLDOWN: 30-min block after a loss on same underlying ---
        if is_buy_option:
            underlying = self._resolve_instrument(symbol) or symbol
            last_loss = self._symbol_loss_cooldown.get(underlying, 0)
            cooldown_secs = 1800  # 30 minutes
            elapsed = time.time() - last_loss
            if last_loss > 0 and elapsed < cooldown_secs:
                remaining = int((cooldown_secs - elapsed) / 60)
                log.info("SYMBOL COOLDOWN: %s blocked — %s lost %d min ago, %d min remaining",
                         symbol, underlying, int(elapsed / 60), remaining)
                self._record_signal_audit(payload, "BLOCKED_SYMBOL_COOLDOWN",
                                          f"{underlying} loss cooldown, {remaining}min left")
                return

        # --- MIDDAY PENALTY: 11:00-13:45 is coin-flip zone (51.8% persistence) ---
        if is_buy_option and 11 * 60 <= time_minutes < 13 * 60 + 45:
            midday_min = 50 if self.mode == "paper" else 70
            score = payload.get("score", 0)
            if score < midday_min:
                log.info("MIDDAY_BLOCK: %s %s blocked at %02d:%02d — score=%.0f < %d "
                         "(51.8%% persistence zone)", side, symbol, hour, minute, score, midday_min)
                self._record_signal_audit(payload, "BLOCKED_MIDDAY_LULL",
                                          f"Score {score:.0f} < {midday_min} in 11:00-13:45 zone")
                return

        # --- 0-DTE LATE BLOCK: no new 0-DTE long entries after 13:30 ---
        # Research: no buying 0DTE after 1:30 PM — gamma risk + theta crush
        if is_buy_option and time_minutes >= 13 * 60 + 30:
            try:
                inst_name = self._resolve_instrument(symbol) or symbol
                inst_cfg = self.instruments.get(inst_name, {})
                strike_step = inst_cfg.get("strike_step", 50)
                if self.option_chain:
                    expiry = self.option_chain.get_nearest_expiry(inst_name)
                    if expiry == datetime.now(IST).strftime("%Y-%m-%d"):
                        log.info("0DTE_LATE_BLOCK: %s %s blocked — 0-DTE entry after 13:30 IST "
                                 "(theta crush + gamma risk)", side, symbol)
                        self._record_signal_audit(payload, "BLOCKED_0DTE_LATE",
                                                  "0-DTE entry after 13:30 IST")
                        return
            except Exception:
                pass

        # --- TIME-OF-DAY SCORING (U-shaped intraday persistence) ---
        # Morning 09:20-10:45: 60% persistence → bonus
        # Transition 10:45-11:00: slightly harder
        # Midday 11:00-13:45: handled by hard block above, survivors get no penalty
        # Afternoon build 13:45-14:00: pre-breakout watch
        # Late session 14:00-15:10: 59% persistence → bonus
        tod_mod = 0
        if is_buy_option:
            if time_minutes <= 10 * 60 + 45:
                tod_mod = 3  # morning momentum window (A+ grade)
            elif time_minutes < 11 * 60:
                tod_mod = -2  # transition
            elif time_minutes < 13 * 60 + 45:
                tod_mod = 0  # midday survivors already passed score >= 70
            elif time_minutes < 14 * 60:
                tod_mod = -1  # afternoon build
            else:
                tod_mod = 3  # late session (A+ grade, 59% persistence)
            if tod_mod != 0:
                score = payload.get("score", 0) + tod_mod
                payload["score"] = score
                log.info("TOD MODIFIER: %+d score at %02d:%02d (%s, score=%.0f)",
                         tod_mod, hour, minute,
                         "morning" if tod_mod > 0 and time_minutes < 11*60 else
                         "late_session" if tod_mod > 0 else "transition",
                         score)

        weekday = now_ist.weekday()
        if weekday == 0:
            score = payload.get("score", 0) + 3
            payload["score"] = score
            log.info("MONDAY EDGE: +3 score (Monday reversal tendency, score=%.0f)", score)

        if self.guardrails and hasattr(self.guardrails, "check_chop_window"):
            chop_check = self.guardrails.check_chop_window(symbol, score=score, now=now_ist)
            if not chop_check:
                log.info("CHOP LOCKOUT: %s", chop_check.reason)
                self._record_signal_audit(payload, "BLOCKED_CHOP", chop_check.reason)
                return

        # Put/call ratio and max pain: record-only until there is proof they help
        inst_name = self._resolve_instrument(symbol)
        self._note_chain_filters(payload, inst_name, side)

        # --- Multi-timeframe RSI filter ---
        rsi_5m = payload.get("rsi", 50)
        rsi_15m = payload.get("rsi_15m", rsi_5m)
        if side.startswith("BUY_C") and (rsi_5m < 30 or rsi_15m < 25):
            log.info("RSI FILTER: BUY CE blocked — RSI5m=%.0f RSI15m=%.0f (need >=30/25)", rsi_5m, rsi_15m)
            self._record_signal_audit(payload, "BLOCKED_RSI", f"BUY CE RSI5={rsi_5m:.0f} RSI15={rsi_15m:.0f}")
            return
        if side.startswith("BUY_P") and (rsi_5m > 70 or rsi_15m > 75):
            log.info("RSI FILTER: BUY PE blocked — RSI5m=%.0f RSI15m=%.0f (need <=70/75)", rsi_5m, rsi_15m)
            self._record_signal_audit(payload, "BLOCKED_RSI", f"BUY PE RSI5={rsi_5m:.0f} RSI15={rsi_15m:.0f}")
            return

        if "PE" in side:
            score = payload.get("score", 0) + 3
            payload["score"] = score
            log.info("PE BOOST: +3 score (PE historically +₹5,972 vs CE -₹3,985, score=%.0f)", score)
        if "CE" in side:
            score = payload.get("score", 0) - 1
            payload["score"] = score
            log.info("CE PENALTY: -1 score (CE historically weaker, score=%.0f)", score)

        self._note_memory(payload, "omega_complete")

        min_score = 38 if self.mode == "paper" else 55
        vol_regime = payload.get("volatility_regime", "NORMAL")

        if confidence == "LOW" and score < 45:
            log.info("LOW CONFIDENCE BLOCKED: %s %s score=%.0f < 45 — LOW needs higher score",
                     side, symbol, score)
            self._record_signal_audit(payload, "BLOCKED_LOW_CONFIDENCE", f"LOW conf score={score:.0f}")
            return

        if self._consecutive_losses >= 4:
            elapsed = time.time() - self._last_loss_time
            if elapsed < 1800:
                remaining = int((1800 - elapsed) / 60)
                log.info("HARD COOLDOWN: %d consecutive losses — %d min pause remaining, blocking %s %s",
                         self._consecutive_losses, remaining, side, symbol)
                self._record_signal_audit(payload, "BLOCKED_HARD_COOLDOWN", f"{self._consecutive_losses} losses, {remaining}min left")
                return
            min_score = max(min_score, 65)
        elif self._consecutive_losses >= 2:
            elapsed = time.time() - self._last_loss_time
            if elapsed < 600:
                remaining = int((600 - elapsed) / 60)
                log.info("LOSS COOLDOWN: %d consecutive losses — %d min cooldown remaining, blocking %s %s",
                         self._consecutive_losses, remaining, side, symbol)
                self._record_signal_audit(payload, "BLOCKED_LOSS_COOLDOWN", f"{self._consecutive_losses} losses, {remaining}min left")
                return
            min_score = max(min_score, 60)
        if "BANKNIFTY" in symbol and self.mode != "paper":
            min_score += 2
            log.info("BANKNIFTY GATE: +2 min_score (min_score=%d)", min_score)
        if "SENSEX" in symbol.upper():
            sensex_min = 55 if self.mode == "paper" else 60
            min_score = max(min_score, sensex_min)
            log.info("SENSEX GATE: min_score raised to %d (wider spreads, lower liquidity)", min_score)
        if score < min_score:
            log.info("Signal rejected: %s %s — confidence=%s score=%.0f (need score>=%.0f, mode=%s)",
                     side, symbol, confidence, score, min_score, self.mode)
            self._record_signal_audit(payload, "BLOCKED_SCORE", f"score {score:.0f} < {min_score:.0f}")
            return

        inst_name = self._resolve_instrument(symbol)
        if not inst_name:
            log.warning("Unknown instrument for symbol %s", symbol)
            return

        # --- CROSS-INDEX DIVERGENCE VETO ---
        # Track recent signal directions; block if this index opposes another within 5 min
        sig_dir = "CE" if "CE" in side else "PE"
        self._recent_signal_dirs[inst_name] = (sig_dir, time.time())
        if is_buy_option and score < 55:
            cross_indices = {"NIFTY", "BANKNIFTY", "SENSEX"} - {inst_name}
            for other in cross_indices:
                other_dir, other_ts = self._recent_signal_dirs.get(other, ("", 0))
                if other_dir and (time.time() - other_ts) < 300:  # within 5 min
                    if other_dir != sig_dir:
                        log.warning("DIVERGENCE VETO: %s %s opposes recent %s %s signal — indices diverging",
                                    inst_name, sig_dir, other, other_dir)
                        self._record_signal_audit(payload, "BLOCKED_DIVERGENCE",
                                                  f"{inst_name} {sig_dir} vs {other} {other_dir}")
                        return

        inst_cfg = self.instruments.get(inst_name, {})
        lot_size = self._entry_lot_size(inst_name)
        conf_lots = {"HIGH": 2, "MEDIUM": 1, "LOW": 0}.get(confidence, 1) if self.mode == "paper" else self.default_qty_lots
        if conf_lots == 0:
            log.info("LOW CONFIDENCE SKIP: %s %s — not trading LOW confidence signals", side, symbol)
            self._record_signal_audit(payload, "BLOCKED_LOW_CONF_SIZING", "LOW confidence = 0 lots")
            return
        quantity = lot_size * conf_lots
        # Anti-martingale: scale UP after consecutive wins (house money effect)
        if self._consecutive_wins >= 3 and self.mode == "paper":
            extra_lots = min(self._consecutive_wins - 2, 2)
            quantity += lot_size * extra_lots
            log.info("ANTI-MARTINGALE: %d consecutive wins — +%d lots (qty=%d)",
                     self._consecutive_wins, extra_lots, quantity)
        if self.ml_engine:
            kelly_f = self.ml_engine.kelly_fraction()
            capital = self.guardrails.capital if self.guardrails else 100000
            kelly_risk = capital * kelly_f
            est_premium_per_lot = 200 * lot_size
            kelly_lots = max(1, int(kelly_risk / est_premium_per_lot))
            if kelly_lots < conf_lots:
                log.info("KELLY CAP: %d→%d lots (kelly_f=%.3f, risk=₹%.0f)", conf_lots, kelly_lots, kelly_f, kelly_risk)
                quantity = lot_size * kelly_lots

        # ── 3-FACTOR DYNAMIC SIZING (research: drawdown + rolling WR + streak) ──
        peak_eq = self.guardrails.capital if self.guardrails else 100000
        cur_eq = self.wallet.balance if self.wallet else peak_eq
        rolling_wr = 0.50
        rolling_n = 0
        if self.memory:
            exp = self.memory.get_expectancy(strategy="omega_complete")
            rolling_wr = exp.get("win_rate", 0.50)
            rolling_n = exp.get("sample", 0)
        dyn_mult = self.re.dynamic_position_multiplier(
            current_equity=cur_eq,
            peak_equity=peak_eq,
            rolling_win_rate=rolling_wr,
            rolling_sample=rolling_n,
            consecutive_losses=self._consecutive_losses,
        )
        if dyn_mult <= 0.0:
            log.warning("DYN_SIZE HALT: multiplier=0 — skipping %s %s", side, symbol)
            self._record_signal_audit(payload, "BLOCKED_DYN_SIZE", f"mult=0 dd/wr/streak")
            return
        if dyn_mult < 1.0:
            old_qty = quantity
            quantity = max(lot_size, int(quantity * dyn_mult) // lot_size * lot_size)
            log.info("DYN_SIZE: %.2f × %d → %d", dyn_mult, old_qty, quantity)

        # ── VIX POSITION SCALING (research: full/<13, 75%/13-17, 50%/17-22, 25%/>22) ──
        india_vix_now = payload.get("india_vix", 0)
        if not india_vix_now and self._day_context:
            india_vix_now = self._day_context.get("vix", {}).get("vix", 0)
        vix_mult = self.re.vix_position_multiplier(india_vix_now)
        if vix_mult < 1.0 and india_vix_now > 0:
            old_qty = quantity
            quantity = max(lot_size, int(quantity * vix_mult) // lot_size * lot_size)
            if quantity != old_qty:
                log.info("VIX_SIZE: VIX=%.1f → %.0f%% (%d→%d)", india_vix_now, vix_mult * 100, old_qty, quantity)

        if time_minutes < 10 * 60 + 30:
            quantity = lot_size
            log.info("EARLY SESSION SIZING: before 10:30 — capped to 1 lot (%d)", quantity)

        direction = "LONG" if side.startswith("BUY") else "SHORT"

        option_type = "CE" if side.endswith("CE") else "PE"
        strike_step = inst_cfg.get("strike_step", 50)
        exchange_seg = "NSE_FNO" if inst_cfg.get("exchange") == "NSE" else "BSE_FNO"

        # === EQUITY CASH PATH: direct stock buy/sell ===
        if asset == "equity":
            equity_price = payload.get("close", 0) or payload.get("entry_price", 0) or sl
            if equity_price <= 0:
                log.warning("EQUITY BLOCKED: no price for %s", symbol)
                self._record_signal_audit(payload, "BLOCKED", "no equity price")
                return

            trade_symbol = symbol.upper()
            security_id = payload.get("security_id", "")
            exchange_seg = "NSE_EQ"
            entry_price = equity_price

            if not security_id and self.option_chain and hasattr(self.option_chain, '_instrument_master'):
                im = self.option_chain._instrument_master
                if im:
                    results = im.search(trade_symbol, segment="NSE_EQ")
                    if results:
                        security_id = str(results[0].security_id)

            quantity = int(payload.get("quantity", 1))
            if quantity <= 0:
                max_per_trade = MAX_RISK_PER_TRADE
                risk_pct = EQUITY_DYNAMIC_SLTP_LEVELS.get(confidence, EQUITY_DYNAMIC_SLTP_LEVELS["LOW"])[0]["sl_pct"] / 100
                quantity = max(1, int(max_per_trade / (entry_price * risk_pct)))

            level_table = self._get_level_table("equity", direction)
            levels = level_table.get(confidence, level_table["LOW"])
            sl_pct = levels[0]["sl_pct"]
            tp_pct = levels[0]["tp_pct"]

            if direction == "LONG":
                sl_price = round(entry_price * (1 - sl_pct / 100), 2)
                tp_price = round(entry_price * (1 + tp_pct / 100), 2)
            else:
                sl_price = round(entry_price * (1 + sl_pct / 100), 2)
                tp_price = round(entry_price * (1 - tp_pct / 100), 2)

            log.info("EQUITY TRADE: %s %s %s qty=%d entry=₹%.2f SL=₹%.2f (%.1f%%) TP=₹%.2f (%.1f%%)",
                     direction, trade_symbol, confidence, quantity, entry_price, sl_price, sl_pct, tp_price, tp_pct)

            eq_broker = getattr(self, 'equity_broker', None)
            if not eq_broker:
                log.warning("EQUITY BLOCKED: no equity broker (Groww) configured for %s", trade_symbol)
                self._record_signal_audit(payload, "BLOCKED", "no_equity_broker")
                return

            from core.broker_base import Order as BrokerOrder, OrderType, ProductType, TransactionType
            txn_type = "BUY" if direction == "LONG" else "SELL"
            product = "CNC"
            order_ref = f"OM-{trade_symbol[:8]}-{int(time.time()) % 100000:05d}"

            order = BrokerOrder(
                security_id=trade_symbol,
                exchange_segment="NSE_EQ",
                transaction_type=txn_type,
                quantity=quantity,
                order_type="MARKET",
                product_type=product,
                price=0,
                tag=order_ref,
            )
            try:
                resp = eq_broker.place_order(order)
            except Exception as e:
                log.error("EQUITY ORDER FAILED: %s — %s", trade_symbol, e)
                self._record_signal_audit(payload, "BLOCKED", f"equity_order_error:{e}")
                return

            if not resp or resp.status in ("REJECTED", "FAILED"):
                log.warning("EQUITY ORDER REJECTED: %s %s", trade_symbol, resp)
                self._record_signal_audit(payload, "BLOCKED", f"equity_rejected:{resp}")
                return

            fill_price = resp.fill_price if resp.fill_price > 0 else entry_price
            eq_order_id = resp.order_id
            position = Position(
                symbol=trade_symbol, security_id=trade_symbol,
                exchange_segment=exchange_seg, option_type="EQ",
                direction=direction, quantity=quantity,
                entry_price=fill_price, sl_price=sl_price, trail_sl=sl_price,
                tp_price=tp_price, entry_order_id=eq_order_id,
                peak_price=fill_price, strategy="omega_equity",
                atr_value=fill_price * MIN_EQUITY_ATR_PCT / 100,
                original_quantity=quantity, confidence=confidence,
                underlying=trade_symbol,
                asset_type="equity",
            )
            self.pm.add_position(position)
            self.re.record_trade_taken()

            if self.wallet:
                margin = fill_price * quantity
                if not self.wallet.deduct_margin(margin, trade_symbol):
                    log.warning("EQUITY BLOCKED: insufficient funds for %s (need ₹%.2f)", trade_symbol, margin)
                    self.pm._open.pop(security_id, None)
                    return

            self.tg.trade_opened(symbol=trade_symbol, direction=direction,
                                  entry_price=fill_price, sl=sl_price, tp=tp_price,
                                  quantity=quantity, confidence=confidence)
            return

        # === STOCK OPTIONS PATH: same as index options with stock-specific levels ===
        contract: OptionContract | None = None
        if self.option_chain and asset in ("options", "stock_options"):
            underlying_price = sl * 1.01 if sl > 0 else 0
            if is_buy_option and hasattr(self.option_chain, 'resolve_delta_option'):
                contract = self.option_chain.resolve_delta_option(
                    underlying=inst_name,
                    underlying_price=underlying_price,
                    option_type=option_type,
                    target_delta=0.55,
                    delta_band=(0.45, 0.65),
                    lot_size=lot_size,
                    strike_step=strike_step,
                )
            if not contract:
                contract = self.option_chain.resolve_atm_option(
                    underlying=inst_name,
                    underlying_price=underlying_price,
                    option_type=option_type,
                    lot_size=lot_size,
                    strike_step=strike_step,
                )

        if contract:
            trade_symbol = contract.trade_symbol
            security_id = contract.security_id
            exchange_seg = contract.exchange_segment
            strike = contract.strike
            entry_price = contract.ltp

            # --- BID-ASK SPREAD VETO: block if spread > 1.5% of mid price ---
            if contract.bid > 0 and contract.ask > 0:
                spread = contract.ask - contract.bid
                spread_pct = (spread / contract.mid_price * 100) if contract.mid_price > 0 else 999
                if spread_pct > 1.5:
                    log.info("SPREAD VETO: %s bid=%.2f ask=%.2f spread=%.2f (%.1f%% > 1.5%%) — illiquid",
                             trade_symbol, contract.bid, contract.ask, spread, spread_pct)
                    self._record_signal_audit(payload, "BLOCKED_WIDE_SPREAD",
                                              f"spread {spread_pct:.1f}% > 1.5%")
                    return
                if contract.oi == 0:
                    log.info("SPREAD VETO: %s OI=0 — no open interest, skipping", trade_symbol)
                    self._record_signal_audit(payload, "BLOCKED_NO_OI", "OI=0")
                    return

            # --- IV CRUSH FILTER: block BUY entries when IV is extremely high (>80th percentile) ---
            # High IV means expensive premiums + imminent IV crush risk
            if is_buy_option and contract.iv > 0:
                # Typical IV ranges: NIFTY 10-35%, BANKNIFTY 15-45%, SENSEX 12-30%
                iv_high_threshold = {"NIFTY": 30, "BANKNIFTY": 40, "SENSEX": 28}.get(inst_name, 35)
                if contract.iv > iv_high_threshold:
                    log.warning("IV FILTER: %s IV=%.1f%% > %d%% threshold — expensive premium, IV crush risk",
                                trade_symbol, contract.iv, iv_high_threshold)
                    self._record_signal_audit(payload, "BLOCKED_HIGH_IV",
                                              f"IV {contract.iv:.1f}% > {iv_high_threshold}%")
                    return
        else:
            if not strike:
                strike = self._compute_atm_strike(inst_name, strike_step)
            trade_symbol = f"{inst_name}{strike}{option_type}"
            security_id = ""
            entry_price = 0
            log.warning("NO CONTRACT resolved for %s — cannot trade without security_id", trade_symbol)

        if not security_id or not security_id.isdigit():
            log.warning("TRADE BLOCKED: no valid security_id for %s (got '%s')", trade_symbol, security_id)
            self._record_signal_audit(payload, "BLOCKED", reason=f"no_security_id:{trade_symbol}")
            return

        correlated = {"NIFTY", "BANKNIFTY", "FINNIFTY", "SENSEX", "BANKEX"}
        if inst_name and inst_name.upper() in correlated:
            same_index = False
            corr_count = 0
            for pos in self.pm.open_positions:
                pos_base = None
                for c in correlated:
                    if c in pos.symbol.upper():
                        pos_base = c
                        break
                if pos_base:
                    if pos_base == inst_name.upper() and pos.direction == direction:
                        same_index = True
                    if pos.direction == direction:
                        corr_count += 1
            if same_index:
                log.warning("Same-index position blocked: %s %s already open", direction, inst_name)
                return
            if corr_count >= 1:
                log.warning("CORRELATED LIMIT: %s %s blocked — %d same-direction index position(s) already open "
                            "(NIFTY/BN/SENSEX ~90%% correlated, treating as single portfolio bet)",
                            direction, inst_name, corr_count)
                return

        if not self._refresh_price(contract, payload):
            return
        entry_price = contract.ltp

        # ── LOT FLOOR: capital affordability check ──
        avail_capital = 0.0
        if self.wallet:
            avail_capital = self.wallet.available
        elif self.guardrails:
            avail_capital = self.guardrails.capital
        if avail_capital > 0 and entry_price > 0:
            est_margin = quantity * entry_price
            max_per_trade = avail_capital * 0.50
            if est_margin > max_per_trade:
                affordable_lots = max(1, int(max_per_trade / (entry_price * lot_size)))
                old_qty = quantity
                quantity = affordable_lots * lot_size
                log.info("LOT FLOOR: capital ₹%.0f — %d→%d qty (afford %d lots, requested %d)",
                         avail_capital, old_qty, quantity, affordable_lots, old_qty // lot_size)
            one_lot_margin = lot_size * entry_price
            if one_lot_margin > avail_capital * 0.70:
                log.warning("LOT FLOOR SKIP: even 1 lot (₹%.0f) > 70%% of available ₹%.0f — skipping",
                            one_lot_margin, avail_capital)
                self._record_signal_audit(payload, "BLOCKED_CAPITAL", f"1 lot ₹{one_lot_margin:.0f} > 70% of ₹{avail_capital:.0f}")
                return

        # ── RISK-PER-TRADE CAP: 3% flat, 5% ceiling for HIGH confidence ──
        if self.guardrails and entry_price > 0 and sl > 0:
            cap_capital = self.guardrails.capital
            sl_distance = abs(entry_price - sl) * 0.01 if sl > 1000 else entry_price * 0.10
            risk_amount = quantity * sl_distance
            max_risk_pct = 5.0 if confidence == "HIGH" else 3.0
            max_risk = cap_capital * max_risk_pct / 100
            if risk_amount > max_risk:
                safe_qty = max(lot_size, int(max_risk / max(sl_distance, 0.01)) // lot_size * lot_size)
                if safe_qty < quantity:
                    log.info("RISK CAP: risk ₹%.0f > %.0f%% of ₹%.0f — qty %d→%d",
                             risk_amount, max_risk_pct, cap_capital, quantity, safe_qty)
                    quantity = safe_qty

        signal = Signal(
            strategy=strategy,
            symbol=trade_symbol,
            security_id=security_id,
            exchange_segment=exchange_seg,
            side=side,
            quantity=quantity,
            price=entry_price,
            sl=sl,
            strike=strike,
        )

        if self.guardrails and entry_price > 0:
            sl_pct = DYNAMIC_SLTP_LEVELS.get(confidence, DYNAMIC_SLTP_LEVELS["MEDIUM"])[0]["sl_pct"] / 100
            premium_sl = entry_price * sl_pct
            risk_check = self.guardrails.check_per_trade_risk(
                entry_price, entry_price - premium_sl, quantity)
            if not risk_check:
                log.warning("Trade blocked by guardrail: %s", risk_check.reason)
                return
        elif self.guardrails and sl > 0:
            est_premium = sl * 0.01
            est_sl = est_premium * 0.90
            risk_check = self.guardrails.check_per_trade_risk(
                est_premium, est_sl, quantity)
            if not risk_check:
                log.warning("Trade blocked by guardrail: %s", risk_check.reason)
                return

        vol_regime = payload.get("volatility_regime", "NORMAL")

        if self.ml_engine:
            try:
                ml_candles = self._ml_candles(inst_name)
                if len(ml_candles) >= 50:
                    ml_result = self.ml_engine.evaluate_signal(
                        ml_candles, signal_direction=direction, signal_score=score, side=side)
                    self._signal_context[trade_symbol] = ml_result
                    if not ml_result["approved"]:
                        log.info("ML SHADOW: %s %s would-block — %s (confidence=%.2f, regime=%s)",
                                 side, symbol, ml_result["reason"],
                                 ml_result["confidence"], ml_result["regime"])
                    if ml_result.get("regime_adjustments"):
                        adj = ml_result["regime_adjustments"]
                        vol_regime = ml_result["regime"]
                        log.info("ML regime=%s: %s", ml_result["regime"], adj.get("notes", ""))
            except Exception as e:
                log.warning("ML evaluation error (continuing without ML): %s", e)

        if self.memory:
            exp = self.memory.get_expectancy(trade_symbol, strategy="omega_complete")
            if exp.get("enough_data") and exp.get("win_rate", 0) > 0:
                kelly_size = self.re.kelly_position_size(
                    win_rate=exp["win_rate"],
                    avg_win_r=exp["avg_win_inr"],  # only their ratio is used
                    avg_loss_r=exp["avg_loss_inr"],
                    capital=self.guardrails.capital if self.guardrails else 100000,
                )
                max_qty_by_kelly = (int(kelly_size / max(entry_price, 1)) // lot_size * lot_size
                                    if entry_price > 0 else quantity)
                if max_qty_by_kelly < quantity and max_qty_by_kelly >= lot_size:
                    log.info("Kelly sizing: %d → %d (win=%.0f%%, avg win ₹%.0f, avg loss ₹%.0f)",
                             quantity, max_qty_by_kelly,
                             exp["win_rate"] * 100, exp["avg_win_inr"], exp["avg_loss_inr"])
                    quantity = max_qty_by_kelly
                    signal.quantity = quantity

            if self.mode != "paper":
                size_mod = self.memory.get_position_size_modifier(trade_symbol)
                if size_mod < 1.0:
                    original_qty = quantity
                    quantity = max(int(quantity * size_mod) // lot_size * lot_size, lot_size)
                    signal.quantity = quantity
                    log.info("Position size reduced by memory: %d → %d", original_qty, quantity)

        if self.mode != "paper":
            regime_size_mult = {"HIGH_VOL": 0.5, "CHOPPY": 0.7, "NORMAL": 1.0, "TRENDING": 1.2}.get(vol_regime, 1.0)
            if regime_size_mult != 1.0:
                original_qty = quantity
                quantity = max(lot_size, int(quantity * regime_size_mult) // lot_size * lot_size)
                signal.quantity = quantity
                if quantity != original_qty:
                    log.info("REGIME sizing (%s): %d → %d (×%.1f)", vol_regime, original_qty, quantity, regime_size_mult)

        score = payload.get("score", 0)
        atr_for_sizing = payload.get("atr", 0)
        confidence_for_risk = payload.get("confidence", "LOW")
        if atr_for_sizing > 0 and entry_price > 0:
            risk_pct = {"HIGH": 3.0, "MEDIUM": 2.0, "LOW": 1.0}.get(confidence_for_risk, 1.0)
            sl_pct_for_sizing = {"HIGH": 12.0, "MEDIUM": 10.0, "LOW": 10.0}.get(confidence_for_risk, 10.0)
            sl_mult_for_sizing = (entry_price * sl_pct_for_sizing / 100) / atr_for_sizing if atr_for_sizing > 0 else 1.5
            cap = self.guardrails.capital if self.guardrails else 100000
            atr_qty = self.re.atr_position_size(
                capital=cap, risk_pct=risk_pct,
                entry_price=entry_price, atr_value=atr_for_sizing,
                sl_multiplier=sl_mult_for_sizing, lot_size=lot_size)
            if atr_qty < quantity:
                log.info("ATR position sizing: %d → %d (risk=%.0f%%, ATR=%.2f, %s)",
                         quantity, atr_qty, risk_pct, atr_for_sizing, confidence_for_risk)
                quantity = atr_qty
                signal.quantity = quantity

        if contract and hasattr(self.broker, "cache_contract"):
            underlying_price_for_slip = sl * 1.01 if sl > 0 else entry_price * 100
            moneyness = abs(contract.strike - underlying_price_for_slip) / underlying_price_for_slip * 100 if underlying_price_for_slip > 0 else 0
            self.broker.cache_contract(
                contract.security_id,
                bid=contract.bid, ask=contract.ask, oi=contract.oi,
                moneyness_pct=moneyness,
                dte_days=dte_from_expiry(contract.expiry) if contract.expiry else 30,
            )

        # the checks above can take seconds, so price the order again
        if not self._refresh_price(contract, payload):
            return
        entry_price = signal.price = contract.ltp

        india_vix = payload.get("india_vix", 0)
        if india_vix > 0 and india_vix < 12 and direction == "SHORT":
            quantity = max(lot_size, (quantity * 7 // 10) // lot_size * lot_size)
            signal.quantity = quantity
            log.info("LOW VIX SIZING: VIX=%.1f < 12, SELL qty reduced to %d (low premium)", india_vix, quantity)

        if "CE" in side and self.mode != "paper":
            quantity = max(lot_size, (quantity * 8 // 10) // lot_size * lot_size)
            signal.quantity = quantity
            log.info("CE SIZE REDUCTION: CE qty reduced to %d (CE historically net negative)", quantity)

        # --- Max risk cap per trade: must be settled before the order goes out ---
        risk_per_unit = abs(entry_price - self._first_stop(entry_price, payload, direction, inst_name)[0])
        if risk_per_unit * quantity > MAX_RISK_PER_TRADE:
            max_qty = max(lot_size, int(MAX_RISK_PER_TRADE / risk_per_unit) // lot_size * lot_size)
            if max_qty < quantity:
                log.info("RISK CAP: ₹%.0f risk (₹%.2f/unit × %d) exceeds ₹%.0f — qty %d → %d",
                         risk_per_unit * quantity, risk_per_unit, quantity, MAX_RISK_PER_TRADE, quantity, max_qty)
                quantity = signal.quantity = max_qty

        resp = self.om.place_entry(signal, self.re, instrument=inst_name)
        if not resp:
            return

        quantity = resp.fill_quantity or quantity       # a real order can be filled in part
        fill_price = resp.fill_price if resp.fill_price > 0 else entry_price
        if fill_price <= 0 and asset == "options":
            log.warning("No option premium available for %s — cannot calculate P&L accurately, skipping trade", trade_symbol)
            return
        if fill_price <= 0:
            fill_price = underlying_close if underlying_close > 0 else entry_price
        atr_value = payload.get("atr", 0)
        confidence = payload.get("confidence", "LOW")
        sl_price, tp_price = self._first_stop(fill_price, payload, direction, inst_name)

        option_atr = fill_price * MIN_OPTION_ATR_PCT / 100
        if atr_value > 0 and fill_price > 0:
            delta_est = 0.5
            estimated_premium_atr = atr_value * delta_est
            option_atr = max(option_atr, min(estimated_premium_atr, fill_price * 0.15))

        position = Position(
            symbol=trade_symbol,
            security_id=security_id,
            exchange_segment=exchange_seg,
            option_type=option_type,
            direction=direction,
            quantity=quantity,
            entry_price=fill_price,
            sl_price=sl_price,
            trail_sl=sl_price,
            tp_price=tp_price,
            entry_order_id=resp.order_id,
            peak_price=fill_price,
            strategy=strategy,
            atr_value=option_atr,
            original_quantity=quantity,
            confidence=confidence,
            expiry=contract.expiry if contract else "",
            underlying=contract.underlying if contract else "",
            strike=contract.strike if contract else 0,
            iv=contract.iv if contract else 0.0,
            underlying_entry_price=self._get_underlying_ltp(inst_name),
            asset_type="stock_options" if asset == "stock_options" else "options",
        )
        self.pm.add_position(position)
        self.re.record_trade_taken()

        if self.wallet:
            margin = fill_price * quantity
            if not self.wallet.deduct_margin(margin, trade_symbol):
                log.warning("TRADE BLOCKED: insufficient wallet funds for %s (need ₹%.2f)", trade_symbol, margin)
                self.pm._open.pop(security_id, None)
                self._record_signal_audit(payload, "BLOCKED_FUNDS", f"need ₹{margin:.0f}")
                return

        try:
            db = OmegaDB.get()
            db.upsert_position(
                security_id=security_id, symbol=trade_symbol,
                exchange_segment=exchange_seg, option_type=option_type,
                direction=direction, quantity=quantity,
                entry_price=fill_price, current_price=0,
                sl_price=position.sl_price, trail_sl=position.trail_sl,
                tp_price=position.tp_price, peak_price=fill_price,
                entry_order_id=resp.order_id, strategy=strategy,
                entry_time=position.entry_time.isoformat(),
                dynamic_level=1,
            )
        except Exception as e:
            log.warning("DB position upsert failed: %s", e)

        self._record_executed(payload, trade_symbol, [position])
        if self.second_lot:
            self.second_lot.bought(position)

        if self.live_feed and contract and contract.security_id.isdigit():
            from core.live_feed import EXCHANGE_SEG_MAP
            seg_int = EXCHANGE_SEG_MAP.get(exchange_seg, 2)
            self.live_feed.subscribe(
                [(seg_int, contract.security_id, 15)])
            log.info("LiveFeed subscribed: %s sid=%s",
                     trade_symbol, contract.security_id)

        self._signal_context[trade_symbol] = self._entry_context(payload)

        self._sync_stop(position, fill_price, 0)

        if self.guardrails:
            est_margin = fill_price * quantity
            self.guardrails.record_allocation(symbol, est_margin)

        self.tg.order_filled(
            side=side,
            symbol=trade_symbol,
            qty=quantity,
            price=fill_price,
            order_id=resp.order_id,
            strike=str(strike) if strike else "",
            expiry=contract.expiry if contract else "",
            iv=contract.iv if contract else 0,
            oi=contract.oi if contract else 0,
            score=score,
        )

    def _first_stop(self, fill_price: float, payload: dict, direction: str, inst_name: str) -> tuple[float, float]:
        """First stop and target for a trade opened at `fill_price`."""
        atr_value = payload.get("atr", 0)
        confidence = payload.get("confidence", "LOW")
        level_table = SHORT_DYNAMIC_SLTP_LEVELS if direction == "SHORT" else DYNAMIC_SLTP_LEVELS
        levels = level_table.get(confidence, level_table["LOW"])
        sl_pct = levels[0]["sl_pct"]
        tp_pct = levels[0]["tp_pct"]

        # SL tightening on loss streaks (sizing already handled by 3-factor model above)
        if self._consecutive_losses >= 3:
            sl_pct = max(sl_pct - 2.0, 3.0)
            log.info("LOSS SL TIGHTEN: %d losses — SL tightened to %.1f%%",
                     self._consecutive_losses, sl_pct)
        elif self._consecutive_losses >= 2:
            sl_pct = max(sl_pct - 1.0, 3.0)
            log.info("LOSS SL TIGHTEN: %d losses — SL tightened to %.1f%%",
                     self._consecutive_losses, sl_pct)

        # --- VIX-adjusted SL widening ---
        india_vix_for_sl = payload.get("india_vix", 0)
        if india_vix_for_sl > 18:
            vix_mult = min(1.4, 1.0 + (india_vix_for_sl - 18) * 0.02)
            sl_pct = round(sl_pct * vix_mult, 1)
            log.info("VIX SL WIDEN: VIX=%.1f > 18 → SL widened to %.1f%% (×%.2f)", india_vix_for_sl, sl_pct, vix_mult)

        # --- ATR-based SL with floor ---
        underlying_name = inst_name.upper().replace("_FUT", "")
        atr_sl_floor = ATR_SL_FLOOR.get(underlying_name, 15.0)
        use_atr_sl = False
        if atr_value > 0 and fill_price > 0:
            delta_est = 0.5
            atr_sl_amount = max(atr_value * delta_est * ATR_SL_MULTIPLIER, atr_sl_floor)
            atr_sl_pct_equiv = (atr_sl_amount / fill_price) * 100
            if atr_sl_pct_equiv < sl_pct * 1.5:
                use_atr_sl = True
                log.info("ATR SL: %.1fx ATR → ₹%.2f (%.1f%%) floor=₹%.0f | pct fallback=%.1f%%",
                         ATR_SL_MULTIPLIER, atr_sl_amount, atr_sl_pct_equiv, atr_sl_floor, sl_pct)

        if use_atr_sl:
            if direction == "LONG":
                sl_price = round(fill_price - atr_sl_amount, 2)
                tp_price = round(fill_price * (1 + tp_pct / 100), 2)
            else:
                sl_price = round(fill_price + atr_sl_amount, 2)
                tp_price = round(fill_price * (1 - tp_pct / 100), 2)
            log.info("ATR-based SL/TP: %s → SL=%.2f (₹%.2f from entry) TP=%.2f (+%s%%)",
                     confidence, sl_price, atr_sl_amount, tp_price, tp_pct)
        else:
            if direction == "LONG":
                sl_price = round(fill_price * (1 - sl_pct / 100), 2)
                tp_price = round(fill_price * (1 + tp_pct / 100), 2)
            else:
                sl_price = round(fill_price * (1 + sl_pct / 100), 2)
                tp_price = round(fill_price * (1 - tp_pct / 100), 2)
            log.info("Pct-based SL/TP: %s → SL=%.2f (-%s%%) TP=%.2f (+%s%%)",
                     confidence, sl_price, sl_pct, tp_price, tp_pct)
        return sl_price, tp_price

    def _refresh_price(self, contract: OptionContract, payload: dict) -> bool:
        """Put the live price on the contract. False (trade skipped) when there is none.

        The option chain is cached for up to 5 minutes, so its price must never be traded on.
        """
        price = 0.0
        try:
            if self.live_feed:
                price = self.live_feed.fresh_ltp(contract.security_id, contract.exchange_segment)
            if price <= 0:
                price = self.broker.fresh_ltp(contract.security_id, contract.exchange_segment)
        except Exception as e:
            log.warning("Live price request failed for %s: %s", contract.trade_symbol, e)
        if price <= 0:
            log.warning("TRADE SKIPPED: no live price for %s", contract.trade_symbol)
            self._record_signal_audit(payload, "BLOCKED_NO_LIVE_PRICE", contract.trade_symbol)
            return False
        if abs(price - contract.ltp) > 0.02 * price:
            log.info("LIVE PRICE: %s chain ₹%.2f → live ₹%.2f",
                     contract.trade_symbol, contract.ltp, price)
        if contract.bid > 0 and contract.ask > 0:   # keep the spread, centred on the live price
            half = min((contract.ask - contract.bid) / 2, price / 2)
            contract.bid, contract.ask = price - half, price + half
        contract.ltp = price
        return True

    def _handle_exit(self, symbol: str, strategy: str) -> None:
        # SIGNAL_EXIT disabled — 0% win rate across 12 trades, -₹1,778 total loss
        # Trail SL handles all exits (58% WR, +₹3,767). Let positions ride.
        log.info("SIGNAL_EXIT disabled — letting TRAIL_SL manage all exits for %s", symbol)

    def _handle_spread_entry(self, payload: dict) -> None:
        symbol = payload["symbol"]
        side = payload["side"]
        option_type = "CE" if "CE" in side else "PE"
        confidence = payload.get("confidence", "MEDIUM")
        score = payload.get("score", 0)

        inst_name = self._resolve_instrument(symbol)
        if not inst_name:
            log.warning("Unknown instrument for spread: %s", symbol)
            return

        inst_cfg = self.instruments.get(inst_name, {})
        lot_size = self._entry_lot_size(inst_name)
        spread_conf = payload.get("confidence", "MEDIUM")
        conf_lots = {"HIGH": 3, "MEDIUM": 2, "LOW": 1}.get(spread_conf, 1) if self.mode == "paper" else self.default_qty_lots
        if lot_size >= 50 and conf_lots > 1:
            conf_lots = max(1, conf_lots - 1)
        quantity = lot_size * conf_lots
        strike_step = inst_cfg.get("strike_step", 50)

        self._note_memory(payload, "omega_spread")

        if not self.option_chain:
            log.warning("No option chain resolver — cannot place spread")
            return

        underlying_price = payload.get("close", 0)
        if underlying_price <= 0:
            underlying_price = payload.get("sl", 0) * 1.01
        if underlying_price <= 0:
            log.warning("No underlying price for spread on %s", inst_name)
            return

        sp_cfg = SPREAD_CONFIG.get(inst_name, SPREAD_CONFIG.get("NIFTY"))
        sell_otm = sp_cfg["sell_otm"]
        hedge_otm = sp_cfg["hedge_otm"]
        min_credit = sp_cfg["MIN_CREDIT"]

        spread = self.option_chain.resolve_spread_pair(
            underlying=inst_name,
            underlying_price=underlying_price,
            option_type=option_type,
            sell_otm_steps=sell_otm,
            hedge_otm_steps=hedge_otm,
            lot_size=lot_size,
            strike_step=strike_step,
        )
        if not spread:
            log.warning("Spread pair resolution failed for %s %s", inst_name, option_type)
            return

        sell_contract, hedge_contract = spread
        if not all(self._refresh_price(c, payload) for c in spread):
            return
        net_credit = sell_contract.mid_price - hedge_contract.mid_price
        spread_width = abs(sell_contract.strike - hedge_contract.strike)
        max_loss_per_unit = spread_width - net_credit

        if max_loss_per_unit <= 0:
            log.warning("Invalid spread: max_loss=%.2f (width=%d - credit=%.2f)",
                        max_loss_per_unit, spread_width, net_credit)
            return

        if net_credit < min_credit:
            log.warning("MIN_CREDIT FILTER: %s spread credit ₹%.2f < ₹%.2f min — rejected",
                        inst_name, net_credit, min_credit)
            return

        max_spreads = 8 if self.mode == "paper" else 2
        spread_count = sum(1 for p in self.pm.open_positions if p.is_spread)
        if spread_count >= max_spreads:
            log.warning("Max %d concurrent spreads reached — blocking %s %s", max_spreads, side, inst_name)
            return

        if self.guardrails:
            risk_check = self.guardrails.check_spread_risk(max_loss_per_unit, quantity, lot_size)
            if not risk_check:
                if risk_check.guardrail == "spread_risk_resize":
                    affordable_qty = int((self.guardrails.capital * 0.08) / max_loss_per_unit) if max_loss_per_unit > 0 else 0
                    affordable_lots = affordable_qty // lot_size if lot_size > 0 else 0
                    if affordable_lots >= 1:
                        quantity = affordable_lots * lot_size
                        log.info("SPREAD RESIZE: reduced to %d lots (%d qty) to fit 8%% cap", affordable_lots, quantity)
                    else:
                        log.warning("Spread blocked by guardrail: %s", risk_check.reason)
                        return
                else:
                    log.warning("Spread blocked by guardrail: %s", risk_check.reason)
                    return

        # Check funds before any leg is sold; the slack covers slippage on the fills
        if self.wallet and self.wallet.available < max_loss_per_unit * quantity * 1.05:
            log.warning("Spread blocked: needs ₹%.0f, available ₹%.0f",
                        max_loss_per_unit * quantity, self.wallet.available)
            self._record_signal_audit(payload, "BLOCKED_FUNDS", "not enough free balance for the spread")
            return

        if hasattr(self.broker, "cache_contract"):
            underlying_price = sell_contract.strike
            for c in (sell_contract, hedge_contract):
                mn = abs(c.strike - underlying_price) / underlying_price * 100 if underlying_price > 0 else 0
                self.broker.cache_contract(
                    c.security_id,
                    bid=c.bid, ask=c.ask, oi=c.oi,
                    moneyness_pct=mn,
                    dte_days=dte_from_expiry(c.expiry) if c.expiry else 30,
                )

        sell_signal = Signal(
            strategy="omega_spread", symbol=sell_contract.trade_symbol,
            security_id=sell_contract.security_id,
            exchange_segment=sell_contract.exchange_segment,
            side="SELL_" + option_type, quantity=quantity,
            price=sell_contract.mid_price, sl=0, strike=sell_contract.strike,
        )
        sell_resp = self.om.place_entry(sell_signal, self.re, instrument=inst_name)
        if not sell_resp:
            log.warning("Sell leg order failed for %s", sell_contract.trade_symbol)
            return

        hedge_signal = Signal(
            strategy="omega_spread", symbol=hedge_contract.trade_symbol,
            security_id=hedge_contract.security_id,
            exchange_segment=hedge_contract.exchange_segment,
            side="BUY_" + option_type, quantity=quantity,
            price=hedge_contract.mid_price, sl=0, strike=hedge_contract.strike,
        )
        hedge_resp = self.om.place_entry(hedge_signal, self.re, instrument=inst_name)
        if not hedge_resp:
            log.warning("Hedge leg order failed for %s — unwinding sell leg", hedge_contract.trade_symbol)
            unwind = Signal(
                strategy="omega_spread", symbol=sell_contract.trade_symbol,
                security_id=sell_contract.security_id,
                exchange_segment=sell_contract.exchange_segment,
                side="EXIT", quantity=quantity, price=0,
                tag=f"{sell_signal.tag}_unwind",
            )
            self.om.place_exit(unwind, "SHORT")
            return

        sell_fill = sell_resp.fill_price if sell_resp.fill_price > 0 else sell_contract.mid_price
        hedge_fill = hedge_resp.fill_price if hedge_resp.fill_price > 0 else hedge_contract.mid_price
        actual_credit = sell_fill - hedge_fill
        actual_max_loss = spread_width - actual_credit

        level_table = SPREAD_SLTP_LEVELS
        levels = level_table.get(confidence, level_table["LOW"])

        # SL/TP reference: SL at 1.65x entry credit, TP at 55% credit decay
        # Actual exits use net-premium % in monitor_positions (spreads bypass is_sl_hit)
        sl_price = round(sell_fill * 1.65, 2)
        tp_price = round(sell_fill * 0.45, 2)

        position = Position(
            symbol=sell_contract.trade_symbol,
            security_id=sell_contract.security_id,
            exchange_segment=sell_contract.exchange_segment,
            option_type=option_type,
            direction="SHORT",
            quantity=quantity,
            entry_price=sell_fill,
            sl_price=sl_price,
            trail_sl=sl_price,
            tp_price=tp_price,
            entry_order_id=sell_resp.order_id,
            peak_price=sell_fill,
            strategy="omega_spread",
            original_quantity=quantity,
            confidence=confidence,
            expiry=sell_contract.expiry,
            underlying=sell_contract.underlying,
            strike=sell_contract.strike,
            iv=sell_contract.iv,
            is_spread=True,
            hedge_security_id=hedge_contract.security_id,
            hedge_trade_symbol=hedge_contract.trade_symbol,
            hedge_strike=hedge_contract.strike,
            spread_width=spread_width,
            net_credit=round(actual_credit, 2),
            max_loss=round(actual_max_loss, 2),
            hedge_entry_price=hedge_fill,
        )
        self.pm.add_position(position)
        self.re.record_trade_taken()

        if self.live_feed and sell_contract.security_id.isdigit():
            from core.live_feed import EXCHANGE_SEG_MAP
            seg_int = EXCHANGE_SEG_MAP.get(sell_contract.exchange_segment, 2)
            self.live_feed.subscribe(
                [(seg_int, sell_contract.security_id, 15)])
            log.info("LiveFeed subscribed SELL leg: %s sid=%s",
                     sell_contract.trade_symbol, sell_contract.security_id)
        if self.live_feed and hedge_contract.security_id.isdigit():
            from core.live_feed import EXCHANGE_SEG_MAP
            seg_int = EXCHANGE_SEG_MAP.get(hedge_contract.exchange_segment, 2)
            self.live_feed.subscribe(
                [(seg_int, hedge_contract.security_id, 15)])
            log.info("LiveFeed subscribed HEDGE leg: %s sid=%s",
                     hedge_contract.trade_symbol, hedge_contract.security_id)

        if self.wallet:
            if not self.wallet.deduct_spread_margin(actual_max_loss, quantity, sell_contract.trade_symbol):
                log.warning("SPREAD BLOCKED: insufficient wallet funds for %s (need ₹%.2f)",
                            sell_contract.trade_symbol, actual_max_loss * quantity)
                self.pm._open.pop(sell_contract.security_id, None)
                return

        if self.guardrails:
            self.guardrails.record_allocation(symbol, actual_max_loss * quantity)

        self._signal_context[sell_contract.trade_symbol] = self._entry_context(payload)
        self._record_executed(payload, f"{sell_contract.trade_symbol}/{hedge_contract.trade_symbol}", [position])

        log.info("SPREAD OPENED: SELL %s @ ₹%.2f / BUY %s @ ₹%.2f | "
                 "credit=₹%.2f, max_loss=₹%.2f/unit, width=%d, qty=%d",
                 sell_contract.trade_symbol, sell_fill,
                 hedge_contract.trade_symbol, hedge_fill,
                 actual_credit, actual_max_loss, spread_width, quantity)

        self.tg.order_filled(
            side=side, symbol=f"{sell_contract.trade_symbol}/{hedge_contract.trade_symbol}",
            qty=quantity, price=sell_fill, order_id=sell_resp.order_id,
            strike=f"{sell_contract.strike}/{hedge_contract.strike}",
            expiry=sell_contract.expiry,
            iv=sell_contract.iv, oi=sell_contract.oi, score=score,
        )

    def _exit_spread(self, pos: Position, sell_ltp: float, reason: str) -> None:
        hedge_ltp = 0.0
        if self.live_feed:
            hedge_ltp = self.live_feed.get_ltp(pos.hedge_security_id, pos.exchange_segment)
        if hedge_ltp <= 0:
            hedge_ltp = self.broker.get_ltp(pos.hedge_security_id, pos.exchange_segment)
        if hedge_ltp <= 0:
            hedge_ltp = pos.hedge_current_price if pos.hedge_current_price > 0 else pos.hedge_entry_price
        pos.hedge_current_price = hedge_ltp

        unwind_sell = Signal(
            strategy=pos.strategy, symbol=pos.symbol,
            security_id=pos.security_id, exchange_segment=pos.exchange_segment,
            side="EXIT", quantity=pos.quantity, price=0,
        )
        sell_ltp = self._place_exit_at(unwind_sell, "SHORT", sell_ltp)

        unwind_hedge = Signal(
            strategy=pos.strategy, symbol=pos.hedge_trade_symbol,
            security_id=pos.hedge_security_id, exchange_segment=pos.exchange_segment,
            side="EXIT", quantity=pos.quantity, price=0,
        )
        hedge_ltp = self._place_exit_at(unwind_hedge, "LONG", hedge_ltp)
        pos.hedge_current_price = hedge_ltp

        sell_pnl = (pos.entry_price - sell_ltp) * pos.quantity
        hedge_pnl = (hedge_ltp - pos.hedge_entry_price) * pos.quantity
        total_pnl = sell_pnl + hedge_pnl

        trade = self.pm.close_position(pos.security_id, sell_ltp, reason)
        if trade:
            trade.pnl = round(total_pnl, 2)
            trade.apply_charges(round(
                leg_charges(pos.entry_price, sell_ltp, pos.quantity, is_long=False)
                + leg_charges(pos.hedge_entry_price, hedge_ltp, pos.quantity), 2))
            if trade.pnl >= 0:
                self._consecutive_losses = 0
                self._consecutive_wins += 1
            else:
                self._consecutive_wins = 0
                self._consecutive_losses += 1
                self._last_loss_time = time.time()
                underlying = self._resolve_instrument(pos.symbol) or pos.symbol
                self._symbol_loss_cooldown[underlying] = time.time()

            if self.guardrails:
                self.guardrails.release_allocation(pos.symbol, pos.max_loss * pos.quantity)
            if self.wallet:
                margin = pos.max_loss * pos.quantity
                self.wallet.release_margin(margin, trade.pnl, pos.symbol, reason)

            try:
                db = OmegaDB.get()
                db.record_trade(
                    symbol=f"{pos.symbol}/{pos.hedge_trade_symbol}",
                    direction="SHORT_SPREAD", option_type=pos.option_type,
                    quantity=pos.quantity, entry_price=pos.entry_price,
                    exit_price=sell_ltp, pnl=trade.pnl,
                    entry_time=trade.entry_time.isoformat(),
                    exit_time=trade.exit_time.isoformat(),
                    exit_reason=reason, strategy=pos.strategy,
                    balance_after=self.wallet.balance if self.wallet else 0,
                    r_multiple=pos.r_multiple(trade.pnl),
                    charges=trade.charges, security_id=pos.security_id,
                )
                db.delete_position(pos.security_id)
            except Exception as e:
                log.warning("DB spread trade record failed: %s", e)

            log.info("SPREAD CLOSED: %s/%s pnl=₹%.2f (sell=₹%.2f, hedge=₹%.2f) reason=%s",
                     pos.symbol, pos.hedge_trade_symbol, trade.pnl, sell_pnl, hedge_pnl, reason)

            self.tg.sl_hit(
                f"{pos.symbol}/{pos.hedge_trade_symbol}", trade.pnl,
                reason=reason, entry=pos.entry_price, exit_price=sell_ltp,
                duration=f"credit=₹{pos.net_credit:.2f}",
            )
            self._record_to_memory(pos, trade, reason)

    def _handle_straddle_entry(self, payload: dict) -> None:
        """Stopped straddle: sell ATM CE + ATM PE with 50% SL per leg.
        Research: +₹28,863 vs iron condor -₹32,933 (TradesViz, 100 days).
        Best risk-adjusted when VIX 13-18, choppy regime.
        """
        symbol = payload["symbol"]
        cfg = STRADDLE_CONFIG

        if self.mode != "paper":
            log.warning("STRADDLE BLOCKED: naked short straddles are paper-only")
            self._record_signal_audit(payload, "BLOCKED_STRADDLE_LIVE", "Paper-only strategy")
            return

        inst_name = self._resolve_instrument(symbol)
        if not inst_name:
            log.warning("STRADDLE: unknown instrument %s", symbol)
            return

        inst_cfg = self.instruments.get(inst_name, {})
        lot_size = self._entry_lot_size(inst_name)
        quantity = lot_size  # 1 lot for straddles — naked sell risk

        # VIX gate
        india_vix = payload.get("india_vix", 0) or (self._day_context or {}).get("vix", {}).get("vix", 0)
        if india_vix < cfg["vix_min"] or india_vix > cfg["vix_max"]:
            log.info("STRADDLE BLOCKED: VIX=%.1f outside [%.0f-%.0f] band",
                     india_vix, cfg["vix_min"], cfg["vix_max"])
            self._record_signal_audit(payload, "BLOCKED_STRADDLE_VIX",
                                      f"VIX {india_vix:.1f} outside band")
            return

        # Time window gate
        now_ist = datetime.now(IST)
        time_minutes = now_ist.hour * 60 + now_ist.minute
        if time_minutes < cfg["entry_window_start"] or time_minutes > cfg["entry_window_end"]:
            log.info("STRADDLE BLOCKED: outside entry window %02d:%02d",
                     now_ist.hour, now_ist.minute)
            return

        # Max concurrent straddles
        straddle_count = len({
            frozenset((p.security_id, p.straddle_pair_sid))
            for p in self.pm.open_positions if p.strategy == "omega_straddle"})
        if straddle_count >= cfg["max_concurrent"]:
            log.info("STRADDLE BLOCKED: %d/%d concurrent straddles",
                     straddle_count, cfg["max_concurrent"])
            return

        # Regime gate: only in choppy/sideways
        regime = payload.get("volatility_regime")
        if regime != "CHOPPY":
            log.info("STRADDLE BLOCKED: regime=%s, need CHOPPY", regime)
            self._record_signal_audit(payload, "BLOCKED_STRADDLE_REGIME",
                                      f"regime={regime}")
            return

        if not self.option_chain:
            log.warning("STRADDLE: no option chain resolver")
            return

        underlying_price = payload.get("close", 0)
        if underlying_price <= 0:
            log.warning("STRADDLE: no underlying price for %s", inst_name)
            return

        strike_step = inst_cfg.get("strike_step", 50)
        atm_strike = round(underlying_price / strike_step) * strike_step

        ce_contract = self.option_chain.resolve_atm_option(
            inst_name, underlying_price, "CE", lot_size=lot_size, strike_step=strike_step)
        pe_contract = self.option_chain.resolve_atm_option(
            inst_name, underlying_price, "PE", lot_size=lot_size, strike_step=strike_step)

        if not ce_contract or not pe_contract:
            log.warning("STRADDLE: could not resolve ATM contracts for %s @ %d",
                        inst_name, atm_strike)
            return

        if any(self.pm.get_position(c.security_id) for c in (ce_contract, pe_contract)):
            log.info("STRADDLE BLOCKED: already holding %s ATM contracts", inst_name)
            return

        if not all(self._refresh_price(c, payload) for c in (ce_contract, pe_contract)):
            return

        combined_premium = ce_contract.mid_price + pe_contract.mid_price
        if combined_premium < cfg["min_premium"]:
            log.info("STRADDLE BLOCKED: combined premium ₹%.2f < ₹%.2f min",
                     combined_premium, cfg["min_premium"])
            return

        # Guardrails
        if self.guardrails:
            risk_check = self.guardrails.check_spread_risk(
                combined_premium * cfg["sl_pct"] / 100, quantity, lot_size)
            if not risk_check:
                log.warning("STRADDLE BLOCKED by guardrail: %s", risk_check.reason)
                return

        if self.wallet and self.wallet.available < combined_premium * quantity:
            log.warning("STRADDLE BLOCKED: need ₹%.2f, wallet has ₹%.2f",
                        combined_premium * quantity, self.wallet.available)
            return

        # Place CE sell leg
        ce_signal = Signal(
            strategy="omega_straddle", symbol=ce_contract.trade_symbol,
            security_id=ce_contract.security_id,
            exchange_segment=ce_contract.exchange_segment,
            side="SELL_CE", quantity=quantity,
            price=ce_contract.mid_price, sl=0, strike=ce_contract.strike,
        )
        ce_resp = self.om.place_entry(ce_signal, self.re, instrument=inst_name)
        if not ce_resp:
            log.warning("STRADDLE: CE sell leg failed for %s", ce_contract.trade_symbol)
            return

        # Place PE sell leg
        pe_signal = Signal(
            strategy="omega_straddle", symbol=pe_contract.trade_symbol,
            security_id=pe_contract.security_id,
            exchange_segment=pe_contract.exchange_segment,
            side="SELL_PE", quantity=quantity,
            price=pe_contract.mid_price, sl=0, strike=pe_contract.strike,
        )
        pe_resp = self.om.place_entry(pe_signal, self.re, instrument=inst_name)
        if not pe_resp:
            log.warning("STRADDLE: PE sell leg failed — unwinding CE", )
            unwind = Signal(
                strategy="omega_straddle", symbol=ce_contract.trade_symbol,
                security_id=ce_contract.security_id,
                exchange_segment=ce_contract.exchange_segment,
                side="EXIT", quantity=quantity, price=0,
                tag=f"{ce_signal.tag}_unwind",
            )
            self.om.place_exit(unwind, "SHORT")
            return

        ce_fill = ce_resp.fill_price if ce_resp.fill_price > 0 else ce_contract.mid_price
        pe_fill = pe_resp.fill_price if pe_resp.fill_price > 0 else pe_contract.mid_price
        total_credit = ce_fill + pe_fill

        # 50% SL on each leg
        ce_sl = round(ce_fill * (1 + cfg["sl_pct"] / 100), 2)
        pe_sl = round(pe_fill * (1 + cfg["sl_pct"] / 100), 2)
        # TP when combined premium decays to 35% (100% - 65% tp_pct)
        tp_target = round(total_credit * (1 - cfg["tp_pct"] / 100), 2)

        # CE position (sell leg)
        ce_pos = Position(
            symbol=ce_contract.trade_symbol,
            security_id=ce_contract.security_id,
            exchange_segment=ce_contract.exchange_segment,
            option_type="CE",
            direction="SHORT",
            quantity=quantity,
            entry_price=ce_fill,
            sl_price=ce_sl,
            trail_sl=ce_sl,
            tp_price=round(ce_fill * 0.35, 2),
            entry_order_id=ce_resp.order_id,
            peak_price=ce_fill,
            strategy="omega_straddle",
            original_quantity=quantity,
            confidence=payload.get("confidence", "MEDIUM"),
            expiry=ce_contract.expiry,
            underlying=ce_contract.underlying,
            strike=ce_contract.strike,
            iv=ce_contract.iv,
            is_spread=False,
        )
        # Straddle metadata on CE position
        ce_pos.straddle_pair_sid = pe_contract.security_id
        ce_pos.straddle_total_credit = total_credit
        ce_pos.straddle_tp_target = tp_target
        self.pm.add_position(ce_pos)

        # PE position (sell leg)
        pe_pos = Position(
            symbol=pe_contract.trade_symbol,
            security_id=pe_contract.security_id,
            exchange_segment=pe_contract.exchange_segment,
            option_type="PE",
            direction="SHORT",
            quantity=quantity,
            entry_price=pe_fill,
            sl_price=pe_sl,
            trail_sl=pe_sl,
            tp_price=round(pe_fill * 0.35, 2),
            entry_order_id=pe_resp.order_id,
            peak_price=pe_fill,
            strategy="omega_straddle",
            original_quantity=quantity,
            confidence=payload.get("confidence", "MEDIUM"),
            expiry=pe_contract.expiry,
            underlying=pe_contract.underlying,
            strike=pe_contract.strike,
            iv=pe_contract.iv,
            is_spread=False,
        )
        pe_pos.straddle_pair_sid = ce_contract.security_id
        pe_pos.straddle_total_credit = total_credit
        pe_pos.straddle_tp_target = tp_target
        self.pm.add_position(pe_pos)

        self.re.record_trade_taken()

        # _exit_position releases entry_price * quantity per leg, so lock the same amounts
        for leg in (ce_pos, pe_pos):
            leg_margin = leg.entry_price * leg.quantity
            if self.wallet:
                self.wallet.deduct_margin(leg_margin, leg.symbol)
            if self.guardrails:
                self.guardrails.record_allocation(leg.symbol, leg_margin)

        for leg in (ce_pos, pe_pos):
            self._signal_context[leg.symbol] = self._entry_context(payload)
        self._record_executed(payload, f"{ce_pos.symbol}/{pe_pos.symbol}", [ce_pos, pe_pos])

        log.info("STRADDLE OPENED: SELL %s @ ₹%.2f + SELL %s @ ₹%.2f | "
                 "credit=₹%.2f, SL=50%% per leg, qty=%d, VIX=%.1f",
                 ce_contract.trade_symbol, ce_fill,
                 pe_contract.trade_symbol, pe_fill,
                 total_credit, quantity, india_vix)

        self.tg.order_filled(
            side="SELL_STRADDLE",
            symbol=f"{ce_contract.trade_symbol}/{pe_contract.trade_symbol}",
            qty=quantity, price=total_credit,
            order_id=ce_resp.order_id,
            strike=f"{atm_strike}",
            expiry=ce_contract.expiry,
            iv=ce_contract.iv, oi=ce_contract.oi,
            score=payload.get("score", 0),
        )

    def monitor_positions(self) -> None:
        """Called every 1s. Implements 5-layer profit engine:
        1. Breakeven lockdown at 3% profit
        2. Scale-out in 3 tranches
        3. Time-decay targets (options theta)
        4. Momentum hold near TP
        5. Loss recovery mode (managed externally via _consecutive_losses)
        """
        if hasattr(self.broker, 'check_pending_sl_orders'):
            self.broker.check_pending_sl_orders()

        # Counterfactual resolution (throttled internally to every 5 min)
        if self.ml_engine:
            try:
                self.ml_engine.resolve_counterfactuals(
                    {sym: self._ml_candles(sym) for sym in ("NIFTY", "BANKNIFTY", "SENSEX")})
            except Exception:
                pass

        now = datetime.now(IST)
        self._pos_snap_counter = getattr(self, '_pos_snap_counter', 0) + 1
        for pos in self.pm.open_positions:
            # A straddle target closes both legs at once; skip the one already closed
            if self.pm.get_position(pos.security_id) is not pos:
                continue
            try:
                ltp = 0.0
                _pos_asset = getattr(pos, 'asset_type', 'options')
                if _pos_asset == "equity" and getattr(self, 'equity_broker', None):
                    ltp = self.equity_broker.get_ltp(pos.symbol, pos.exchange_segment)
                else:
                    if self.live_feed:
                        ltp = self.live_feed.get_ltp(pos.security_id, pos.exchange_segment)
                    if ltp <= 0:
                        ltp = self.broker.get_ltp(pos.security_id, pos.exchange_segment)
                if ltp <= 0:
                    continue
                self.pm.update_price(pos.security_id, ltp)

                if getattr(self, '_pos_snap_counter', 0) % 5 == 0:
                    try:
                        hold_min = (now - pos.entry_time).total_seconds() / 60 if hasattr(pos, 'entry_time') and pos.entry_time else 0
                        pnl = (ltp - pos.entry_price) * pos.quantity if pos.direction == "LONG" else (pos.entry_price - ltp) * pos.quantity
                        pnl_pct = ((ltp - pos.entry_price) / pos.entry_price * 100) if pos.entry_price > 0 else 0
                        if pos.direction == "SHORT":
                            pnl_pct = -pnl_pct
                        OmegaDB.get().record_position_snapshot(
                            symbol=pos.symbol, direction=pos.direction,
                            entry_price=pos.entry_price, current_price=ltp,
                            sl_price=pos.sl_price, trail_sl=getattr(pos, 'trail_sl', 0),
                            unrealised_pnl=pnl, pnl_pct=pnl_pct,
                            hold_minutes=hold_min,
                            delta=getattr(pos, 'delta', 0), iv=getattr(pos, 'iv', 0),
                        )
                    except Exception:
                        pass

            except Exception as exc:
                log.warning("LTP fetch failed for %s: %s", pos.symbol, exc)
                continue

            # --- EXPIRY-DAY 14:00 EXIT: gamma explodes in last 90 min ---
            if pos.expiry:
                try:
                    dte = dte_from_expiry(pos.expiry)
                    if dte <= 0.1 and now.hour >= 14:
                        log.info("EXPIRY EXIT: %s %s — 0DTE past 14:00 IST, gamma risk too high (dte=%.2f)",
                                 pos.direction, pos.symbol, dte)
                        if pos.is_spread:
                            self._exit_spread(pos, ltp, "EXPIRY_DAY_1400")
                        else:
                            self._exit_position(pos, ltp, "EXPIRY_DAY_1400")
                        continue
                except Exception:
                    pass

            # --- STRADDLE MONITORING: per-leg 50% SL + combined TP ---
            if pos.strategy == "omega_straddle":
                pair_sid = pos.straddle_pair_sid
                pair_pos = self.pm.get_position(pair_sid) if pair_sid else None

                # Per-leg SL: short sold option, SL if LTP rises 50% above entry
                if ltp >= pos.sl_price:
                    log.info("STRADDLE LEG SL: %s entry=₹%.2f ltp=₹%.2f sl=₹%.2f",
                             pos.symbol, pos.entry_price, ltp, pos.sl_price)
                    self._exit_position(pos, ltp, "STRADDLE_LEG_SL")
                    continue

                # Combined TP: both legs' premium decayed enough
                if pair_pos:
                    pair_ltp = 0.0
                    if self.live_feed:
                        pair_ltp = self.live_feed.get_ltp(pair_sid, pos.exchange_segment)
                    if pair_ltp <= 0:
                        pair_ltp = self.broker.get_ltp(pair_sid, pos.exchange_segment)
                    if pair_ltp > 0:
                        combined_now = ltp + pair_ltp
                        tp_target = getattr(pos, 'straddle_tp_target', 0)
                        if tp_target > 0 and combined_now <= tp_target:
                            log.info("STRADDLE TP: combined=₹%.2f <= target=₹%.2f (credit=₹%.2f)",
                                     combined_now, tp_target,
                                     getattr(pos, 'straddle_total_credit', 0))
                            self._exit_position(pos, ltp, "STRADDLE_COMBINED_TP")
                            self._exit_position(pair_pos, pair_ltp, "STRADDLE_COMBINED_TP")
                            continue

                # EOD exit: take whatever profit/loss at 15:00
                if now.hour >= 15:
                    log.info("STRADDLE EOD: %s closing at EOD, ltp=₹%.2f", pos.symbol, ltp)
                    self._exit_position(pos, ltp, "STRADDLE_EOD")
                    continue

                # Straddles skip directional trail — handled above
                continue

            if pos.is_spread and pos.hedge_security_id:
                try:
                    hedge_ltp = 0.0
                    if self.live_feed:
                        hedge_ltp = self.live_feed.get_ltp(pos.hedge_security_id, pos.exchange_segment)
                    if hedge_ltp <= 0:
                        hedge_ltp = self.broker.get_ltp(pos.hedge_security_id, pos.exchange_segment)
                    if hedge_ltp > 0:
                        pos.hedge_current_price = hedge_ltp
                    else:
                        log.warning("Hedge LTP=0 for %s (sid=%s) — spread SL blind",
                                    pos.hedge_trade_symbol, pos.hedge_security_id)
                except Exception as e:
                    log.warning("Hedge LTP fetch failed for %s: %s", pos.hedge_trade_symbol, e)

                spot = self._underlying_spot(pos.underlying)
                if pos.expiry and pos.net_credit > 0 and spot > 0 and pos.iv > 0:
                    try:
                        dte = dte_from_expiry(pos.expiry)
                        sell_g = compute_greeks(spot, pos.strike, dte, pos.iv, pos.option_type)
                        hedge_g = compute_greeks(spot, pos.hedge_strike, dte, pos.iv, pos.option_type)
                        current_net = ltp - pos.hedge_current_price
                        should_exit, exit_reason = should_exit_spread_by_greeks(
                            sell_g, hedge_g, pos.net_credit, current_net, dte, spot)
                        if should_exit:
                            log.info("GREEKS EXIT: %s %s reason=%s dte=%.1f theta=%.2f",
                                     pos.direction, pos.symbol, exit_reason, dte, sell_g.theta)
                            self._exit_spread(pos, ltp, exit_reason)
                            continue
                    except Exception as e:
                        log.debug("Greeks calc skipped for %s: %s", pos.symbol, e)

            hold_seconds = (now - pos.entry_time).total_seconds()
            hold_minutes = hold_seconds / 60

            profit_pct = ((ltp - pos.entry_price) / pos.entry_price * 100
                          if pos.is_long else
                          (pos.entry_price - ltp) / pos.entry_price * 100)
            pos.peak_profit_pct = max(pos.peak_profit_pct, profit_pct)

            _asset = getattr(pos, 'asset_type', 'options')
            if _asset == "equity":
                min_atr = pos.entry_price * MIN_EQUITY_ATR_PCT / 100
            else:
                min_atr = pos.entry_price * MIN_OPTION_ATR_PCT / 100
            premium_atr = max(pos.atr_value, min_atr) if pos.atr_value > 0 else min_atr
            is_bought_option = pos.direction == "LONG" and ("CE" in pos.symbol or "PE" in pos.symbol)
            if is_bought_option and _asset != "equity":
                premium_atr *= 1.3

            level_table = self._get_level_table(getattr(pos, 'asset_type', 'options'), pos.direction, is_spread=pos.is_spread)
            levels = level_table.get(pos.confidence, level_table["LOW"])
            past_all_levels = pos.max_dynamic_level > 0

            # Spreads: SL/TP on net premium only — no directional trail
            if pos.is_spread and pos.net_credit > 0 and pos.hedge_current_price <= 0:
                pos.hedge_current_price = pos.hedge_entry_price
            if pos.is_spread and pos.net_credit > 0 and pos.hedge_current_price > 0:
                net_premium = ltp - pos.hedge_current_price
                net_pnl_pct = (pos.net_credit - net_premium) / pos.net_credit * 100
                sl_pct = levels[0]["sl_pct"]
                if net_pnl_pct < -sl_pct:
                    log.info("SPREAD_SL: %s net_credit=%.2f net_now=%.2f loss=%.1f%% > %s%%",
                             pos.symbol, pos.net_credit, net_premium, net_pnl_pct, sl_pct)
                    self._exit_spread(pos, ltp, "SPREAD_NET_SL")
                    continue
                tp_pct = levels[min(pos.dynamic_level, len(levels)-1)]["tp_pct"]
                if net_pnl_pct >= tp_pct:
                    log.info("SPREAD_TP: %s net_credit=%.2f net_now=%.2f profit=%.1f%% >= %s%%",
                             pos.symbol, pos.net_credit, net_premium, net_pnl_pct, tp_pct)
                    self._exit_spread(pos, ltp, "SPREAD_NET_TP")
                    continue
                # Time-based TP: if profitable and within 30 min of close, take it
                if net_pnl_pct > 0 and now.hour >= 15 and now.minute >= 0:
                    log.info("SPREAD_TIME_TP: %s net_credit=%.2f net_now=%.2f profit=%.1f%% — EOD exit",
                             pos.symbol, pos.net_credit, net_premium, net_pnl_pct)
                    self._exit_spread(pos, ltp, "SPREAD_TIME_TP")
                    continue
                # Skip directional trail for spreads — net premium SL handles it
                new_trail = pos.trail_sl
                old_trail = pos.trail_sl
                trail_eval = {"detail": "", "r_multiple": 0, "tier": "", "peak": pos.peak_price, "sl": pos.trail_sl}
            else:
                india_vix_now = self._day_context.get("vix", {}).get("vix", 0) if self._day_context else 0
                trail_eval = self.re.evaluate_trail(
                    current_price=ltp,
                    entry_price=pos.entry_price,
                    existing_sl=pos.trail_sl,
                    direction=pos.direction,
                    peak_price=pos.peak_price,
                    atr_value=premium_atr,
                    hold_seconds=hold_seconds,
                    initial_sl=pos.sl_price,
                    india_vix=india_vix_now,
                )
                pos.peak_price = trail_eval["peak"]

                new_trail = trail_eval["sl"]
                old_trail = pos.trail_sl

            if hold_minutes < 15 and new_trail != old_trail:
                log.info("TRAIL DIAG: %s ltp=%.2f entry=%.2f trail %.2f→%.2f profit=%.1f%% R=%.2f %s hold=%.0fm detail=%s",
                         pos.symbol, ltp, pos.entry_price, old_trail, new_trail, profit_pct,
                         trail_eval.get("r_multiple", 0), trail_eval.get("tier", ""),
                         hold_minutes, trail_eval.get("detail", ""))

            # Early trail freeze removed — let trades breathe with wider trail widths instead

            if past_all_levels:
                tight_width = 4.0
                peak = pos.peak_price
                if pos.is_long:
                    atr_trail = round(peak - (tight_width * premium_atr), 2)
                    if atr_trail > new_trail:
                        new_trail = atr_trail
                else:
                    atr_trail = round(peak + (tight_width * premium_atr), 2)
                    if new_trail <= 0 or atr_trail < new_trail:
                        new_trail = atr_trail

            # --- PROFIT PROTECTION: if we were up 15%+, guarantee at least 5% profit ---
            if pos.peak_profit_pct >= 15.0 and not pos.breakeven_locked:
                min_profit_sl = pos.entry_price * (1.05 if pos.is_long else 0.95)
                if pos.is_long and new_trail < min_profit_sl:
                    new_trail = round(min_profit_sl, 2)
                elif not pos.is_long and (new_trail > min_profit_sl or new_trail <= 0):
                    new_trail = round(min_profit_sl, 2)

            # --- 1. BREAKEVEN LOCKDOWN ---
            if not pos.breakeven_locked and profit_pct >= BREAKEVEN_PROFIT_PCT:
                be_buffer = pos.entry_price * 0.03
                if pos.is_long:
                    be_price = round(pos.entry_price + be_buffer, 2)
                    if be_price > new_trail:
                        new_trail = be_price
                else:
                    be_price = round(pos.entry_price - be_buffer, 2)
                    if new_trail <= 0 or be_price < new_trail:
                        new_trail = be_price
                pos.breakeven_locked = True
                log.info("BREAKEVEN LOCKED: %s %s profit=%.1f%% → SL moved to %.2f (entry=%.2f, buffer=%.2f)",
                         pos.direction, pos.symbol, profit_pct, be_price, pos.entry_price, be_buffer)

            self.pm.update_trail_sl(pos.security_id, new_trail)

            if not self._sync_stop(pos, ltp, hold_seconds):
                continue

            if trail_eval["detail"]:
                log.info("Trail: %s %s hold=%.0fs pATR=%.2f profit=%.1f%% R=%.2f %s | %s",
                         pos.direction, pos.symbol, hold_seconds,
                         premium_atr, profit_pct,
                         trail_eval.get("r_multiple", 0), trail_eval.get("tier", ""),
                         trail_eval["detail"])

            # --- 2. SCALE-OUT IN 3 TRANCHES ---
            lot_size = self._get_lot_size(pos.symbol, pos.security_id, pos.exchange_segment)
            tranche_1_pct = {"HIGH": 10.0, "MEDIUM": 8.0, "LOW": 6.0}.get(pos.confidence, 6.0)
            tranche_2_pct = {"HIGH": 18.0, "MEDIUM": 14.0, "LOW": 10.0}.get(pos.confidence, 10.0)

            # a spread is only ever closed whole: a part exit would leave its bought leg behind
            if pos.is_spread:
                pass
            elif pos.tranche_exits == 0 and profit_pct >= tranche_1_pct:
                exit_qty = max(lot_size, (pos.quantity // 3) // lot_size * lot_size)
                if exit_qty < pos.quantity:
                    log.info("TRANCHE 1: %s %s profit=%.1f%% ≥ %.0f%% — exit %d of %d @ %.2f",
                             pos.direction, pos.symbol, profit_pct, tranche_1_pct,
                             exit_qty, pos.quantity, ltp)
                    if self._partial_exit(pos, exit_qty, ltp):
                        pos.tranche_exits = 1

            elif pos.tranche_exits == 1 and profit_pct >= tranche_2_pct:
                exit_qty = max(lot_size, (pos.quantity // 2) // lot_size * lot_size)
                if exit_qty < pos.quantity:
                    log.info("TRANCHE 2: %s %s profit=%.1f%% ≥ %.0f%% — exit %d of %d @ %.2f",
                             pos.direction, pos.symbol, profit_pct, tranche_2_pct,
                             exit_qty, pos.quantity, ltp)
                    if self._partial_exit(pos, exit_qty, ltp):
                        pos.tranche_exits = 2

            if self.pm.get_position(pos.security_id) is not pos:
                continue                         # the exchange's stop had sold it all

            # --- 3. TIME-DECAY TARGETS: disabled — let trades reach full TP ---
            effective_tp = pos.tp_price

            # --- GREED EXTENSION: disabled when dynamic levels handle escalation ---
            if past_all_levels and not pos.tp_extended and pos.confidence in ("HIGH", "MEDIUM"):
                greed_thresholds = {"HIGH": (15.0, 20.0), "MEDIUM": (10.0, 12.0)}
                check_pct, extend_pct = greed_thresholds[pos.confidence]
                if profit_pct >= check_pct:
                    if pos.is_long:
                        new_tp = round(pos.entry_price * (1 + extend_pct / 100), 2)
                    else:
                        new_tp = round(pos.entry_price * (1 - extend_pct / 100), 2)
                    log.info("GREED EXTEND: %s %s profit=%.1f%% ≥ %.0f%% → TP %.2f → %.2f (+%.0f%%)",
                             pos.confidence, pos.symbol, profit_pct, check_pct, pos.tp_price, new_tp, extend_pct)
                    pos.tp_price = new_tp
                    effective_tp = new_tp
                    pos.tp_extended = True

            # --- 4. MOMENTUM HOLD: only in ATR trail mode, not during level-ups ---
            tp_hit = self._check_tp_hit(pos, ltp, effective_tp)
            if tp_hit and past_all_levels and profit_pct > pos.peak_profit_pct - 0.3:
                if hold_minutes < 120:
                    log.info("MOMENTUM HOLD: %s %s profit=%.1f%% (peak=%.1f%%) — still climbing, delaying TP",
                             pos.direction, pos.symbol, profit_pct, pos.peak_profit_pct)
                    tp_hit = False

            # --- STAGNATION EXIT: disabled — let trades breathe ---

            # --- DUAL-DOMAIN EXIT: underlying trail + option catastrophe ---
            if not pos.is_spread and pos.underlying and pos.underlying_entry_price > 0:
                u_ltp = self._underlying_spot(pos.underlying)
                if u_ltp > 0:
                    u_atr = pos.atr_value * (pos.underlying_entry_price / max(pos.entry_price, 1))
                    dual = self.re.evaluate_dual_domain_trail(
                        option_price=ltp,
                        option_entry=pos.entry_price,
                        underlying_price=u_ltp,
                        underlying_entry=pos.underlying_entry_price,
                        direction=pos.direction,
                        option_sl=pos.trail_sl,
                        underlying_peak=pos.underlying_peak_price,
                        underlying_atr=u_atr,
                        hold_seconds=hold_seconds,
                    )
                    pos.underlying_peak_price = dual["underlying_peak"]
                    if dual["exit"]:
                        log.info("DUAL_DOMAIN_EXIT: %s %s — %s", pos.direction, pos.symbol, dual["reason"])
                        self._exit_position(pos, ltp, f"DUAL_DOMAIN_{dual['domain'].upper()}")
                        continue

            # --- DELTA-BASED EXIT: abandon far-OTM, book deep-ITM ---
            if (not pos.is_spread and pos.asset_type == "options"
                    and pos.expiry and pos.strike > 0 and pos.underlying):
                try:
                    _spot = self._underlying_spot(pos.underlying)
                    if _spot > 0:
                        _dte = dte_from_expiry(pos.expiry)
                        _iv = pos.iv if pos.iv > 0 else 15.0
                        _g = compute_greeks(_spot, pos.strike, _dte, _iv, pos.option_type)
                        _abs_delta = abs(_g.delta)
                        if pos.is_long:
                            if _abs_delta < 0.20 and hold_minutes > 30:
                                log.info("DELTA ABANDON: %s %s delta=%.3f < 0.20 — too far OTM to recover",
                                         pos.direction, pos.symbol, _g.delta)
                                self._exit_position(pos, ltp, "DELTA_ABANDON")
                                continue
                            if _abs_delta > 0.80 and hold_minutes > 15:
                                log.info("DELTA DEEP ITM: %s %s delta=%.3f > 0.80 — booking ITM profit",
                                         pos.direction, pos.symbol, _g.delta)
                                self._exit_position(pos, ltp, "DELTA_DEEP_ITM_TP")
                                continue
                        else:
                            if _abs_delta > 0.80 and hold_minutes > 30:
                                log.info("DELTA ABANDON: %s %s delta=%.3f > 0.80 — short going deep ITM, cut loss",
                                         pos.direction, pos.symbol, _g.delta)
                                self._exit_position(pos, ltp, "DELTA_ABANDON")
                                continue
                            if _abs_delta < 0.20 and hold_minutes > 15:
                                log.info("DELTA DEEP OTM: %s %s delta=%.3f < 0.20 — short decayed, booking profit",
                                         pos.direction, pos.symbol, _g.delta)
                                self._exit_position(pos, ltp, "DELTA_DEEP_OTM_TP")
                                continue
                except Exception as e:
                    log.debug("Delta exit check failed for %s: %s", pos.symbol, e)

            # --- EXIT CHECKS ---
            # Spreads use net-premium SL only (handled above), skip individual leg trail SL
            if pos.is_sl_hit and not pos.is_spread and hold_seconds >= SL_GRACE_SECONDS:
                log.info("SL HIT: %s %s @ %.2f (SL=%.2f) pnl=%.1f%% hold=%.0fs level=L%d",
                         pos.direction, pos.symbol, ltp, pos.trail_sl, profit_pct, hold_seconds, pos.dynamic_level)
                self._exit_position(pos, ltp, "TRAIL_SL")
            elif pos.is_sl_hit and not pos.is_spread and hold_seconds < SL_GRACE_SECONDS:
                log.info("SL GRACE: %s %s SL hit at %.2f but hold=%.0fs < %ds grace — holding",
                         pos.direction, pos.symbol, ltp, hold_seconds, SL_GRACE_SECONDS)

            elif tp_hit:
                level_table = self._get_level_table(getattr(pos, 'asset_type', 'options'), pos.direction, is_spread=pos.is_spread)
                levels = level_table.get(pos.confidence, level_table["LOW"])
                start_level = pos.dynamic_level
                jumped = False
                while pos.dynamic_level < len(levels):
                    next_level = levels[pos.dynamic_level]
                    new_tp_pct = next_level["tp_pct"]
                    if pos.is_long:
                        candidate_tp = round(pos.entry_price * (1 + new_tp_pct / 100), 2)
                    else:
                        candidate_tp = round(pos.entry_price * (1 - new_tp_pct / 100), 2)
                    past_this = (ltp >= candidate_tp) if pos.is_long else (ltp <= candidate_tp)
                    new_sl = pos.tp_price
                    pos.sl_price = new_sl
                    pos.trail_sl = new_sl
                    pos.tp_price = candidate_tp
                    pos.dynamic_level += 1
                    jumped = True
                    if not past_this:
                        break

                if jumped:
                    self.pm.update_trail_sl(pos.security_id, pos.trail_sl)
                    sl_pct_actual = abs(pos.trail_sl - pos.entry_price) / pos.entry_price * 100
                    tp_pct_actual = abs(pos.tp_price - pos.entry_price) / pos.entry_price * 100
                    if pos.dynamic_level - start_level > 1:
                        log.info("MULTI-LEVEL JUMP: %s %s L%d→L%d profit=%.1f%% | SL=%.2f (%.1f%%) TP=%.2f (%.1f%%)",
                                 pos.direction, pos.symbol, start_level, pos.dynamic_level,
                                 profit_pct, pos.trail_sl, sl_pct_actual, pos.tp_price, tp_pct_actual)
                    else:
                        log.info("LEVEL UP: %s %s L%d→L%d profit=%.1f%% | SL=%.2f (%.1f%%) TP=%.2f (%.1f%%)",
                                 pos.direction, pos.symbol, start_level, pos.dynamic_level,
                                 profit_pct, pos.trail_sl, sl_pct_actual, pos.tp_price, tp_pct_actual)
                    self._tell_still_open(pos, ltp, f"moved up to level {pos.dynamic_level}")
                    try:
                        db = OmegaDB.get()
                        db.update_position(
                            security_id=pos.security_id,
                            sl_price=pos.sl_price, trail_sl=pos.trail_sl,
                            tp_price=pos.tp_price, dynamic_level=pos.dynamic_level,
                        )
                    except Exception as e:
                        log.warning("DB level-up update failed: %s", e)

                if pos.dynamic_level >= len(levels) and self._check_tp_hit(pos, ltp, pos.tp_price):
                    pos.tp_price = 0
                    pos.max_dynamic_level = pos.dynamic_level
                    log.info("ATR TRAIL MODE: %s %s passed L%d (profit=%.1f%%) — no more levels, ATR 1.5x trailing",
                             pos.direction, pos.symbol, pos.dynamic_level, profit_pct)
                    self._tell_still_open(pos, ltp, f"passed level {pos.dynamic_level}, the last one")

            elif not pos.is_spread and self._is_sl_skipped(pos, ltp):
                log.critical("SL-SKIP FREEFALL: %s %s LTP=%.2f fell past SL=%.2f — "
                             "emergency exit at LTP-1%%",
                             pos.direction, pos.symbol, ltp, pos.trail_sl)
                self._exit_position(pos, ltp, "SL_SKIP_EMERGENCY")

    _INDEX_SEC_IDS = {"NIFTY": "13", "BANKNIFTY": "25", "SENSEX": "51",
                      "FINNIFTY": "27", "BANKEX": "12"}

    def _underlying_spot(self, underlying: str) -> float:
        sec_id = self._INDEX_SEC_IDS.get((underlying or "").upper())
        if not sec_id:
            return 0.0
        try:
            if self.live_feed:
                return self.live_feed.get_ltp(sec_id, "IDX_I")
        except Exception:
            pass
        return 0.0

    def _check_tp_hit(self, pos, ltp: float, decayed_tp: float) -> bool:
        if decayed_tp <= 0 or ltp <= 0:
            return False
        if pos.direction == "LONG":
            return ltp >= decayed_tp
        return ltp <= decayed_tp

    def _entry_lot_size(self, inst_name: str) -> int:
        """Lot for a new trade: the daily contract file first, then instruments.yaml."""
        configured = self.instruments.get(inst_name, {}).get("lot_size", 65)
        resolve = getattr(self.option_chain, "resolve_lot_size", None)
        lot = resolve(inst_name, fallback=configured) if resolve else configured
        if lot != configured:
            log.info("LOT SIZE: %s contract file=%d (config=%d), using the file",
                     inst_name, lot, configured)
        return lot

    def _get_lot_size(self, symbol: str, security_id: str = "",
                      exchange_segment: str = "") -> int:
        """Lot of a contract already held."""
        master = getattr(self.option_chain, "_instrument_master", None)
        lot = master.contract_lot(security_id, exchange_segment) if master and security_id else 0
        if lot > 0:
            return lot
        upper = symbol.upper()
        # longest name first: "NIFTY" is also inside "BANKNIFTY"
        for name in sorted(self.instruments, key=len, reverse=True):
            if name.upper() in upper:
                return self.instruments[name].get("lot_size", 65)
        return 65

    allow_new_spreads = True   # set from settings; open spreads are managed either way
    experience = None          # memory of similar trades (core/experience.py); advice only
    breakout = None            # trial without orders (core/breakout.py); records only
    second_lot = None          # paper experiment (core/second_lot.py); records only, never trades

    def _sell_now(self, pos: Position, quantity: int, price: float, tag: str) -> OrderState:
        """Send the exit order and report what was really filled. Nothing filled means nothing may be booked."""
        order = Signal(strategy=pos.strategy, symbol=pos.symbol, security_id=pos.security_id,
                       exchange_segment=pos.exchange_segment, side="EXIT", quantity=quantity,
                       price=price if self.mode == "paper" else 0,      # live orders are priced from a fresh quote
                       tag=f"{pos.strategy}_{pos.symbol}_{int(time.time())}_{tag}")
        resp = self.om.place_exit(order, pos.direction)
        done = self.om.settle(resp, quantity, price) if resp else OrderState()
        if done is None or done.sold < quantity:
            log.error("EXIT INCOMPLETE: %s, %s of %d filled", pos.symbol, done.sold if done else "unknown", quantity)
            self._warn_not_sold(pos, "The exit order was not fully filled.")
        return done or OrderState()

    def _warn_not_sold(self, pos: Position, why: str) -> None:
        if time.time() >= self._stop_told.get(pos.security_id, 0):
            self._stop_told[pos.security_id] = time.time() + 600
            self.tg.send(f"NOT SOLD YET: {pos.symbol}\n{why} The bot keeps trying. "
                         "Please check the order in the Dhan app.")

    def _place_exit_at(self, exit_signal: Signal, direction: str, ltp: float) -> float:
        """Send an exit and return the price to book: the fill, or ltp without one.

        Paper fills start from ltp and add the slippage model. Live orders keep
        price=0, so the order manager prices them from a fresh quote.
        """
        if self.mode == "paper":
            exit_signal.price = ltp
        resp = self.om.place_exit(exit_signal, direction)
        fill = getattr(resp, "fill_price", 0)
        return fill if isinstance(fill, (int, float)) and fill > 0 else ltp

    # ── the stop order resting at the exchange ─────────────────────────
    # It and the bot can both sell the same trade. So: one stop at most, at the level the bot itself
    # acts on, and never a sale by the bot before that stop is known to be gone.
    def _sync_stop(self, pos: Position, ltp: float, hold_seconds: float) -> bool:
        """Keep the exchange's stop where the bot would sell. False if that stop has sold the trade."""
        if pos.is_spread or not pos.is_long or pos.asset_type not in ("options", "stock_options"):
            return True
        now = time.time()
        if pos.sl_order_id and (ltp <= pos.stop_level or now >= self._stop_check.get(pos.security_id, 0)):
            self._stop_check[pos.security_id] = now + STOP_CHECK_SEC
            state = self.om.order_state(pos.sl_order_id)
            if state and state.sold:
                return not self._exit_position(pos, ltp, "TRAIL_SL")
            if state and state.gone:             # refused, expired, or lost in a restart
                pos.sl_order_id, pos.stop_level = "", 0.0
        delayed = hold_seconds < SL_GRACE_SECONDS
        level = round(pos.entry_price * (1 - SAFETY_STOP_PCT / 100), 2) if delayed else pos.trail_sl
        if level <= 0 or ltp <= level or (pos.sl_order_id and level == pos.stop_level):
            return True                          # at or below the level, the bot's own check sells
        if now < self._stop_retry.get(pos.security_id, 0):
            return True
        if pos.sl_order_id:
            state = self.om.end_order(pos.sl_order_id)
            if state is None:
                self._stop_retry[pos.security_id] = now + STOP_RETRY_SEC
                return True
            if state.sold:
                return not self._exit_position(pos, ltp, "TRAIL_SL")
            pos.sl_order_id, pos.stop_level = "", 0.0
        resp = self.om.place_sl_limit(
            security_id=pos.security_id, exchange_segment=pos.exchange_segment, direction=pos.direction,
            quantity=pos.quantity, trigger_price=level, buffer_pct=10.0 if delayed else 2.0)
        if resp and resp.order_id and resp.status != "REJECTED":
            pos.sl_order_id, pos.stop_level = resp.order_id, level
        else:
            self._stop_retry[pos.security_id] = now + STOP_RETRY_SEC
            log.error("No stop at the exchange for %s, trying again in %ds", pos.symbol, STOP_RETRY_SEC)
        return True

    def _clear_stop(self, pos: Position):
        """Before the bot sells: what the exchange's stop already sold, or None if that is not known yet."""
        if not pos.sl_order_id:
            return OrderState()
        state = self.om.end_order(pos.sl_order_id)
        if state is None:
            log.error("NOT SOLD YET: %s, the exchange has not confirmed that its stop order is cancelled", pos.symbol)
            self._warn_not_sold(pos, "The exchange has not confirmed that its stop order is cancelled.")
        return state

    def _partial_exit(self, pos, exit_qty: int, price: float) -> bool:
        with self._exit_lock:
            return self._sell_part(pos, exit_qty, price)

    def _sell_part(self, pos, exit_qty: int, price: float) -> bool:
        if self.pm.get_position(pos.security_id) is not pos:
            return False
        stop = self._clear_stop(pos)
        if stop is None:
            return False
        if stop.sold:
            self._exit_position(pos, price, "TRAIL_SL")
            return False
        pos.sl_order_id, pos.stop_level = "", 0.0     # the next round places one for what is left
        done = self._sell_now(pos, exit_qty, price, "partial")
        if not done.sold:
            return False
        self._book_part(pos, done.sold, done.price, "PARTIAL_TP")
        return True

    def _book_part(self, pos, exit_qty: int, price: float, reason: str) -> None:
        pos.quantity -= exit_qty
        pos.partial_exit_done = True
        trade = self.pm.record_partial_exit(pos, exit_qty, price, reason)
        if self.second_lot:
            self.second_lot.bot_sold(pos, exit_qty, price, reason)
        charges = leg_charges(pos.entry_price, price, exit_qty, pos.is_long)
        trade.apply_charges(charges)
        pos.partial_pnl -= charges
        pnl = trade.pnl

        if self.guardrails:
            self.guardrails.release_allocation(pos.symbol, pos.entry_price * exit_qty)
        if self.wallet:
            margin_released = pos.entry_price * exit_qty
            self.wallet.release_margin(margin_released, pnl, pos.symbol, reason)

        try:
            OmegaDB.get().record_trade(
                symbol=trade.symbol, direction=trade.direction,
                option_type=trade.option_type, quantity=trade.quantity,
                entry_price=trade.entry_price, exit_price=trade.exit_price,
                pnl=trade.pnl, entry_time=trade.entry_time.isoformat(),
                exit_time=trade.exit_time.isoformat(),
                exit_reason=trade.exit_reason, strategy=pos.strategy,
                balance_after=self.wallet.balance if self.wallet else 0,
                signal_confidence=pos.confidence, charges=trade.charges,
                security_id=pos.security_id)
        except Exception as e:
            log.warning("DB partial exit record failed: %s", e)

        self.tg.sl_hit(pos.symbol, round(pnl, 2), reason=reason,
                       entry=pos.entry_price, exit_price=price,
                       duration=f"partial {exit_qty}qty")

        log.info("PARTIAL EXIT done: %s pnl=₹%.2f, remaining qty=%d",
                 pos.symbol, pnl, pos.quantity)

    def _is_sl_skipped(self, pos, ltp: float) -> bool:
        active_sl = pos.trail_sl if pos.trail_sl > 0 else pos.sl_price
        if active_sl <= 0 or ltp <= 0:
            return False
        if pos.direction == "LONG":
            gap_pct = (active_sl - ltp) / active_sl * 100 if active_sl > 0 else 0
            return ltp < active_sl and gap_pct > 3.0
        else:
            gap_pct = (ltp - active_sl) / active_sl * 100 if active_sl > 0 else 0
            return ltp > active_sl and gap_pct > 3.0

    def close_manually(self, pos: Position, reason: str) -> float:
        """Close one position from the dashboard. Returns the exit price used."""
        ltp = self.live_feed.get_ltp(pos.security_id, pos.exchange_segment) if self.live_feed else 0
        if ltp <= 0:
            ltp = self.broker.get_ltp(pos.security_id, pos.exchange_segment)
        if ltp <= 0:
            ltp = pos.current_price if pos.current_price > 0 else pos.entry_price
        if pos.is_spread:
            self._exit_spread(pos, ltp, reason)
        elif not self._exit_position(pos, ltp, reason):
            raise RuntimeError("not fully sold yet, the bot keeps trying")
        return ltp

    def square_off_all(self) -> None:
        if not self.pm.open_positions:
            return
        log.info("SQUARE OFF: closing %d positions", self.pm.open_count)
        for pos in self.pm.open_positions:
            ltp = self.broker.get_ltp(pos.security_id, pos.exchange_segment)
            if ltp <= 0:
                ltp = pos.current_price if pos.current_price > 0 else pos.entry_price
            if pos.is_spread:
                self._exit_spread(pos, ltp, "SQUARE_OFF")
            else:
                self._exit_position(pos, ltp, "SQUARE_OFF")

    def _tell_still_open(self, pos, ltp: float, what: str) -> None:
        """A stop that moved is not a sale: say so, with the profit so far."""
        gain = (ltp - pos.entry_price) * pos.quantity * (1 if pos.direction == "LONG" else -1)
        self.tg.send(f"STILL OPEN: {pos.symbol} {what}\nProfit so far: Rs.{gain:+,.2f} before charges"
                     f"\nEntry {pos.entry_price:.2f}, now {ltp:.2f}, stop now {pos.trail_sl:.2f}")

    def _exit_position(self, pos: Position, price: float, reason: str) -> bool:
        """Sell and book the trade. False if it is still open."""
        with self._exit_lock:             # the dashboard's close button runs beside the main loop
            return self._sell_all(pos, price, reason)

    def _sell_all(self, pos: Position, price: float, reason: str) -> bool:
        if self.pm.get_position(pos.security_id) is not pos:
            return True                   # already sold
        stop = self._clear_stop(pos)
        if stop is None:
            return False
        left = max(pos.quantity - stop.sold, 0)
        _asset = getattr(pos, 'asset_type', 'options')
        if _asset == "equity" and getattr(self, 'equity_broker', None):
            from core.broker_base import Order as BrokerOrder
            txn_type = "SELL" if pos.direction == "LONG" else "BUY"
            order_ref = f"OM-X{pos.symbol[:6]}-{int(time.time()) % 100000:05d}"
            order = BrokerOrder(
                security_id=pos.symbol,
                exchange_segment="NSE_EQ",
                transaction_type=txn_type,
                quantity=pos.quantity,
                order_type="MARKET",
                product_type="CNC",
                price=0,
                tag=order_ref,
            )
            try:
                resp = self.equity_broker.place_order(order)
                log.info("GROWW EXIT: %s %s qty=%d reason=%s → %s",
                         txn_type, pos.symbol, pos.quantity, reason,
                         resp.status if resp else "NO_RESP")
            except Exception as e:
                log.error("GROWW EXIT FAILED: %s %s — %s", pos.symbol, reason, e)
        else:
            done = self._sell_now(pos, left, price, reason.lower()) if left else OrderState()
            if stop.sold:
                log.warning("STOP FILLED: the exchange sold %d of %d %s at %.2f",
                            stop.sold, pos.quantity, pos.symbol, stop.price)
            sold = stop.sold + done.sold
            if sold:
                price = round((stop.price * stop.sold + done.price * done.sold) / sold, 2)
            if sold < pos.quantity:
                pos.sl_order_id, pos.stop_level = "", 0.0       # finished; the next round places a new one
                if sold:
                    self._book_part(pos, sold, price, reason)
                return False
        trade = self.pm.close_position(pos.security_id, price, reason)
        if trade:
            if self.second_lot:
                self.second_lot.bot_sold(pos, pos.quantity, price, reason)
            if _asset != "equity":
                trade.apply_charges(leg_charges(pos.entry_price, price, pos.quantity, pos.is_long))
            if trade.pnl >= 0:
                self._consecutive_losses = 0
                self._consecutive_wins += 1
            else:
                self._consecutive_wins = 0
                self._consecutive_losses += 1
                self._last_loss_time = time.time()
                underlying = self._resolve_instrument(pos.symbol) or pos.symbol
                self._symbol_loss_cooldown[underlying] = time.time()
                log.info("SYMBOL COOLDOWN SET: %s — 30-min block on %s after ₹%.0f loss",
                         pos.symbol, underlying, trade.pnl)
                if self._consecutive_losses >= 4:
                    log.warning("LOSS RECOVERY SEVERE: %d consecutive losses — next: 1/3 size, score>=60, 15-min cooldown, MEDIUM/HIGH only",
                                self._consecutive_losses)
                elif self._consecutive_losses >= 2:
                    log.warning("LOSS RECOVERY: %d consecutive losses — 15-min cooldown, MEDIUM/HIGH only, score>=55",
                                self._consecutive_losses)
            if reason in ("TRAIL_SL", "SL_SKIP_EMERGENCY") and trade.pnl < 0:
                self.re.record_symbol_sl(pos.symbol)
            if self.guardrails:
                est_margin = pos.entry_price * pos.quantity
                self.guardrails.release_allocation(pos.symbol, est_margin)
            if self.wallet:
                margin = pos.entry_price * pos.quantity
                self.wallet.release_margin(margin, trade.pnl, pos.symbol, reason)
            try:
                db = OmegaDB.get()
                ctx = self._signal_context.get(pos.symbol, self._signal_context.get(pos.security_id, {}))
                hold_min = 0
                try:
                    hold_min = (trade.exit_time - trade.entry_time).total_seconds() / 60
                except Exception:
                    pass
                db.record_trade(
                    symbol=trade.symbol, direction=trade.direction,
                    option_type=trade.option_type, quantity=trade.quantity,
                    entry_price=trade.entry_price, exit_price=trade.exit_price,
                    pnl=trade.pnl,
                    entry_time=trade.entry_time.isoformat(),
                    exit_time=trade.exit_time.isoformat(),
                    exit_reason=reason, strategy=pos.strategy,
                    balance_after=self.wallet.balance if self.wallet else 0,
                    signal_score=ctx.get("signal_score", 0),
                    signal_confidence=ctx.get("signal_confidence", pos.confidence),
                    volatility_regime=ctx.get("volatility_regime", "NORMAL"),
                    adx_value=ctx.get("adx_value", 0),
                    rsi_value=ctx.get("rsi_value", 50),
                    atr_value=ctx.get("atr_value", 0),
                    volume_ratio=ctx.get("volume_ratio", 1.0),
                    supertrend_dir=ctx.get("supertrend_dir", ""),
                    vwap_position=ctx.get("vwap_position", ""),
                    hold_minutes=hold_min,
                    r_multiple=pos.r_multiple(trade.pnl + pos.partial_pnl),
                    ensemble_regime=ctx.get("ensemble_regime", ""),
                    ensemble_confidence=ctx.get("ensemble_confidence", 0),
                    regime_aligned=ctx.get("regime_aligned", 1),
                    charges=trade.charges, security_id=pos.security_id,
                )
                db.delete_position(pos.security_id)
            except Exception as e:
                log.warning("DB trade record failed: %s", e)
            duration = ""
            if hasattr(trade, "entry_time") and hasattr(trade, "exit_time"):
                try:
                    dur = trade.exit_time - trade.entry_time
                    mins = int(dur.total_seconds() // 60)
                    if mins >= 60:
                        duration = f"{mins // 60}h {mins % 60}m"
                    else:
                        duration = f"{mins}m"
                except Exception:
                    pass
            self.tg.sl_hit(
                trade.symbol, trade.pnl,
                reason=reason,
                entry=pos.entry_price,
                exit_price=price,
                duration=duration,
            )
            self._record_to_memory(pos, trade, reason)
        return True

    def _record_to_memory(self, pos: Position, trade, reason: str) -> None:
        if not self.memory:
            return
        try:
            ctx = self._signal_context.pop(pos.symbol, {})
            pnl = trade.pnl + pos.partial_pnl
            r_multiple = pos.r_multiple(pnl)
            trade_ctx = self.memory.build_trade_context(
                symbol=pos.symbol, direction=pos.direction,
                option_type=pos.option_type,
                entry_price=pos.entry_price, exit_price=trade.exit_price,
                sl_price=pos.initial_sl, pnl=pnl,
                entry_time=pos.entry_time, exit_time=trade.exit_time,
                exit_reason=reason, quantity=pos.original_quantity, r_multiple=r_multiple,
                signal_score=ctx.get("signal_score", 0),
                signal_confidence=ctx.get("signal_confidence", "LOW"),
                adx_value=ctx.get("adx_value", 0),
                vwap_position=ctx.get("vwap_position", "UNKNOWN"),
                supertrend_dir=ctx.get("supertrend_dir", "UNKNOWN"),
                volume_ratio=ctx.get("volume_ratio", 1.0),
                atr_value=ctx.get("atr_value", 0),
                strategy=pos.strategy,
                volatility_regime=ctx.get("volatility_regime", "NORMAL"),
            )
            self.memory.record_trade(trade_ctx)

            if self.ml_engine:
                try:
                    self.ml_engine.record_trade_outcome(
                        signal_id=pos.ml_signal_id or None, symbol=pos.symbol,
                        direction="SHORT_SPREAD" if pos.is_spread else pos.direction,
                        entry_price=pos.entry_price, exit_price=trade.exit_price, pnl=pnl,
                        exit_reason=reason, r_multiple=r_multiple,
                        hold_seconds=(trade.exit_time - pos.entry_time).total_seconds())
                except Exception as e:
                    log.warning("ML outcome recording failed: %s", e)

            if self.memory.trade_count % 10 == 0:
                self.memory.analyze_patterns()
                health = self.memory.get_health_report()
                if health["status"] in ("CRITICAL", "DEGRADED"):
                    self.tg.error("MEMORY_HEALTH",
                                  Exception(f"System health: {health['status']} — "
                                            f"{'; '.join(health['alerts'])}"))

            if self.memory.trade_count % 5 == 0:
                try:
                    from core.analytics import load_trades, compute_analytics, get_edge_summary
                    all_trades = load_trades()
                    analytics = compute_analytics(all_trades)
                    edge = get_edge_summary(analytics)
                    o = analytics["overall"]
                    log.info("ANALYTICS [%d trades]: WR=%.1f%% PF=%.2f Exp=₹%.0f MaxDD=₹%.0f | Edge: %s profitable, %s unprofitable",
                             o["total_trades"], o["win_rate"], o["profit_factor"], o["expectancy"],
                             o["max_drawdown"],
                             edge["profitable"][0]["filter"] if edge["profitable"] else "none",
                             edge["unprofitable"][0]["filter"] if edge["unprofitable"] else "none")
                except Exception:
                    pass
        except Exception as e:
            log.error("Failed to record trade to memory: %s", e)

    def auto_select_instrument(self) -> str | None:
        from core.signal_generator import calc_adx, calc_atr, SignalGenerator
        scores = []
        for name in self.instruments:
            adx_val = 25.0
            vol_rank = 0.5
            try:
                sg = SignalGenerator(self.instruments, poll_interval=5)
                candles = sg.fetch_candles(name)
                if candles and len(candles) > 20:
                    adx_vals = calc_adx(candles, 14)
                    adx_val = adx_vals[-1] if adx_vals else 25.0
                    atr_vals = calc_atr(candles, 14)
                    atr_pct = (atr_vals[-1] / candles[-1].close * 100) if candles[-1].close > 0 and atr_vals[-1] > 0 else 0.5
                    vol_rank = min(atr_pct / 2.0, 1.0)
            except Exception:
                pass
            scores.append(self.ins_sel.score(
                name=name,
                adx=adx_val,
                volume_rank=vol_rank,
                iv_percentile=40.0,
                spread_pct=0.3,
            ))
        if scores:
            best = self.ins_sel.select_best(scores)
            return best.name
        return None

    def _resolve_instrument(self, symbol: str) -> str | None:
        upper = symbol.upper()
        if upper in self.instruments:
            return upper
        best, best_len = None, 0
        for name in self.instruments:
            if name in upper and len(name) > best_len:
                best, best_len = name, len(name)
        return best

    def _compute_atm_strike(self, inst_name: str, strike_step: int) -> int:
        cfg = self.instruments.get(inst_name, {})
        sec_id = cfg.get("dhan_security_id", "")
        exchange = "NSE_FNO" if cfg.get("exchange") == "NSE" else "BSE_FNO"
        try:
            ltp = self.broker.get_ltp(sec_id, exchange)
            if ltp > 0:
                return round(ltp / strike_step) * strike_step
        except Exception:
            pass
        return 0

    def _lookup_security_id(self, option_symbol: str, exchange_segment: str) -> str:
        return option_symbol

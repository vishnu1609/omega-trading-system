"""
Pre-Trade Guardrails — 15 Scenario Stress-Test Framework

Every signal passes through these checks BEFORE reaching the risk engine.
Any guardrail failure = signal rejected with a logged reason.

Categories:
  1. Capital Allocation & Concurrency (Scenarios 1-4)
  2. Data Infrastructure (Scenarios 5-6)
  3. Volatility & Indicator Regimes (Scenarios 7-9)
  4. Derivative & Instrument Mechanics (Scenarios 10-12)
  5. Risk Architecture (Scenarios 13-15)
"""
from __future__ import annotations

import logging
from datetime import datetime, time as dt_time
from zoneinfo import ZoneInfo

log = logging.getLogger(__name__)
IST = ZoneInfo("Asia/Kolkata")

EXPIRY_DAYS = {
    "NIFTY": 1,       # Tuesday = weekday 1 (weekly expiry moved from Thu→Tue, Sep 2025 SEBI circular)
    "BANKNIFTY": -1,   # Monthly only (last Tuesday) — weekly discontinued Nov 2024; -1 = use calendar
    "FINNIFTY": -1,    # Monthly only — weekly discontinued Nov 2024; -1 = use calendar
    "SENSEX": 4,      # Friday = weekday 4 (weekly expiry — only BSE weekly left)
    "BANKEX": -1,      # Monthly only — weekly discontinued Nov 2024; -1 = use calendar
}

SECTOR_NSE = {"NIFTY", "BANKNIFTY", "FINNIFTY", "SENSEX", "BANKEX",
              "NIFTY_FUT", "BANKNIFTY_FUT"}

INDEX_SYMBOLS = {"NIFTY", "BANKNIFTY", "FINNIFTY", "SENSEX", "BANKEX"}


class GuardrailResult:
    __slots__ = ("passed", "reason", "guardrail")

    def __init__(self, passed: bool, reason: str = "", guardrail: str = ""):
        self.passed = passed
        self.reason = reason
        self.guardrail = guardrail

    def __bool__(self) -> bool:
        return self.passed


PASS = GuardrailResult(True)


class Guardrails:
    def __init__(
        self,
        capital: float = 100_000,
        max_risk_per_trade_pct: float = 2.0,
        nse_allocation_cap: float = 0.70,
        adx_min_threshold: float = 18.0,
        vwap_warmup_time: str = "09:30",
        candle_max_staleness_sec: float = 330,
        expiry_day_cutoff: str = "12:30",
        event_blackout_minutes_before: int = 15,
        event_blackout_minutes_after: int = 30,
        step_trail_breakeven_pct: float = 20.0,
        step_trail_lock_pct: float = 40.0,
        step_trail_tight_pct: float = 60.0,
        chop_lockout_start: str = "10:00",
        chop_lockout_end: str = "13:15",
        chop_lockout_min_score: float = 53.0,
    ):
        self.capital = capital
        self.max_risk_per_trade_pct = max_risk_per_trade_pct
        self.nse_cap = nse_allocation_cap
        self.adx_min = adx_min_threshold

        h, m = map(int, vwap_warmup_time.split(":"))
        self.vwap_warmup = dt_time(h, m, tzinfo=IST)

        self.candle_max_stale = candle_max_staleness_sec

        eh, em = map(int, expiry_day_cutoff.split(":"))
        self.expiry_cutoff = dt_time(eh, em, tzinfo=IST)  # default 13:30 (research: no 0DTE after 1:30 PM)

        self.event_before = event_blackout_minutes_before
        self.event_after = event_blackout_minutes_after

        self.step_breakeven = step_trail_breakeven_pct
        self.step_lock = step_trail_lock_pct
        self.step_tight = step_trail_tight_pct

        ch_s, cm_s = map(int, chop_lockout_start.split(":"))
        ch_e, cm_e = map(int, chop_lockout_end.split(":"))
        self.chop_start = dt_time(ch_s, cm_s, tzinfo=IST)
        self.chop_end = dt_time(ch_e, cm_e, tzinfo=IST)
        self.chop_min_score = chop_lockout_min_score

        self._event_blackouts: list[datetime] = []
        self._allocated_nse: float = 0.0
        self._recent_index_signals: dict[str, str] = {}

    # ── Scenario 1: Capital Allocation Caps (time-aware) ────────────────

    def check_sector_allocation(self, symbol: str,
                                estimated_margin: float) -> GuardrailResult:
        cap = self.capital * self.nse_cap
        if self._allocated_nse + estimated_margin > cap:
            return GuardrailResult(
                False,
                f"Allocation cap ₹{cap:,.0f} ({self.nse_cap:.0%}) would be exceeded "
                f"(current: ₹{self._allocated_nse:,.0f} + ₹{estimated_margin:,.0f})",
                "sector_allocation",
            )
        return PASS

    def record_allocation(self, symbol: str, margin: float) -> None:
        self._allocated_nse += margin

    def release_allocation(self, symbol: str, margin: float) -> None:
        self._allocated_nse = max(0, self._allocated_nse - margin)

    # ── Scenario 2: Per-Trade Risk Cap ───────────────────────────────────

    def check_per_trade_risk(self, entry_price: float, sl_price: float,
                             quantity: int) -> GuardrailResult:
        if entry_price <= 0 or sl_price <= 0:
            return PASS
        risk = abs(entry_price - sl_price) * quantity
        max_risk = self.capital * self.max_risk_per_trade_pct / 100
        if risk > max_risk:
            return GuardrailResult(
                False,
                f"Trade risk ₹{risk:,.0f} exceeds {self.max_risk_per_trade_pct}% "
                f"cap of ₹{max_risk:,.0f} on ₹{self.capital:,.0f} capital",
                "per_trade_risk",
            )
        return PASS

    # ── Scenario 3: Index Conflict Rule ──────────────────────────────────

    def check_index_conflict(self, cycle_signals: list[dict]) -> GuardrailResult:
        index_sides: dict[str, str] = {}
        for sig in cycle_signals:
            sym = sig.get("symbol", "").upper()
            if sym not in INDEX_SYMBOLS:
                continue
            side = sig.get("side", "")
            if side in ("BUY_CE", "SELL_PE", "BUY"):
                direction = "BULLISH"
            elif side in ("BUY_PE", "SELL_CE", "SELL"):
                direction = "BEARISH"
            else:
                continue
            index_sides[sym] = direction

        if len(index_sides) < 2:
            return PASS

        directions = set(index_sides.values())
        if len(directions) > 1:
            return GuardrailResult(
                False,
                f"Index conflict: {index_sides} — indices disagree on direction, "
                f"freezing all index trades until alignment",
                "index_conflict",
            )
        return PASS

    # ── Scenario 5: Candle Freshness Check ───────────────────────────────

    def check_candle_freshness(self, candle_time: datetime,
                               symbol: str) -> GuardrailResult:
        now = datetime.now(IST)
        if candle_time.tzinfo is None:
            candle_time = candle_time.replace(tzinfo=IST)
        staleness = (now - candle_time).total_seconds()
        if staleness > self.candle_max_stale:
            return GuardrailResult(
                False,
                f"Stale data for {symbol}: candle is {staleness:.0f}s old "
                f"(max {self.candle_max_stale:.0f}s). Yahoo may be delayed.",
                "candle_freshness",
            )
        return PASS

    # ── Scenario 7: ADX Regime Filter ────────────────────────────────────

    def check_adx_regime(self, adx_value: float,
                         symbol: str) -> GuardrailResult:
        if adx_value < self.adx_min:
            return GuardrailResult(
                False,
                f"ADX regime filter: {symbol} ADX={adx_value:.1f} < {self.adx_min} "
                f"(sideways/noise — signals suppressed)",
                "adx_regime",
            )
        return PASS

    # ── Scenario 8: VWAP Warm-Up Period ──────────────────────────────────

    def check_vwap_warmup(self, symbol: str) -> GuardrailResult:
        now = datetime.now(IST)
        if now.timetz() < self.vwap_warmup:
            return GuardrailResult(
                False,
                f"VWAP warm-up: {symbol} — before {self.vwap_warmup.strftime('%H:%M')}, "
                f"waiting for 3 candles to establish intraday VWAP",
                "vwap_warmup",
            )
        return PASS

    # ── Scenario 9: Economic Calendar Blackout ───────────────────────────

    def add_event_blackout(self, event_time: datetime) -> None:
        self._event_blackouts.append(event_time)

    def check_event_blackout(self) -> GuardrailResult:
        now = datetime.now(IST)
        for evt in self._event_blackouts:
            from datetime import timedelta
            before = evt - timedelta(minutes=self.event_before)
            after = evt + timedelta(minutes=self.event_after)
            if before <= now <= after:
                return GuardrailResult(
                    False,
                    f"Event blackout active: scheduled event at "
                    f"{evt.strftime('%H:%M')} IST "
                    f"({self.event_before}min before / {self.event_after}min after)",
                    "event_blackout",
                )
        return PASS

    # ── Scenario 10: 0-DTE Expiry Day Rules ──────────────────────────────

    def check_expiry_day(self, symbol: str) -> GuardrailResult:
        upper = symbol.upper()
        now = datetime.now(IST)

        expiry_weekday = None
        for name, wd in EXPIRY_DAYS.items():
            if name in upper:
                expiry_weekday = wd
                break
        if expiry_weekday is None:
            return PASS

        # -1 means monthly only (no weekly) — skip weekday-based expiry check
        if expiry_weekday < 0:
            return PASS

        if now.weekday() != expiry_weekday:
            return PASS

        if now.timetz() >= self.expiry_cutoff:
            return GuardrailResult(
                False,
                f"0-DTE filter: {symbol} expiry today, past {self.expiry_cutoff.strftime('%H:%M')} — "
                f"extreme theta decay, new entries blocked. "
                f"Use ITM (delta >= 0.70) and max 15-min holding only.",
                "expiry_day",
            )
        return PASS

    # ── Scenario 12: Session Kill-Switch (hardcoded times) ───────────────

    def check_session_killswitch(self, symbol: str) -> GuardrailResult:
        now = datetime.now(IST)
        kill_time = dt_time(14, 30, tzinfo=IST)
        if now.timetz() >= kill_time:
            return GuardrailResult(
                False,
                f"Session kill-switch: past 14:30 — "
                f"no new entries (late-day trades consistently lose)",
                "session_killswitch",
            )
        return PASS

    # ── Scenario 15: Step-Ladder Trailing Stop ───────────────────────────

    # Step levels: (profit_pct_threshold, lock_pct_of_entry)
    # At 3% profit → lock breakeven (0% + brokerage buffer)
    # At 8% profit → lock 5%, at 15% → lock 10%, at 20% → lock 15%
    _STEP_LEVELS = [(3.0, 0.0), (8.0, 5.0), (15.0, 10.0), (20.0, 15.0)]

    def compute_step_trail_sl(
        self,
        entry_price: float,
        current_price: float,
        existing_sl: float,
        direction: str,
        prev_candle_low: float = 0,
        brokerage: float = 40,
        trail_pct: float = 0.15,
        atr_value: float = 0.0,
    ) -> float:
        if entry_price <= 0 or current_price <= 0:
            return existing_sl

        is_long = direction.upper() == "LONG"
        if is_long:
            profit_pct = (current_price - entry_price) / entry_price * 100
        else:
            profit_pct = (entry_price - current_price) / entry_price * 100

        if profit_pct <= 0:
            return existing_sl

        be_buffer = brokerage / entry_price * 100 if entry_price > 0 else 0.5
        new_sl = existing_sl

        for threshold, lock_pct in self._STEP_LEVELS:
            if profit_pct < threshold:
                break
            effective_lock = lock_pct if lock_pct > 0 else be_buffer
            if is_long:
                candidate = round(entry_price * (1 + effective_lock / 100), 2)
            else:
                candidate = round(entry_price * (1 - effective_lock / 100), 2)
            if is_long:
                new_sl = max(new_sl, candidate)
            else:
                new_sl = candidate if (new_sl <= 0 or candidate < new_sl) else new_sl

        if atr_value > 0:
            if is_long:
                atr_trail = round(current_price - 1.5 * atr_value, 2)
                if atr_trail > new_sl:
                    new_sl = atr_trail
            else:
                atr_trail = round(current_price + 1.5 * atr_value, 2)
                if new_sl <= 0 or atr_trail < new_sl:
                    new_sl = atr_trail

        if is_long:
            return max(new_sl, existing_sl)
        else:
            if existing_sl <= 0:
                return new_sl
            return min(new_sl, existing_sl) if new_sl > 0 else existing_sl

    # ── Scenario 20: Mid-Morning Chop Lockout ─────────────────────────────

    def is_chop_window(self, now: datetime | None = None) -> bool:
        dt_now = now.astimezone(IST) if (now and now.tzinfo) else (now.replace(tzinfo=IST) if now else datetime.now(IST))
        if dt_now.weekday() >= 5:
            return False
        t = dt_now.timetz()
        return self.chop_start <= t <= self.chop_end

    def check_chop_window(self, symbol: str, score: float = 0.0,
                          now: datetime | None = None) -> GuardrailResult:
        if self.is_chop_window(now=now) and score < self.chop_min_score:
            return GuardrailResult(
                False,
                f"Chop Regime Lockout ({self.chop_start.strftime('%H:%M')}-{self.chop_end.strftime('%H:%M')} IST): "
                f"{symbol} score={score:.1f} < {self.chop_min_score:.0f} required during mid-morning chop window",
                "chop_regime_lockout",
            )
        return PASS

    # ── Scenario 19: Time-of-Day Filter ────────────────────────────────────

    def check_time_of_day(self, symbol: str) -> GuardrailResult:
        now = datetime.now(IST)
        t = now.timetz()

        opening_end = dt_time(9, 30, tzinfo=IST)
        if t < opening_end:
            return GuardrailResult(
                False,
                f"Opening chaos filter: {symbol} — first 15min (9:15-9:30) "
                f"is erratic with gap reactions, waiting for direction",
                "time_of_day",
            )

        return PASS

    # ── Combined Pre-Signal Check ────────────────────────────────────────

    def check_spread_risk(self, max_loss: float, quantity: int,
                          lot_size: int = 1) -> GuardrailResult:
        risk = max_loss * quantity
        spread_risk_pct = 8.0
        max_risk = self.capital * spread_risk_pct / 100
        if risk > max_risk:
            affordable_qty = int(max_risk / max_loss) if max_loss > 0 else 0
            affordable_lots = affordable_qty // lot_size if lot_size > 0 else 0
            if affordable_lots >= 1:
                return GuardrailResult(
                    False,
                    f"Spread risk ₹{risk:,.0f} exceeds {spread_risk_pct}% cap ₹{max_risk:,.0f} "
                    f"— reduce to {affordable_lots} lot(s) ({affordable_lots * lot_size} qty)",
                    "spread_risk_resize",
                )
            return GuardrailResult(
                False,
                f"Spread risk ₹{risk:,.0f} exceeds {spread_risk_pct}% cap ₹{max_risk:,.0f} "
                f"— even 1 lot too expensive for current capital",
                "spread_risk",
            )
        return PASS

    def pre_signal_check(self, symbol: str, adx_value: float = 0,
                         candle_time: datetime | None = None,
                         is_spread: bool = False,
                         score: float | None = None) -> GuardrailResult:
        checks = [
            self.check_time_of_day(symbol),
            self.check_vwap_warmup(symbol),
            self.check_session_killswitch(symbol),
        ]
        if score is not None:
            checks.append(self.check_chop_window(symbol, score=score))
        if not is_spread:
            checks.append(self.check_adx_regime(adx_value, symbol))
        if candle_time:
            checks.append(self.check_candle_freshness(candle_time, symbol))

        for c in checks:
            if not c:
                log.warning("GUARDRAIL [%s] %s: %s", c.guardrail, symbol, c.reason)
                return c
        return PASS

    def pre_trade_check(self, symbol: str, entry_price: float,
                        sl_price: float, quantity: int,
                        estimated_margin: float = 0) -> GuardrailResult:
        checks = [
            self.check_per_trade_risk(entry_price, sl_price, quantity),
            self.check_sector_allocation(symbol, estimated_margin),
        ]
        for c in checks:
            if not c:
                log.warning("GUARDRAIL [%s] %s: %s", c.guardrail, symbol, c.reason)
                return c
        return PASS

    # ── Scenario 16: Broker Outage Defcon Alert ────────────────────────────

    def check_broker_health(self, broker, telegram=None) -> bool:
        try:
            broker.get_available_margin()
            return True
        except Exception as exc:
            log.critical("DEFCON 1: Broker API unreachable — %s", exc)
            if telegram:
                try:
                    telegram.error("DEFCON1_BROKER", Exception(
                        "Broker API is DOWN while positions may be open. "
                        "Call Dhan RMS desk immediately to square off manually."))
                except Exception:
                    pass
            return False

    # ── Scenario 18: Contract Rollover ──────────────────────────────────

    def check_contract_rollover(self, symbol: str,
                                expiry_date: datetime | None = None,
                                days_before: int = 3) -> GuardrailResult:
        if not expiry_date:
            return PASS

        now = datetime.now(IST)
        from datetime import timedelta
        rollover_date = expiry_date - timedelta(days=days_before)

        if now.date() >= rollover_date.date():
            days_to_expiry = (expiry_date.date() - now.date()).days
            return GuardrailResult(
                False,
                f"Contract rollover warning: {symbol} expires in {days_to_expiry} day(s). "
                f"Liquidity drying up, spreads widening. Switch to next month contract.",
                "contract_rollover",
            )
        return PASS

    # ── Scenario 17: Freak Tick Sanity (price-level check) ───────────────

    def check_price_sanity(self, symbol: str, current_price: float,
                           prev_price: float,
                           max_move_pct: float = 5.0) -> GuardrailResult:
        if prev_price <= 0 or current_price <= 0:
            return PASS
        move_pct = abs(current_price - prev_price) / prev_price * 100
        if move_pct > max_move_pct:
            return GuardrailResult(
                False,
                f"Possible freak tick on {symbol}: {move_pct:.1f}% move "
                f"(₹{prev_price:.2f}→₹{current_price:.2f}) exceeds {max_move_pct}% threshold",
                "freak_tick",
            )
        return PASS

    # ── Scenario 19: PCR Neutral Band Filter ────────────────────────────

    def check_pcr_filter(self, pcr: float, direction: str,
                         symbol: str = "") -> GuardrailResult:
        """Block trades against extreme PCR sentiment.

        Research: PCR 0.85-1.15 = neutral. Below 0.70 = extreme call buying
        (bearish contrarian), above 1.30 = extreme put buying (bullish contrarian).
        Block directional trades that fight extreme PCR readings.
        """
        if pcr <= 0:
            return PASS
        is_bullish = direction == "LONG" and "CE" in symbol.upper() or \
                     direction == "SHORT" and "PE" in symbol.upper()
        is_bearish = not is_bullish

        if pcr < 0.70 and is_bullish:
            return GuardrailResult(
                False,
                f"PCR={pcr:.2f} < 0.70 (extreme call buying) — blocking bullish {symbol}. "
                f"Contrarian signal: market may reverse down",
                "pcr_extreme_low",
            )
        if pcr > 1.30 and is_bearish:
            return GuardrailResult(
                False,
                f"PCR={pcr:.2f} > 1.30 (extreme put buying) — blocking bearish {symbol}. "
                f"Contrarian signal: market may bounce",
                "pcr_extreme_high",
            )
        return PASS

    # ── Scenario 20: Max Pain Proximity Filter (expiry day) ───────────

    def check_max_pain_filter(self, underlying: str, spot_price: float,
                              max_pain_strike: int,
                              india_vix: float = 0.0) -> GuardrailResult:
        """On expiry day, block directional trades when spot is near max pain.

        Research: BANKNIFTY closes within 100pts of max pain 60% of the time.
        Conditional accuracy ~72% when VIX < 15 and weekly move < 300pts.
        When spot is within 100pts of max pain on expiry day, directional
        trades lose edge — market gravitates toward max pain.
        """
        if max_pain_strike <= 0 or spot_price <= 0:
            return PASS

        now = datetime.now(IST)
        base = underlying.upper()
        expiry_day = EXPIRY_DAYS.get(base)
        if expiry_day is None or expiry_day < 0:
            return PASS
        if now.weekday() != expiry_day:
            return PASS

        distance = abs(spot_price - max_pain_strike)
        # Tighter filter when VIX is low (higher max pain accuracy)
        threshold = 75 if (india_vix > 0 and india_vix < 15) else 150

        if distance <= threshold:
            return GuardrailResult(
                False,
                f"MAX_PAIN: {base} spot {spot_price:.0f} within {distance:.0f}pts of "
                f"max pain {max_pain_strike} on expiry day (threshold={threshold}). "
                f"Gravitational pull → skip directional trades",
                "max_pain_proximity",
            )
        return PASS

    def reset_daily(self) -> None:
        self._allocated_nse = 0.0
        self._recent_index_signals.clear()
        self._event_blackouts.clear()
        log.info("Guardrails reset for new trading day")

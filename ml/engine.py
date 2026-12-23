"""
Omega ML Engine

Records every signal and trade, retrains a small LightGBM win/loss model every
15 closed trades, and tests it only on later data. The model is advisory: its
opinion is stored with each signal so it can be judged on new trades, but it
never blocks or sizes one. Falls back to a linear model without LightGBM.
"""
from __future__ import annotations

import json
import logging
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

from ml.features import (Candle, FEATURE_NAMES, MODEL_FEATURE_NAMES, extract_features,
                         features_to_array, model_features)
from ml.sqlite_buffer import MLBuffer
from ml.regime import RegimeDetector, Regime, REGIME_NAMES
from ml.regime_ensemble import EnsembleRegimeClassifier
from ml.counterfactual import CounterfactualResolver
from ml.validation import MIN_TRAIN, fit_lgbm, to_matrix, walk_forward

log = logging.getLogger(__name__)
IST = ZoneInfo("Asia/Kolkata")

DATA_DIR = Path(__file__).parent.parent / "data" / "ml"
MODEL_DIR = DATA_DIR / "models"

try:
    import lightgbm as lgb
    HAS_LGBM = True
except ImportError:
    lgb = None
    HAS_LGBM = False
    log.warning("LightGBM not installed — using the linear model")

try:
    from sklearn.linear_model import SGDClassifier
    from sklearn.preprocessing import StandardScaler
    import pickle
    HAS_SKLEARN = True
except ImportError:
    SGDClassifier = None
    StandardScaler = None
    HAS_SKLEARN = False
    log.warning("scikit-learn not installed — online learning disabled")


class OmegaMLEngine:
    """Central ML engine with self-healing SQLite buffer."""

    def __init__(self, min_confidence: float = 0.55, auto_train: bool = True):
        self.min_confidence = min_confidence
        self.auto_train = auto_train

        self.buffer = MLBuffer()
        self._migrate_json_buffer()

        self.regime_detector = RegimeDetector.load()
        self.regime_ensemble = EnsembleRegimeClassifier.load()
        self._last_regime: Regime = Regime.CHOPPY
        self._regime_history: list[dict] = []

        self.counterfactual = CounterfactualResolver(self.buffer)

        # LightGBM primary model
        self._lgbm_model = None
        self._lgbm_trained = False
        self._load_lgbm()

        # SGD online adapter
        self._sgd_model = None
        self._sgd_scaler = None
        self._sgd_trained = False
        self._load_sgd()

        self._retrain_threshold = 15  # full retrain every 15 new trades

        log.info(
            "ML Engine v2 initialized — lgbm=%s, sgd=%s, buffer=%d signals/%d trades",
            "TRAINED" if self._lgbm_trained else "UNTRAINED",
            "TRAINED" if self._sgd_trained else "UNTRAINED",
            self.buffer.signal_count(),
            self.buffer.trade_count(),
        )

    def evaluate_signal(
        self,
        candles: list[Candle],
        signal_direction: str = "LONG",
        signal_score: float = 0.0,
        side: str = "BUY_CE",
    ) -> dict:
        features = extract_features(candles, lookback=50)
        if not features:
            return {
                "approved": True,
                "reason": "no_features",
                "confidence": 0.5,
                "regime": REGIME_NAMES[self._last_regime],
                "ml_score": 0.0,
            }

        # Primary: ensemble classifier (deterministic, no training needed)
        regime, regime_probs = self.regime_ensemble.predict(features)
        # Fallback cross-check with K-Means if trained
        if self.regime_detector._trained:
            kmeans_regime, _ = self.regime_detector.predict(features)
            if kmeans_regime != regime:
                regime_probs[f"kmeans_{REGIME_NAMES[kmeans_regime]}"] = 0.3
        self._last_regime = regime
        self._regime_history.append({
            "time": datetime.now(IST).isoformat(),
            "regime": REGIME_NAMES[regime],
            "probs": regime_probs,
        })
        if len(self._regime_history) > 100:
            self._regime_history = self._regime_history[-100:]

        p_win, confidence_source, expected_r, approved = self._advise(features, side)
        reason = "approved" if approved else f"low_expected_R ({expected_r:.2f}, p_win={p_win:.2f})"

        regime_adjustments = self._get_regime_adjustments(regime, signal_direction)

        choppy_min = 55 if self.min_confidence <= 0.60 else 65
        if regime == Regime.CHOPPY and signal_score < choppy_min:
            approved = False
            reason = f"choppy_regime + weak_signal (need {choppy_min})"

        return {
            "approved": approved,
            "reason": reason,
            "confidence": p_win,
            "is_win_prediction": p_win > 0.5,
            "regime": REGIME_NAMES[regime],
            "regime_probs": regime_probs,
            "regime_adjustments": regime_adjustments,
            "ml_score": p_win * 100,
            "expected_r": round(expected_r, 3),
            "model_source": confidence_source,
            "features_snapshot": {
                "adx": features.get("adx_14", 0),
                "rsi": features.get("rsi_14", 0),
                "atr_pct": features.get("atr_pct", 0),
                "volume_ratio": features.get("volume_ratio", 0),
            },
        }

    def _payoff(self) -> float:
        """Average win divided by average loss on bought options."""
        stats = self.buffer.get_trade_stats("LONG")
        if stats["total"] < 10 or not stats["avg_win"] or not stats["avg_loss"]:
            return 1.5
        return stats["avg_win"] / abs(stats["avg_loss"])

    def _advise(self, features: dict[str, float], side: str) -> tuple[float, str, float, bool]:
        """(win probability, model used, expected R after costs, would the model take it)."""
        p_win, source = self._predict_win_prob(model_features(features, side))
        expected_r = p_win * self._payoff() - (1 - p_win) - 0.05
        return p_win, source, expected_r, source == "default" or expected_r >= 0.15

    def _predict_win_prob(self, feat_array: np.ndarray) -> tuple[float, str]:
        X = feat_array.reshape(1, -1)
        try:
            if self._lgbm_trained:
                return float(self._lgbm_model.predict(X)[0]), "lgbm"
            if self._sgd_trained:
                return float(self._sgd_model.predict_proba(self._sgd_scaler.transform(X))[0, 1]), "sgd"
        except Exception as e:
            log.warning("ML prediction failed: %s", e)
        return 0.5, "default"

    def record_signal(
        self,
        payload: dict,
        status: str,
        candles: list[Candle] | None = None,
    ) -> int | None:
        """Record every signal (executed or blocked) to SQLite."""
        features = None
        feature_names = None
        p_win = ml_approved = None
        if candles and len(candles) >= 50:
            feat_dict = extract_features(candles, lookback=50)
            if feat_dict:
                features = features_to_array(feat_dict, FEATURE_NAMES).tolist()
                feature_names = FEATURE_NAMES
                p, source, _, ok = self._advise(feat_dict, payload.get("side", ""))
                if source != "default":
                    p_win, ml_approved = round(p, 4), ok

        signal_id = self.buffer.log_signal(
            symbol=payload.get("symbol", ""),
            side=payload.get("side", ""),
            score=float(payload.get("score", 0)),
            confidence=payload.get("confidence", "LOW"),
            regime=payload.get("volatility_regime", "NORMAL"),
            status=status,
            features=features,
            feature_names=feature_names,
            adx=payload.get("adx", 0),
            rsi=payload.get("rsi", 50),
            choppiness=payload.get("choppiness", 50),
            atr_pct=payload.get("atr_pct", 0),
            bb_position=payload.get("bb_position", 0.5),
            volume_ratio=payload.get("volume_ratio", 1.0),
            p_win=p_win,
            ml_approved=ml_approved,
        )

        log.info("Signal logged for ML: %s %s %s score=%.0f (signals=%d)",
                 status, payload.get("side", ""), payload.get("symbol", ""),
                 float(payload.get("score", 0)), self.buffer.signal_count())

        return signal_id

    @property
    def trades_since_retrain(self) -> int:
        return max(0, self.buffer.trade_count() - self.buffer.get_meta("trades_at_retrain", 0))

    def record_trade_outcome(
        self,
        signal_id: int | None,
        symbol: str,
        direction: str,
        entry_price: float,
        exit_price: float,
        pnl: float,
        exit_reason: str = "",
        hold_seconds: float = 0,
        r_multiple: float = 0,
    ) -> None:
        """Save a closed trade and label the signal that opened it."""
        is_win = pnl > 0
        trade_id = self.buffer.log_trade(
            symbol=symbol, direction=direction, entry_price=entry_price,
            regime=REGIME_NAMES[self._last_regime],
            features=self.buffer.signal_features(signal_id), signal_id=signal_id)
        self.buffer.close_trade(
            trade_id=trade_id, exit_price=exit_price, pnl=pnl, is_win=is_win,
            exit_reason=exit_reason, hold_seconds=hold_seconds, r_multiple=r_multiple)
        log.info("Trade recorded for ML: %s %s pnl=%.2f signal=%s (%d/%d to retrain)",
                 symbol, "WIN" if is_win else "LOSS", pnl, signal_id,
                 self.trades_since_retrain, self._retrain_threshold)
        if self.auto_train and self.trades_since_retrain >= self._retrain_threshold:
            self._full_retrain()

    def _full_retrain(self) -> bool:
        """Retrain on every labelled signal, then test on later data."""
        rows = self.buffer.training_rows()
        if len(rows) < MIN_TRAIN or len({r["won"] for r in rows}) < 2:
            log.info("Skipping retrain: %d labelled signals (need %d, with wins and losses)",
                     len(rows), MIN_TRAIN)
            return False
        X, y = to_matrix(rows)
        real = sum(r["real"] for r in rows)
        validation = None
        if HAS_LGBM:
            try:
                self._lgbm_model = fit_lgbm(X, y)
                self._lgbm_trained = True
                self._save_lgbm()
                validation = walk_forward(rows)
            except Exception as e:
                log.warning("LightGBM retrain failed: %s", e)
        if HAS_SKLEARN:
            try:
                self._sgd_scaler = StandardScaler().fit(X)
                self._sgd_model = SGDClassifier(loss="log_loss", alpha=0.01, max_iter=1000,
                                                random_state=42)
                self._sgd_model.fit(self._sgd_scaler.transform(X), y)
                self._sgd_trained = True
                self._save_sgd()
            except Exception as e:
                log.warning("SGD retrain failed: %s", e)
        if not (self._lgbm_trained or self._sgd_trained):
            return False
        try:
            self.regime_detector = RegimeDetector()
            self.regime_detector.train([r["features"] for r in rows])
            self.regime_detector.save()
        except Exception as e:
            log.warning("Regime retrain failed: %s", e)
        self.buffer.set_meta("trades_at_retrain", self.buffer.trade_count())
        self.buffer.set_meta("last_training", {
            "time": datetime.now(IST).isoformat(), "signals": len(rows), "real_trades": real,
            "wins": int(y.sum()), "validation": validation})
        log.info("ML retrained on %d signals (%d real trades, %d wins)", len(rows), real, y.sum())
        return True

    def _get_regime_adjustments(self, regime: Regime, direction: str) -> dict:
        if regime == Regime.TRENDING:
            return {
                "sl_multiplier": 1.2,
                "tp_multiplier": 1.5,
                "trail_atr_factor": 2.5,
                "confidence_boost": 10,
                "hold_longer": True,
                "notes": "Strong trend — wider stops, bigger targets, let winners run",
            }
        elif regime == Regime.RANGING:
            return {
                "sl_multiplier": 0.8,
                "tp_multiplier": 0.7,
                "trail_atr_factor": 1.5,
                "confidence_boost": -5,
                "hold_longer": False,
                "notes": "Range-bound — tight stops, quick profits, mean-reversion bias",
            }
        elif regime == Regime.VOLATILE:
            return {
                "sl_multiplier": 1.5,
                "tp_multiplier": 1.3,
                "trail_atr_factor": 3.0,
                "confidence_boost": 0,
                "hold_longer": False,
                "notes": "High volatility — wide stops to avoid noise, cautious sizing",
            }
        else:
            return {
                "sl_multiplier": 0.7,
                "tp_multiplier": 0.5,
                "trail_atr_factor": 1.0,
                "confidence_boost": -15,
                "hold_longer": False,
                "notes": "Choppy — tight everything, reduce exposure, many false signals",
            }

    def get_current_regime(self) -> dict:
        return {
            "regime": REGIME_NAMES[self._last_regime],
            "adjustments": self._get_regime_adjustments(self._last_regime, "LONG"),
            "history": self._regime_history[-10:],
        }

    def get_model_stats(self) -> dict:
        stats = self.buffer.get_trade_stats()
        return {
            "lgbm": {
                "trained": self._lgbm_trained,
                "model_type": "LightGBM(depth=3, leaves=7)",
            },
            "sgd": {
                "trained": self._sgd_trained,
                "model_type": "SGDClassifier(log_loss)",
            },
            "regime_detector": {
                "trained": self.regime_detector._trained,
                "current_regime": REGIME_NAMES[self._last_regime],
            },
            "buffer": {
                "signals": self.buffer.signal_count(),
                "trades": self.buffer.trade_count(),
                "trade_stats": stats,
                "retrain_threshold": self._retrain_threshold,
                "trades_since_retrain": self.trades_since_retrain,
            },
            "last_training": self.buffer.get_meta("last_training"),
            "shadow": self.buffer.shadow_stats(),
        }

    def kelly_fraction(self) -> float:
        """Half-Kelly fraction from trade history. Returns 0.0-0.5 (capped)."""
        stats = self.buffer.get_trade_stats("LONG")
        if stats["total"] < 10:
            return 0.10  # default 10% until enough history
        win_rate, payoff = stats["win_rate"] / 100, self._payoff()
        kelly = (win_rate * payoff - (1 - win_rate)) / payoff
        return round(max(0.02, min(0.50, kelly / 2)), 3)

    def force_retrain(self) -> dict:
        self._full_retrain()
        return self.get_model_stats()

    # --- Model persistence ---

    def _save_lgbm(self) -> None:
        if not HAS_LGBM or self._lgbm_model is None:
            return
        MODEL_DIR.mkdir(parents=True, exist_ok=True)
        path = MODEL_DIR / "lgbm_signal.txt"
        self._lgbm_model.save_model(str(path))
        log.info("LightGBM saved: %s", path)

    def _load_lgbm(self) -> None:
        path = MODEL_DIR / "lgbm_signal.txt"
        if not HAS_LGBM or not path.exists():
            return
        try:
            model = lgb.Booster(model_file=str(path))
        except Exception as e:
            log.warning("LightGBM load failed: %s", e)
            return
        if model.feature_name() != MODEL_FEATURE_NAMES:
            log.warning("Ignoring %s: trained on different inputs", path.name)
            return
        self._lgbm_model, self._lgbm_trained = model, True

    def _save_sgd(self) -> None:
        if not HAS_SKLEARN or self._sgd_model is None:
            return
        MODEL_DIR.mkdir(parents=True, exist_ok=True)
        with open(MODEL_DIR / "sgd_signal.pkl", "wb") as f:
            pickle.dump({"model": self._sgd_model, "scaler": self._sgd_scaler}, f)
        log.info("SGD model saved")

    def _load_sgd(self) -> None:
        path = MODEL_DIR / "sgd_signal.pkl"
        if not HAS_SKLEARN or not path.exists():
            return
        try:
            data = pickle.loads(path.read_bytes())
            if data["scaler"].n_features_in_ == len(MODEL_FEATURE_NAMES):
                self._sgd_model, self._sgd_scaler = data["model"], data["scaler"]
                self._sgd_trained = True
        except Exception as e:
            log.warning("SGD load failed: %s", e)

    def _migrate_json_buffer(self) -> None:
        """One-time migration from old JSON trade buffer."""
        old_path = DATA_DIR / "trade_buffer.json"
        if old_path.exists() and self.buffer.trade_count() == 0:
            count = self.buffer.migrate_from_json(old_path)
            if count > 0:
                backup = old_path.with_suffix(".json.bak")
                old_path.rename(backup)
                log.info("Migrated %d trades, old file backed up to %s", count, backup)

    def resolve_counterfactuals(self, candles_by_symbol: dict[str, list[Candle]]) -> int:
        """Label skipped signals from index candles. Call from the main loop."""
        return self.counterfactual.maybe_resolve(candles_by_symbol)

    def save_all(self) -> None:
        self._save_lgbm()
        self._save_sgd()
        self.regime_detector.save()
        self.regime_ensemble.save()
        log.info("All ML models saved")

    @classmethod
    def create_fresh(cls, min_confidence: float = 0.55) -> OmegaMLEngine:
        engine = cls(min_confidence=min_confidence)
        engine.regime_detector = RegimeDetector()
        return engine

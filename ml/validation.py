"""
Training and honest testing of the win/loss model.

The model is tested only on signals that came after everything it was trained
on. Training signals whose outcome was still open when the test period starts
are dropped, so no future price leaks in (de Prado 2018, ch. 7). Its score is
compared with always guessing the more common result.
"""
from __future__ import annotations

import logging

import numpy as np

from ml.features import MODEL_FEATURE_NAMES, model_features

log = logging.getLogger(__name__)

try:
    import lightgbm as lgb
    HAS_LGBM = True
except ImportError:
    lgb = None
    HAS_LGBM = False

MIN_TRAIN = 40
LGBM_PARAMS = {
    "objective": "binary", "max_depth": 3, "num_leaves": 7, "learning_rate": 0.05,
    "bagging_fraction": 0.8, "bagging_freq": 1, "feature_fraction": 0.8,
    "lambda_l1": 0.1, "lambda_l2": 1.0, "verbose": -1, "seed": 42, "num_threads": 2,
}


def to_matrix(rows: list[dict]) -> tuple[np.ndarray, np.ndarray]:
    X = np.array([model_features(r["features"], r["side"]) for r in rows], dtype=np.float32)
    return X, np.array([r["won"] for r in rows], dtype=np.int32)


def fit_lgbm(X: np.ndarray, y: np.ndarray):
    data = lgb.Dataset(X, label=y, feature_name=MODEL_FEATURE_NAMES)
    return lgb.train({**LGBM_PARAMS, "min_data_in_leaf": max(5, len(y) // 20)},
                     data, num_boost_round=40)


def _log_loss(y: np.ndarray, p: np.ndarray) -> float:
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))


def walk_forward(rows: list[dict], n_folds: int = 5, fit=fit_lgbm) -> dict | None:
    """Test on later data. `rows` must be oldest first. None if there is too little."""
    if len(rows) < MIN_TRAIN * 2:
        return None
    X, y = to_matrix(rows)
    start = np.array([r["start"] for r in rows])
    end = np.array([r["end"] for r in rows])
    preds, base, actual = [], [], []
    for test in np.array_split(np.arange(MIN_TRAIN, len(rows)), n_folds):
        train = np.flatnonzero(end[:test[0]] < start[test[0]])
        if len(train) < MIN_TRAIN // 2 or len(np.unique(y[train])) < 2:
            continue
        preds.append(fit(X[train], y[train]).predict(X[test]))
        base.append(np.full(len(test), y[train].mean()))
        actual.append(y[test])
    if not preds:
        return None
    p, b, t = map(np.concatenate, (preds, base, actual))
    result = {
        "tested_on": len(t), "folds": len(preds),
        "accuracy": round(float(np.mean((p > 0.5) == t)) * 100, 1),
        "baseline_accuracy": round(float(np.mean((b > 0.5) == t)) * 100, 1),
        "log_loss": round(_log_loss(t, p), 4),
        "baseline_log_loss": round(_log_loss(t, b), 4),
    }
    result["beats_baseline"] = (result["accuracy"] > result["baseline_accuracy"]
                                and result["log_loss"] < result["baseline_log_loss"])
    log.info("Walk-forward: %s", result)
    return result

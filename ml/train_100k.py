"""
Train ML models on the 100K dataset.

Pipeline:
  1. Load dataset_100k.json
  2. Train LightGBM (if available) or SGD classifier
  3. Train regime detector
  4. 5-fold cross-validation
  5. Save models to data/ml/models/
"""
from __future__ import annotations

import json
import logging
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent.parent))
from ml.features import FEATURE_NAMES, features_to_array
from ml.regime import RegimeDetector

log = logging.getLogger(__name__)
DATA_DIR = Path(__file__).parent.parent / "data" / "ml"
MODEL_DIR = DATA_DIR / "models"


def load_dataset(path: Path | None = None) -> tuple[np.ndarray, np.ndarray, list[dict]]:
    jsonl_path = DATA_DIR / "dataset_100k.jsonl"
    json_path = path or DATA_DIR / "dataset_100k.json"

    # Prefer JSONL (streaming, low-memory) over JSON
    if jsonl_path.exists():
        print(f"Loading JSONL {jsonl_path}...")
        X_list, y_list, feat_dicts = [], [], []
        with open(jsonl_path) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                entry = json.loads(line)
                features = entry["features"]
                X_list.append(features_to_array(features, FEATURE_NAMES))
                y_list.append(float(entry["label"]))
                feat_dicts.append(features)
    elif json_path.exists():
        print(f"Loading JSON {json_path}...")
        X_list, y_list, feat_dicts = [], [], []
        with open(json_path) as f:
            data = json.load(f)
        for entry in data:
            features = entry["features"]
            X_list.append(features_to_array(features, FEATURE_NAMES))
            y_list.append(float(entry["label"]))
            feat_dicts.append(features)
        del data
    else:
        raise FileNotFoundError(f"No dataset found at {jsonl_path} or {json_path}")

    X = np.array(X_list, dtype=np.float32)
    y = np.array(y_list, dtype=np.float32)
    del X_list, y_list
    print(f"Loaded: {len(X)} samples, {X.shape[1]} features, "
          f"{int(y.sum())}W / {int(len(y) - y.sum())}L")
    return X, y, feat_dicts


def train_lgbm(X: np.ndarray, y: np.ndarray, n_folds: int = 5) -> object | None:
    try:
        import lightgbm as lgb
    except ImportError:
        print("LightGBM not available, skipping")
        return None

    print(f"\n=== LightGBM Training ({n_folds}-fold CV) ===")

    params = {
        "objective": "binary",
        "metric": "binary_logloss",
        "boosting_type": "gbdt",
        "num_leaves": 15,
        "max_depth": 4,
        "learning_rate": 0.05,
        "feature_fraction": 0.8,
        "bagging_fraction": 0.8,
        "bagging_freq": 5,
        "min_child_samples": 50,
        "lambda_l1": 0.1,
        "lambda_l2": 0.1,
        "verbose": -1,
    }

    from sklearn.model_selection import StratifiedKFold
    from sklearn.metrics import accuracy_score, precision_score, recall_score, f1_score

    skf = StratifiedKFold(n_splits=n_folds, shuffle=True, random_state=42)
    fold_metrics = []

    for fold, (train_idx, val_idx) in enumerate(skf.split(X, y)):
        X_tr, y_tr = X[train_idx], y[train_idx]
        X_val, y_val = X[val_idx], y[val_idx]

        train_data = lgb.Dataset(X_tr, label=y_tr)
        val_data = lgb.Dataset(X_val, label=y_val, reference=train_data)

        model = lgb.train(
            params, train_data,
            num_boost_round=500,
            valid_sets=[val_data],
            callbacks=[lgb.early_stopping(30), lgb.log_evaluation(0)],
        )

        preds = (model.predict(X_val) > 0.5).astype(int)
        acc = accuracy_score(y_val, preds)
        prec = precision_score(y_val, preds, zero_division=0)
        rec = recall_score(y_val, preds, zero_division=0)
        f1 = f1_score(y_val, preds, zero_division=0)
        fold_metrics.append({"acc": acc, "prec": prec, "rec": rec, "f1": f1})
        print(f"  Fold {fold+1}: acc={acc:.3f} prec={prec:.3f} rec={rec:.3f} f1={f1:.3f}")

    avg = {k: np.mean([m[k] for m in fold_metrics]) for k in fold_metrics[0]}
    std = {k: np.std([m[k] for m in fold_metrics]) for k in fold_metrics[0]}
    print(f"\n  CV avg: acc={avg['acc']:.3f}±{std['acc']:.3f} "
          f"prec={avg['prec']:.3f} rec={avg['rec']:.3f} f1={avg['f1']:.3f}")

    # Train final model on all data
    print("\n  Training final model on full dataset...")
    full_data = lgb.Dataset(X, label=y)
    final_model = lgb.train(params, full_data, num_boost_round=300)

    # Feature importance
    importance = final_model.feature_importance(importance_type="gain")
    feat_names = FEATURE_NAMES[:X.shape[1]]
    top_features = sorted(zip(feat_names, importance), key=lambda x: -x[1])[:15]
    print("\n  Top 15 features by gain:")
    for name, imp in top_features:
        print(f"    {name}: {imp:.0f}")

    # Save
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    model_path = MODEL_DIR / "lgbm_100k.txt"
    final_model.save_model(str(model_path))
    print(f"\n  Saved: {model_path}")

    # Save metrics
    metrics_path = MODEL_DIR / "lgbm_100k_metrics.json"
    metrics_path.write_text(json.dumps({
        "samples": len(X),
        "features": X.shape[1],
        "cv_folds": n_folds,
        "cv_accuracy": round(avg["acc"], 4),
        "cv_precision": round(avg["prec"], 4),
        "cv_recall": round(avg["rec"], 4),
        "cv_f1": round(avg["f1"], 4),
        "top_features": [(n, round(float(v), 1)) for n, v in top_features],
        "trained_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }, indent=2))

    return final_model


def train_sgd(X: np.ndarray, y: np.ndarray, n_folds: int = 5):
    """SGD classifier — always available, no lightgbm needed."""
    try:
        from sklearn.linear_model import SGDClassifier
        from sklearn.preprocessing import StandardScaler
        from sklearn.model_selection import StratifiedKFold
        from sklearn.metrics import accuracy_score, precision_score, recall_score, f1_score
        import pickle
    except ImportError:
        print("scikit-learn not available, skipping SGD")
        return None

    print(f"\n=== SGD Classifier Training ({n_folds}-fold CV) ===")

    skf = StratifiedKFold(n_splits=n_folds, shuffle=True, random_state=42)
    fold_metrics = []

    for fold, (train_idx, val_idx) in enumerate(skf.split(X, y)):
        X_tr, y_tr = X[train_idx], y[train_idx]
        X_val, y_val = X[val_idx], y[val_idx]

        scaler = StandardScaler()
        X_tr_s = scaler.fit_transform(X_tr)
        X_val_s = scaler.transform(X_val)

        clf = SGDClassifier(
            loss="log_loss", penalty="l2", alpha=0.0001,
            max_iter=1000, tol=1e-4, random_state=42,
            class_weight="balanced",
        )
        clf.fit(X_tr_s, y_tr)

        preds = clf.predict(X_val_s)
        acc = accuracy_score(y_val, preds)
        prec = precision_score(y_val, preds, zero_division=0)
        rec = recall_score(y_val, preds, zero_division=0)
        f1 = f1_score(y_val, preds, zero_division=0)
        fold_metrics.append({"acc": acc, "prec": prec, "rec": rec, "f1": f1})
        print(f"  Fold {fold+1}: acc={acc:.3f} prec={prec:.3f} rec={rec:.3f} f1={f1:.3f}")

    avg = {k: np.mean([m[k] for m in fold_metrics]) for k in fold_metrics[0]}
    print(f"\n  CV avg: acc={avg['acc']:.3f} prec={avg['prec']:.3f} "
          f"rec={avg['rec']:.3f} f1={avg['f1']:.3f}")

    # Final model
    scaler = StandardScaler()
    X_s = scaler.fit_transform(X)
    clf = SGDClassifier(
        loss="log_loss", penalty="l2", alpha=0.0001,
        max_iter=1000, tol=1e-4, random_state=42,
        class_weight="balanced",
    )
    clf.fit(X_s, y)

    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    with open(MODEL_DIR / "sgd_100k.pkl", "wb") as f:
        pickle.dump({"model": clf, "scaler": scaler}, f)
    print(f"  Saved: {MODEL_DIR / 'sgd_100k.pkl'}")

    return clf


def train_regime(X: np.ndarray, feat_dicts: list[dict]):
    print("\n=== Regime Detector Training ===")
    detector = RegimeDetector()
    sample_idx = np.random.choice(len(feat_dicts), size=min(5000, len(feat_dicts)), replace=False)
    selected = [feat_dicts[i] for i in sample_idx]
    detector.train(selected)
    detector.save()
    print("  Regime detector saved")
    return detector


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    start = time.time()

    dataset_path = DATA_DIR / "dataset_100k.json"
    if not dataset_path.exists():
        print("No dataset found. Run collect_100k.py first.")
        print("Running collection now...")
        from ml.collect_100k import collect_100k, save_dataset
        samples = collect_100k()
        save_dataset(samples)

    X, y, feat_dicts = load_dataset()

    # Train both models
    lgbm_model = train_lgbm(X, y)
    sgd_model = train_sgd(X, y)
    regime = train_regime(X, feat_dicts)

    elapsed = time.time() - start
    print(f"\n{'='*50}")
    print(f"Training complete in {elapsed:.0f}s")
    print(f"Dataset: {len(X)} samples")
    print(f"Models saved to: {MODEL_DIR}")
    if lgbm_model:
        print("  - lgbm_100k.txt (primary)")
    if sgd_model:
        print("  - sgd_100k.pkl (fallback)")
    print("  - regime detector")


if __name__ == "__main__":
    main()

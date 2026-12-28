"""LightGBM filter opsional untuk menyaring sinyal entry.

Catatan penting:
- Model ini hanya filter probabilitas, bukan jaminan profit.
- Split data bersifat kronologis (train -> validasi -> test) agar tidak
  mencampur masa depan ke data latih.
- Jika dependency/data belum siap, kelas ini memberi error yang jelas dan
  pipeline utama tetap berjalan tanpanya.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from core.config import MLConfig, StrategyConfig
from core.paths import PROJECT_ROOT
from ml_filter.dataset import FEATURE_COLUMNS, build_dataset

logger = logging.getLogger(__name__)


class MLNotReadyError(RuntimeError):
    """Dependency atau data belum cukup untuk melatih model."""


class LightGBMFilter:
    def __init__(
        self,
        ml_config: MLConfig,
        strategy_config: StrategyConfig,
        model_path: str | Path | None = None,
    ) -> None:
        self.ml_config = ml_config
        self.strategy_config = strategy_config
        self.model_path = Path(model_path) if model_path else PROJECT_ROOT / ml_config.model_file
        self._booster = None

    # ------------------------------------------------------------------ #
    # Availability
    # ------------------------------------------------------------------ #
    @staticmethod
    def dependency_available() -> tuple[bool, str]:
        try:
            import lightgbm  # noqa: F401

            return True, ""
        except Exception as exc:  # noqa: BLE001
            return False, f"lightgbm tidak tersedia: {exc}"

    def model_exists(self) -> bool:
        return self.model_path.exists()

    # ------------------------------------------------------------------ #
    # Training
    # ------------------------------------------------------------------ #
    def train(self, df: pd.DataFrame) -> dict[str, Any]:
        available, reason = self.dependency_available()
        if not available:
            raise MLNotReadyError(reason)

        import lightgbm as lgb
        from sklearn.metrics import accuracy_score, precision_score, recall_score, roc_auc_score

        X, y, meta = build_dataset(df, self.strategy_config, self.ml_config)
        if len(X) < self.ml_config.min_train_rows:
            raise MLNotReadyError(
                f"Data latih kurang: {len(X)} baris < minimum {self.ml_config.min_train_rows}. "
                "Kumpulkan data lebih banyak dengan `python main.py collect`."
            )

        n = len(X)
        train_end = int(n * self.ml_config.train_ratio)
        valid_end = int(n * (self.ml_config.train_ratio + self.ml_config.valid_ratio))
        X_train, y_train = X.iloc[:train_end], y.iloc[:train_end]
        X_valid, y_valid = X.iloc[train_end:valid_end], y.iloc[train_end:valid_end]
        X_test, y_test = X.iloc[valid_end:], y.iloc[valid_end:]

        if y_train.nunique() < 2:
            raise MLNotReadyError("Label training hanya satu kelas; data belum representatif")
        if len(X_test) == 0:
            raise MLNotReadyError("Data test kosong; tambah data historis")

        model = lgb.LGBMClassifier(
            objective="binary",
            n_estimators=self.ml_config.n_estimators,
            learning_rate=self.ml_config.learning_rate,
            num_leaves=self.ml_config.num_leaves,
            min_child_samples=self.ml_config.min_child_samples,
            subsample=0.8,
            colsample_bytree=0.8,
            random_state=42,
            n_jobs=2,
            verbose=-1,
        )
        fit_kwargs: dict[str, Any] = {}
        if len(X_valid) > 0 and y_valid.nunique() > 1:
            fit_kwargs["eval_set"] = [(X_valid, y_valid)]
            fit_kwargs["callbacks"] = [lgb.early_stopping(50, verbose=False), lgb.log_evaluation(0)]
        model.fit(X_train, y_train, **fit_kwargs)

        proba_test = model.predict_proba(X_test)[:, 1]
        pred_test = (proba_test >= 0.5).astype(int)
        report: dict[str, Any] = {
            "rows_total": int(n),
            "rows_train": int(len(X_train)),
            "rows_valid": int(len(X_valid)),
            "rows_test": int(len(X_test)),
            "base_rate_test_pct": float(y_test.mean() * 100.0),
            "accuracy": float(accuracy_score(y_test, pred_test)),
            "precision": float(precision_score(y_test, pred_test, zero_division=0)),
            "recall": float(recall_score(y_test, pred_test, zero_division=0)),
            "roc_auc": float(roc_auc_score(y_test, proba_test))
            if y_test.nunique() > 1
            else float("nan"),
            "probability_threshold": self.ml_config.probability_threshold,
            "label_horizon": self.ml_config.label_horizon,
            "min_label_return": self.ml_config.min_label_return,
            "train_start_ts": int(meta["timestamp"].iloc[0]),
            "train_end_ts": int(meta["timestamp"].iloc[train_end - 1]),
            "valid_end_ts": int(meta["timestamp"].iloc[valid_end - 1]),
            "test_start_ts": int(meta["timestamp"].iloc[valid_end]),
            "test_end_ts": int(meta["timestamp"].iloc[-1]),
        }
        importance = pd.Series(model.feature_importances_, index=FEATURE_COLUMNS)
        report["feature_importance_top"] = {
            k: int(v) for k, v in importance.sort_values(ascending=False).head(8).items()
        }

        self.model_path.parent.mkdir(parents=True, exist_ok=True)
        model.booster_.save_model(str(self.model_path))
        report_path = self.model_path.with_suffix(".report.json")
        report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        self._booster = model.booster_

        logger.info(
            "Model LightGBM disimpan di %s (AUC test=%.3f)", self.model_path, report["roc_auc"]
        )
        return report

    # ------------------------------------------------------------------ #
    # Inference
    # ------------------------------------------------------------------ #
    def load(self):
        available, reason = self.dependency_available()
        if not available:
            raise MLNotReadyError(reason)
        if not self.model_path.exists():
            raise MLNotReadyError(f"Model belum ada: {self.model_path}")
        import lightgbm as lgb

        self._booster = lgb.Booster(model_file=str(self.model_path))
        return self._booster

    def predict_proba(self, df: pd.DataFrame) -> pd.Series:
        if self._booster is None:
            self.load()
        from ml_filter.dataset import build_features

        X = build_features(df, self.strategy_config)[FEATURE_COLUMNS]
        valid = X.notna().all(axis=1)
        proba = pd.Series(np.nan, index=X.index, dtype="float64")
        if valid.any():
            proba.loc[valid] = self._booster.predict(X.loc[valid])
        return proba

"""Walk-forward validation dengan pembagian data kronologis.

Prinsip:
- Data TIDAK diacak. Pembagian selalu berurutan berdasarkan waktu.
- Train/validasi hanya dipakai untuk pengembangan & pemilihan parameter.
- Test (out-of-sample) tidak boleh dipakai untuk tuning apa pun.
- Setiap fold memiliki batas periode yang jelas (timestamp + index).
- ``purge_bars`` / ``embargo_bars`` memberi jarak antar periode untuk
  mencegah kebocoran (mis. horizon label ML atau posisi yang masih terbuka).
- Eksekusi tetap mengikuti aturan engine: sinyal di close bar t, eksekusi di
  open bar t+1. Indikator dihitung ulang per potongan sehingga tidak ada data
  masa depan yang bocor ke fold sebelumnya.

Modul ini tidak mengubah parameter strategi dan tidak mengoptimasi profit.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from backtest.engine import BacktestEngine
from backtest.metrics import compute_metrics
from core.config import Settings, WalkForwardConfig
from strategies.base import BaseStrategy
from strategies.indicators import validate_ohlcv, warmup_bars

logger = logging.getLogger(__name__)

# Jumlah bar minimum agar satu periode dianggap bermakna.
MIN_WINDOW_BARS = 5

# Metrik yang ditampilkan per periode (dipetakan dari compute_metrics).
_PERIOD_METRIC_KEYS = (
    "final_equity",
    "total_return_pct",
    "cagr_pct",
    "max_drawdown_pct",
    "sharpe",
    "sortino",
    "turnover",
    "num_trades",
    "win_rate_pct",
    "profit_factor",
    "avg_win_usdt",
    "avg_loss_usdt",
    "expectancy_usdt",
    "avg_trade_return_pct",
    "fees_paid_usdt",
    "exposure_pct",
)


@dataclass(frozen=True)
class Window:
    """Rentang bar half-open ``[start, end)`` pada satu DataFrame."""

    name: str
    start: int
    end: int

    @property
    def bars(self) -> int:
        return self.end - self.start

    def to_dict(self) -> dict[str, int]:
        return {"name": self.name, "start": self.start, "end": self.end, "bars": self.bars}


@dataclass(frozen=True)
class Fold:
    """Satu fold walk-forward: train → validasi → test."""

    index: int
    train: Window
    valid: Window
    test: Window

    def to_dict(self) -> dict[str, Any]:
        return {
            "fold": self.index,
            "train": self.train.to_dict(),
            "valid": self.valid.to_dict(),
            "test": self.test.to_dict(),
        }


def make_folds(
    n_bars: int,
    cfg: WalkForwardConfig,
    min_window_bars: int = MIN_WINDOW_BARS,
) -> list[Fold]:
    """Bagi ``n_bars`` bar kronologis menjadi beberapa fold walk-forward.

    Skema:
    - Region test = bagian terakhir (1 - train_ratio - valid_ratio).
    - Region test dibagi menjadi ``n_folds`` blok berurutan.
    - Untuk tiap fold, window validasi adalah ``valid_ratio`` terakhir sebelum
      blok test; window train adalah sisanya sebelum validasi.
    - ``mode="expanding"``: train selalu mulai dari bar pertama (data tumbuh).
    - ``mode="rolling"``: panjang train tetap ``train_ratio * n`` (jendela geser).

    Raises:
        ValueError: bila konfigurasi tidak valid atau data terlalu pendek.
    """
    if n_bars <= 0:
        raise ValueError("Tidak ada data untuk walk-forward")
    if cfg.n_folds < 1:
        raise ValueError("n_folds harus >= 1")
    if cfg.mode not in ("expanding", "rolling"):
        raise ValueError(f"mode walk-forward tidak dikenal: {cfg.mode!r}")
    if not (0.0 < cfg.train_ratio < 1.0):
        raise ValueError("train_ratio harus di antara 0 dan 1")
    if not (0.0 <= cfg.valid_ratio < 1.0):
        raise ValueError("valid_ratio harus di antara 0 dan 1")
    if cfg.train_ratio + cfg.valid_ratio >= 1.0:
        raise ValueError("train_ratio + valid_ratio harus < 1 (sisakan porsi test)")
    if cfg.purge_bars < 0 or cfg.embargo_bars < 0:
        raise ValueError("purge_bars/embargo_bars tidak boleh negatif")

    dev_ratio = cfg.train_ratio + cfg.valid_ratio
    test_region_start = int(round(n_bars * dev_ratio))
    # Minimal sisakan satu bar dev di depan (train_start=0 tetap butuh train).
    test_region_start = max(min(test_region_start, n_bars), 1)
    test_total = n_bars - test_region_start

    if test_total < cfg.n_folds * min_window_bars:
        raise ValueError(
            f"Data terlalu pendek: region test {test_total} bar tidak cukup "
            f"untuk {cfg.n_folds} fold (min {min_window_bars} bar/fold)"
        )

    # Bagi region test menjadi blok berurutan (selisih maksimal 1 bar).
    base, remainder = divmod(test_total, cfg.n_folds)
    test_blocks: list[tuple[int, int]] = []
    cursor = test_region_start
    for k in range(cfg.n_folds):
        size = base + (1 if k < remainder else 0)
        test_blocks.append((cursor, cursor + size))
        cursor += size

    valid_size = max(int(round(n_bars * cfg.valid_ratio)), min_window_bars)
    train_size = max(int(round(n_bars * cfg.train_ratio)), min_window_bars)

    folds: list[Fold] = []
    for k, (test_start, test_end) in enumerate(test_blocks):
        dev_end = test_start - cfg.embargo_bars
        valid_start = dev_end - valid_size
        train_end = valid_start - cfg.purge_bars
        train_start = 0 if cfg.mode == "expanding" else train_end - train_size

        if train_start < 0 or valid_start < 0:
            raise ValueError(f"Fold {k} tidak muat: window train/validasi negatif")

        train = Window("train", train_start, train_end)
        valid = Window("valid", valid_start, dev_end)
        test = Window("test", test_start, test_end)
        for window in (train, valid, test):
            if window.bars < min_window_bars:
                raise ValueError(
                    f"Fold {k} window {window.name} hanya {window.bars} bar "
                    f"(min {min_window_bars})"
                )
        folds.append(Fold(index=k, train=train, valid=valid, test=test))

    return folds


def _format_ts(ts: int) -> str:
    return pd.to_datetime(int(ts), unit="ms", utc=True).strftime("%Y-%m-%d %H:%M")


def _safe_number(value: Any) -> Any:
    """Ubah inf/nan menjadi None agar aman diserialisasi ke JSON."""
    if isinstance(value, float):
        if not np.isfinite(value):
            return None
    return value


def _buy_hold_pct(frame: pd.DataFrame) -> float:
    """Return buy-and-hold sederhana pada periode yang sama (tanpa biaya)."""
    if len(frame) < 2:
        return 0.0
    first = float(frame["close"].iloc[0])
    last = float(frame["close"].iloc[-1])
    if first <= 0:
        return 0.0
    return (last / first - 1.0) * 100.0


@dataclass
class PeriodResult:
    window: Window
    start_ts: int
    end_ts: int
    metrics: dict[str, Any]
    buy_hold_pct: float

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "start": self.window.start,
            "end": self.window.end,
            "bars": self.window.bars,
            "start_time": _format_ts(self.start_ts),
            "end_time": _format_ts(self.end_ts),
            "buy_hold_pct": self.buy_hold_pct,
        }
        payload.update({k: self.metrics[k] for k in _PERIOD_METRIC_KEYS if k in self.metrics})
        diagnostics = self.metrics.get("signal_diagnostics")
        if diagnostics is not None:
            payload["signal_diagnostics"] = diagnostics
        return payload


@dataclass
class FoldResult:
    fold: Fold
    train: PeriodResult
    valid: PeriodResult
    test: PeriodResult
    warnings: list[str]

    @property
    def oos_vs_is_return_delta_pct(self) -> float:
        """Selisih return test (OOS) terhadap validasi (in-sample proxy)."""
        return self.test.metrics["total_return_pct"] - self.valid.metrics["total_return_pct"]

    def to_dict(self) -> dict[str, Any]:
        return {
            "fold": self.fold.index,
            "train": self.train.to_dict(),
            "valid": self.valid.to_dict(),
            "test": self.test.to_dict(),
            "oos_vs_is_return_delta_pct": _safe_number(self.oos_vs_is_return_delta_pct),
            "warnings": list(self.warnings),
        }


@dataclass
class WalkForwardReport:
    folds: list[FoldResult]
    config: WalkForwardConfig
    fee_pct: float
    slippage_pct: float
    strategy_name: str
    timeframe: str
    total_bars: int
    warnings: list[str]

    def aggregate(self) -> dict[str, Any]:
        """Ringkasan out-of-sample gabungan antar fold test."""
        tests = [f.test.metrics for f in self.folds]
        if not tests:
            return {}
        returns = np.array([m["total_return_pct"] for m in tests], dtype="float64")
        drawdowns = np.array([m["max_drawdown_pct"] for m in tests], dtype="float64")
        finite_pf = [m["profit_factor"] for m in tests if np.isfinite(m["profit_factor"])]
        total_trades = int(sum(m["num_trades"] for m in tests))
        return {
            "num_folds": len(tests),
            "mean_test_return_pct": float(returns.mean()),
            "median_test_return_pct": float(np.median(returns)),
            "positive_test_folds": int((returns > 0).sum()),
            "mean_test_max_drawdown_pct": float(drawdowns.mean()),
            "worst_test_max_drawdown_pct": float(drawdowns.min()),
            "total_test_trades": total_trades,
            "mean_test_profit_factor": float(np.mean(finite_pf)) if finite_pf else None,
            "mean_oos_vs_is_delta_pct": float(
                np.mean([f.oos_vs_is_return_delta_pct for f in self.folds])
            ),
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "strategy": self.strategy_name,
            "timeframe": self.timeframe,
            "total_bars": self.total_bars,
            "fee_pct": self.fee_pct,
            "slippage_pct": self.slippage_pct,
            "config": {
                "train_ratio": self.config.train_ratio,
                "valid_ratio": self.config.valid_ratio,
                "n_folds": self.config.n_folds,
                "mode": self.config.mode,
                "purge_bars": self.config.purge_bars,
                "embargo_bars": self.config.embargo_bars,
            },
            "aggregate": {k: _safe_number(v) for k, v in self.aggregate().items()},
            "folds": [f.to_dict() for f in self.folds],
            "warnings": list(self.warnings),
        }

    def summary(self) -> str:
        agg = self.aggregate()
        lines = [
            "=" * 68,
            "WALK-FORWARD VALIDATION",
            "=" * 68,
            f"Strategi          : {self.strategy_name}",
            f"Timeframe         : {self.timeframe}",
            f"Total bar         : {self.total_bars}",
            f"Split             : train {self.config.train_ratio:.0%} / "
            f"valid {self.config.valid_ratio:.0%} / "
            f"test {1 - self.config.train_ratio - self.config.valid_ratio:.0%}",
            f"Mode              : {self.config.mode}",
            f"Fold              : {self.config.n_folds}",
            f"Purge / Embargo   : {self.config.purge_bars} / {self.config.embargo_bars} bar",
            f"Fee / Slippage    : {self.fee_pct:.4%} / {self.slippage_pct:.4%}",
            "-" * 68,
        ]
        for f in self.folds:
            t, v, s = f.train, f.valid, f.test
            lines += [
                f"Fold {f.fold.index}:",
                f"  train [{t.window.start}:{t.window.end}] "
                f"{_format_ts(t.start_ts)} → {_format_ts(t.end_ts)}",
                f"  valid [{v.window.start}:{v.window.end}] "
                f"{_format_ts(v.start_ts)} → {_format_ts(v.end_ts)}",
                f"  test  [{s.window.start}:{s.window.end}] "
                f"{_format_ts(s.start_ts)} → {_format_ts(s.end_ts)}",
                f"  IS return (valid) : {v.metrics['total_return_pct']:+.2f}%",
                f"  OOS return (test) : {s.metrics['total_return_pct']:+.2f}% "
                f"(buy&hold {s.buy_hold_pct:+.2f}%)",
                f"  max DD test       : {s.metrics['max_drawdown_pct']:.2f}%",
                f"  profit factor     : {s.metrics['profit_factor']:.2f}",
                f"  trade (test)      : {s.metrics['num_trades']} "
                f"(win {s.metrics['win_rate_pct']:.0f}%, "
                f"expectancy {s.metrics['expectancy_usdt']:+.4f})",
                f"  OOS - IS          : {f.oos_vs_is_return_delta_pct:+.2f}%",
            ]
            diag = s.metrics.get("signal_diagnostics")
            if diag:
                lines.append(
                    f"  diag test         : bar {diag.get('bars', 0)} "
                    f"(valid {diag.get('bars_valid', 0)}, "
                    f"tradeable {diag.get('bars_tradeable', 0)}, "
                    f"warmup {diag.get('warmup_bars', 0)})"
                )
                lines.append(
                    f"  sinyal test       : entry {diag.get('entry_after_filter', 0)} "
                    f"dari breakout {diag.get('entry_before_filter', 0)}; "
                    f"tolak ema {diag.get('rejected_ema')}, "
                    f"adx {diag.get('rejected_adx')}, "
                    f"volume {diag.get('rejected_volume')}, "
                    f"rsi {diag.get('rejected_rsi')}"
                )
                lines.append(
                    f"  eksekusi test     : posisi dibuka {diag.get('positions_opened', 0)}, "
                    f"diblokir risk {diag.get('blocked_entries', 0)}"
                )
            for w in f.warnings:
                lines.append(f"  ! {w}")
        lines += [
            "-" * 68,
            f"Rata-rata return test : {agg.get('mean_test_return_pct', 0.0):+.2f}%",
            f"Fold test positif     : {agg.get('positive_test_folds', 0)}/{agg.get('num_folds', 0)}",
            f"Total trade test      : {agg.get('total_test_trades', 0)}",
            f"Rata-rata max DD test : {agg.get('mean_test_max_drawdown_pct', 0.0):.2f}%",
            f"Rata-rata OOS - IS    : {agg.get('mean_oos_vs_is_delta_pct', 0.0):+.2f}%",
        ]
        for w in self.warnings:
            lines.append(f"PERINGATAN: {w}")
        lines.append("=" * 68)
        return "\n".join(lines)


def _period_result(
    engine: BacktestEngine,
    frame: pd.DataFrame,
    window: Window,
    timeframe: str,
    min_trades: int,
) -> tuple[PeriodResult, list[str]]:
    start_ts = int(frame["timestamp"].iloc[0])
    end_ts = int(frame["timestamp"].iloc[-1])
    warmup = warmup_bars(engine.settings.strategy)
    warnings: list[str] = []

    if window.bars < warmup:
        # Periode terlalu pendek untuk indikator; jangan jalankan engine
        # (library indikator akan error). Laporkan sebagai periode kosong.
        initial_cash = engine.settings.backtest.initial_cash
        equity = pd.Series(np.full(len(frame), initial_cash, dtype="float64"))
        metrics = compute_metrics(equity, pd.DataFrame(), initial_cash, bars_per_year=0.0)
        warnings.append(
            f"{window.name}: {window.bars} bar < warmup strategi ({warmup}) — "
            "periode dilewati, sinyal tidak dihitung"
        )
        if 0 < min_trades:
            warnings.append(
                f"{window.name}: hanya 0 trade (< {min_trades}) — statistik belum kuat"
            )
        return (
            PeriodResult(
                window=window,
                start_ts=start_ts,
                end_ts=end_ts,
                metrics=metrics,
                buy_hold_pct=_buy_hold_pct(frame),
            ),
            warnings,
        )

    result = engine.run(frame)
    metrics = result.metrics
    diag = metrics.get("signal_diagnostics") or {}
    if metrics["num_trades"] == 0:
        warnings.append(
            f"{window.name}: 0 trade — tidak ada posisi dibuka, return 0%"
        )
    blocked = int(diag.get("blocked_entries", 0) or 0)
    if blocked > 0:
        warnings.append(
            f"{window.name}: {blocked} entry diblokir risk manager "
            "(mis. notional hasil sizing < min_notional_usdt)"
        )
    if metrics["num_trades"] < min_trades:
        warnings.append(
            f"{window.name}: hanya {metrics['num_trades']} trade "
            f"(< {min_trades}) — statistik belum kuat"
        )
    return (
        PeriodResult(
            window=window,
            start_ts=start_ts,
            end_ts=end_ts,
            metrics=metrics,
            buy_hold_pct=_buy_hold_pct(frame),
        ),
        warnings,
    )


def run_walk_forward(
    settings: Settings,
    df: pd.DataFrame,
    strategy: BaseStrategy | None = None,
    cfg: WalkForwardConfig | None = None,
) -> WalkForwardReport:
    """Jalankan walk-forward validation pada ``df`` (kronologis).

    Setiap periode (train/valid/test) dijalankan pada potongan DataFrame
    terpisah sehingga indikator dihitung ulang tanpa melihat masa depan.
    """
    validate_ohlcv(df)
    cfg = cfg or settings.walk_forward
    folds = make_folds(len(df), cfg)

    # Engine me-reset RiskManager setiap run dan strategi bersifat stateless,
    # sehingga aman dipakai ulang lintas periode tanpa membawa state.
    engine = BacktestEngine(settings, strategy=strategy)

    fold_results: list[FoldResult] = []
    report_warnings: list[str] = []
    for fold in folds:
        period_results = {}
        fold_warnings: list[str] = []
        for window in (fold.train, fold.valid, fold.test):
            frame = df.iloc[window.start : window.end].reset_index(drop=True)
            period_result, warnings = _period_result(
                engine,
                frame,
                window,
                settings.market.timeframe,
                cfg.min_trades_warning,
            )
            period_results[window.name] = period_result
            fold_warnings.extend(warnings)

        fold_results.append(
            FoldResult(
                fold=fold,
                train=period_results["train"],
                valid=period_results["valid"],
                test=period_results["test"],
                warnings=fold_warnings,
            )
        )

    total_test_trades = sum(f.test.metrics["num_trades"] for f in fold_results)
    if total_test_trades < cfg.min_trades_warning:
        report_warnings.append(
            f"Total trade out-of-sample hanya {total_test_trades} "
            f"(< {cfg.min_trades_warning}); hasil belum cukup untuk menyimpulkan edge."
        )

    return WalkForwardReport(
        folds=fold_results,
        config=cfg,
        fee_pct=settings.backtest.fee_pct,
        slippage_pct=settings.backtest.slippage_pct,
        strategy_name=engine.strategy.name,
        timeframe=settings.market.timeframe,
        total_bars=len(df),
        warnings=report_warnings,
    )

#!/usr/bin/env python3
"""Legacy BTC CLI shipped with Multi-Market Research Desk.

Contoh:
    python main.py check
    python main.py collect --days 180
    python main.py backtest --export
    python main.py paper --replay 500
    python main.py train-ml
    python main.py live      # selalu ditolak
"""

from __future__ import annotations

import argparse
import json
import logging
import platform
import shutil
import sys
import time
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any

import pandas as pd

from core.config import Settings
from core.logging_utils import setup_logging
from core.paths import DATA_DIR, PROJECT_ROOT, ensure_runtime_dirs
from live.guard import LiveTradingDisabled, live_trading_allowed, run_live
from market_data.storage import load_ohlcv
from risk.manager import RiskManager

logger = logging.getLogger("main")


# ---------------------------------------------------------------------- #
# Helpers
# ---------------------------------------------------------------------- #
def _print_json(payload: Any) -> None:
    print(json.dumps(payload, indent=2, default=str))


def _load_frame(path: str | None, settings: Settings) -> pd.DataFrame:
    if path:
        return load_ohlcv(path)
    from market_data.collector import MarketDataCollector

    collector = MarketDataCollector(settings.market)
    data_path = collector.local_path()
    if not data_path.exists():
        raise FileNotFoundError(
            f"Data belum ada di {data_path}. Jalankan `python main.py collect` dulu."
        )
    return load_ohlcv(data_path)


def _describe_frame(df: pd.DataFrame) -> dict[str, Any]:
    return {
        "rows": int(len(df)),
        "start": pd.Timestamp(int(df["timestamp"].iloc[0]), unit="ms", tz="UTC").isoformat(),
        "end": pd.Timestamp(int(df["timestamp"].iloc[-1]), unit="ms", tz="UTC").isoformat(),
    }


# ---------------------------------------------------------------------- #
# Commands
# ---------------------------------------------------------------------- #
def cmd_check(args: argparse.Namespace) -> int:
    settings = Settings.load(args.config)
    packages = ["ccxt", "pandas", "numpy", "ta", "lightgbm", "scikit-learn", "scipy"]
    versions: dict[str, str] = {}
    missing: list[str] = []
    for pkg in packages:
        try:
            versions[pkg] = version(pkg)
        except PackageNotFoundError:
            versions[pkg] = "TIDAK TERPASANG"
            missing.append(pkg)

    ensure_runtime_dirs()
    writable = {}
    for path in (DATA_DIR, PROJECT_ROOT / "logs"):
        try:
            probe = path / ".write_probe"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
            writable[str(path)] = True
        except OSError:
            writable[str(path)] = False

    from market_data.collector import MarketDataCollector

    collector = MarketDataCollector(settings.market)
    data_path = collector.local_path()
    data_info: dict[str, Any] = {"path": str(data_path), "exists": data_path.exists()}
    if data_path.exists():
        df = load_ohlcv(data_path)
        data_info.update(_describe_frame(df))

    allowed, live_reason = live_trading_allowed(settings)
    disk = shutil.disk_usage(PROJECT_ROOT)
    report = {
        "python": sys.version.split()[0],
        "platform": f"{platform.system()} {platform.machine()}",
        "packages": versions,
        "missing_packages": missing,
        "directories_writable": writable,
        "market_data": data_info,
        "live_trading_allowed": allowed,
        "live_trading_reason": live_reason,
        "emergency_stop_active": (DATA_DIR / "EMERGENCY_STOP").exists(),
        "disk_free_gb": round(disk.free / 1e9, 1),
        "test_runner": "unittest (pytest tidak terpasang)",
    }
    _print_json(report)
    return 0


def cmd_collect(args: argparse.Namespace) -> int:
    settings = Settings.load(args.config)
    from market_data.collector import MarketDataCollector, timeframe_to_ms
    from market_data.storage import load_dataset_metadata

    days = args.days if args.days is not None else settings.market.history_days
    # Perkiraan ukuran CSV (~90 byte/baris) sebelum mengunduh data besar.
    bars_est = int(days * 86_400_000 / timeframe_to_ms(settings.market.timeframe))
    est_bytes = bars_est * 90
    free = shutil.disk_usage(PROJECT_ROOT).free
    if est_bytes > free * 0.25:
        print(
            f"Dibatalkan: estimasi data {est_bytes / 1e6:.1f} MB melebihi 25% "
            f"ruang kosong ({free / 1e9:.1f} GB). Persempit --days.",
            file=sys.stderr,
        )
        return 2

    collector = MarketDataCollector(settings.market)
    try:
        df = collector.update_cache(days=days, full_refresh=args.full_refresh)
    finally:
        active_exchange = collector.active_exchange_id
        collector.close()
    info = _describe_frame(df)
    info["path"] = str(collector.local_path())
    info["exchange"] = active_exchange
    info["symbol"] = settings.market.symbol
    info["timeframe"] = settings.market.timeframe
    metadata = load_dataset_metadata(collector.local_path())
    if metadata is not None:
        info["dataset"] = metadata
    _print_json(info)
    return 0


def cmd_backtest(args: argparse.Namespace) -> int:
    settings = Settings.load(args.config)
    df = _load_frame(args.data, settings)

    from backtest.engine import BacktestEngine
    from strategies.registry import make_strategy

    signal_filter = None
    if args.ml_filter:
        from ml_filter.lightgbm_filter import LightGBMFilter, MLNotReadyError

        if not settings.ml.enabled:
            print(
                "ML filter nonaktif secara default (belum terbukti memiliki edge). "
                "Set \"ml.enabled\": true di config jika ingin bereksperimen.",
                file=sys.stderr,
            )
            return 2

        ml_filter = LightGBMFilter(settings.ml, settings.strategy)
        if not ml_filter.model_exists():
            print(
                f"Model ML belum ada di {ml_filter.model_path}.\n"
                "Jalankan `python main.py train-ml` terlebih dahulu.",
                file=sys.stderr,
            )
            return 2
        try:
            proba = ml_filter.predict_proba(df)
        except MLNotReadyError as exc:
            print(f"ML filter tidak bisa dipakai: {exc}", file=sys.stderr)
            return 2
        signal_filter = proba >= settings.ml.probability_threshold
        print(
            "PERINGATAN: prediksi ML diterapkan pada seluruh rentang backtest. "
            "Jika rentang itu termasuk periode training/validasi model, hasil "
            "mengandung in-sample bias dan tidak boleh dianggap bukti edge.",
            file=sys.stderr,
        )
        report_path = ml_filter.model_path.with_suffix(".report.json")
        if report_path.exists():
            try:
                report = json.loads(report_path.read_text(encoding="utf-8"))
                train_end = int(report.get("train_end_ts", 0))
                start_ts = int(df["timestamp"].iloc[0])
                if train_end and start_ts <= train_end:
                    print(
                        "PERINGATAN KERAS: backtest dimulai sebelum akhir periode "
                        "training model -> data leakage/in-sample.",
                        file=sys.stderr,
                    )
            except (OSError, ValueError, TypeError, KeyError):
                pass

    engine = BacktestEngine(
        settings, strategy=make_strategy(args.strategy, settings.strategy)
    )
    result = engine.run(df, signal_filter=signal_filter)
    print(result.summary())
    print(f"Periode data      : {_describe_frame(df)['start']} -> {_describe_frame(df)['end']}")

    if len(result.trades):
        trades = result.trades.copy()
        trades["entry_time"] = pd.to_datetime(trades["entry_ts"], unit="ms", utc=True)
        trades["exit_time"] = pd.to_datetime(trades["exit_ts"], unit="ms", utc=True)
        print("\nTrade terakhir:")
        print(
            trades[
                ["entry_time", "exit_time", "entry_price", "exit_price", "net_pnl", "return_pct", "exit_reason"]
            ]
            .tail(10)
            .to_string(index=False)
        )

    if args.export:
        ensure_runtime_dirs()
        trades_path = DATA_DIR / "backtest_trades.csv"
        equity_path = DATA_DIR / "backtest_equity.csv"
        result.trades.to_csv(trades_path, index=False)
        result.equity_curve.to_csv(equity_path, index=False)
        print(f"\nTrade  -> {trades_path}")
        print(f"Equity -> {equity_path}")
    return 0


def cmd_paper(args: argparse.Namespace) -> int:
    settings = Settings.load(args.config)
    from paper.runner import PaperTrader

    state_path = Path(args.state) if args.state else PROJECT_ROOT / settings.paper.state_file
    trader = PaperTrader(settings, state_path=state_path)

    collector = None
    if args.fetch:
        from market_data.collector import MarketDataCollector

        collector = MarketDataCollector(settings.market)

    def run_cycle(replay: int) -> dict[str, Any]:
        if collector is not None:
            collector.update_cache()
        return trader.run_once(replay_bars=replay)

    try:
        summary = run_cycle(args.replay)
        _print_json(summary)
        if args.loop:
            while True:
                time.sleep(args.interval)
                try:
                    summary = run_cycle(0)
                except KeyboardInterrupt:
                    raise
                except Exception as exc:  # noqa: BLE001
                    # Data exchange gagal/invalid: jangan buka posisi, lanjut
                    # pada siklus berikutnya.
                    logger.exception("Siklus paper trading gagal")
                    print(
                        json.dumps(
                            {"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "error": str(exc)}
                        ),
                        file=sys.stderr,
                    )
                    continue
                print(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), **summary}, default=str))
    except KeyboardInterrupt:
        print("\nPaper trading dihentikan.", file=sys.stderr)
    finally:
        if collector is not None:
            collector.close()
    return 0


def cmd_train_ml(args: argparse.Namespace) -> int:
    settings = Settings.load(args.config)
    df = _load_frame(args.data, settings)
    from ml_filter.lightgbm_filter import LightGBMFilter, MLNotReadyError

    ml_filter = LightGBMFilter(settings.ml, settings.strategy)
    try:
        report = ml_filter.train(df)
    except MLNotReadyError as exc:
        print(f"Model belum bisa dilatih: {exc}", file=sys.stderr)
        return 2
    _print_json(report)
    print(f"\nModel disimpan di {ml_filter.model_path}")
    print(
        "Catatan: metrik di atas adalah evaluasi statistik pada data test, "
        "bukan bukti strategi profitable. Selalu verifikasi dengan backtest "
        "walk-forward dan paper trading."
    )
    return 0


def cmd_live(args: argparse.Namespace) -> int:
    settings = Settings.load(args.config)
    try:
        run_live(settings)
    except LiveTradingDisabled as exc:
        print(f"Live trading dinonaktifkan: {exc}", file=sys.stderr)
        return 1
    return 0


def cmd_risk(args: argparse.Namespace) -> int:
    settings = Settings.load(args.config)
    from paper.runner import risk_state_path_for

    paper_state = Path(args.state) if args.state else PROJECT_ROOT / settings.paper.state_file
    manager = RiskManager(
        settings.risk,
        state_path=risk_state_path_for(paper_state),
        persist=True,
    )
    if args.emergency_stop:
        manager.trigger_emergency_stop(args.emergency_stop)
    if args.clear_emergency:
        manager.clear_emergency_stop()
    if args.reset:
        manager.reset_halt()
    _print_json(manager.status())
    return 0


def cmd_walk_forward(args: argparse.Namespace) -> int:
    settings = Settings.load(args.config)
    df = _load_frame(args.data, settings)
    from strategies.registry import make_strategy
    from validation.walk_forward import run_walk_forward

    strategy = make_strategy(args.strategy, settings.strategy)
    report = run_walk_forward(settings, df, strategy=strategy)
    info = _describe_frame(df)
    print(
        f"Periode data: {info['start']} -> {info['end']} "
        f"({info['rows']} bar, {settings.market.timeframe})"
    )
    print(report.summary())
    if args.export:
        ensure_runtime_dirs()
        out = DATA_DIR / "walk_forward_report.json"
        out.write_text(json.dumps(report.to_dict(), indent=2, default=str), encoding="utf-8")
        print(f"Report -> {out}")
    return 0


def cmd_robustness(args: argparse.Namespace) -> int:
    settings = Settings.load(args.config)
    df = _load_frame(args.data, settings)
    from strategies.registry import make_strategy
    from validation.robustness import run_robustness

    strategy = make_strategy(args.strategy, settings.strategy)
    report = run_robustness(settings, df, strategy=strategy)
    info = _describe_frame(df)
    print(
        f"Periode data: {info['start']} -> {info['end']} "
        f"({info['rows']} bar, {settings.market.timeframe})"
    )
    print(report.summary())
    if args.export:
        ensure_runtime_dirs()
        out = DATA_DIR / "robustness_report.json"
        out.write_text(json.dumps(report.to_dict(), indent=2, default=str), encoding="utf-8")
        print(f"Report -> {out}")
    return 0


def cmd_research(args: argparse.Namespace) -> int:
    settings = Settings.load(args.config)
    df = _load_frame(args.data, settings)
    from research.strategy_research import run_final_holdout, run_strategy_comparison

    names = (
        [s.strip() for s in args.strategies.split(",") if s.strip()]
        if args.strategies
        else None
    )
    info = _describe_frame(df)
    print(
        f"Periode data: {info['start']} -> {info['end']} "
        f"({info['rows']} bar, {settings.market.timeframe})"
    )

    if args.final:
        print(
            "PERINGATAN: final holdout dievaluasi sekali. Hasil ini TIDAK boleh "
            "dipakai untuk memilih strategi/parameter/filter; bila dipakai, "
            "klaim out-of-sample tidak lagi valid.",
            file=sys.stderr,
        )
        holdout_report = run_final_holdout(
            settings,
            df,
            strategy_names=names,
            holdout_ratio=args.holdout_ratio,
            ledger_path=DATA_DIR / "final_holdout_ledger.json",
        )
        print(holdout_report.summary())
        if args.export:
            ensure_runtime_dirs()
            out = DATA_DIR / "final_holdout_report.json"
            out.write_text(
                json.dumps(holdout_report.to_dict(), indent=2, default=str),
                encoding="utf-8",
            )
            print(f"Report -> {out}")
        return 0

    report = run_strategy_comparison(
        settings,
        df,
        strategy_names=names,
        holdout_ratio=args.holdout_ratio,
    )
    print(report.summary())
    if args.export:
        ensure_runtime_dirs()
        out = DATA_DIR / "strategy_research_report.json"
        out.write_text(json.dumps(report.to_dict(), indent=2, default=str), encoding="utf-8")
        print(f"Report -> {out}")
    return 0


def _dev_frame(args: argparse.Namespace, settings: Settings) -> tuple[pd.DataFrame, int]:
    """Ambil development data saja; final holdout tidak boleh dipakai riset."""
    df = _load_frame(args.data, settings)
    from research.strategy_research import split_dev_holdout

    split = split_dev_holdout(df, holdout_ratio=args.holdout_ratio)
    info = _describe_frame(df)
    print(
        f"Periode data penuh: {info['start']} -> {info['end']} "
        f"({info['rows']} bar, {settings.market.timeframe})"
    )
    print(
        f"RESEARCH ONLY: memakai dev {split.dev_bars} bar; "
        f"holdout {split.holdout_bars} bar TIDAK dipakai untuk riset/tuning."
    )
    return split.dev, split.holdout_bars


def cmd_edge_isolation(args: argparse.Namespace) -> int:
    settings = Settings.load(args.config)
    dev, _ = _dev_frame(args, settings)
    from research.edge_isolation import run_edge_isolation

    names = (
        [s.strip() for s in args.strategies.split(",") if s.strip()]
        if args.strategies
        else None
    )
    report = run_edge_isolation(settings, dev, strategy_names=names)
    print(report.summary())
    if args.export:
        ensure_runtime_dirs()
        out = DATA_DIR / "stage5_edge_isolation_report.json"
        out.write_text(json.dumps(report.to_dict(), indent=2, default=str), encoding="utf-8")
        print(f"Report -> {out}")
    return 0


def cmd_multi_timeframe(args: argparse.Namespace) -> int:
    settings = Settings.load(args.config)
    dev, _ = _dev_frame(args, settings)
    from research.timeframe_research import run_timeframe_research

    names = (
        [s.strip() for s in args.strategies.split(",") if s.strip()]
        if args.strategies
        else None
    )
    timeframes = tuple(t.strip() for t in args.timeframes.split(",") if t.strip())
    report = run_timeframe_research(
        settings,
        dev,
        strategy_names=names,
        timeframes=timeframes,
        n_segments=args.segments,
    )
    print(report.summary())
    if args.export:
        ensure_runtime_dirs()
        out = DATA_DIR / "stage5_multi_timeframe_report.json"
        out.write_text(json.dumps(report.to_dict(), indent=2, default=str), encoding="utf-8")
        print(f"Report -> {out}")
    return 0


def cmd_research_walk_forward(args: argparse.Namespace) -> int:
    settings = Settings.load(args.config)
    dev, _ = _dev_frame(args, settings)
    from research.research_walk_forward import run_research_walk_forward

    names = (
        [s.strip() for s in args.strategies.split(",") if s.strip()]
        if args.strategies
        else None
    )
    report = run_research_walk_forward(
        settings,
        dev,
        strategy_names=names,
        n_folds=args.folds,
        ledger_path=DATA_DIR / "final_holdout_ledger.json",
    )
    print(report.summary())
    if args.export:
        ensure_runtime_dirs()
        out = DATA_DIR / "stage5_research_walk_forward_report.json"
        out.write_text(json.dumps(report.to_dict(), indent=2, default=str), encoding="utf-8")
        print(f"Report -> {out}")
    return 0


def cmd_stage5(args: argparse.Namespace) -> int:
    settings = Settings.load(args.config)
    dev, _ = _dev_frame(args, settings)
    from research.stage5 import run_stage5

    names = (
        [s.strip() for s in args.strategies.split(",") if s.strip()]
        if args.strategies
        else None
    )
    timeframes = tuple(t.strip() for t in args.timeframes.split(",") if t.strip())
    report = run_stage5(
        settings,
        dev,
        strategy_names=names,
        timeframes=timeframes,
        n_folds=args.folds,
        n_segments=args.segments,
        ledger_path=DATA_DIR / "final_holdout_ledger.json",
    )
    print(report.summary())
    if args.export:
        ensure_runtime_dirs()
        out = DATA_DIR / "stage5_diagnostic_report.json"
        out.write_text(json.dumps(report.to_dict(), indent=2, default=str), encoding="utf-8")
        print(f"Report -> {out}")
    return 0


def cmd_stage6(args: argparse.Namespace) -> int:
    settings = Settings.load(args.config)
    dev, _ = _dev_frame(args, settings)
    from research.stage6 import export_experiments, render_markdown, run_stage6

    names = (
        [s.strip() for s in args.strategies.split(",") if s.strip()]
        if args.strategies
        else None
    )
    timeframes = tuple(t.strip() for t in args.timeframes.split(",") if t.strip())
    report = run_stage6(
        settings,
        dev,
        strategy_names=names,
        timeframes=timeframes,
        n_folds=args.folds,
        ledger_path=DATA_DIR / "final_holdout_ledger.json",
        include_timeframes=not args.skip_timeframes,
        include_walk_forward=not args.skip_walk_forward,
    )
    print(report.summary())
    if args.export:
        ensure_runtime_dirs()
        out = DATA_DIR / "stage6_diagnostic_report.json"
        out.write_text(json.dumps(report.to_dict(), indent=2, default=str), encoding="utf-8")
        md = DATA_DIR / "stage6_research_report.md"
        md.write_text(render_markdown(report), encoding="utf-8")
        experiments = export_experiments(report, DATA_DIR / "stage6_experiments")
        print(f"Report JSON -> {out}")
        print(f"Report MD   -> {md}")
        print(f"Experiments -> {len(experiments)} file di {DATA_DIR / 'stage6_experiments'}")
    return 0


def cmd_stage7(args: argparse.Namespace) -> int:
    settings = Settings.load(args.config)
    dev, _ = _dev_frame(args, settings)
    from research.stage7 import (
        export_experiments,
        render_confirmation,
        render_markdown,
        run_stage7,
    )

    report = run_stage7(
        settings,
        dev,
        ledger_path=DATA_DIR / "final_holdout_ledger.json",
        design_doc_path=DATA_DIR / "stage7_hypothesis_design.md",
        n_boot=args.n_boot,
        seed=args.seed,
    )
    print(report.summary())
    if args.export:
        ensure_runtime_dirs()
        out = DATA_DIR / "stage7_diagnostic_report.json"
        out.write_text(
            json.dumps(report.to_dict(), indent=2, default=str), encoding="utf-8"
        )
        md = DATA_DIR / "stage7_research_report.md"
        md.write_text(render_markdown(report), encoding="utf-8")
        confirmation = DATA_DIR / "stage7_hypothesis_confirmation.md"
        confirmation.write_text(render_confirmation(report), encoding="utf-8")
        ledger = DATA_DIR / "stage7_experiment_ledger.json"
        ledger.write_text(
            json.dumps(report.frozen_ledger, indent=2, default=str), encoding="utf-8"
        )
        experiments = export_experiments(report, DATA_DIR / "stage7_experiments")
        print(f"Report JSON -> {out}")
        print(f"Report MD   -> {md}")
        print(f"Confirmation -> {confirmation}")
        print(f"Ledger      -> {ledger}")
        print(f"Experiments -> {len(experiments)} file di {DATA_DIR / 'stage7_experiments'}")
    return 0


# ---------------------------------------------------------------------- #
# Stage 8 — Track A (MTF analyst) & Track B (forward data)
# ---------------------------------------------------------------------- #
def _print_stage8_panel(result: Any) -> None:
    print(f"Symbol        : {result.snapshot['symbol']}")
    print(f"As-of (UTC)   : {result.snapshot['asof_utc']}")
    print(f"Data status   : {result.snapshot['data_status']}")
    print(f"Market state  : {result.state.state} (sebelumnya {result.state.prev_state})")
    print(f"Bias          : " + " · ".join(
        f"{tf}={result.snapshot['bias'][tf]}" for tf in ("h1", "m15", "m5", "m1")
    ))
    print(f"Opportunity   : {result.opportunity.get('status')} "
          f"(setup {result.opportunity.get('setup_type')}, skor {result.opportunity.get('score')})")
    print(f"Warnings      : {result.warnings.get('count')} "
          f"(countertrend={result.warnings.get('countertrend_risk')}, "
          f"conflict={result.warnings.get('htf_ltf_conflict')})")
    print("-" * 62)
    for key, value in result.panel.items():
        print(f"{key:22s}: {value or '-'}")


def cmd_stage8_analyze(args: argparse.Namespace) -> int:
    from analysis.stage8 import export_artifacts, run_analysis

    result = run_analysis(DATA_DIR, symbol=args.symbol, asof=args.asof)
    _print_stage8_panel(result)
    if args.export:
        ensure_runtime_dirs()
        written = export_artifacts(result, DATA_DIR, mt5_dir=args.mt5_dir)
        for name, path in sorted(written.items()):
            print(f"{name:16s} -> {path}")
    return 0


def cmd_stage8_mtf_report(args: argparse.Namespace) -> int:
    from analysis.stage8 import DISCLAIMER, export_artifacts, run_analysis
    from forward.collector import render_report, store_summary

    result = run_analysis(DATA_DIR, symbol=args.symbol, asof=args.asof)
    _print_stage8_panel(result)
    if not args.export:
        print("\n(Tambahkan --export untuk menulis laporan & snapshot.)")
        return 0

    ensure_runtime_dirs()
    written = export_artifacts(result, DATA_DIR, mt5_dir=args.mt5_dir)
    summary = store_summary(DATA_DIR, args.symbol)
    collection_path = DATA_DIR / "stage8_data_collection_report.md"
    collection_path.write_text(
        render_report(summary, disclaimer=DISCLAIMER), encoding="utf-8", newline="\n"
    )
    written["data_collection_report"] = str(collection_path)
    written["report_md"] = str(DATA_DIR / "stage8_mtf_analysis_report.md")
    for name, path in sorted(written.items()):
        print(f"{name:22s} -> {path}")
    return 0


def cmd_stage8_collect(args: argparse.Namespace) -> int:
    from analysis.stage8 import DISCLAIMER
    from forward.collector import (
        FORWARD_TIMEFRAMES,
        ForwardCollector,
        render_report,
        store_summary,
        verify_forward_store,
    )

    if args.verify:
        result = verify_forward_store(DATA_DIR, args.symbol)
        _print_json(result)
        return 0 if result["ok"] else 1

    timeframes = tuple(t.strip() for t in args.timeframes.split(",") if t.strip())
    unknown = [tf for tf in timeframes if tf not in FORWARD_TIMEFRAMES]
    if unknown:
        print(
            f"Error: timeframe tidak didukung: {unknown}. Pilihan: {list(FORWARD_TIMEFRAMES)}",
            file=sys.stderr,
        )
        return 2

    collector = ForwardCollector(DATA_DIR, symbol=args.symbol)
    reports = []
    try:
        for timeframe in timeframes:
            report = collector.collect(
                timeframe, days=args.days, dry_run=args.dry_run
            )
            reports.append(report)
            print(
                f"{timeframe:4s} fetched={report.fetched_bars:6d} new={report.new_bars:6d} "
                f"in_progress={report.dropped_in_progress:3d} gaps={len(report.gaps):3d} "
                f"anomalies={len(report.anomalies):3d} errors={len(report.errors):2d} "
                f"partitions={len(report.partitions)}",
                file=sys.stderr if args.json else sys.stdout,
            )
    finally:
        collector.close()

    if args.json:
        _print_json([report.as_dict() for report in reports])

    if args.export and not args.dry_run:
        ensure_runtime_dirs()
        summary = store_summary(DATA_DIR, args.symbol)
        out = DATA_DIR / "stage8_data_collection_report.md"
        out.write_text(
            render_report(summary, reports=reports, disclaimer=DISCLAIMER),
            encoding="utf-8",
            newline="\n",
        )
        print(f"Data collection report -> {out}", file=sys.stderr if args.json else sys.stdout)

    failed = any(report.errors or report.anomalies for report in reports)
    return 1 if failed else 0


# ---------------------------------------------------------------------- #
# Parser
# ---------------------------------------------------------------------- #
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Multi-Market Research Desk — legacy BTC CLI")
    parser.add_argument("--config", default=None, help="Path config JSON (default: config/settings.json)")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("check", help="Cek environment, dependency, data, dan status live")

    collect = sub.add_parser("collect", help="Unduh OHLCV via CCXT public API")
    collect.add_argument("--days", type=int, default=None, help="Jumlah hari riwayat")
    collect.add_argument("--full-refresh", action="store_true", help="Unduh ulang seluruh riwayat")

    backtest = sub.add_parser("backtest", help="Backtest strategi pada data lokal")
    backtest.add_argument("--data", default=None, help="Path CSV OHLCV alternatif")
    backtest.add_argument("--strategy", default="trend_breakout", help="Nama strategi dari registry")
    backtest.add_argument("--ml-filter", action="store_true", help="Saring entry dengan LightGBM")
    backtest.add_argument("--export", action="store_true", help="Simpan trade & equity ke data/")

    paper = sub.add_parser("paper", help="Paper trading dengan modal virtual")
    paper.add_argument("--state", default=None, help="Path state JSON paper trading")
    paper.add_argument("--replay", type=int, default=0, help="Replay N bar terakhir saat state baru")
    paper.add_argument("--fetch", action="store_true", help="Update data dari exchange sebelum run")
    paper.add_argument("--loop", action="store_true", help="Jalankan berulang")
    paper.add_argument("--interval", type=int, default=3600, help="Interval loop dalam detik")

    ml = sub.add_parser("train-ml", help="Latih filter LightGBM (opsional)")
    ml.add_argument("--data", default=None, help="Path CSV OHLCV alternatif")

    sub.add_parser("live", help="Live trading (selalu ditolak pada versi ini)")

    risk = sub.add_parser("risk", help="Status & kontrol risk manager paper trading")
    risk.add_argument("--state", default=None, help="Path paper state JSON")
    risk.add_argument("--emergency-stop", default=None, metavar="REASON", help="Aktifkan emergency stop")
    risk.add_argument("--clear-emergency", action="store_true", help="Hapus emergency stop")
    risk.add_argument("--reset", action="store_true", help="Reset halt manual")

    wf = sub.add_parser("walk-forward", help="Walk-forward validation kronologis (out-of-sample)")
    wf.add_argument("--data", default=None, help="Path CSV OHLCV alternatif")
    wf.add_argument("--strategy", default="trend_breakout", help="Nama strategi dari registry")
    wf.add_argument("--export", action="store_true", help="Simpan report JSON ke data/")

    robust = sub.add_parser("robustness", help="Sensitivity & regime testing (diagnostik)")
    robust.add_argument("--data", default=None, help="Path CSV OHLCV alternatif")
    robust.add_argument("--strategy", default="trend_breakout", help="Nama strategi dari registry")
    robust.add_argument("--export", action="store_true", help="Simpan report JSON ke data/")

    research = sub.add_parser("research", help="Riset pembanding strategi & final holdout OOS")
    research.add_argument("--data", default=None, help="Path CSV OHLCV alternatif")
    research.add_argument("--strategies", default=None, help="Daftar dipisah koma (default: semua)")
    research.add_argument(
        "--final",
        action="store_true",
        help="Evaluasi final holdout sekali pakai (tidak boleh untuk memilih strategi)",
    )
    research.add_argument("--holdout-ratio", type=float, default=0.2, help="Proporsi holdout akhir")
    research.add_argument("--export", action="store_true", help="Simpan report JSON ke data/")

    edge = sub.add_parser(
        "edge-isolation",
        help="RESEARCH ONLY: sinyal vs risk manager, fixed-notional, B&H, cash, matched exposure",
    )
    edge.add_argument("--data", default=None, help="Path CSV OHLCV alternatif")
    edge.add_argument("--strategies", default=None, help="Daftar dipisah koma (default: lima strategi)")
    edge.add_argument("--holdout-ratio", type=float, default=0.2, help="Proporsi holdout yang dipisah")
    edge.add_argument("--export", action="store_true", help="Simpan report JSON ke data/")

    mtf = sub.add_parser(
        "multi-timeframe",
        help="RESEARCH ONLY: riset 1h/4h/1d dengan resampling kronologis",
    )
    mtf.add_argument("--data", default=None, help="Path CSV OHLCV alternatif")
    mtf.add_argument("--strategies", default=None, help="Daftar dipisah koma (default: lima strategi)")
    mtf.add_argument("--timeframes", default="1h,4h,1d", help="Daftar timeframe dipisah koma")
    mtf.add_argument("--segments", type=int, default=4, help="Jumlah segmen stabilitas")
    mtf.add_argument("--holdout-ratio", type=float, default=0.2, help="Proporsi holdout yang dipisah")
    mtf.add_argument("--export", action="store_true", help="Simpan report JSON ke data/")

    rwf = sub.add_parser(
        "research-walk-forward",
        help="RESEARCH ONLY: walk-forward >=5 fold pada development data",
    )
    rwf.add_argument("--data", default=None, help="Path CSV OHLCV alternatif")
    rwf.add_argument("--strategies", default=None, help="Daftar dipisah koma (default: lima strategi)")
    rwf.add_argument("--folds", type=int, default=5, help="Jumlah fold (target test >=6 bulan/fold)")
    rwf.add_argument("--holdout-ratio", type=float, default=0.2, help="Proporsi holdout yang dipisah")
    rwf.add_argument("--export", action="store_true", help="Simpan report JSON ke data/")

    stage5 = sub.add_parser(
        "stage5",
        help="RESEARCH ONLY: laporan diagnostik Tahap 5 (edge + timeframe + walk-forward)",
    )
    stage5.add_argument("--data", default=None, help="Path CSV OHLCV alternatif")
    stage5.add_argument("--strategies", default=None, help="Daftar dipisah koma (default: lima strategi)")
    stage5.add_argument("--timeframes", default="1h,4h,1d", help="Daftar timeframe dipisah koma")
    stage5.add_argument("--segments", type=int, default=4, help="Jumlah segmen stabilitas")
    stage5.add_argument("--folds", type=int, default=5, help="Jumlah fold walk-forward")
    stage5.add_argument("--holdout-ratio", type=float, default=0.2, help="Proporsi holdout yang dipisah")
    stage5.add_argument("--export", action="store_true", help="Simpan report JSON ke data/")

    stage6 = sub.add_parser(
        "stage6",
        help="RESEARCH ONLY: market regime & gross edge discovery (Tahap 6)",
    )
    stage6.add_argument("--data", default=None, help="Path CSV OHLCV alternatif")
    stage6.add_argument("--strategies", default=None, help="Daftar dipisah koma (default: lima strategi)")
    stage6.add_argument("--timeframes", default="1h,4h,1d", help="Daftar timeframe dipisah koma")
    stage6.add_argument("--folds", type=int, default=5, help="Jumlah fold walk-forward")
    stage6.add_argument("--holdout-ratio", type=float, default=0.2, help="Proporsi holdout yang dipisah")
    stage6.add_argument("--skip-timeframes", action="store_true", help="Lewati blok perbandingan timeframe")
    stage6.add_argument("--skip-walk-forward", action="store_true", help="Lewati blok walk-forward")
    stage6.add_argument(
        "--export",
        action="store_true",
        help="Simpan report JSON + Markdown + eksperimen ke data/",
    )

    stage7 = sub.add_parser(
        "stage7",
        help="RESEARCH ONLY: konfirmasi edge independen & hipotesis pasar (Tahap 7)",
    )
    stage7.add_argument("--data", default=None, help="Path CSV OHLCV alternatif")
    stage7.add_argument("--holdout-ratio", type=float, default=0.2, help="Proporsi holdout yang dipisah")
    stage7.add_argument("--n-boot", type=int, default=1000, help="Jumlah bootstrap (deterministik per seed)")
    stage7.add_argument("--seed", type=int, default=7, help="Seed RNG untuk reproducibility")
    stage7.add_argument(
        "--export",
        action="store_true",
        help="Simpan report JSON + Markdown + ledger + eksperimen ke data/",
    )

    stage8_analyze = sub.add_parser(
        "stage8-analyze",
        help="RESEARCH ONLY: analisis multi-timeframe H1/M15/M5/M1 (tanpa order)",
    )
    stage8_analyze.add_argument("--symbol", default="BTC/USDT", help="Simbol CCXT")
    stage8_analyze.add_argument(
        "--asof", default=None, help="Cutoff UTC ISO (default: closed candle terakhir)"
    )
    stage8_analyze.add_argument(
        "--mt5-dir", default=None, help="Folder MQL5/Files untuk salinan snapshot bridge"
    )
    stage8_analyze.add_argument(
        "--export", action="store_true", help="Simpan snapshot, laporan, diagnostic, SVG ke data/"
    )

    stage8_collect = sub.add_parser(
        "stage8-collect",
        help="FORWARD ONLY: koleksi OHLCV closed candle via public API (tanpa order)",
    )
    stage8_collect.add_argument("--symbol", default="BTC/USDT", help="Simbol CCXT")
    stage8_collect.add_argument(
        "--timeframes", default="1h,15m,5m,1m", help="Daftar timeframe dipisah koma"
    )
    stage8_collect.add_argument("--days", type=int, default=None, help="Override jumlah hari")
    stage8_collect.add_argument(
        "--dry-run", action="store_true", help="Fetch & validasi tanpa menulis apa pun"
    )
    stage8_collect.add_argument(
        "--verify", action="store_true", help="Verifikasi hash chain & file tanpa fetch"
    )
    stage8_collect.add_argument("--json", action="store_true", help="Cetak laporan run sebagai JSON")
    stage8_collect.add_argument(
        "--export", action="store_true", help="Tulis stage8_data_collection_report.md ke data/"
    )

    stage8_report = sub.add_parser(
        "stage8-mtf-report",
        help="RESEARCH ONLY: laporan MTF + snapshot MT5 + contoh SVG (tanpa order)",
    )
    stage8_report.add_argument("--symbol", default="BTC/USDT", help="Simbol CCXT")
    stage8_report.add_argument(
        "--asof", default=None, help="Cutoff UTC ISO (default: closed candle terakhir)"
    )
    stage8_report.add_argument(
        "--mt5-dir", default=None, help="Folder MQL5/Files untuk salinan snapshot bridge"
    )
    stage8_report.add_argument(
        "--export", action="store_true", help="Simpan seluruh deliverable Stage 8 ke data/"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    settings = Settings.load(args.config)
    setup_logging(settings.runtime.log_level)

    commands = {
        "check": cmd_check,
        "collect": cmd_collect,
        "backtest": cmd_backtest,
        "paper": cmd_paper,
        "train-ml": cmd_train_ml,
        "live": cmd_live,
        "risk": cmd_risk,
        "walk-forward": cmd_walk_forward,
        "robustness": cmd_robustness,
        "research": cmd_research,
        "edge-isolation": cmd_edge_isolation,
        "multi-timeframe": cmd_multi_timeframe,
        "research-walk-forward": cmd_research_walk_forward,
        "stage5": cmd_stage5,
        "stage6": cmd_stage6,
        "stage7": cmd_stage7,
        "stage8-analyze": cmd_stage8_analyze,
        "stage8-collect": cmd_stage8_collect,
        "stage8-mtf-report": cmd_stage8_mtf_report,
    }
    try:
        return commands[args.command](args)
    except FileNotFoundError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001
        logger.exception("Perintah %s gagal", args.command)
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

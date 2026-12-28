"""Paper trading persisten tanpa uang sungguhan.

Mensimulasikan strategi pada candle yang sudah closed menggunakan modal
virtual. State (kas, posisi, waktu bar terakhir, status risk) disimpan ke
JSON sehingga bisa dilanjutkan antar-run.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from core.config import Settings
from core.lockfile import FileLock, LockError
from core.paths import PROJECT_ROOT
from execution.broker import SimulatedBroker
from execution.rules import ExitDecision, evaluate_exit
from market_data.collector import MarketDataCollector
from market_data.storage import load_ohlcv
from risk.manager import RiskManager, RiskState
from strategies.indicators import finite, validate_ohlcv, warmup_bars
from strategies.trend_breakout import TrendBreakoutStrategy

logger = logging.getLogger(__name__)


def risk_state_path_for(paper_state_path: str | Path) -> Path:
    """Path file risk state yang berpasangan dengan paper state."""
    return Path(paper_state_path).parent / "paper_risk_state.json"


class PaperTrader:
    def __init__(
        self,
        settings: Settings,
        state_path: str | Path | None = None,
        data_path: str | Path | None = None,
        lock_path: str | Path | None = None,
    ) -> None:
        self.settings = settings
        self.state_path = Path(state_path) if state_path else PROJECT_ROOT / settings.paper.state_file
        self.data_path = Path(data_path) if data_path else self._default_data_path()
        # Lock path default berada di samping state file bila state kustom
        # diberikan (mis. test), agar tidak menyentuh data/ proyek.
        if lock_path is not None:
            self.lock_path = Path(lock_path)
        elif state_path is not None:
            self.lock_path = self.state_path.with_suffix(self.state_path.suffix + ".lock")
        else:
            self.lock_path = PROJECT_ROOT / settings.paper.lock_file
        self.lock_timeout = float(settings.paper.lock_timeout_seconds)
        self.strategy = TrendBreakoutStrategy(settings.strategy)
        self.broker = SimulatedBroker(
            settings.backtest.initial_cash,
            settings.backtest.fee_pct,
            settings.backtest.slippage_pct,
        )
        self.risk = RiskManager(
            settings.risk,
            state_path=risk_state_path_for(self.state_path),
            persist=True,
        )
        # Muat risk state dari disk (persist=True di atas), tetapi jangan
        # menulis per-bar: risk state hanya disimpan bersamaan dengan
        # snapshot paper (lihat _save_state) agar tetap konsisten saat crash.
        self.risk.persist = False
        self.last_processed_ts: int | None = None
        self.created_at: str | None = None
        self.trade_log: list[dict[str, Any]] = []
        self._loaded = False

    def _default_data_path(self) -> Path:
        collector = MarketDataCollector(self.settings.market)
        return collector.local_path()

    # ------------------------------------------------------------------ #
    # Persistence
    # ------------------------------------------------------------------ #
    def _load_state(self) -> None:
        if self._loaded or not self.state_path.exists():
            self._loaded = True
            return
        raw = json.loads(self.state_path.read_text(encoding="utf-8"))
        self.broker = SimulatedBroker.from_dict(raw["broker"])
        self.last_processed_ts = raw.get("last_processed_ts")
        self.created_at = raw.get("created_at")
        self.trade_log = list(raw.get("trades") or [])
        risk_raw = raw.get("risk")
        # File risk_state terpisah adalah sumber kebenaran (bisa lebih baru,
        # mis. emergency stop diaktifkan via CLI). Snapshot lama di paper
        # state hanya dipakai bila file risk state belum pernah ada.
        if risk_raw and not self.risk.state_path.exists():
            valid = {f.name for f in dataclasses.fields(RiskState)}
            self.risk.state = RiskState(**{k: v for k, v in risk_raw.items() if k in valid})
        self._loaded = True

    def _save_state(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        # Simpan risk state lebih dulu (atomik) lalu snapshot paper (atomik).
        # Keduanya mencerminkan kondisi akhir run yang sama; bila crash di
        # antara, paling buruk risk state sedikit lebih maju (arah aman).
        self.risk.save()
        payload = {
            "version": 1,
            "broker": self.broker.to_dict(),
            "risk": dataclasses.asdict(self.risk.state),
            "last_processed_ts": self.last_processed_ts,
            "created_at": self.created_at or datetime.now(timezone.utc).isoformat(),
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "trades": self.trade_log[-1000:],
        }
        tmp = self.state_path.with_suffix(self.state_path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        os.replace(tmp, self.state_path)

    # ------------------------------------------------------------------ #
    # Run
    # ------------------------------------------------------------------ #
    def run_once(
        self,
        df: pd.DataFrame | None = None,
        replay_bars: int = 0,
    ) -> dict[str, Any]:
        """Jalankan satu siklus dengan lock eksklusif pada state.

        Lock mencegah dua proses memproses state yang sama bersamaan (yang
        bisa menduplikasi trade / merusak snapshot). Lock dilepas otomatis
        oleh OS bila proses crash.
        """
        lock = FileLock(self.lock_path, timeout=self.lock_timeout)
        try:
            lock.acquire()
        except LockError as exc:
            logger.warning("Paper trading dilewati: %s", exc)
            raise
        try:
            return self._run_once_locked(df, replay_bars)
        finally:
            lock.release()

    def _run_once_locked(
        self,
        df: pd.DataFrame | None = None,
        replay_bars: int = 0,
    ) -> dict[str, Any]:
        self._ensure_loaded()
        if df is None:
            if not self.data_path.exists():
                raise FileNotFoundError(
                    f"Data belum ada: {self.data_path}. Jalankan `python main.py collect` dulu."
                )
            df = load_ohlcv(self.data_path)

        validate_ohlcv(df)
        minimum = warmup_bars(self.settings.strategy) + 2
        if len(df) < minimum:
            raise ValueError(f"Data terlalu pendek: {len(df)} bar < {minimum} bar minimum")

        signals = self.strategy.generate_signals(df)
        ts = signals["timestamp"].to_numpy(dtype="int64")
        opens = signals["open"].to_numpy(dtype="float64")
        highs = signals["high"].to_numpy(dtype="float64")
        lows = signals["low"].to_numpy(dtype="float64")
        closes = signals["close"].to_numpy(dtype="float64")
        atr = signals["atr"].to_numpy(dtype="float64")
        entry_sig = signals["entry_signal"].to_numpy(dtype=bool)
        exit_sig = signals["exit_signal"].to_numpy(dtype=bool)
        n = len(signals)

        if self.last_processed_ts is None and replay_bars <= 0:
            self.last_processed_ts = int(ts[-1])
            self._save_state()
            return self._summary(processed_bars=0, new_trades=[])

        if self.last_processed_ts is None:
            start = max(1, n - int(replay_bars))
        else:
            start = max(1, int(np.searchsorted(ts, int(self.last_processed_ts), side="right")))

        cfg = self.settings.backtest
        new_trades: list[dict[str, Any]] = []
        processed = 0

        for i in range(start, n):
            prev = i - 1
            if self.broker.in_position:
                position = self.broker.position
                assert position is not None
                decision: ExitDecision | None = None
                if self.risk.halted:
                    decision = ExitDecision("risk_halt", float(opens[i]))
                else:
                    decision = evaluate_exit(
                        opens[i],
                        highs[i],
                        lows[i],
                        closes[i],
                        position,
                        bars_held=i - position.entry_index,
                        exit_signal=bool(exit_sig[prev]),
                        config=cfg,
                    )
                if decision is not None:
                    trade = self.broker.sell(decision.price, int(ts[i]), decision.reason)
                    trade["bars_held"] = i - position.entry_index
                    trade["entry_time"] = pd.Timestamp(int(trade["entry_ts"]), unit="ms", tz="UTC").isoformat()
                    trade["exit_time"] = pd.Timestamp(int(trade["exit_ts"]), unit="ms", tz="UTC").isoformat()
                    new_trades.append(trade)
                    self.trade_log.append(trade)
                    self.risk.on_trade_closed(
                        trade["net_pnl"], self.broker.equity(float(closes[i])), int(ts[i])
                    )
            elif entry_sig[prev] and finite(atr[prev]) and atr[prev] > 0:
                equity = self.broker.equity(float(opens[i]))
                allowed, _ = self.risk.can_trade(equity, int(ts[i]))
                if allowed:
                    entry_fill = float(opens[i]) * (1.0 + cfg.slippage_pct)
                    stop_price = entry_fill - cfg.stop_loss_atr * float(atr[prev])
                    notional = self.risk.position_size(
                        equity,
                        self.broker.cash,
                        float(opens[i]),
                        stop_price,
                        cfg.fee_pct,
                        cfg.slippage_pct,
                    )
                    if notional > 0:
                        self.broker.buy(float(opens[i]), notional, int(ts[i]), float(atr[prev]), i)

            equity = self.broker.equity(float(closes[i]))
            self.risk.update_equity(equity, int(ts[i]))
            self.last_processed_ts = int(ts[i])
            processed += 1

        self._save_state()
        return self._summary(processed_bars=processed, new_trades=new_trades)

    # ------------------------------------------------------------------ #
    # Informational
    # ------------------------------------------------------------------ #
    def position_view(self) -> dict[str, Any] | None:
        pos = self.broker.position
        if pos is None:
            return None
        return {
            "entry_time": pd.Timestamp(pos.entry_ts, unit="ms", tz="UTC").isoformat(),
            "entry_price": pos.entry_price,
            "qty": pos.qty,
            "notional": pos.notional,
        }

    def _summary(self, processed_bars: int, new_trades: list[dict[str, Any]]) -> dict[str, Any]:
        self._load_state()
        last_close = None
        if self.data_path.exists():
            try:
                local = load_ohlcv(self.data_path)
                last_close = float(local["close"].iloc[-1])
            except (FileNotFoundError, ValueError):
                last_close = None
        equity = self.broker.equity(last_close) if last_close is not None else self.broker.cash
        return {
            "processed_bars": processed_bars,
            "new_trades": new_trades,
            "num_new_trades": len(new_trades),
            "total_trades": len(self.trade_log),
            "cash_usdt": round(self.broker.cash, 6),
            "position": self.position_view(),
            "equity_usdt": round(equity, 6),
            "last_processed_ts": self.last_processed_ts,
            "last_processed_time": pd.Timestamp(self.last_processed_ts, unit="ms", tz="UTC").isoformat()
            if self.last_processed_ts
            else None,
            "risk": self.risk.status(),
            "state_file": str(self.state_path),
        }

    def _ensure_loaded(self) -> None:
        self._load_state()

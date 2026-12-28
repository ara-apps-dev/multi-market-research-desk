"""Risk management terpisah dari strategi dan AI.

Menangani:
- batas risiko per trade (position sizing berbasis jarak stop),
- batas eksposur posisi,
- daily loss limit (UTC day),
- max drawdown dari equity peak,
- consecutive losses,
- emergency stop berbasis file (manual kill switch).

Modul ini tidak bergantung pada strategi maupun model ML.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from core.config import RiskConfig
from core.paths import DATA_DIR

logger = logging.getLogger(__name__)


def _to_utc(ts: int | float | datetime | pd.Timestamp) -> pd.Timestamp:
    if isinstance(ts, pd.Timestamp):
        stamp = ts
    elif isinstance(ts, datetime):
        stamp = pd.Timestamp(ts)
    else:
        stamp = pd.Timestamp(int(ts), unit="ms")
    if stamp.tzinfo is None:
        stamp = stamp.tz_localize("UTC")
    return stamp.tz_convert("UTC")


@dataclass
class RiskState:
    day: str | None = None
    day_start_equity: float = 0.0
    realized_pnl_today: float = 0.0
    consecutive_losses: int = 0
    peak_equity: float = 0.0
    halted: bool = False
    halt_reason: str | None = None
    halted_at: str | None = None


class RiskManager:
    def __init__(
        self,
        config: RiskConfig,
        state_path: str | Path | None = None,
        emergency_file: str | Path | None = None,
        persist: bool = False,
        check_emergency: bool = True,
    ) -> None:
        self.config = config
        self.state = RiskState()
        self.persist = persist
        # Backtest memakai check_emergency=False agar hasil tidak dipengaruhi
        # file emergency stop nyata di disk (determinisme).
        self.check_emergency = check_emergency
        self.state_path = Path(state_path) if state_path else DATA_DIR / "risk_state.json"
        self.emergency_file = Path(emergency_file) if emergency_file else DATA_DIR / "EMERGENCY_STOP"
        if persist and self.state_path.exists():
            self._load()

    # ------------------------------------------------------------------ #
    # Status
    # ------------------------------------------------------------------ #
    @property
    def halted(self) -> bool:
        return self.state.halted or self.emergency_active

    @property
    def emergency_active(self) -> bool:
        return self.check_emergency and self.emergency_file.exists()

    def status(self) -> dict[str, Any]:
        return {
            **dataclasses.asdict(self.state),
            "emergency_active": self.emergency_active,
            "max_risk_per_trade_pct": self.config.max_risk_per_trade_pct,
            "max_position_pct": self.config.max_position_pct,
            "daily_loss_limit_pct": self.config.daily_loss_limit_pct,
            "max_drawdown_pct": self.config.max_drawdown_pct,
        }

    # ------------------------------------------------------------------ #
    # Core checks
    # ------------------------------------------------------------------ #
    def update_equity(self, equity: float, ts: int | float | datetime | pd.Timestamp) -> None:
        """Perbarui peak equity, cek drawdown, dan daily loss (mark-to-market)."""
        self._rollover(ts, equity)
        self.state.peak_equity = max(self.state.peak_equity, float(equity))
        if not self.state.halted and self.state.peak_equity > 0:
            drawdown = 1.0 - float(equity) / self.state.peak_equity
            if drawdown >= self.config.max_drawdown_pct:
                self._halt("max_drawdown", ts, f"drawdown {drawdown:.2%}")
        # Monitoring unrealized PnL: equity sudah mencakup posisi terbuka
        # (mark-to-market). Bila kerugian mengambang sejak awal hari
        # melampaui batas, hentikan entry baru walau belum terealisasi.
        if (
            not self.state.halted
            and self.config.monitor_unrealized_pnl
            and self.state.day_start_equity > 0
        ):
            day_loss = (self.state.day_start_equity - float(equity)) / self.state.day_start_equity
            if day_loss >= self.config.daily_loss_limit_pct:
                self._halt("daily_loss", ts, f"unrealized daily loss {day_loss:.2%}")
        self._save()

    def can_trade(
        self, equity: float, ts: int | float | datetime | pd.Timestamp
    ) -> tuple[bool, str]:
        """Apakah boleh membuka posisi baru."""
        self._rollover(ts, equity)
        if self.emergency_active:
            return False, "emergency_stop"
        if self.state.halted:
            return False, self.state.halt_reason or "halted"
        if float(equity) < self.config.min_equity_usdt:
            return False, "equity_below_minimum"
        return True, ""

    def position_size(
        self,
        equity: float,
        cash: float,
        entry_price: float,
        stop_price: float,
        fee_pct: float = 0.001,
        slippage_pct: float = 0.0,
    ) -> float:
        """Hitung notional (USDT) berbasis risiko, dibatasi eksposur & kas.

        Kerugian diperhitungkan pada harga fill nyata: entry kena slippage
        (harga naik), exit stop kena slippage (harga turun), ditambah fee
        entry dan exit. Dengan begitu risiko riil saat stop tidak melebihi
        ``max_risk_per_trade_pct``.

        Mengembalikan 0 bila trade tidak memenuhi batas minimum.
        """
        equity = float(equity)
        entry_price = float(entry_price)
        stop_price = float(stop_price)
        if equity < self.config.min_equity_usdt:
            return 0.0
        if entry_price <= 0 or stop_price <= 0 or stop_price >= entry_price:
            return 0.0
        if not (0.0 <= slippage_pct < 1.0) or not (0.0 <= fee_pct < 1.0):
            return 0.0

        entry_fill = entry_price * (1.0 + slippage_pct)
        stop_fill = stop_price * (1.0 - slippage_pct)
        stop_fill = max(stop_fill, 0.0)
        if entry_fill <= stop_fill:
            return 0.0

        # unit = notional / entry_fill
        # loss = unit*(entry_fill - stop_fill) + notional*fee + unit*stop_fill*fee
        loss_per_notional = (
            (entry_fill - stop_fill) / entry_fill
            + fee_pct * (1.0 + stop_fill / entry_fill)
        )
        if loss_per_notional <= 0:
            return 0.0

        risk_amount = equity * self.config.max_risk_per_trade_pct
        notional = risk_amount / loss_per_notional

        max_by_exposure = equity * self.config.max_position_pct
        max_by_cash = max(float(cash), 0.0) / (1.0 + fee_pct)
        notional = min(notional, max_by_exposure, max_by_cash)
        if notional < self.config.min_notional_usdt:
            return 0.0
        return notional

    def on_trade_closed(
        self,
        net_pnl: float,
        equity: float,
        ts: int | float | datetime | pd.Timestamp,
    ) -> None:
        """Catat hasil trade yang sudah ditutup."""
        self._rollover(ts, equity)
        self.state.realized_pnl_today += float(net_pnl)
        if net_pnl < 0:
            self.state.consecutive_losses += 1
        else:
            self.state.consecutive_losses = 0

        loss_limit = self.config.daily_loss_limit_pct * self.state.day_start_equity
        if not self.state.halted and loss_limit > 0 and self.state.realized_pnl_today <= -loss_limit:
            self._halt(
                "daily_loss",
                ts,
                f"realized {self.state.realized_pnl_today:.4f} USDT <= -{loss_limit:.4f}",
            )
        elif (
            not self.state.halted
            and self.state.consecutive_losses >= self.config.max_consecutive_losses
        ):
            self._halt("consecutive_losses", ts, f"{self.state.consecutive_losses} losses berturut")

        self.update_equity(equity, ts)
        self._save()

    # ------------------------------------------------------------------ #
    # Emergency stop / reset
    # ------------------------------------------------------------------ #
    def trigger_emergency_stop(self, reason: str = "manual") -> None:
        self.emergency_file.parent.mkdir(parents=True, exist_ok=True)
        payload = {"reason": reason, "at": datetime.now(timezone.utc).isoformat()}
        self.emergency_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        self._halt("emergency_stop", datetime.now(timezone.utc), reason)
        logger.warning("EMERGENCY STOP aktif: %s", reason)
        self._save()

    def clear_emergency_stop(self) -> None:
        if self.emergency_file.exists():
            self.emergency_file.unlink()
        if self.state.halt_reason == "emergency_stop":
            self.state.halted = False
            self.state.halt_reason = None
            self.state.halted_at = None
        logger.info("Emergency stop dibersihkan (perlu konfirmasi manual)")
        self._save()

    def reset_halt(self) -> None:
        """Reset manual halt (drawdown/consecutive/daily)."""
        self.state.halted = False
        self.state.halt_reason = None
        self.state.halted_at = None
        self.state.consecutive_losses = 0
        self.state.realized_pnl_today = 0.0
        self._save()

    # ------------------------------------------------------------------ #
    # Internal
    # ------------------------------------------------------------------ #
    def _rollover(self, ts: int | float | datetime | pd.Timestamp, equity: float) -> None:
        day = _to_utc(ts).strftime("%Y-%m-%d")
        if self.state.day is None:
            self.state.day = day
            self.state.day_start_equity = float(equity)
            self.state.peak_equity = max(self.state.peak_equity, float(equity))
            return
        if day == self.state.day:
            return

        self.state.day = day
        self.state.day_start_equity = float(equity)
        self.state.realized_pnl_today = 0.0
        self.state.consecutive_losses = 0
        # Halt harian dan consecutive loss otomatis berakhir di hari baru.
        if self.state.halted and self.state.halt_reason in {"daily_loss", "consecutive_losses"}:
            logger.info("Halt %s berakhir pada hari baru %s", self.state.halt_reason, day)
            self.state.halted = False
            self.state.halt_reason = None
            self.state.halted_at = None

    def _halt(self, reason: str, ts: Any, detail: str = "") -> None:
        if self.state.halted:
            return
        self.state.halted = True
        self.state.halt_reason = reason
        self.state.halted_at = _to_utc(ts).isoformat()
        logger.warning("Trading dihentikan oleh risk manager: %s (%s)", reason, detail)

    def _save(self, force: bool = False) -> None:
        if not self.persist and not force:
            return
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_path.with_suffix(self.state_path.suffix + ".tmp")
        tmp.write_text(json.dumps(dataclasses.asdict(self.state), indent=2), encoding="utf-8")
        os.replace(tmp, self.state_path)

    def save(self) -> None:
        """Tulis state ke disk tanpa memandang flag persist.

        Dipakai paper trading agar risk state disimpan pada titik yang sama
        dengan snapshot paper (menghindari risk state mendahului posisi/TS).
        """
        self._save(force=True)

    def _load(self) -> None:
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("Gagal memuat risk state %s: %s", self.state_path, exc)
            return
        valid = {f.name for f in dataclasses.fields(RiskState)}
        self.state = RiskState(**{k: v for k, v in raw.items() if k in valid})

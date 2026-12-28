"""Konfigurasi project berbasis dataclass + JSON.

Tidak memakai PyYAML agar dependency tetap ringan. Semua nilai default
aman: live trading selalu nonaktif.
"""

from __future__ import annotations

import dataclasses
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.paths import DEFAULT_CONFIG_PATH

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class MarketConfig:
    exchange_id: str = "binance"
    fallback_exchange_ids: tuple[str, ...] = ("kraken",)
    symbol: str = "BTC/USDT"
    timeframe: str = "1h"
    fetch_limit: int = 1000
    history_days: int = 180
    max_retries: int = 3
    request_timeout_ms: int = 30000


@dataclass(frozen=True)
class StrategyConfig:
    ema_fast: int = 20
    ema_slow: int = 50
    adx_window: int = 14
    adx_min: float = 20.0
    donchian_window: int = 20
    atr_window: int = 14
    rsi_window: int = 14
    rsi_max: float = 75.0
    volume_window: int = 20
    volume_mult: float = 1.0
    exit_on_ema_cross: bool = True


@dataclass(frozen=True)
class RiskConfig:
    """Batas risiko. Persentase dalam bentuk desimal (0.01 = 1%)."""

    max_risk_per_trade_pct: float = 0.01
    max_position_pct: float = 0.95
    daily_loss_limit_pct: float = 0.03
    max_drawdown_pct: float = 0.10
    max_consecutive_losses: int = 4
    min_equity_usdt: float = 5.0
    min_notional_usdt: float = 5.0
    # Pindai unrealized PnL (equity mark-to-market) untuk daily loss.
    # Default aktif = lebih konservatif: kerugian mengambang ikut menghentikan
    # entry baru sebelum kerugian terealisasi.
    monitor_unrealized_pnl: bool = True


@dataclass(frozen=True)
class BacktestConfig:
    initial_cash: float = 10.0
    fee_pct: float = 0.001
    slippage_pct: float = 0.0005
    stop_loss_atr: float = 2.0
    take_profit_atr: float = 4.0
    max_holding_bars: int = 240


@dataclass(frozen=True)
class PaperConfig:
    state_file: str = "data/paper_state.json"
    poll_seconds: int = 3600
    warmup_bars: int = 200
    # File lock eksklusif: mencegah dua proses paper trading menulis state
    # yang sama secara bersamaan (korupsi/duplikasi trade).
    lock_file: str = "data/paper_state.lock"
    # 0 = gagal cepat bila lock sudah dipegang proses lain (paling aman).
    lock_timeout_seconds: float = 0.0


@dataclass(frozen=True)
class WalkForwardConfig:
    """Pembagian data kronologis untuk walk-forward validation.

    Porsi test = 1 - train_ratio - valid_ratio. Data TIDAK diacak.
    """

    train_ratio: float = 0.6
    valid_ratio: float = 0.2
    n_folds: int = 3
    mode: str = "expanding"  # "expanding" atau "rolling"
    # Bar yang dibuang di batas train/valid/test untuk mencegah leakage
    # (mis. horizon label ML) atau tumpang tindih posisi.
    purge_bars: int = 0
    embargo_bars: int = 0
    # Peringatan bila jumlah trade per periode di bawah ambang ini.
    min_trades_warning: int = 10


@dataclass(frozen=True)
class RobustnessConfig:
    """Pengaturan sensitivity & regime testing (tanpa optimasi profit)."""

    fee_multipliers: tuple[float, ...] = (0.5, 1.0, 2.0)
    slippage_multipliers: tuple[float, ...] = (0.5, 1.0, 2.0)
    # Perubahan relatif parameter strategi (mis. -0.1 = -10%).
    parameter_deltas: tuple[float, ...] = (-0.1, 0.0, 0.1)
    regime_windows: int = 6
    regime_bull_pct: float = 2.0
    regime_bear_pct: float = -2.0
    min_trades_warning: int = 10


@dataclass(frozen=True)
class ResearchConfig:
    """Mode backtest RESEARCH ONLY.

    Sepenuhnya terpisah dari paper/live. Tidak pernah mengirim order nyata
    dan tidak dapat dipakai runner paper/live. Bertujuan mengukur kualitas
    sinyal tanpa account-level circuit breaker serta tanpa minimum notional
    produksi. Semua hasil wajib dilabeli RESEARCH ONLY dan tidak boleh
    dipakai untuk mengklaim strategi aman untuk live.
    """

    # Sizing deterministik yang terdokumentasi. "fixed_fractional" memakai
    # porsi tetap dari equity awal; "fixed_notional" memakai notional absolut.
    sizing_mode: str = "fixed_fractional"
    fixed_fraction_pct: float = 0.95
    fixed_notional_usdt: float = 100.0
    initial_cash: float = 10.0
    # Riset: matikan circuit breaker akun & minimum notional produksi agar
    # sinyal dapat diukur secara independen. Risiko tetap dicatat, bukan
    # dihentikan otomatis.
    disable_circuit_breaker: bool = True
    bypass_min_notional: bool = True
    # Ambang peringatan; tidak menghentikan simulasi.
    high_exposure_warning_pct: float = 80.0
    high_drawdown_warning_pct: float = 50.0
    # Benchmark exposure yang sebanding memakai rata-rata exposure strategi.
    matched_exposure_band_pct: float = 10.0


@dataclass(frozen=True)
class MLConfig:
    # Nonaktif secara default: ML filter belum terbukti punya edge.
    # Aktifkan hanya untuk eksperimen eksplisit.
    enabled: bool = False
    label_horizon: int = 12
    min_label_return: float = 0.002
    train_ratio: float = 0.6
    valid_ratio: float = 0.2
    num_leaves: int = 15
    learning_rate: float = 0.03
    n_estimators: int = 300
    min_child_samples: int = 50
    probability_threshold: float = 0.55
    min_train_rows: int = 500
    model_file: str = "data/models/lightgbm_filter.txt"


@dataclass(frozen=True)
class RuntimeConfig:
    log_level: str = "INFO"
    live_trading_enabled: bool = False
    live_confirm_env: str = "BTC_TRADER_LIVE_CONFIRM"


@dataclass(frozen=True)
class Settings:
    market: MarketConfig = field(default_factory=MarketConfig)
    strategy: StrategyConfig = field(default_factory=StrategyConfig)
    backtest: BacktestConfig = field(default_factory=BacktestConfig)
    risk: RiskConfig = field(default_factory=RiskConfig)
    paper: PaperConfig = field(default_factory=PaperConfig)
    ml: MLConfig = field(default_factory=MLConfig)
    runtime: RuntimeConfig = field(default_factory=RuntimeConfig)
    walk_forward: WalkForwardConfig = field(default_factory=WalkForwardConfig)
    robustness: RobustnessConfig = field(default_factory=RobustnessConfig)
    research: ResearchConfig = field(default_factory=ResearchConfig)

    @classmethod
    def load(cls, path: str | Path | None = None) -> "Settings":
        """Muat settings dari JSON; nilai yang hilang memakai default."""
        config_path = Path(path) if path else DEFAULT_CONFIG_PATH
        if not config_path.exists():
            logger.warning("Config %s tidak ditemukan, memakai default", config_path)
            return cls()
        with config_path.open("r", encoding="utf-8") as fh:
            raw: dict[str, Any] = json.load(fh)
        return cls.from_dict(raw)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "Settings":
        return cls(
            market=_build(MarketConfig, raw.get("market")),
            strategy=_build(StrategyConfig, raw.get("strategy")),
            backtest=_build(BacktestConfig, raw.get("backtest")),
            risk=_build(RiskConfig, raw.get("risk")),
            paper=_build(PaperConfig, raw.get("paper")),
            ml=_build(MLConfig, raw.get("ml")),
            runtime=_build(RuntimeConfig, raw.get("runtime")),
            walk_forward=_build(WalkForwardConfig, raw.get("walk_forward")),
            robustness=_build(RobustnessConfig, raw.get("robustness")),
            research=_build(ResearchConfig, raw.get("research")),
        )

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


def _build(dc_type: type, data: dict[str, Any] | None) -> Any:
    if not data:
        return dc_type()
    valid = {f.name for f in dataclasses.fields(dc_type)}
    unknown = set(data) - valid
    if unknown:
        logger.warning("Mengabaikan key config tidak dikenal untuk %s: %s", dc_type.__name__, sorted(unknown))
    return dc_type(**{k: v for k, v in data.items() if k in valid})

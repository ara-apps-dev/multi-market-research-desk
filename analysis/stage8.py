"""Orkestrasi Stage 8 Track A: analisis multi-timeframe, snapshot, dan laporan.

Alur (read-only, tanpa order):

    mtf.build_context  →  structure/aoi per TF  →  state machine
    →  continuation / reversal / transition  →  warnings  →  opportunity
    →  snapshot kanonik (JSON + format baris MQL5)  →  laporan markdown
    →  diagnostic JSON  →  contoh SVG

Dua lintasan opportunity dipakai: lintasan pertama menghasilkan arah/R:R/zona
untuk mengevaluasi peringatan; lintasan kedua menerapkan penalti skor dari
peringatan. Deterministik untuk input dan ``generated_at`` yang sama.

Pemisahan kategori yang selalu dinyatakan eksplisit:

- **Algorithmically detected** — swing, HH/HL/LH/LL, BOS/CHoCH, breakout,
  failed breakout, sweep, pullback, range, zona AOI, state, transisi.
- **Heuristic** — skor kekuatan zona, skor kontinuasi/reversal, kualitas setup,
  peringatan risiko, klasifikasi bias.
- **Unvalidated predictive interpretation** — implikasi arah masa depan.
  Tidak ada klaim profitabilitas atau akurasi prediktif.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from analysis.confluence import compare_zones
from analysis.aoi import generate_aois
from analysis.continuation import analyze_continuation
from analysis.entry_review import review_entry
from analysis.mtf import MTFContext, MTF_TIMEFRAMES, DISPLAY, build_context
from analysis.opportunity import evaluate_opportunity
from analysis.reversal import analyze_reversal
from analysis.snapshot import (
    build_panel,
    build_snapshot,
    render_lines,
    write_json,
    write_lines,
)
from analysis.state import evaluate_state
from analysis.structure import StructureReport, analyze_structure
from analysis.svgchart import render_svg, write_svg
from analysis.transition import analyze_transition
from analysis.warnings import evaluate_warnings

PIPELINE_VERSION = "stage8-analysis-1.0"

DISCLAIMER = (
    "Riset/analisis/visualisasi saja. Tidak ada order, tidak ada klaim "
    "profitabilitas atau akurasi prediktif. Live, paper, dan ML tetap disabled."
)


@dataclass
class AnalysisResult:
    """Hasil lengkap Track A untuk satu as-of."""

    context: object
    structures: dict[str, StructureReport]
    aois: dict
    state: object
    continuation: dict[str, object]
    reversal: dict[str, object]
    transition: dict[str, object]
    warnings: dict[str, object]
    opportunity: dict[str, object]
    snapshot: dict[str, object]

    @property
    def panel(self) -> dict[str, str]:
        return build_panel(self.snapshot)

    def lines(self) -> str:
        return render_lines(self.snapshot)


def run_analysis(
    data_dir: str | Path,
    symbol: str = "BTC/USDT",
    asof: str | None = None,
    *,
    generated_at: str | None = None,
) -> AnalysisResult:
    """Jalankan pipeline Track A penuh pada data forward (closed candles only)."""
    return analyze_context(build_context(data_dir, symbol, asof), generated_at=generated_at)


def analyze_context(context: MTFContext, *, generated_at: str | None = None) -> AnalysisResult:
    """Analyze a previously validated context without fetching or writing OHLCV."""
    structures: dict[str, StructureReport] = {}
    aois: dict = {}
    for timeframe in MTF_TIMEFRAMES:
        frame = context.frames.get(timeframe)
        if frame is None or frame.empty:
            continue
        report = analyze_structure(frame, timeframe, asof_ms=context.cutoff_ms)
        structures[timeframe] = report
        aois[timeframe] = generate_aois(frame, report)

    state = evaluate_state(context, structures, aois)
    continuation = analyze_continuation(structures, aois, state)
    reversal = analyze_reversal(structures, aois, state)
    transition = analyze_transition(structures, aois, state)

    provisional = evaluate_opportunity(
        structures,
        aois,
        state,
        continuation,
        reversal,
        transition,
        {"score_penalty": 0},
    )
    warnings = evaluate_warnings(
        structures,
        aois,
        state,
        direction=provisional.get("direction"),
        rr=(provisional.get("rr") or {}).get("rr"),
        zone=provisional.get("aoi"),
    )
    opportunity = evaluate_opportunity(
        structures,
        aois,
        state,
        continuation,
        reversal,
        transition,
        warnings,
    )

    snapshot = build_snapshot(
        context,
        structures,
        aois,
        state,
        continuation,
        reversal,
        transition,
        warnings,
        opportunity,
        generated_at=generated_at,
    )
    return AnalysisResult(
        context=context,
        structures=structures,
        aois=aois,
        state=state,
        continuation=continuation,
        reversal=reversal,
        transition=transition,
        warnings=warnings,
        opportunity=opportunity,
        snapshot=snapshot,
    )


def build_diagnostic(result: AnalysisResult) -> dict[str, object]:
    """Ringkasan mesin-terbaca untuk ``stage8_diagnostic_report.json``."""
    snapshot = result.snapshot
    state = result.state
    opportunity = result.opportunity

    event_counts = {
        tf: _count_by(report.events, "event") for tf, report in result.structures.items()
    }
    aoi_counts = {
        tf: _count_by(report.active(), "type") for tf, report in result.aois.items()
    }

    intersections = compare_zones(result.aois)
    entry_review = review_entry(
        result.context, result.structures, result.aois, opportunity, intersections
    )

    return {
        "stage": 8,
        "pipeline_version": PIPELINE_VERSION,
        "track": "A",
        "generated_at_utc": snapshot["generated_at_utc"],
        "asof_utc": snapshot["asof_utc"],
        "symbol": snapshot["symbol"],
        "data_status": snapshot["data_status"],
        "timeframes": snapshot["timeframes"],
        "markets_state": {
            "timeframe": state.timeframe,
            "state": state.state,
            "prev_state": state.prev_state,
            "direction": state.direction,
            "cooldown_applied": state.cooldown_applied,
            "transition": state.transition,
            "reason": list(state.reason),
        },
        "bias": snapshot["bias"],
        "event_counts": event_counts,
        "aoi_counts": aoi_counts,
        "aoi_confluence": intersections,
        "entry_review": entry_review,
        "continuation": _compact_continuation(result.continuation),
        "reversal": _compact_reversal(result.reversal),
        "transition": _compact_transition(result.transition),
        "warnings": {
            "count": result.warnings.get("count"),
            "codes": list(result.warnings.get("codes", [])),
            "highest_severity": result.warnings.get("highest_severity"),
            "score_penalty": result.warnings.get("score_penalty"),
            "countertrend_risk": result.warnings.get("countertrend_risk"),
            "htf_ltf_conflict": result.warnings.get("htf_ltf_conflict"),
        },
        "opportunity": _compact_opportunity(opportunity),
        "panel": build_panel(snapshot),
        "safety": {
            "live_trading": "DISABLED",
            "paper_trading": "DISABLED",
            "ml": "DISABLED",
            "orders_emitted": False,
            "claims_profitability": False,
            "claims_predictive_accuracy": False,
        },
        "provenance": snapshot["provenance"],
        "disclaimer": DISCLAIMER,
    }


def render_markdown(result: AnalysisResult) -> str:
    """Laporan markdown lengkap Track A (deliverable riset)."""
    snapshot = result.snapshot
    state = result.state
    opportunity = result.opportunity
    lines: list[str] = []

    lines.append("# Stage 8 — Multi-Timeframe Market Analyst (Track A)")
    lines.append("")
    lines.append(f"> {DISCLAIMER}")
    lines.append("")
    lines.append("## 1. Ringkasan eksekutif")
    lines.append("")
    lines.append(f"- Symbol: `{snapshot['symbol']}`")
    lines.append(f"- As-of (UTC): `{snapshot['asof_utc']}`")
    lines.append(f"- Dibuat (UTC): `{snapshot['generated_at_utc']}`")
    lines.append(f"- Pipeline: `{PIPELINE_VERSION}` · data: `{snapshot['data_status']}`")
    lines.append(f"- Market state (H1): **{state.state}** (sebelumnya {state.prev_state})")
    lines.append(f"- Bias: H1 `{snapshot['bias']['h1']}` · M15 `{snapshot['bias']['m15']}` · "
                 f"M5 `{snapshot['bias']['m5']}` · M1 `{snapshot['bias']['m1']}`")
    lines.append(f"- Opportunity: **{opportunity.get('status')}** "
                 f"(setup `{opportunity.get('setup_type')}`, skor {opportunity.get('score')})")
    lines.append(f"- Countertrend risk: `{result.warnings.get('countertrend_risk')}` · "
                 f"HTF/LTF conflict: `{result.warnings.get('htf_ltf_conflict')}`")
    lines.append("")
    lines.append("Tidak ada perintah BUY/SELL. Status hanya untuk observasi riset.")
    lines.append("")

    lines.append("## 2. Metodologi & pemisahan kategori")
    lines.append("")
    lines.append("**Algorithmically detected** (deterministik dari OHLCV, dapat diuji): "
                 "swing pivot, HH/HL/LH/LL, BOS, CHoCH, breakout/failed breakout, retest, "
                 "liquidity sweep, pullback, range, zona AOI, state, transisi, "
                 "sinkronisasi timeframe.")
    lines.append("")
    lines.append("**Heuristic** (aturan tetap, bukan hasil optimasi): skor kekuatan zona, "
                 "skor kontinuasi/reversal, skor kualitas setup, peringatan risiko, "
                 "pemetaan bias ke status opportunity.")
    lines.append("")
    lines.append("**Unvalidated predictive interpretation**: setiap implikasi arah "
                 "(POTENTIAL LONG/SHORT, CONTINUATION, REVERSAL WATCH) adalah hipotesis "
                 "yang belum diuji pada periode independen. Tidak ada klaim profitabilitas "
                 "atau akurasi prediktif. Holdout Stage 4 dan hipotesis Stage 7 tetap beku.")
    lines.append("")
    lines.append("Presedensi keras HTF/LTF: H1 adalah konteks utama; sinyal M1/M5 tidak "
                 "mengubah bias H1 tanpa `TRANSITION` terdokumentasi (H1 liquidity sweep + "
                 "H1 CHoCH, atau H1 close menembus level invalidasi H1). M1 hanya untuk timing.")
    lines.append("")

    lines.append("## 3. Data & provenance (closed candles only)")
    lines.append("")
    lines.append("| TF | Bar | Close terakhir (UTC) | Umur (ms) | Stale | Sha256 (16) |")
    lines.append("|---|---|---|---|---|---|")
    for tf in MTF_TIMEFRAMES:
        info = snapshot["timeframes"].get(tf, {})
        sha = (info.get("sha256") or "-")[:16]
        lines.append(
            f"| {DISPLAY[tf]} | {info.get('bars')} | {info.get('last_ts_utc')} | "
            f"{info.get('age_ms')} | {info.get('stale')} | `{sha}` |"
        )
    lines.append("")
    lines.append("Hanya candle yang sudah closed dipakai. Data forward disimpan terpisah "
                 "dari dataset development/holdout Stage 4.")
    lines.append("")

    lines.append("## 4. Struktur pasar per timeframe")
    lines.append("")
    for tf in MTF_TIMEFRAMES:
        report = result.structures.get(tf)
        if report is None:
            lines.append(f"### {DISPLAY[tf]} — data tidak tersedia")
            lines.append("")
            continue
        trend = report.trend or {}
        lines.append(f"### {DISPLAY[tf]}")
        lines.append("")
        lines.append(f"- Bar: {report.bars} · ATR14: {report.atr:,.2f} · "
                     f"swing: {len(report.swings)}")
        lines.append(f"- Tren struktural: `{trend.get('trend')}` "
                     f"(weakening={trend.get('weakening')}) · bias: `{report.bias}` · "
                     f"dominan: `{report.dominant}`")
        counts = _count_by(report.events, "event")
        if counts:
            lines.append("- Event: " + ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))
        if report.pullback:
            lines.append(f"- Pullback: `{report.pullback.get('direction')}` "
                         f"ratio {report.pullback.get('ratio')}")
        if report.range:
            lines.append(f"- Range: `{report.range.get('lower')}`–`{report.range.get('upper')}`")
        recent = sorted(report.events, key=lambda e: int(e["ts"]))[-6:]
        if recent:
            lines.append("")
            lines.append("| Waktu (UTC) | Event | Arah | Harga | Konfirmasi | Invalidasi |")
            lines.append("|---|---|---|---|---|---|")
            for event in recent:
                lines.append(
                    f"| {event['ts_utc']} | {event['event']} | {event['direction']} | "
                    f"{float(event['price']):,.2f} | {event['confirmation_state']} | "
                    f"{_fmt_price(event.get('invalidation_price'))} |"
                )
        lines.append("")

    lines.append("## 5. Area of interest (AOI) aktif")
    lines.append("")
    for tf in MTF_TIMEFRAMES:
        report = result.aois.get(tf)
        if report is None:
            continue
        zones = sorted(
            report.active(), key=lambda z: int(z["strength_score"]), reverse=True
        )[:5]
        lines.append(f"### {DISPLAY[tf]}")
        lines.append("")
        if not zones:
            lines.append("Tidak ada zona aktif.")
            lines.append("")
            continue
        lines.append("| ID | Tipe | Bias | Lower | Upper | Skor | Status | Touch |")
        lines.append("|---|---|---|---|---|---|---|---|")
        for zone in zones:
            lines.append(
                f"| `{zone['id']}` | {zone['type']} | {zone['bias']} | "
                f"{float(zone['lower']):,.2f} | {float(zone['upper']):,.2f} | "
                f"{zone['strength_score']} | {zone['status']} | {zone['touch_count']} |"
            )
        lines.append("")
    lines.append("Zona diturunkan dari price structure OHLCV saja. Tidak ada klaim "
                 "order institusional, footprint, atau order book.")
    lines.append("")

    lines.append("## 6. State & transisi")
    lines.append("")
    lines.append(f"- State saat ini: **{state.state}** (arah `{state.direction}`)")
    lines.append(f"- State sebelumnya: `{state.prev_state}` · cooldown: `{state.cooldown_applied}`")
    lines.append(f"- Sejak (UTC): `{snapshot['market_state']['since_utc']}`")
    for reason in state.reason:
        lines.append(f"- Alasan: {reason}")
    if state.transition:
        lines.append(f"- Transisi internal state: `{state.transition}`")
    lines.append("")
    lines.append("**Transition analysis**")
    lines.append("")
    if result.transition.get("available"):
        lines.append(f"- {result.transition.get('from_state')} → "
                     f"{result.transition.get('to_state')} "
                     f"(`{result.transition.get('event')}`)")
        lines.append(f"- Konfirmasi: `{result.transition.get('confirmation_state')}` · "
                     f"level: {_fmt_price(result.transition.get('confirmation_level'))} · "
                     f"invalidasi: {_fmt_price(result.transition.get('invalidation_price'))}")
        for reason in result.transition.get("reasons", []):
            lines.append(f"- {reason}")
    else:
        lines.append("- Tidak ada transisi terdeteksi.")
    lines.append("")

    lines.append("## 7. Kontinuasi & reversal")
    lines.append("")
    cont = result.continuation
    lines.append(f"**Kontinuasi**: `{cont.get('label')}` · skor {cont.get('score')} · "
                 f"arah `{cont.get('direction')}`")
    for reason in cont.get("reasons_for", [])[:5]:
        lines.append(f"- (+ ) {reason}")
    for reason in cont.get("reasons_against", [])[:5]:
        lines.append(f"- (−) {reason}")
    lines.append("")
    rev = result.reversal
    lines.append(f"**Reversal**: `{rev.get('label')}` · tier {rev.get('tier')} · "
                 f"skor {rev.get('score')} · arah `{rev.get('direction')}`")
    for reason in rev.get("reasons_for", [])[:5]:
        lines.append(f"- (+ ) {reason}")
    for reason in rev.get("reasons_against", [])[:5]:
        lines.append(f"- (−) {reason}")
    if rev.get("ltf_only"):
        lines.append("- Catatan: hanya bukti LTF — bukan reversal H1.")
    lines.append("")

    lines.append("## 8. Opportunity engine")
    lines.append("")
    lines.append("| Field | Nilai |")
    lines.append("|---|---|")
    lines.append(f"| Status | **{opportunity.get('status')}** |")
    lines.append(f"| Bias | {opportunity.get('bias')} |")
    lines.append(f"| Setup type | {opportunity.get('setup_type')} |")
    lines.append(f"| Skor | {opportunity.get('score')} / 100 |")
    lines.append(f"| Entry area | {_fmt_range(opportunity.get('entry_area'))} |")
    lines.append(f"| Invalidasi | {_fmt_price(opportunity.get('invalidation_price'))} |")
    lines.append(f"| Stop | {_fmt_price(opportunity.get('stop_location'))} |")
    targets = opportunity.get("targets") or []
    lines.append(f"| Target | {', '.join(_fmt_price(t) for t in targets) or 'N/A'} |")
    rr = (opportunity.get("rr") or {}).get("rr")
    lines.append(f"| R:R | {rr if rr is not None else 'N/A'} |")
    lines.append(f"| Setup quality | {opportunity.get('setup_quality')} |")
    lines.append(f"| Countertrend risk | {opportunity.get('countertrend_risk')} |")
    lines.append(f"| HTF/LTF conflict | {opportunity.get('htf_ltf_conflict')} |")
    lines.append(f"| Expiry (UTC) | {opportunity.get('expires_utc')} |")
    lines.append("")
    components = opportunity.get("components") or {}
    if components:
        lines.append("Komponen skor: " + ", ".join(
            f"{k}={v}" for k, v in components.items()
        ))
        lines.append("")
    for reason in opportunity.get("reasons_for", []):
        lines.append(f"- Mendukung: {reason}")
    for reason in opportunity.get("reasons_against", []):
        lines.append(f"- Menentang: {reason}")
    required = opportunity.get("confirmation_required") or []
    if required:
        lines.append("- Konfirmasi yang dibutuhkan: " + "; ".join(str(r) for r in required))
    lines.append("- Tidak ada perintah eksekusi (`open_trade_command=false`).")
    lines.append("")

    lines.append("## 9. Peringatan risiko")
    lines.append("")
    warning_items = result.warnings.get("warnings") or []
    if not warning_items:
        lines.append("Tidak ada peringatan aktif.")
        lines.append("")
    else:
        lines.append("| Kode | Severity | Dampak skor | Penjelasan |")
        lines.append("|---|---|---|---|")
        for warning in warning_items:
            lines.append(
                f"| {warning['code']} | {warning['severity']} | "
                f"{warning['score_impact']} | {warning['message']} |"
            )
        lines.append("")
        lines.append(f"Total penalti skor: {result.warnings.get('score_penalty')}")
        lines.append("")
    lines.append("Risk manager produksi tidak disentuh oleh modul ini.")
    lines.append("")

    lines.append("## 10. Panel MT5 (pratinjau)")
    lines.append("")
    lines.append("| Section | Nilai |")
    lines.append("|---|---|")
    for key, value in result.panel.items():
        lines.append(f"| {key} | {value or '-'} |")
    lines.append("")

    lines.append("## 11. Known limitations")
    lines.append("")
    lines.append("- Zona dan struktur hanya diturunkan dari OHLCV; tidak ada order book, "
                 "footprint, atau data posisi institusional.")
    lines.append("- Skor bersifat heuristic tetap (tidak dioptimasi); ambang tidak "
                 "dikalibrasi pada periode independen.")
    lines.append("- Data M1/M5/M15 forward terbatas pada yang sudah dikoleksi; jika ada TF "
                 "stale, hasil berstatus `PARTIAL` dan tidak boleh dianggap lengkap.")
    lines.append("- Tidak ada bukti profitabilitas; tidak ada klaim akurasi prediktif.")
    lines.append("- MT5 menerima snapshot berkala; panel tidak real-time tick-by-tick.")
    lines.append("- Jam server broker MT5 dapat berbeda dari UTC (label terpisah di panel).")
    lines.append("")

    lines.append("## 12. Reproduksi")
    lines.append("")
    lines.append("```bash")
    lines.append(".venv/bin/python main.py stage8-mtf-report --export")
    lines.append("```")
    lines.append("")
    lines.append(f"_Snapshot schema: `{snapshot.get('schema_version')}`._")
    lines.append("")
    return "\n".join(lines)


def export_artifacts(
    result: AnalysisResult,
    out_dir: str | Path,
    *,
    mt5_dir: str | Path | None = None,
    svg_timeframes: tuple[str, ...] = MTF_TIMEFRAMES,
) -> dict[str, str]:
    """Tulis snapshot, laporan, diagnostic, dan contoh SVG. Kembalikan path."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    written: dict[str, str] = {}

    snapshot_path = write_json(result.snapshot, out / "stage8_snapshot.json")
    written["snapshot_json"] = str(snapshot_path)

    lines_text = result.lines()
    lines_path = write_lines(lines_text, out / "stage8_mtf_snapshot.txt")
    written["snapshot_lines"] = str(lines_path)

    if mt5_dir is not None:
        bridge = write_lines(lines_text, Path(mt5_dir) / "stage8_mtf_snapshot.txt")
        written["mt5_bridge"] = str(bridge)

    report_path = out / "stage8_mtf_analysis_report.md"
    report_path.write_text(render_markdown(result), encoding="utf-8", newline="\n")
    written["report_md"] = str(report_path)

    diagnostic_path = out / "stage8_diagnostic_report.json"
    diagnostic_path.write_text(
        json.dumps(build_diagnostic(result), indent=2, sort_keys=True, ensure_ascii=False)
        + "\n",
        encoding="utf-8",
        newline="\n",
    )
    written["diagnostic_json"] = str(diagnostic_path)

    for timeframe in svg_timeframes:
        report = result.structures.get(timeframe)
        frame = result.context.frames.get(timeframe)
        if report is None or frame is None or frame.empty:
            continue
        svg = render_svg(
            frame,
            timeframe,
            report,
            result.aois.get(timeframe),
            state=result.state,
            opportunity=result.opportunity,
            caption=(
                f"{DISPLAY[timeframe]} as-of {result.snapshot['asof_utc']} | "
                f"{DISCLAIMER}"
            ),
        )
        written[f"svg_{timeframe}"] = write_svg(svg, out / f"stage8_chart_{timeframe}.svg")
    return written


def _count_by(items: list[dict[str, object]], key: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in items:
        name = str(item.get(key))
        counts[name] = counts.get(name, 0) + 1
    return dict(sorted(counts.items()))


def _fmt_price(value: object) -> str:
    if value is None:
        return "N/A"
    try:
        return f"{float(value):,.2f}"
    except (TypeError, ValueError):
        return "N/A"


def _fmt_range(value: object) -> str:
    if isinstance(value, dict):
        low = value.get("lower")
        high = value.get("upper")
        if low is not None and high is not None:
            return f"{float(low):,.2f} – {float(high):,.2f}"
    if isinstance(value, (list, tuple)) and len(value) == 2:
        return f"{float(value[0]):,.2f} – {float(value[1]):,.2f}"
    return _fmt_price(value)


def _compact_continuation(continuation: dict[str, object]) -> dict[str, object]:
    return {
        "available": continuation.get("available"),
        "label": continuation.get("label"),
        "direction": continuation.get("direction"),
        "score": continuation.get("score"),
        "components": continuation.get("components"),
        "rr": (continuation.get("rr") or {}).get("rr"),
        "reasons_for_count": len(continuation.get("reasons_for") or []),
        "reasons_against_count": len(continuation.get("reasons_against") or []),
    }


def _compact_reversal(reversal: dict[str, object]) -> dict[str, object]:
    return {
        "available": reversal.get("available"),
        "label": reversal.get("label"),
        "tier": reversal.get("tier"),
        "score": reversal.get("score"),
        "direction": reversal.get("direction"),
        "against_trend": reversal.get("against_trend"),
        "ltf_only": reversal.get("ltf_only"),
        "htf_confirmed": reversal.get("htf_confirmed"),
        "transition_required": reversal.get("transition_required"),
    }


def _compact_transition(transition: dict[str, object]) -> dict[str, object]:
    return {
        "available": transition.get("available"),
        "detected": transition.get("detected"),
        "from_state": transition.get("from_state"),
        "to_state": transition.get("to_state"),
        "event": transition.get("event"),
        "confirmation_state": transition.get("confirmation_state"),
        "confirmation_level": transition.get("confirmation_level"),
        "invalidation_price": transition.get("invalidation_price"),
        "transition_required": transition.get("transition_required"),
    }


def _compact_opportunity(opportunity: dict[str, object]) -> dict[str, object]:
    return {
        "status": opportunity.get("status"),
        "bias": opportunity.get("bias"),
        "direction": opportunity.get("direction"),
        "setup_type": opportunity.get("setup_type"),
        "score": opportunity.get("score"),
        "components": opportunity.get("components"),
        "rr": (opportunity.get("rr") or {}).get("rr"),
        "entry_area": opportunity.get("entry_area"),
        "invalidation_price": opportunity.get("invalidation_price"),
        "stop_location": opportunity.get("stop_location"),
        "targets": opportunity.get("targets"),
        "setup_quality": opportunity.get("setup_quality"),
        "countertrend_risk": opportunity.get("countertrend_risk"),
        "htf_ltf_conflict": opportunity.get("htf_ltf_conflict"),
        "open_trade_command": opportunity.get("open_trade_command"),
        "expires_utc": opportunity.get("expires_utc"),
    }

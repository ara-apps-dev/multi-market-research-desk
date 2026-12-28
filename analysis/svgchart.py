"""Generator SVG mandiri (tanpa matplotlib/plotly) untuk contoh visualisasi.

Menampilkan candle terakhir, rectangle AOI, marker event struktur, dan panel
teks (state/bias/opportunity). Deterministik: input sama → SVG sama
(kecuali ``caption``/waktu yang diberikan pemanggil).

Hanya untuk visualisasi riset. Tidak ada order.
"""

from __future__ import annotations

import html

import pandas as pd

from analysis.mtf import DISPLAY
from analysis.structure import StructureReport

TF_COLORS = {
    "1h": "#1f77b4",
    "15m": "#ff7f0e",
    "5m": "#2ca02c",
    "1m": "#d62728",
}

MARK_EVENTS = {
    "BOS": "#1f77b4",
    "CHoCH": "#9467bd",
    "BREAKOUT": "#2ca02c",
    "FAILED_BREAKOUT": "#8c564b",
    "LIQUIDITY_SWEEP": "#e377c2",
}

CHART_WIDTH = 980
CHART_HEIGHT = 560
PANEL_WIDTH = 320
MARGIN = 24
BARS = 120


def render_svg(
    df: pd.DataFrame,
    timeframe: str,
    structure: StructureReport,
    aoi,
    *,
    state=None,
    opportunity: dict[str, object] | None = None,
    bars: int = BARS,
    caption: str = "",
) -> str:
    """Render satu chart SVG untuk sebuah timeframe."""
    if df is None or df.empty:
        return _empty_svg(timeframe, caption)

    view = df.tail(bars).reset_index(drop=True)
    structure_events = [e for e in structure.events if int(e["ts"]) >= int(view["timestamp"].iloc[0])]
    price_high = float(view["high"].max())
    price_low = float(view["low"].min())
    if price_high <= price_low:
        price_high = price_low + 1.0

    plot_w = CHART_WIDTH - PANEL_WIDTH - 2 * MARGIN
    plot_h = CHART_HEIGHT - 2 * MARGIN
    n = len(view)
    step = plot_w / max(n, 1)
    body_w = max(1.5, step * 0.6)

    def x_of(index: int) -> float:
        return MARGIN + step * index + step / 2.0

    def y_of(price: float) -> float:
        ratio = (price - price_low) / (price_high - price_low)
        return MARGIN + plot_h * (1.0 - ratio)

    parts: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{CHART_WIDTH}" height="{CHART_HEIGHT}" '
        f'viewBox="0 0 {CHART_WIDTH} {CHART_HEIGHT}" font-family="Menlo, Consolas, monospace">',
        f'<rect x="0" y="0" width="{CHART_WIDTH}" height="{CHART_HEIGHT}" fill="#ffffff"/>',
    ]

    # Grid & sumbu harga
    for i in range(5):
        price = price_low + (price_high - price_low) * i / 4.0
        y = y_of(price)
        parts.append(
            f'<line x1="{MARGIN}" y1="{y:.2f}" x2="{MARGIN + plot_w:.2f}" y2="{y:.2f}" '
            f'stroke="#eeeeee" stroke-width="1"/>'
        )
        parts.append(
            f'<text x="{MARGIN + plot_w + 4:.2f}" y="{y + 4:.2f}" font-size="11" '
            f'fill="#666666">{price:,.0f}</text>'
        )

    # Candle
    for i, row in view.iterrows():
        open_p = float(row["open"])
        close_p = float(row["close"])
        high_p = float(row["high"])
        low_p = float(row["low"])
        color = "#2ca02c" if close_p >= open_p else "#d62728"
        x = x_of(int(i))
        parts.append(
            f'<line x1="{x:.2f}" y1="{y_of(high_p):.2f}" x2="{x:.2f}" y2="{y_of(low_p):.2f}" '
            f'stroke="{color}" stroke-width="1"/>'
        )
        top = y_of(max(open_p, close_p))
        bottom = y_of(min(open_p, close_p))
        height = max(1.0, bottom - top)
        parts.append(
            f'<rect x="{x - body_w / 2:.2f}" y="{top:.2f}" width="{body_w:.2f}" '
            f'height="{height:.2f}" fill="{color}"/>'
        )

    # AOI
    if aoi is not None:
        for zone in aoi.active():
            upper = float(zone["upper"])
            lower = float(zone["lower"])
            if upper < price_low or lower > price_high:
                continue
            y_top = y_of(min(upper, price_high))
            y_bottom = y_of(max(lower, price_low))
            color = "#2ca02c" if zone["bias"] == "BULLISH" else "#d62728"
            opacity = 0.10 if zone["status"] == "USED" else 0.18
            parts.append(
                f'<rect x="{MARGIN}" y="{y_top:.2f}" width="{plot_w:.2f}" '
                f'height="{max(1.0, y_bottom - y_top):.2f}" fill="{color}" '
                f'fill-opacity="{opacity}" stroke="{color}" stroke-opacity="0.35" stroke-width="0.5"/>'
            )
            parts.append(
                f'<text x="{MARGIN + 4}" y="{y_top + 11:.2f}" font-size="10" '
                f'fill="{color}">{html.escape(str(zone["type"]))} {zone["lower"]:.0f}-{zone["upper"]:.0f}'
                f' s{zone["strength_score"]} {zone["status"]}</text>'
            )

    # Event markers
    ts_list = view["timestamp"].tolist()
    for event in structure_events:
        ts = int(event["ts"])
        if ts not in ts_list:
            continue
        index = ts_list.index(ts)
        x = x_of(index)
        y = y_of(float(event["price"]))
        color = MARK_EVENTS.get(str(event["event"]), "#555555")
        parts.append(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="3" fill="{color}"/>')
        label = f"{event['event']} {event['direction'][0]}"
        parts.append(
            f'<text x="{x + 4:.2f}" y="{y - 6:.2f}" font-size="9" fill="{color}">'
            f"{html.escape(label)}</text>"
        )

    # Level invalidasi opportunity
    if opportunity and opportunity.get("invalidation_price"):
        invalidation = float(opportunity["invalidation_price"])
        if price_low <= invalidation <= price_high:
            y = y_of(invalidation)
            parts.append(
                f'<line x1="{MARGIN}" y1="{y:.2f}" x2="{MARGIN + plot_w:.2f}" y2="{y:.2f}" '
                f'stroke="#d62728" stroke-width="1" stroke-dasharray="6 4"/>'
            )
            parts.append(
                f'<text x="{MARGIN + 4}" y="{y - 4:.2f}" font-size="10" fill="#d62728">'
                f"INVALIDATION {invalidation:.0f}</text>"
            )

    # Panel teks
    panel_x = MARGIN + plot_w + 60
    panel_lines = _panel_lines(timeframe, structure, state, opportunity)
    parts.append(
        f'<rect x="{panel_x}" y="{MARGIN}" width="{PANEL_WIDTH - 40}" height="{plot_h}" '
        f'fill="#fafafa" stroke="#dddddd"/>'
    )
    for idx, line in enumerate(panel_lines):
        parts.append(
            f'<text x="{panel_x + 10}" y="{MARGIN + 20 + idx * 18}" font-size="11" '
            f'fill="#222222">{html.escape(line)}</text>'
        )

    if caption:
        parts.append(
            f'<text x="{MARGIN}" y="{CHART_HEIGHT - 6}" font-size="11" fill="#666666">'
            f"{html.escape(caption)}</text>"
        )
    parts.append("</svg>")
    return "\n".join(parts)


def _panel_lines(timeframe: str, structure: StructureReport, state, opportunity) -> list[str]:
    lines = [f"{DISPLAY.get(timeframe, timeframe)} CHART"]
    lines.append(f"bars: {structure.bars}  atr: {structure.atr:,.1f}")
    lines.append(f"structure bias: {structure.bias}")
    lines.append(f"trend: {(structure.trend or {}).get('trend')}")
    lines.append(f"swings: {len(structure.swings)}")
    if state is not None:
        lines.append(f"state: {state.state}")
        lines.append(f"prev: {state.prev_state}")
    if opportunity:
        lines.append(f"status: {opportunity.get('status')}")
        lines.append(f"setup: {opportunity.get('setup_type')}")
        lines.append(f"score: {opportunity.get('score')}")
        rr = (opportunity.get("rr") or {}).get("rr")
        lines.append(f"rr: {rr if rr is not None else 'N/A'}")
        lines.append(f"risk: {opportunity.get('countertrend_risk')}")
    lines.append("")
    lines.append("legend (warna marker):")
    for name in MARK_EVENTS:
        lines.append(f"  {name}")
    return lines


def write_svg(svg: str, path: str) -> str:
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(svg)
    return path


def _empty_svg(timeframe: str, caption: str) -> str:
    label = html.escape(f"{DISPLAY.get(timeframe, timeframe)} — data tidak tersedia {caption}")
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{CHART_WIDTH}" height="120" '
        f'viewBox="0 0 {CHART_WIDTH} 120" font-family="Menlo, monospace">'
        f'<rect width="{CHART_WIDTH}" height="120" fill="#ffffff"/>'
        f'<text x="20" y="60" font-size="12" fill="#666666">{label}</text></svg>'
    )

"""Snapshot kanonik (JSON) + format baris ``section|key|value`` untuk MT5.

Snapshot bersifat read-only terhadap data: hanya membaca hasil analisis dan
menuliskannya secara atomik. Tidak ada order, tidak ada akses akun.

Skema mengikuti dokumen arsitektur §3.8:
``schema_version, generated_at_utc, asof_utc, symbol, data_status,
timeframes, market_state, bias, events, swings, aois, opportunity,
warnings, staleness, provenance``.
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from analysis.mtf import MTF_TIMEFRAMES, iso_utc
from analysis.state import StateReport
from analysis.structure import StructureReport

SCHEMA_VERSION = "stage8-snapshot-1.0"
HEADER = "STAGE8_SNAPSHOT"
MAX_EVENTS_PER_TF = 8
MAX_SWINGS_PER_TF = 8
MAX_AOIS_PER_TF = 10
PANEL_SECTIONS = (
    "H1 Bias",
    "M15 Structure",
    "M5 Setup",
    "M1 Trigger",
    "Market State",
    "Current AOI",
    "Potential Direction",
    "Setup Type",
    "Confirmation Status",
    "Risk/Reward",
    "Countertrend Risk",
    "HTF/LTF Conflict",
    "Invalidation Price",
    "Supporting Reasons",
    "Warning Reasons",
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def build_snapshot(
    context,
    structures: dict[str, StructureReport],
    aois: dict,
    state: StateReport,
    continuation: dict[str, object],
    reversal: dict[str, object],
    transition: dict[str, object],
    warnings: dict[str, object],
    opportunity: dict[str, object],
    *,
    generated_at: str | None = None,
) -> dict[str, object]:
    """Bangun snapshot kanonik deterministik (kecuali ``generated_at``)."""
    data_status = "PARTIAL" if context.is_partial() else "OK"

    events: list[dict[str, object]] = []
    for tf in MTF_TIMEFRAMES:
        report = structures.get(tf)
        if report is None:
            continue
        recent = sorted(report.events, key=lambda e: int(e["ts"]))[-MAX_EVENTS_PER_TF:]
        events.extend(_compact_event(e) for e in recent)

    zones: list[dict[str, object]] = []
    for tf in MTF_TIMEFRAMES:
        report = aois.get(tf)
        if report is None:
            continue
        zones.extend(_compact_zone(z) for z in report.active()[:MAX_AOIS_PER_TF])

    swings: list[dict[str, object]] = []
    for tf in MTF_TIMEFRAMES:
        report = structures.get(tf)
        if report is None:
            continue
        recent_labels = sorted(report.labels, key=lambda e: int(e["pivot_ts"]))[
            -MAX_SWINGS_PER_TF:
        ]
        swings.extend(_compact_swing(e) for e in recent_labels)

    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at_utc": generated_at or _utc_now(),
        "asof_utc": context.asof_utc,
        "symbol": context.symbol,
        "data_status": data_status,
        "timeframes": context.info(),
        "market_state": {
            "timeframe": state.timeframe,
            "state": state.state,
            "prev_state": state.prev_state,
            "direction": state.direction,
            "reason": list(state.reason),
            "supporting_event_ids": list(state.supporting_event_ids),
            "since_utc": iso_utc(state.since_ts),
            "cooldown_applied": state.cooldown_applied,
            "transition": state.transition,
        },
        "bias": {
            "h1": state.bias.get("1h", "NEUTRAL"),
            "m15": state.bias.get("15m", "NEUTRAL"),
            "m5": state.bias.get("5m", "NEUTRAL"),
            "m1": state.bias.get("1m", "NEUTRAL"),
        },
        "events": events,
        "swings": swings,
        "aois": zones,
        "continuation": continuation,
        "reversal": reversal,
        "transition": transition,
        "opportunity": opportunity,
        "warnings": warnings,
        "staleness": {
            tf: {
                "age_ms": context.age_ms(tf),
                "stale": context.stale(tf),
            }
            for tf in MTF_TIMEFRAMES
        },
        "provenance": {
            tf: {"sha256": context.data_hash(tf), "bars": len(context.frames.get(tf, []))}
            for tf in MTF_TIMEFRAMES
        },
    }


def render_lines(snapshot: dict[str, object]) -> str:
    """Render snapshot menjadi baris ``section|key|value`` untuk file bridge."""
    lines: list[str] = [f"{HEADER}|{snapshot['schema_version']}"]
    lines.append(_kv("meta", "generated_at_utc", snapshot["generated_at_utc"]))
    lines.append(_kv("meta", "asof_utc", snapshot["asof_utc"]))
    lines.append(_kv("meta", "symbol", snapshot["symbol"]))
    lines.append(_kv("meta", "data_status", snapshot["data_status"]))

    market = snapshot["market_state"]
    lines.append(_kv("state", "state", market["state"]))
    lines.append(_kv("state", "prev_state", market["prev_state"]))
    lines.append(_kv("state", "direction", market["direction"]))
    lines.append(_kv("state", "since_utc", market["since_utc"]))
    lines.append(_kv("state", "reason", " | ".join(market["reason"])))

    bias = snapshot["bias"]
    for key in ("h1", "m15", "m5", "m1"):
        lines.append(_kv("bias", key, bias[key]))

    timeframes = snapshot["timeframes"]
    for tf in MTF_TIMEFRAMES:
        info = timeframes.get(tf, {})
        lines.append(_kv(f"tf_{tf}", "bars", info.get("bars")))
        lines.append(_kv(f"tf_{tf}", "last_close", info.get("last_close")))
        lines.append(_kv(f"tf_{tf}", "last_ts_utc", info.get("last_ts_utc")))
        lines.append(_kv(f"tf_{tf}", "stale", info.get("stale")))

    for event in snapshot["events"]:
        lines.append(
            "event|{timeframe}|{event}|{direction}|{confirmation_state}|{price}|{ts_utc}|{event_id}".format(
                **event
            )
        )
    for swing in snapshot.get("swings", []):
        lines.append(
            "swing|{timeframe}|{label}|{price}|{pivot_ts_utc}|{confirmed_ts_utc}|{confirmation_state}".format(
                **swing
            )
        )
    for zone in snapshot["aois"]:
        lines.append(
            "aoi|{timeframe}|{id}|{type}|{bias}|{lower}|{upper}|{mid}|{strength_score}|{status}|{touch_count}".format(
                **zone
            )
        )

    panel = build_panel(snapshot)
    for key in PANEL_SECTIONS:
        lines.append(_kv("panel", key, panel.get(key, "")))

    opp = snapshot["opportunity"]
    lines.append(_kv("opp", "status", opp.get("status")))
    lines.append(_kv("opp", "bias", opp.get("bias")))
    lines.append(_kv("opp", "setup_type", opp.get("setup_type")))
    lines.append(_kv("opp", "score", opp.get("score")))
    lines.append(_kv("opp", "entry_area", opp.get("entry_area")))
    lines.append(_kv("opp", "invalidation_price", opp.get("invalidation_price")))
    lines.append(_kv("opp", "targets", " | ".join(str(t) for t in opp.get("targets", []))))
    lines.append(_kv("opp", "rr", (opp.get("rr") or {}).get("rr")))

    warning_block = snapshot["warnings"]
    lines.append(_kv("warnings", "count", warning_block.get("count")))
    for warning in warning_block.get("warnings", []):
        lines.append(
            "warning|{code}|{severity}|{message}".format(**warning)
        )

    provenance = snapshot["provenance"]
    for tf in MTF_TIMEFRAMES:
        lines.append(_kv("prov", tf, (provenance.get(tf) or {}).get("sha256")))
    return "\n".join(lines) + "\n"


def build_panel(snapshot: dict[str, object]) -> dict[str, str]:
    """Ringkasan panel MT5 yang ringkas dan dapat dibaca."""
    opp = snapshot["opportunity"]
    market = snapshot["market_state"]
    reversal = snapshot.get("reversal") or {}
    warnings_block = snapshot.get("warnings") or {}
    rr = (opp.get("rr") or {}).get("rr")
    zone = opp.get("aoi") or {}

    panel = {
        "H1 Bias": _bias_label(snapshot, "h1"),
        "M15 Structure": _tf_structure(snapshot, "15m"),
        "M5 Setup": _tf_event(snapshot, "5m"),
        "M1 Trigger": _tf_event(snapshot, "1m"),
        "Market State": str(market.get("state")),
        "Current AOI": (
            f"{zone.get('id')} {zone.get('type')} {zone.get('lower')}-{zone.get('upper')}"
            if zone
            else "NONE"
        ),
        "Potential Direction": str(opp.get("bias")),
        "Setup Type": str(opp.get("setup_type")),
        "Confirmation Status": _confirmation_status(opp, reversal),
        "Risk/Reward": f"{rr:.2f}" if isinstance(rr, (int, float)) else "N/A",
        "Countertrend Risk": str(warnings_block.get("countertrend_risk", "LOW")),
        "HTF/LTF Conflict": "YES" if warnings_block.get("htf_ltf_conflict") else "NO",
        "Invalidation Price": str(opp.get("invalidation_price") or "N/A"),
        "Supporting Reasons": _join(opp.get("reasons_for", [])),
        "Warning Reasons": _join(
            [w["message"] for w in warnings_block.get("warnings", [])]
        ),
    }
    return panel


def write_json(snapshot: dict[str, object], path: str | Path) -> Path:
    """Simpan JSON kanonik secara atomik (deterministik urutan kunci)."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(snapshot, indent=2, sort_keys=True, ensure_ascii=False)
    _atomic_write(target, payload + "\n")
    return target


def write_lines(text: str, path: str | Path) -> Path:
    """Simpan file baris untuk MT5 secara atomik."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write(target, text)
    return target


def _atomic_write(target: Path, text: str) -> None:
    handle, temp_path = tempfile.mkstemp(dir=str(target.parent), prefix=".tmp_")
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.replace(temp_path, target)
    except BaseException:
        if os.path.exists(temp_path):
            os.unlink(temp_path)
        raise


def _kv(section: str, key: str, value: object) -> str:
    return f"{section}|{key}|{'' if value is None else value}"


def _bias_label(snapshot: dict[str, object], tf_key: str) -> str:
    return str((snapshot.get("bias") or {}).get(tf_key, "NEUTRAL"))


def _tf_structure(snapshot: dict[str, object], timeframe: str) -> str:
    for event in reversed(snapshot.get("events", [])):
        if event.get("timeframe") == timeframe and event.get("event") in (
            "BOS",
            "CHoCH",
            "BREAKOUT",
            "FAILED_BREAKOUT",
            "RANGE",
        ):
            return f"{event['event']} {event['direction']}"
    return "NONE"


def _tf_event(snapshot: dict[str, object], timeframe: str) -> str:
    for event in reversed(snapshot.get("events", [])):
        if event.get("timeframe") == timeframe:
            return f"{event['event']} {event['direction']} @{event['ts_utc']}"
    return "NONE"


def _confirmation_status(opp: dict[str, object], reversal: dict[str, object]) -> str:
    status = str(opp.get("status"))
    if status == "INVALIDATED":
        return "INVALID"
    if status in ("CONTINUATION", "POTENTIAL_LONG", "POTENTIAL_SHORT"):
        return "WAITING TRIGGER"
    if reversal.get("ltf_only"):
        return "LTF ONLY"
    return "UNCONFIRMED"


def _join(items: object) -> str:
    if not isinstance(items, list):
        return ""
    return "; ".join(str(i) for i in items[:3])


def _compact_event(event: dict[str, object]) -> dict[str, object]:
    return {
        "timeframe": event["timeframe"],
        "event": event["event"],
        "direction": event["direction"],
        "confirmation_state": event["confirmation_state"],
        "price": event["price"],
        "ts_utc": event["ts_utc"],
        "event_id": event["event_id"],
    }


def _compact_zone(zone: dict[str, object]) -> dict[str, object]:
    return {
        "timeframe": zone["timeframe"],
        "id": zone["id"],
        "type": zone["type"],
        "bias": zone["bias"],
        "lower": zone["lower"],
        "upper": zone["upper"],
        "mid": zone["mid"],
        "strength_score": zone["strength_score"],
        "status": zone["status"],
        "touch_count": zone["touch_count"],
    }


def _compact_swing(label: dict[str, object]) -> dict[str, object]:
    return {
        "timeframe": label["timeframe"],
        "label": label["event"],
        "price": label["price"],
        "pivot_ts_utc": iso_utc(label["pivot_ts"]),
        "confirmed_ts_utc": label["ts_utc"],
        "confirmation_state": label["confirmation_state"],
    }

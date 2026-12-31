"""Loopback-only dashboard using the same research path as the local CLI."""

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from threading import Event, Lock, Thread
import sqlite3
import time
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from analysis.fresh_market import FreshMarket, MarketDataUnavailable, PAIRS, SOURCE
from analysis.local_qwen import LocalOllama, REASONS, render_answer
from analysis.stage8 import analyze_context, build_diagnostic
from dashboard.mt5_bridge import SnapshotPublisher
from dashboard.mt5_account_profile import read_broker_profiles
from dashboard.demo_pilot_status import read_demo_pilot_status
from dashboard.idle_director import DESTINATIONS, ROLES, choose_break
from dashboard.multi_source import build_comparison
from dashboard.m1_scanner import scan_m1
from dashboard.scalp_research import read_scalp_status
from dashboard.original_setup import read_original_setups
from dashboard.order_journal import journal_date, journal_workbook, order_book
from dashboard.qwen_review import ProactiveReview
from dashboard.source_archive import append_observation
from dashboard.validation_progress import read_progress
from dashboard.tailnet_access import PrivateAccess, allowed_origin
from dashboard.xau_research import build_xau_analysis
from research.mt5_broker_feed_observer import DEFAULT_DB as BROKER_ARCHIVE_DB, report as broker_archive_report

ROOT = Path(__file__).resolve().parent
STATIC = {
    "/": ("index.html", "text/html"),
    "/app.css": ("app.css", "text/css"),
    "/app.js": ("app.js", "text/javascript"),
    "/logo.png": ("assets/multi_market_research_desk_mark.png", "image/png"),
    "/analyst-sprites.png": ("assets/analyst_sprite_sheet.png", "image/png"),
    "/analyst-activities.png": ("assets/analyst_activity_sprite_sheet.png", "image/png"),
    "/office-break-props.png": ("assets/office_break_props.png", "image/png"),
    "/office-dispenser.png": ("assets/office_dispenser.png", "image/png"),
    "/office-snack.png": ("assets/office_snack_prop.png", "image/png"),
    "/office-interior.webp": ("assets/office_interior.webp", "image/webp"),
    "/office-poses.png": ("assets/office_directional_poses.png", "image/png"),
    "/office-snacks.png": ("assets/office_snack_sprite_sheet.png", "image/png"),
}
def read_sniper_workspace(files, *, xau=False, reaction=False):
    import csv
    import math
    import time

    def nonnegative(value):
        try:
            amount = float(value)
        except (TypeError, ValueError):
            return None
        return amount if math.isfinite(amount) and amount >= 0 else None

    empty = {"available": False, "orders": []}
    if files is None:
        return empty
    try:
        filename = "sniper_xau_workspace.csv" if xau else "sniper_workspace.csv"
        if reaction:
            symbol = "XAUUSD" if xau else "BTCUSD"
            filename = f"sniper_zone_reaction_account_{symbol}.csv"
        with (Path(files) / filename).open(encoding="utf-8", newline="") as stream:
            rows = csv.reader(stream)
            schema, _stamp, currency, balance, equity, pnl, trends, status, setup, count, *decision = next(rows)
            if schema != "sniper-v1":
                return empty
            # MT5 writes datetime fields as terminal-local text. Use the
            # opened file's modification time to check freshness without
            # guessing the broker or terminal timezone.
            import os
            written_at = os.fstat(stream.fileno()).st_mtime
            if not 0 <= time.time() - written_at <= 20:
                return empty
            orders = []
            for kind, ticket, pair, side, lots, price, sl, tp, profit, *extra in rows:
                if kind not in {"position", "pending", "closed"} or not ticket.isdecimal():
                    return empty
                risk, pct, planned_risk, evidence, opened, outcome, exit_price, closed, position = (
                    extra + [""] * 9
                )[:9]
                orders.append(dict(kind=kind, ticket=ticket, pair=pair, side=side,
                                   lots=lots, price=price, sl=sl, tp=tp, profit=profit,
                                   entry_risk=nonnegative(risk), risk_pct=nonnegative(pct),
                                   planned_risk=nonnegative(planned_risk), evidence=evidence,
                                   opened=opened, outcome=outcome, exit_price=exit_price,
                                   closed=closed, position=position))
        amounts = [float(value) for value in (balance, equity, pnl)]
        if not all(math.isfinite(value) for value in amounts):
            return empty
        fields = ("zone", "trigger", "filter", "order_status", "last_check", "checked_at_utc",
                  "plan", "flip_watch", "base_watch", "history_status", "break_watch", "break_zone",
                  "continuation_watch", "continuation_levels",
                  "quote_view", "touch_view", "first_limit", "first_reason", "entry_count", "pair_entry_count",
                  "auto_mode")
        decision_data = dict(zip(fields, decision))
        counts = {}
        for field in ("entry_count", "pair_entry_count"):
            value = decision_data.pop(field, "")
            counts[field] = int(value) if value.isascii() and value.isdecimal() else None
        return dict(decision=decision_data, available=True, currency=currency, balance=amounts[0], equity=amounts[1],
                    pnl=amounts[2], trends=trends, status=status, setup=setup,
                    count=int(count), orders=orders, written_at=written_at,
                    snapshot_pair="XAUUSD" if xau else "BTCUSD", **counts)
    except (OSError, ValueError, StopIteration, csv.Error):
        return empty


def read_zone_reaction(files, symbol):
    import csv
    import os

    empty = {"available": False}
    if files is None or symbol not in {"BTCUSD", "XAUUSD"}:
        return empty
    path = Path(files) / f"sniper_zone_reaction_{symbol}.csv"
    try:
        with path.open(encoding="utf-8", newline="") as stream:
            if not 0 <= time.time() - os.fstat(stream.fileno()).st_mtime <= 20:
                return empty
            schema, pair, state, *values = next(csv.reader(stream))
    except (OSError, ValueError, StopIteration, csv.Error):
        return empty
    fields = ("status", "side", "band", "invalidation", "checked_at", "last_side",
              "last_time", "last_band", "last_close", "last_reference")
    pending_fields = ("limit_type", "limit_levels", "limit_status", "stop_type", "stop_levels", "stop_status")
    reversal_fields = ("reversal_status", "reversal_reason", "reversal_levels")
    preview_fields = ("quote_view", "touch_view", "first_limit", "first_reason")
    snapshot_fields = fields + pending_fields + reversal_fields + preview_fields
    count_fields = ("candidate_count", "neckline_candidate_count")
    valid_lengths = {len(fields), len(fields + pending_fields), len(fields + pending_fields + reversal_fields),
                     len(snapshot_fields), len(snapshot_fields + count_fields)}
    if (schema != "zone-reaction-v1" or pair != symbol or len(values) not in valid_lengths
            or state not in {"waiting_data", "waiting_zone", "watching", "candidate"}):
        return empty
    snapshot = dict(zip(snapshot_fields, values), available=True, state=state)
    for key, value in zip(count_fields, values[len(snapshot_fields):]):
        try:
            count = int(value)
        except ValueError:
            continue
        if count >= 0:
            snapshot[key] = count
    return snapshot


DEFAULT_SYMBOL = "BTC/USD"
EXTRA_ZONE_SYMBOLS = tuple(symbol for symbol in PAIRS if symbol != DEFAULT_SYMBOL)
OFFICE_SYMBOLS = (DEFAULT_SYMBOL, "XAU/USD", *EXTRA_ZONE_SYMBOLS)
MAX_BODY = 8192


def research_snapshot(context, diagnostic):
    review = diagnostic["entry_review"]
    return {
        "source": SOURCE,
        "asof_utc": context.asof_utc,
        "symbol": context.symbol,
        "closed_price": context.last_close("1m"),
        "timeframes": diagnostic["timeframes"],
        "closes": context.frames["1m"][["timestamp", "close"]].tail(90).values.tolist(),
        "review": review,
        "reversal": diagnostic.get("reversal"),
        "reason_labels": [REASONS.get(code, code) for code in review["reason_codes"]],
        "m1_scan": scan_m1(context.frames["1m"]),
        "order_execution": "OFF",
    }


class Workspace:
    def __init__(self, market, model, symbol=DEFAULT_SYMBOL, publisher=None,
                 mt5_files=None, xau_publisher=None):
        self.market = market
        self.model = model
        self.symbol = symbol
        self.publisher = publisher
        self.mt5_files = mt5_files
        self.xau_publisher = xau_publisher
        self._validation_lock = Lock()
        self._validation_report = None
        self._validation_at = 0.0
        self._cached_analysis = None
        self._market_lock = Lock()
        self._zone_lock = Lock()
        self._zone_feeds = {symbol: FreshMarket() for symbol in EXTRA_ZONE_SYMBOLS}
        self._zone_snapshots = {}
        self._question_lock = Lock()
        self._activity_lock = Lock()
        self._active = set()
        self._recent = []
        self._cached_context = None
        self._snapshot = None
        self._source_lock = Lock()
        self._source_comparison = None
        self._source_comparison_at = 0.0
        self._xau_lock = Lock()
        self._xau_analysis = None
        self._xau_payload = None
        self._xau_analysis_at = 0.0
        self._source_archive = ROOT.parent / "data" / "research" / "multi_source_observations.sqlite"
        self._idle_model = LocalOllama(model.model, port=model.port, timeout=6)
        self.proactive_review = ProactiveReview(model)
        self._idle_plan_lock = Lock()
        self._idle_plan_refreshing = False
        self._idle_plan_at = 0.0
        self._idle_sequence = 0
        self._idle_recent = []
        self._idle_plan = {
            "sequence": 0, "role": None, "destination": None,
            "source": "loading", "created_at_utc": None,
        }

    @contextmanager
    def _working(self, role):
        with self._activity_lock:
            self._active.add(role)
        outcome = "complete"
        try:
            yield
        except Exception:
            outcome = "error"
            raise
        finally:
            with self._activity_lock:
                self._active.remove(role)
                self._recent.append({
                    "role": role, "outcome": outcome,
                    "at": datetime.now(timezone.utc).isoformat(),
                })
                self._recent = self._recent[-12:]

    def activity(self):
        with self._activity_lock:
            return {"active": sorted(self._active), "recent": list(reversed(self._recent))}

    def snapshot(self):
        with self._market_lock:
            # Call context even when there's a cached analysis: it validates
            # freshness or raises, preventing silent fallback on network errors.
            try:
                with self._working("data"):
                    context = self.market.context(self.symbol)
            except MarketDataUnavailable:
                if self.publisher:
                    self.publisher.fail("Feed publik belum menghasilkan candle terbaru.")
                raise
            if context is not self._cached_context:
                with self._working("zone"):
                    analysis = analyze_context(context)
                with self._working("entry"):
                    diagnostic = build_diagnostic(analysis)
                self._snapshot = research_snapshot(context, diagnostic)
                self._cached_context = context
                self._cached_analysis = analysis
            if self.publisher:
                try:
                    self.publisher.publish(self._cached_analysis, {
                        "M1 Microstructure": self._snapshot["m1_scan"]["summary"],
                        "M1 Signs / 60": str(self._snapshot["m1_scan"].get("events_60", 0)),
                    }, entry_review=self._snapshot["review"])
                except (OSError, ValueError) as exc:
                    self.publisher.fail(str(exc))
            return self._snapshot

    def extra_zone_snapshot(self, symbol):
        with self._zone_lock:
            context = self._zone_feeds[symbol].context(symbol)
            cached_context, snapshot = self._zone_snapshots.get(symbol, (None, None))
            if context is not cached_context:
                snapshot = research_snapshot(context, build_diagnostic(analyze_context(context)))
                self._zone_snapshots[symbol] = (context, snapshot)
            return snapshot

    def bridge_status(self):
        if self.publisher is None:
            return {"state": "OFF", "asof_utc": None, "error": None}
        return self.publisher.status()

    def broker_profiles(self):
        if self.mt5_files is None:
            return {"state": "BLOCKED", "final_broker_validation_passed": False,
                    "orders_enabled": False, "profiles": [],
                    "reasons": ["Folder MQL5/Files belum dikonfigurasi."]}
        return read_broker_profiles(self.mt5_files)

    def demo_pilot_status(self):
        return read_demo_pilot_status(self.mt5_files)

    def broker_cohort(self):
        if not BROKER_ARCHIVE_DB.is_file():
            return {"schema": "mt5-broker-feed-archive-v1", "state": "WAITING",
                    "scope": "raw prospective broker data only", "strategy_gate_passed": False,
                    "demo_orders": "OFF", "real_orders": "OFF", "symbols": {}}
        uri = BROKER_ARCHIVE_DB.resolve().as_uri() + "?mode=ro"
        with sqlite3.connect(uri, uri=True, timeout=3) as conn:
            conn.execute("BEGIN")
            return broker_archive_report(conn)

    def validation(self):
        with self._validation_lock:
            now = time.monotonic()
            if self._validation_report is None or now - self._validation_at >= 20:
                self._validation_report = read_progress()
                self._validation_at = now
            return self._validation_report

    def source_comparison(self):
        if self.mt5_files is None:
            raise RuntimeError("Folder feed MT5 belum dikonfigurasi.")
        with self._source_lock:
            now = time.monotonic()
            if self._source_comparison is None or now - self._source_comparison_at >= 60:
                with self._market_lock:
                    public_btc = self.market.context("BTC/USD")
                self._source_comparison = build_comparison(self.mt5_files, public_btc)
                append_observation(self._source_archive, self._source_comparison)
                self._source_comparison_at = now
            return self._source_comparison

    def xau_analysis(self):
        if self.mt5_files is None:
            raise RuntimeError("Folder feed MT5 XAUUSD belum dikonfigurasi.")
        with self._xau_lock:
            now = time.monotonic()
            if self._xau_payload is None or now - self._xau_analysis_at >= 20:
                analysis, payload = build_xau_analysis(self.mt5_files)
                self._xau_analysis = analysis
                self._xau_payload = payload
                self._xau_analysis_at = now
            if self.xau_publisher:
                try:
                    self.xau_publisher.publish(self._xau_analysis, {
                        "M1 Microstructure": self._xau_payload["m1_scan"]["summary"],
                        "M1 Signs / 60": str(self._xau_payload["m1_scan"].get("events_60", 0)),
                    }, entry_review=self._xau_payload["review"])
                except (OSError, ValueError) as exc:
                    self.xau_publisher.fail(str(exc))
            return dict(self._xau_payload)

    def idle_plan(self):
        with self._idle_plan_lock:
            if (time.monotonic() - self._idle_plan_at >= 30
                    and not self._idle_plan_refreshing):
                self._idle_plan_refreshing = True
                Thread(target=self._refresh_idle_plan, daemon=True).start()
            return dict(self._idle_plan)

    def _refresh_idle_plan(self):
        try:
            active = set(self.activity()["active"])
            available = [role for role in ROLES if role not in active]
            choice = None
            source = "Qwen Lokal"
            try:
                choice = choose_break(self._idle_model, available, self._idle_recent)
            except Exception:
                source = "Rotasi siaga"
            if choice is None and available:
                recent_counts = {role: sum(item["role"] == role for item in self._idle_recent[-6:])
                                 for role in available}
                least_served = min(recent_counts.values())
                fair_roles = [role for role in available if recent_counts[role] == least_served]
                destination = DESTINATIONS[self._idle_sequence % len(DESTINATIONS)]
                role = fair_roles[self._idle_sequence % len(fair_roles)]
                choice = {"role": role, "destination": destination}
            with self._idle_plan_lock:
                if choice:
                    self._idle_sequence += 1
                    self._idle_plan = {
                        "sequence": self._idle_sequence,
                        **choice,
                        "source": source,
                        "created_at_utc": datetime.now(timezone.utc).isoformat(),
                    }
                    self._idle_recent.append(choice)
                    self._idle_recent = self._idle_recent[-6:]
        finally:
            with self._idle_plan_lock:
                self._idle_plan_at = time.monotonic()
                self._idle_plan_refreshing = False

    def runtime(self):
        busy = "qwen" in self.activity()["active"]
        health = LocalOllama(self.model.model, port=self.model.port, timeout=2)
        state = {
            "model": self.model.model, "ollama": "OFFLINE", "model_installed": False,
            "model_loaded": False, "answering": busy, "ollama_version": None,
        }
        try:
            state["ollama_version"] = health._request("/api/version").get("version")
            state["ollama"] = "ONLINE"
            installed = health._request("/api/tags").get("models", [])
            running = health._request("/api/ps").get("models", [])
            state["model_installed"] = any(
                item.get("name") == health.model and item.get("size", 0) > 0
                and not item.get("remote_model") and not item.get("remote_host")
                for item in installed
            )
            state["model_loaded"] = any(item.get("name") == health.model for item in running)
        except (RuntimeError, TypeError, AttributeError):
            if state["ollama"] == "ONLINE":
                state["ollama"] = "DEGRADED"
        return state

    def answer(self, question, symbol=DEFAULT_SYMBOL):
        if "sniper" in question.casefold() and symbol in (DEFAULT_SYMBOL, "XAU/USD"):
            status = read_sniper_workspace(self.mt5_files, xau=symbol == "XAU/USD")
            answer = (" ".join((status["status"], status["setup"], status["trends"]))
                      if status["available"] else "Snapshot EA Sniper belum tersedia atau sudah basi.")
            return {"answer": answer, "order_execution": "OFF"}
        if not self._question_lock.acquire(blocking=False):
            raise WorkspaceBusy("Qwen sedang menjawab pertanyaan lain.")
        try:
            if symbol == "XAU/USD":
                snapshot = self.xau_analysis()
            elif symbol == DEFAULT_SYMBOL:
                snapshot = self.snapshot()
            elif symbol in EXTRA_ZONE_SYMBOLS:
                snapshot = self.extra_zone_snapshot(symbol)
            else:
                raise ValueError("Pair tidak tersedia untuk analisa zona.")
            review = snapshot["review"]
            with self._working("qwen"):
                topics = self.model.select_topics(question, review, has_plan=False)
            answer = render_answer(review, topics)
            m1_scan = snapshot.get("m1_scan")
            if m1_scan:
                count = m1_scan.get("events_60", 0)
                answer += ("\nObservasi M1 tertutup: " + m1_scan["summary"]
                           + f" Tanda mikro pada 60 candle: {count}."
                           + " Ini bukan entry; konfirmasi timeframe lebih tinggi dan biaya tetap perlu ditinjau.")
            return {
                "answer": answer,
                "asof_utc": snapshot["asof_utc"],
                "snapshot": snapshot,
                "order_execution": "OFF",
            }
        finally:
            self._question_lock.release()

    def refresh_proactive_reviews(self, stop):
        feeds = [(self.symbol, self.snapshot)]
        if self.mt5_files is not None:
            feeds.append(("XAU/USD", self.xau_analysis))
        for symbol, fetch in feeds:
            if stop.is_set():
                break
            try:
                snapshot = fetch()
                if self._question_lock.acquire(blocking=False):
                    try:
                        self.proactive_review.refresh(symbol, snapshot)
                    finally:
                        self._question_lock.release()
            except (RuntimeError, ValueError, OSError, KeyError, TypeError):
                self.proactive_review.missing(symbol)


class WorkspaceBusy(Exception):
    pass


class Handler(BaseHTTPRequestHandler):
    server_version = "MultiMarketDesk"

    def log_request(self, code="-", size="-"):
        if self.path != "/api/activity" or code != 200:
            super().log_request(code, size)

    def _json(self, status, value):
        return self._send(status, "application/json", json.dumps(value, allow_nan=False).encode())

    def _send(self, status, media, data, *, attachment=None):
        self.send_response(status)
        self.send_header("Content-Type", media if attachment else f"{media}; charset=utf-8")
        if attachment:
            self.send_header("Content-Disposition", f'attachment; filename="{attachment}"')
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
                         "connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(data)

    def _trusted_origin(self):
        return allowed_origin(self, f"127.0.0.1:{self.server.server_port}", PrivateAccess.load())

    def _market_error(self, exc):
        return self._json(503, {
            "error": str(exc), "decision": "SKIP", "order_execution": "OFF",
        })

    def do_GET(self):
        if not self._trusted_origin():
            return self._json(403, {"error": "Alamat atau identitas dashboard tidak diizinkan."})
        if self.path in STATIC:
            filename, media = STATIC[self.path]
            return self._send(200, media, (ROOT / filename).read_bytes())
        if self.path == "/api/activity":
            return self._json(200, self.server.workspace.activity())
        if self.path == "/api/runtime":
            return self._json(200, self.server.workspace.runtime())
        if self.path == "/api/qwen-review":
            return self._json(200, self.server.workspace.proactive_review.status())
        if self.path == "/api/mt5":
            return self._json(200, self.server.workspace.bridge_status())
        if self.path == "/api/broker-profile":
            return self._json(200, self.server.workspace.broker_profiles())
        if self.path == "/api/original-setups":
            return self._json(200, read_original_setups(self.server.workspace.mt5_files))
        request = urlsplit(self.path)
        if request.path == "/api/zone-pairs":
            return self._json(200, {"pairs": EXTRA_ZONE_SYMBOLS})
        if request.path == "/api/zone-market":
            symbol = parse_qs(request.query).get("pair", [""])[0]
            if symbol not in EXTRA_ZONE_SYMBOLS:
                return self._json(400, {"error": "Pair tidak tersedia untuk analisa zona."})
            try:
                return self._json(200, self.server.workspace.extra_zone_snapshot(symbol))
            except MarketDataUnavailable as exc:
                return self._market_error(exc)
        if request.path in {"/api/sniper-workspace", "/api/sniper-journal.xlsx"}:
            files = self.server.workspace.mt5_files
            btc = read_sniper_workspace(files)
            xau = read_sniper_workspace(files, xau=True)
            reactions = {
                symbol: read_zone_reaction(files, symbol) |
                {"account": read_sniper_workspace(files, xau=symbol == "XAUUSD", reaction=True)}
                for symbol in ("BTCUSD", "XAUUSD")
            }
            accounts = (btc, xau, *(row["account"] for row in reactions.values()))
            broker_zone = None
            if any(account["available"] for account in accounts):
                servers = {profile.get("account_server") for profile in read_broker_profiles(files)["profiles"]
                           if profile.get("account_server")}
                if servers == {"FBS-Demo"}:
                    # FBS MetaTrader follows the EET/EEST clock with European DST rules.
                    try:
                        broker_zone = ZoneInfo("Europe/Helsinki")
                    except ZoneInfoNotFoundError:
                        pass
            book = order_book(*accounts, broker_zone=broker_zone)
            if request.path == "/api/sniper-workspace":
                return self._json(200, btc | {"xau": xau, "zone_reaction": reactions, "order_book": book})
            filters = parse_qs(request.query)
            pair = filters.get("pair", ["all"])[0]
            ea = filters.get("ea", ["all"])[0]
            outcome = filters.get("outcome", ["all"])[0]
            start = filters.get("from", [""])[0]
            end = filters.get("to", [""])[0]
            if ((start and not journal_date(start)) or (end and not journal_date(end))
                    or (start and end and start > end)):
                return self._json(400, {"error": "Rentang tanggal jurnal tidak valid."})
            try:
                local_zone = ZoneInfo(filters["tz"][0]) if "tz" in filters else None
            except (ValueError, ZoneInfoNotFoundError):
                return self._json(400, {"error": "Zona waktu jurnal tidak valid."})
            trades = []
            for row in book["rows"]:
                if (row["kind"] != "closed" or (pair != "all" and row["pair"] != pair)
                        or (ea != "all" and row["ea"] != ea) or (outcome != "all" and row["outcome"] != outcome)):
                    continue
                day = row["closed_date"]
                if local_zone:
                    local_close = (datetime.fromisoformat(row["closed_utc"]).astimezone(local_zone)
                                   if row["closed_utc"] else None)
                    day = local_close.date().isoformat() if local_close else None
                    row = row | {"closed_local": local_close.isoformat(sep=" ") if local_close else ""}
                if (start and (not day or day < start)) or (end and (not day or day > end)):
                    continue
                trades.append(row)
            return self._send(200, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                              journal_workbook(trades, local_zone.key if local_zone else None),
                              attachment="jurnal-otomatis-mt5.xlsx")
        if self.path == "/api/scalp-research":
            return self._json(200, read_scalp_status(self.server.workspace.mt5_files))
        if self.path == "/api/demo-pilot":
            try:
                return self._json(200, self.server.workspace.demo_pilot_status())
            except (RuntimeError, ValueError, OSError, KeyError, TypeError) as exc:
                return self._json(503, {"state": "BLOCKED", "error": str(exc),
                                        "blockers": ["Status pilot DEMO tidak tersedia."],
                                        "orders_enabled": False})
        if self.path == "/api/broker-cohort":
            try:
                return self._json(200, self.server.workspace.broker_cohort())
            except (RuntimeError, ValueError, OSError, sqlite3.Error) as exc:
                return self._json(503, {"state": "ERROR", "error": str(exc),
                                        "strategy_gate_passed": False, "demo_orders": "OFF",
                                        "real_orders": "OFF"})
        if self.path == "/api/validation":
            try:
                return self._json(200, self.server.workspace.validation())
            except (RuntimeError, ValueError, OSError, sqlite3.Error) as exc:
                return self._json(503, {"error": str(exc), "demo_orders": "OFF", "real_orders": "OFF"})
        if self.path == "/api/sources":
            try:
                return self._json(200, self.server.workspace.source_comparison())
            except (RuntimeError, ValueError, OSError, KeyError, TypeError) as exc:
                return self._json(503, {"error": str(exc), "scope": "read-only source comparison"})
        if self.path == "/api/xau-analysis":
            try:
                return self._json(200, self.server.workspace.xau_analysis())
            except (RuntimeError, ValueError, OSError, KeyError, TypeError) as exc:
                return self._json(503, {"error": str(exc), "symbol": "XAU/USD",
                                        "order_execution": "OFF"})
        if self.path == "/api/idle-plan":
            return self._json(200, self.server.workspace.idle_plan())
        if self.path == "/api/snapshot":
            try:
                return self._json(200, self.server.workspace.snapshot())
            except MarketDataUnavailable as exc:
                return self._market_error(exc)
        return self._json(404, {"error": "Halaman tidak ditemukan."})

    def do_POST(self):
        origin = self._trusted_origin()
        if not origin or self.headers.get_all("Origin") != [origin]:
            return self._json(403, {"error": "Request tanya harus berasal dari dashboard lokal."})
        if self.path != "/api/ask":
            return self._json(404, {"error": "Halaman tidak ditemukan."})
        if self.headers.get_content_type() != "application/json":
            return self._json(415, {"error": "Gunakan JSON."})
        length = self.headers.get("Content-Length", "")
        if not length.isascii() or not length.isdecimal() or len(length) > 5:
            return self._json(400, {"error": "Ukuran request tidak valid."})
        if not 1 <= int(length) <= MAX_BODY:
            return self._json(413, {"error": "Pertanyaan terlalu panjang."})
        self.connection.settimeout(5)
        try:
            payload = json.loads(self.rfile.read(int(length)))
            question = payload.get("question") if isinstance(payload, dict) else None
            symbol = payload.get("symbol", DEFAULT_SYMBOL) if isinstance(payload, dict) else DEFAULT_SYMBOL
        except (ValueError, TimeoutError):
            return self._json(400, {"error": "Pertanyaan JSON tidak valid."})
        if not isinstance(question, str) or not 1 <= len(question.strip()) <= 1000:
            return self._json(400, {"error": "Pertanyaan harus berisi 1–1000 karakter."})
        if symbol not in OFFICE_SYMBOLS:
            return self._json(400, {"error": "Pair tidak tersedia untuk analisa zona."})
        try:
            return self._json(200, self.server.workspace.answer(question.strip(), symbol))
        except WorkspaceBusy as exc:
            return self._json(409, {"error": str(exc)})
        except MarketDataUnavailable as exc:
            return self._market_error(exc)
        except RuntimeError as exc:
            return self._json(503, {"error": str(exc), "order_execution": "OFF"})


def make_server(workspace, port):
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.workspace = workspace
    return server


def publish_loop(workspace, stop):
    """Refresh the bridge even when no tab is open."""
    while not stop.is_set():
        try:
            workspace.snapshot()
        except MarketDataUnavailable:
            pass  # Snapshot cache and bridge status expose the failure.
        try:
            workspace.source_comparison()
        except (RuntimeError, ValueError, OSError, KeyError, TypeError, sqlite3.Error):
            pass  # The read-only endpoint exposes source-feed failures when requested.
        try:
            workspace.xau_analysis()
        except (RuntimeError, ValueError, OSError, KeyError, TypeError):
            pass  # XAU bridge/read-only dashboard expose the current feed status.
        stop.wait(max(1, 60 - (time.time() - 9) % 60))


def review_loop(workspace, stop):
    """Run one bounded review cycle independently of the browser and bridge."""
    while not stop.is_set():
        workspace.refresh_proactive_reviews(stop)
        stop.wait(max(1, 60 - (time.time() - 15) % 60))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--model", default="qwen3:4b")
    parser.add_argument("--ollama-port", type=int, default=11434)
    parser.add_argument("--mt5-files", type=Path, help="Folder MQL5/Files untuk snapshot terbaru.")
    args = parser.parse_args()
    publisher = SnapshotPublisher(args.mt5_files) if args.mt5_files else None
    xau_publisher = (SnapshotPublisher(args.mt5_files, "stage8_xau_snapshot.txt")
                     if args.mt5_files else None)
    workspace = Workspace(FreshMarket(), LocalOllama(args.model, port=args.ollama_port),
                          publisher=publisher, mt5_files=args.mt5_files,
                          xau_publisher=xau_publisher)
    stop = Event()
    with make_server(workspace, args.port) as server:
        print(f"Multi-Market Desk: http://127.0.0.1:{server.server_port}/", flush=True)
        if publisher:
            Thread(target=publish_loop, args=(workspace, stop), daemon=True).start()
        Thread(target=review_loop, args=(workspace, stop), daemon=True).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            stop.set()


if __name__ == "__main__":
    main()

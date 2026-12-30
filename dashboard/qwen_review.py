"""Proactive, read-only Qwen assessment of closed-candle research snapshots."""

from datetime import datetime, timedelta, timezone
import json
from threading import Lock

from analysis.entry_review import TRIGGER_LIFETIME_MS
from analysis.local_qwen import LocalOllama, REASONS

MAX_AGE_SECONDS = 120
VERDICTS = {
    "SKIP": ("SKIP",),
    "WAIT": ("WAIT", "SKIP"),
    "CANDIDATE": ("ENTRY_CANDIDATE", "WAIT", "SKIP"),
}


def _evidence(snapshot):
    review = snapshot["review"]
    facts = {"REVIEW": " ".join(REASONS.get(code, code) for code in review["reason_codes"])}
    zone = review.get("entry_zone")
    if zone:
        facts["M5_ZONE"] = f'Zona M5 {zone["lower"]}–{zone["upper"]} ({zone["type"]})'
    for field, label in (("setup", "M5"), ("trigger", "M1")):
        event = review.get(field)
        facts[label] = f'{label}: {event["type"]} terkonfirmasi' if event else f"{label}: belum terkonfirmasi"
    micro = snapshot.get("m1_scan") or {}
    if micro.get("summary"):
        facts["MICRO"] = micro["summary"]
    reversal = snapshot.get("reversal") or {}
    if reversal.get("available"):
        facts["REVERSAL"] = f'Reversal {reversal.get("direction")}: {reversal.get("label")}'
    quality = review.get("quality") or {}
    if quality.get("worst_edge_rr_before_costs") is not None:
        facts["RR"] = f'R:R zona sebelum biaya {quality["worst_edge_rr_before_costs"]}'
    return facts


def assess(model, snapshot):
    """Return only a bounded verdict and references to trusted input facts."""
    review = snapshot["review"]
    allowed = VERDICTS[review["decision"]]
    facts = _evidence(snapshot)
    models = model._request("/api/tags").get("models", [])
    if not isinstance(models, list) or not any(
        isinstance(item, dict) and item.get("name") == model.model
        and isinstance(item.get("size"), int) and item["size"] > 0
        and not item.get("remote_model") and not item.get("remote_host")
        for item in models
    ):
        raise RuntimeError("Model Qwen lokal belum tersedia.")
    schema = {"type": "object", "additionalProperties": False,
              "required": ["verdict", "evidence"],
              "properties": {
                  "verdict": {"type": "string", "enum": list(allowed)},
                  "evidence": {"type": "array", "minItems": 1, "maxItems": 2, "uniqueItems": True,
                               "items": {"type": "string", "enum": list(facts)}},
              }}
    reply = model._request("/api/chat", {
        "model": model.model, "stream": False, "think": False, "format": schema,
        "options": {"temperature": 0, "num_predict": 96},
        "messages": [
            {"role": "system", "content": "Nilai kelayakan setup riset hanya dari fakta di input. "
             "WAIT jika konfirmasi belum lengkap, SKIP bila ada hambatan, dan ENTRY_CANDIDATE "
             "hanya bila status deterministik sudah CANDIDATE dan bukti mendukung. "
             "Pilih satu atau dua bukti utama, termasuk bukti yang paling menjelaskan hambatan. "
             "Ikuti pilihan dalam skema dan keluarkan hanya JSON."},
            {"role": "user", "content": json.dumps({"instrumen": snapshot["symbol"],
                "review_deterministik": review["decision"], "bukti": facts}, ensure_ascii=False)},
        ],
    })
    try:
        message = reply["message"]
        result = json.loads(message["content"])
        if message.get("tool_calls") or not isinstance(result, dict) or set(result) != {"verdict", "evidence"}:
            raise ValueError
        verdict, selected = result["verdict"], result["evidence"]
        if (verdict not in allowed or not isinstance(selected, list) or not 1 <= len(selected) <= 2
                or any(not isinstance(key, str) or key not in facts for key in selected)
                or len(set(selected)) != len(selected)):
            raise ValueError
    except (KeyError, TypeError, AttributeError, ValueError) as exc:
        raise RuntimeError("Qwen tidak mengembalikan penilaian yang valid.") from exc
    return verdict, [facts[key] for key in selected]


class ProactiveReview:
    def __init__(self, model):
        self.model = LocalOllama(model.model, port=model.port, timeout=18)
        self._lock = Lock()
        self._results = {}

    def _store(self, symbol, status, **fields):
        with self._lock:
            self._results[symbol] = {"status": status, **fields}

    def refresh(self, symbol, snapshot):
        review = snapshot["review"]
        cutoff = datetime.fromisoformat(snapshot["asof_utc"])
        expires = cutoff + timedelta(seconds=MAX_AGE_SECONDS)
        if review["decision"] == "CANDIDATE" and review.get("expires_utc"):
            expires = min(expires, datetime.fromisoformat(review["expires_utc"]))
            trigger = review.get("trigger")
            if trigger:
                expires = min(expires, datetime.fromisoformat(trigger["confirmed_at_utc"])
                              + timedelta(milliseconds=TRIGGER_LIFETIME_MS))
        now = datetime.now(timezone.utc)
        if not cutoff <= now < expires:
            self._store(symbol, "STALE")
            return
        try:
            verdict, evidence = assess(self.model, snapshot)
        except RuntimeError:
            self._store(symbol, "MODEL_UNAVAILABLE", asof_utc=snapshot["asof_utc"])
            return
        if datetime.now(timezone.utc) >= expires:
            self._store(symbol, "STALE")
            return
        self._store(symbol, "READY", verdict=verdict, evidence=evidence,
                    review_decision=review["decision"], asof_utc=snapshot["asof_utc"],
                    expires_utc=expires.isoformat())

    def missing(self, symbol):
        self._store(symbol, "DATA_UNAVAILABLE")

    def status(self):
        with self._lock:
            results = self._results.copy()
        now = datetime.now(timezone.utc)
        for symbol, row in results.items():
            if row["status"] == "READY" and now >= datetime.fromisoformat(row["expires_utc"]):
                results[symbol] = {"status": "STALE"}
        return {"model": self.model.model, "mode": "RESEARCH_ONLY", "pairs": results}

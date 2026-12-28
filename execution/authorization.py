"""Fail-closed authorization evaluation for future MT5 order adapters.

This module only evaluates evidence and produces an authorization report. It
has no broker connection and cannot submit, cancel, or modify an order.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class ExecutionMode(StrEnum):
    DRY_RUN = "DRY_RUN"
    DEMO = "DEMO"
    LIVE = "LIVE"


@dataclass(frozen=True)
class AuthorizationEvidence:
    """Facts supplied by trusted deterministic components, never by the LLM."""

    mode: ExecutionMode
    intent: str
    account_mode: str | None = None
    account_id_verified: bool = False
    account_allowlisted: bool = False
    symbol_allowlisted: bool = False
    strategy_gate_passed: bool = False
    broker_validation_passed: bool = False
    demo_acceptance_passed: bool = False
    live_readiness_passed: bool = False
    deterministic_plan_passed: bool = False
    risk_checks_passed: bool = False
    quote_is_fresh: bool = False
    intent_is_unique: bool = False
    kill_switch_active: bool = True
    mode_activated: bool = False


@dataclass(frozen=True)
class AuthorizationReport:
    mode: ExecutionMode
    eligible: bool
    submission_enabled: bool
    reasons: tuple[str, ...]


def evaluate_authorization(evidence: AuthorizationEvidence) -> AuthorizationReport:
    """Evaluate a proposed entry and fail closed on every missing safety fact.

    ``eligible`` means only that required evidence is present. This module
    deliberately keeps ``submission_enabled`` false in every mode; a separate,
    reviewed broker adapter is required before any order API can be called.
    """
    reasons: list[str] = []
    if evidence.intent != "ENTRY_CANDIDATE":
        reasons.append("Intent bukan ENTRY_CANDIDATE")
    if not evidence.account_id_verified:
        reasons.append("Identitas akun belum diverifikasi")
    if not evidence.account_allowlisted:
        reasons.append("Akun tidak ada dalam allowlist")
    if not evidence.symbol_allowlisted:
        reasons.append("Simbol tidak ada dalam allowlist")
    if not evidence.strategy_gate_passed:
        reasons.append("Gerbang validasi strategi belum lolos")
    if not evidence.broker_validation_passed:
        reasons.append("Validasi broker/simbol belum lolos")
    if not evidence.deterministic_plan_passed:
        reasons.append("Rencana deterministik belum lolos")
    if not evidence.risk_checks_passed:
        reasons.append("Pemeriksaan risiko belum lolos")
    if not evidence.quote_is_fresh:
        reasons.append("Harga/quote kedaluwarsa atau belum diverifikasi")
    if not evidence.intent_is_unique:
        reasons.append("Intent duplikat atau belum diperiksa")
    if evidence.kill_switch_active:
        reasons.append("Kill switch aktif")
    if not evidence.mode_activated:
        reasons.append("Mode belum diaktifkan secara eksplisit")

    if evidence.mode == ExecutionMode.DEMO:
        if evidence.account_mode != "DEMO":
            reasons.append("Akun MT5 bukan DEMO atau modenya tidak diketahui")
        if not evidence.demo_acceptance_passed:
            reasons.append("Penerimaan Stage 13 belum lolos")
    elif evidence.mode == ExecutionMode.LIVE:
        if evidence.account_mode != "REAL":
            reasons.append("Akun MT5 bukan REAL atau modenya tidak diketahui")
        if not evidence.live_readiness_passed:
            reasons.append("Kesiapan live Stage 14 belum lolos")
    elif evidence.mode == ExecutionMode.DRY_RUN:
        # Dry-run is a report only; it never represents an order authorization.
        reasons.append("Dry-run tidak mengizinkan pengiriman order")

    return AuthorizationReport(
        mode=evidence.mode,
        eligible=not reasons,
        submission_enabled=False,
        reasons=tuple(reasons),
    )

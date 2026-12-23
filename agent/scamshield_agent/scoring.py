"""Stage 2 — Deterministic scoring: decay, floor ratchet, caller multipliers, impersonation cross-check.

The only place the risk_score number changes. Pure code, perfectly reproducible.
"""

from __future__ import annotations

from .schemas import (
    CallContext,
    ClaimedType,
    ImpersonationClaim,
    LLMOutput,
    LLMSignal,
    RiskLevel,
    Signal,
)

# ─── Constants (tunable) ─────────────────────────────────────────────────────

REASSURE_STEP = 12
IDLE_DECAY = 3
FLOOR_AFTER_CRITICAL = 55
FLOOR_AFTER_HIGH = 40
IMPERSONATION_MISMATCH = 20
GOV_CLAIM = 15

CALLER_MULTIPLIERS: dict[str, float] = {
    "flagged": 1.4,
    "unknown": 1.1,
    "contact": 0.9,
    "trusted": 0.7,
}

FLAGGED_INITIAL_FLOOR = 25

# ─── Band thresholds (sensitivity-adjustable) ─────────────────────────────

_DEFAULT_BANDS: dict[str, int] = {
    "safe": 0,
    "suspicious": 25,
    "high_risk": 55,
    "critical": 80,
}

_SENSITIVITY_SCORE_SHIFT: dict[str, int] = {
    "cautious": -10,
    "balanced": 0,
    "aggressive": 10,
}


def band_min(level_name: str, sensitivity: str = "balanced") -> int:
    """Return the minimum score for entering a risk level, adjusted by sensitivity."""
    shift = _SENSITIVITY_SCORE_SHIFT.get(sensitivity, 0)
    return max(0, _DEFAULT_BANDS[level_name] + shift)


# ─── Risk level from score ───────────────────────────────────────────────────

def risk_level_for_score(score: int) -> RiskLevel:
    if score <= 24:
        return RiskLevel.safe
    if score <= 54:
        return RiskLevel.suspicious
    if score <= 79:
        return RiskLevel.high_risk
    return RiskLevel.critical


# ─── Scoring dataclass ───────────────────────────────────────────────────────

class ScoreResult:
    __slots__ = ("risk_score", "risk_level", "floor", "delta", "new_signals", "impersonation_claim")

    def __init__(self, risk_score: int, risk_level: RiskLevel, floor: int, delta: int,
                 new_signals: list[Signal], impersonation_claim: ImpersonationClaim | None):
        self.risk_score = risk_score
        self.risk_level = risk_level
        self.floor = floor
        self.delta = delta
        self.new_signals = new_signals
        self.impersonation_claim = impersonation_claim


def compute_score(
    prior_score: int,
    prior_floor: int,
    llm_out: LLMOutput,
    context: CallContext,
    turn_seq: int,
    signals_seen: set[str],
) -> ScoreResult:
    """Deterministic score update. Returns new score, floor, and any synthetic signals."""
    new_signals: list[Signal] = []

    # ── Decay ────────────────────────────────────────────────────────────
    if llm_out.reassurance_flag:
        base = prior_score - REASSURE_STEP
    elif llm_out.proposed_delta == 0:
        base = prior_score - IDLE_DECAY
    else:
        base = prior_score

    # ── Caller multiplier ────────────────────────────────────────────────
    multiplier = CALLER_MULTIPLIERS.get(context.phone_number_class, 1.1)
    adjusted_delta = int(llm_out.proposed_delta * multiplier)

    # ── Impersonation cross-check (§4.2) ─────────────────────────────────
    impersonation_bonus = 0
    if llm_out.impersonation_claim:
        impersonation_bonus = _impersonation_check(llm_out.impersonation_claim, context, turn_seq, new_signals)

    # ── Compute raw score ────────────────────────────────────────────────
    raw = base + adjusted_delta + impersonation_bonus

    # ── Floor logic ──────────────────────────────────────────────────────
    floor = prior_floor
    # Flagged callers start with elevated floor
    if turn_seq == 1 and context.phone_number_class == "flagged":
        floor = max(floor, FLAGGED_INITIAL_FLOOR)

    # Convert LLM signals to Signal objects and check for sev-3
    has_critical_signal = False
    for s in llm_out.signals:
        if s.is_new and s.id not in signals_seen:
            new_signals.append(Signal(
                id=s.id, label=s.label, category=s.category,
                severity=s.severity, quote=s.quote, chunk_seq=turn_seq,
                is_new=True, source="text_llm",
            ))
            if s.severity == 3:
                has_critical_signal = True

    # Update floor based on signals
    if has_critical_signal:
        floor = max(floor, FLOOR_AFTER_CRITICAL)
    elif raw >= 55:  # HIGH_RISK_MIN
        floor = max(floor, FLOOR_AFTER_HIGH)

    # ── Clamp ────────────────────────────────────────────────────────────
    new_score = max(floor, min(100, raw))
    delta = new_score - prior_score

    return ScoreResult(
        risk_score=new_score,
        risk_level=risk_level_for_score(new_score),
        floor=floor,
        delta=delta,
        new_signals=new_signals,
        impersonation_claim=llm_out.impersonation_claim,
    )


def _impersonation_check(
    claim: ImpersonationClaim,
    context: CallContext,
    turn_seq: int,
    new_signals: list[Signal],
) -> int:
    """Cross-check impersonation claim against CallContext. Returns bonus delta."""
    bonus = 0

    if claim.claimed_type == ClaimedType.government:
        bonus = GOV_CLAIM
        new_signals.append(Signal(
            id="gov_impersonation", label="Caller claims government authority",
            category="impersonation", severity=3, quote=claim.claimed_name or "government",
            chunk_seq=turn_seq, source="cross_check",
        ))
    elif claim.claimed_type in (ClaimedType.bank, ClaimedType.credit_card, ClaimedType.insurer, ClaimedType.telecom):
        known_list = _get_known_list(claim.claimed_type, context)
        if claim.claimed_name and known_list:
            # Check if claimed name matches any known provider
            claimed_lower = claim.claimed_name.lower()
            if not any(claimed_lower in k.lower() or k.lower() in claimed_lower for k in known_list):
                bonus = IMPERSONATION_MISMATCH
                new_signals.append(Signal(
                    id="provider_mismatch",
                    label=f"Caller claims to be {claim.claimed_name} but not in known providers",
                    category="impersonation", severity=3,
                    quote=claim.claimed_name, chunk_seq=turn_seq, source="cross_check",
                ))

    return bonus


def _get_known_list(claimed_type: ClaimedType, context: CallContext) -> list[str]:
    mapping = {
        ClaimedType.bank: context.banks,
        ClaimedType.credit_card: context.credit_card_issuers,
        ClaimedType.insurer: context.insurers,
        ClaimedType.telecom: context.telecoms,
    }
    return mapping.get(claimed_type, [])

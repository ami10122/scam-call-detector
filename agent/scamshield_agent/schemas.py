"""Pydantic models for the ScamShield agent — policy-driven architecture.

The LLM only detects (signals + delta). Deterministic code scores, gates, and decides actions.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


# ─── Enums ───────────────────────────────────────────────────────────────────

class RiskLevel(str, Enum):
    safe = "safe"
    suspicious = "suspicious"
    high_risk = "high_risk"
    critical = "critical"


class ScamType(str, Enum):
    government_impersonation = "government_impersonation"
    tech_support = "tech_support"
    payment_fraud = "payment_fraud"
    credential_theft = "credential_theft"
    grandparent = "grandparent"
    prize_lottery = "prize_lottery"
    manipulation = "manipulation"


class ActionTool(str, Enum):
    send_phone_popup = "send_phone_popup"
    play_call_voice_alert = "play_call_voice_alert"
    alert_family_whatsapp = "alert_family_whatsapp"
    call_family_member = "call_family_member"


class ActionStatus(str, Enum):
    proposed = "proposed"
    pending_confirmation = "pending_confirmation"
    executed = "executed"
    denied = "denied"
    failed = "failed"
    simulated = "simulated"


class ExecutionMode(str, Enum):
    decide_only = "decide_only"
    simulate = "simulate"


class Sensitivity(str, Enum):
    cautious = "cautious"
    balanced = "balanced"
    aggressive = "aggressive"


class ConfirmMode(str, Enum):
    auto = "auto"
    gate = "gate"
    off = "off"


class ClaimedType(str, Enum):
    bank = "bank"
    credit_card = "credit_card"
    insurer = "insurer"
    telecom = "telecom"
    family = "family"
    government = "government"
    other = "other"


# TARGET — add after ClaimedType enum
Speaker = Literal["caller", "protected", "unknown", "system"]


# ─── Call Context ────────────────────────────────────────────────────────────

class FamilyContact(BaseModel):
    id: str
    name: str
    relationship: str
    can_call: bool = True
    in_alert_group: bool = False


class ProtectedPerson(BaseModel):
    name: Optional[str] = None
    preferred_language: Optional[str] = None


class CallContext(BaseModel):
    phone_number_class: Literal["trusted", "contact", "unknown", "flagged"] = "unknown"
    caller_number: Optional[str] = None
    banks: list[str] = Field(default_factory=list)
    credit_card_issuers: list[str] = Field(default_factory=list)
    insurers: list[str] = Field(default_factory=list)
    telecoms: list[str] = Field(default_factory=list)
    family_contacts: list[FamilyContact] = Field(default_factory=list)
    protected_person: Optional[ProtectedPerson] = None
    locale: Optional[str] = None
    timezone: Optional[str] = None


# ─── Customer Policy ─────────────────────────────────────────────────────────

class ToolPolicy(BaseModel):
    min_level: RiskLevel = RiskLevel.suspicious
    confirm: ConfirmMode = ConfirmMode.auto
    min_confidence: Optional[float] = None


class QuietHours(BaseModel):
    enabled: bool = False
    from_time: str = "22:00"
    to_time: str = "07:00"
    tz: str = "Asia/Jerusalem"
    suppress: list[str] = Field(default_factory=list)
    downgrade_to: Optional[str] = None


class RateLimitRule(BaseModel):
    max_per_call: Optional[int] = None
    min_seconds_between: Optional[int] = None


class CustomerPolicy(BaseModel):
    policy_version: str = "1"
    sensitivity: Sensitivity = Sensitivity.balanced
    tools: dict[str, ToolPolicy] = Field(default_factory=lambda: {
        "send_phone_popup": ToolPolicy(min_level=RiskLevel.suspicious, confirm=ConfirmMode.auto),
        "play_call_voice_alert": ToolPolicy(min_level=RiskLevel.high_risk, confirm=ConfirmMode.auto),
        "alert_family_whatsapp": ToolPolicy(min_level=RiskLevel.high_risk, confirm=ConfirmMode.auto, min_confidence=0.6),
        "call_family_member": ToolPolicy(min_level=RiskLevel.critical, confirm=ConfirmMode.gate),
    })
    quiet_hours: QuietHours = Field(default_factory=QuietHours)
    rate_limits: dict[str, RateLimitRule] = Field(default_factory=lambda: {
        "send_phone_popup": RateLimitRule(min_seconds_between=45, max_per_call=3),
        "play_call_voice_alert": RateLimitRule(min_seconds_between=60, max_per_call=2),
        "alert_family_whatsapp": RateLimitRule(min_seconds_between=120, max_per_call=2),
        "call_family_member": RateLimitRule(max_per_call=1),
    })


# ─── Session creation ────────────────────────────────────────────────────────

class CreateSessionRequest(BaseModel):
    session_id: Optional[str] = None
    call_context: CallContext
    policy: CustomerPolicy = Field(default_factory=CustomerPolicy)
    execution_mode: ExecutionMode = ExecutionMode.decide_only


class CreateSessionResponse(BaseModel):
    session_id: str
    created_at: str  # ISO-8601 UTC
    execution_mode: str = "decide_only"


# ─── Turn request/response (contract surface) ───────────────────────────────

class ClapMetric(BaseModel):
    """One CLAP audio-classifier score for this chunk's caller audio."""
    name: str          # synthetic_voice | phishing_scam | manipulation_urgency
    pos: float
    neg: float
    gap: float         # neg - pos; higher leans "malicious"
    flagged: bool      # gap over threshold


class ChunkIn(BaseModel):
    speaker: Speaker
    text: str
    ts: Optional[str] = None  # ISO-8601 UTC
    clap: Optional[list[ClapMetric]] = None  # acoustic metrics for this turn (caller only)


class TranscriptEntry(BaseModel):
    """Lightweight speaker+text for transcript_context."""
    speaker: Speaker
    text: str


class ActionOutcome(BaseModel):
    action_id: str
    status: ActionStatus
    outcome_note: Optional[str] = None


class TurnRequest(BaseModel):
    seq: int  # 0-based chunk index
    chunk: ChunkIn
    transcript_context: list[TranscriptEntry] = Field(default_factory=list)
    prior_action_outcomes: list[ActionOutcome] = Field(default_factory=list)


class Signal(BaseModel):
    id: str
    label: str
    category: str
    severity: int = Field(ge=1, le=3)  # 1=minor, 2=serious, 3=critical
    quote: Optional[str] = None
    chunk_seq: int
    is_new: bool = True
    source: str = "text_llm"


class ActionIntent(BaseModel):
    id: str
    tool: ActionTool
    args: dict[str, Any] = Field(default_factory=dict)
    reason: str
    requires_confirmation: bool = False
    status: ActionStatus = ActionStatus.proposed
    result: Optional[dict[str, Any]] = None


class Assessment(BaseModel):
    risk_score: int = Field(ge=0, le=100)
    risk_level: RiskLevel
    scam_type: Optional[str] = None
    confidence: Optional[float] = None
    delta: int = 0
    status: Literal["monitoring", "alerting", "intervening"] = "monitoring"
    rationale: str = ""
    signals: list[Signal] = Field(default_factory=list)
    signals_total: int = 0


class TurnResponse(BaseModel):
    session_id: str
    seq: int
    assessment: Assessment
    actions: list[ActionIntent] = Field(default_factory=list)
    meta: dict = Field(default_factory=dict)


# ─── Confirm / Resume ────────────────────────────────────────────────────────

class ConfirmActionRequest(BaseModel):
    action_id: str
    decision: Literal["approve", "deny"]


class ConfirmActionResponse(BaseModel):
    action_id: str
    status: ActionStatus


# ─── Close session ───────────────────────────────────────────────────────────

class CallSummary(BaseModel):
    session_id: str
    final_risk_score: int
    final_risk_level: RiskLevel
    scam_type: Optional[str] = None
    signals_total: int = 0
    actions_total: int = 0
    duration_chunks: int = 0


# ─── LLM output (Stage 1 — Detect only, no actions) ─────────────────────────

class ImpersonationClaim(BaseModel):
    claimed_type: ClaimedType
    claimed_name: Optional[str] = None


class LLMSignal(BaseModel):
    id: str
    label: str
    category: str
    severity: int = Field(ge=1, le=3)
    quote: str
    is_new: bool = True


class LLMOutput(BaseModel):
    """What the LLM returns — detection only, no action decisions."""
    signals: list[LLMSignal] = Field(default_factory=list)
    proposed_delta: int = Field(ge=0, le=100, default=0)
    scam_type: Optional[str] = None
    confidence: float = Field(ge=0.0, le=1.0, default=0.5)
    reassurance_flag: bool = False
    impersonation_claim: Optional[ImpersonationClaim] = None
    rationale: str = ""

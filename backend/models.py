"""
Data models for the ScamMeIfYouCan backend.

Speaker, RiskLevel, and tool names are aligned with the agent contract (DECISION_LOGIC.md / API_CONTRACT.md).
"""

from __future__ import annotations
from pydantic import BaseModel
from typing import Optional, Literal
from datetime import datetime

# ── Canonical enums (aligned with agent contract) ─────────────────────────────

# "protected" = the elderly person being protected (agent contract term)
# "agent"     = the guardian agent speaking into the call
Speaker = Literal["caller", "protected", "unknown", "system", "agent"]

# Risk levels exactly as the agent uses them (DECISION_LOGIC.md §3.2)
RiskLevel = Literal["safe", "suspicious", "high_risk", "critical"]

# The four tools the agent can use (API_CONTRACT.md §6)
AgentTool = Literal[
    "send_phone_popup",       # popup on elder's phone
    "play_call_voice_alert",  # spoken warning into the live call
    "alert_family_whatsapp",  # WhatsApp to family group
    "call_family_member",     # phone call to a family member
]

# ── CallContext fields (carried from StartCallRequest into the agent) ──────────

class FamilyContactIn(BaseModel):
    id: str
    name: str
    relationship: str
    can_call: bool = True
    in_alert_group: bool = True


# ── Requests (what callers/orchestrators send) ────────────────────────────────

class StartCallRequest(BaseModel):
    # Who is being protected
    elder_name: str
    elder_phone: str

    # Caller identity
    caller_phone: str
    phone_number_class: Literal["trusted", "contact", "unknown", "flagged"] = "unknown"

    # CallContext — the elder's real providers (used by the agent for impersonation checks)
    banks: list[str] = []
    credit_card_issuers: list[str] = []
    insurers: list[str] = []
    telecoms: list[str] = []
    family_contacts: list[FamilyContactIn] = []


class ClapMetric(BaseModel):
    """One CLAP audio-classifier score for a caller turn (from the transcript file)."""
    name: str          # synthetic_voice | phishing_scam | manipulation_urgency
    pos: float
    neg: float
    gap: float         # neg - pos; higher leans "malicious"
    flagged: bool      # [FLAG] (gap over threshold) vs [ ok ]


class MessageRequest(BaseModel):
    speaker: Speaker
    text: str
    clap: Optional[list[ClapMetric]] = None


class RiskUpdateRequest(BaseModel):
    """The external agent decides the risk score and level — we store it."""
    score: float                  # 0–100
    level: RiskLevel
    triggers: list[str] = []     # signal labels for display
    scam_type: Optional[str] = None
    rationale: Optional[str] = None


class InterventionRequest(BaseModel):
    """An action the agent decided to take."""
    tool: AgentTool
    message: str
    target: Optional[str] = None           # e.g. contact name / contact_id
    requires_confirmation: bool = False
    agent_action_id: Optional[str] = None  # links back to agent's act_N id


class ConfirmActionRequest(BaseModel):
    action_id: Optional[str] = None
    decision: Literal["approve", "deny"]


class PlaybackRequest(BaseModel):
    paused: bool


class CallerHistoryEntryRequest(BaseModel):
    elder_name: str
    risk_score: float
    outcome: str
    notes: Optional[str] = None


# ── Stored documents ──────────────────────────────────────────────────────────

class CallMessage(BaseModel):
    id: str
    call_id: str
    speaker: Speaker
    text: str
    timestamp: datetime
    clap: Optional[list[ClapMetric]] = None   # CLAP audio metrics for this turn (caller only)


class RiskSnapshot(BaseModel):
    id: str
    call_id: str
    score: float
    level: RiskLevel
    triggers: list[str] = []
    scam_type: Optional[str] = None
    rationale: Optional[str] = None
    timestamp: datetime
    # Agent reasoning metrics (surfaced in the AI Reasoning tab)
    detector: Optional[Literal["llm", "heuristic"]] = None
    confidence: Optional[float] = None
    latency_ms: Optional[int] = None
    delta: Optional[int] = None
    status: Optional[Literal["monitoring", "alerting", "intervening"]] = None


class Intervention(BaseModel):
    id: str
    call_id: str
    tool: str                              # AgentTool value
    message: str
    target: Optional[str] = None
    timestamp: datetime
    requires_confirmation: bool = False
    status: str = "proposed"              # proposed | pending_confirmation | executed | denied
    agent_action_id: Optional[str] = None


class CallerHistoryEntry(BaseModel):
    id: str
    phone_number: str
    call_date: datetime
    elder_name: str
    risk_score: float
    outcome: str
    notes: Optional[str] = None


class CallSession(BaseModel):
    id: str
    elder_name: str
    elder_phone: str
    caller_phone: str
    phone_number_class: str = "unknown"
    started_at: datetime
    ended_at: Optional[datetime] = None
    active: bool = True
    paused: bool = False
    current_risk_score: float = 0.0
    current_risk_level: RiskLevel = "safe"
    scam_type: Optional[str] = None

"""In-memory session state store with policy-driven state."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Optional

from .schemas import (
    ActionStatus,
    ActionTool,
    CallContext,
    CustomerPolicy,
    ExecutionMode,
    RiskLevel,
    Signal,
)


@dataclass
class ActionRecord:
    id: str
    tool: ActionTool
    args: dict
    reason: str
    requires_confirmation: bool
    status: ActionStatus
    proposed_at: float  # timestamp
    confirmed_at: Optional[float] = None
    outcome_note: Optional[str] = None


@dataclass
class SessionState:
    session_id: str
    created_at: float
    context: CallContext
    policy: CustomerPolicy

    # Accumulating state
    risk_score: int = 0
    risk_level: RiskLevel = RiskLevel.safe
    floor: int = 0
    scam_type: Optional[str] = None
    signals: list[Signal] = field(default_factory=list)
    signals_seen: set[str] = field(default_factory=set)  # signal IDs already counted
    actions: list[ActionRecord] = field(default_factory=list)
    actions_taken: dict[str, list[float]] = field(default_factory=dict)  # tool -> timestamps for dedup
    turns_seen: int = 0
    action_counter: int = 0
    execution_mode: ExecutionMode = ExecutionMode.decide_only
    closed: bool = False

    # Graduated escalation state — see policy_gate._select_next_tier_action
    intervention_tier: int = -1            # highest tier index reached; -1 = none yet
    last_intervention_turn: int = -1       # turns_seen value when the last generic-pass intervention fired
    score_at_last_intervention: int = 0    # risk_score snapshot at that intervention

    def next_action_id(self) -> str:
        self.action_counter += 1
        return f"act_{self.action_counter}"

    def record_action(self, tool: str, timestamp: float) -> None:
        """Track action for rate limiting."""
        if tool not in self.actions_taken:
            self.actions_taken[tool] = []
        self.actions_taken[tool].append(timestamp)


# Global store
_sessions: dict[str, SessionState] = {}


def get_session(session_id: str) -> Optional[SessionState]:
    return _sessions.get(session_id)


def create_session(session_id: str, context: CallContext, policy: CustomerPolicy,
                   execution_mode: ExecutionMode) -> SessionState:
    state = SessionState(
        session_id=session_id,
        created_at=datetime.now(UTC).timestamp(),
        context=context,
        policy=policy,
        execution_mode=execution_mode,
    )
    _sessions[session_id] = state
    return state


def delete_session(session_id: str) -> None:
    _sessions.pop(session_id, None)

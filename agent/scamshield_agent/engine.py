"""LangGraph-based engine implementing the four-stage decision pipeline.

Graph: analyze → route → monitor|decide → route → execute|approval_gate → execute|denied
"""

from __future__ import annotations

import logging
import time
from datetime import UTC, datetime
from typing import Any, Optional

from langgraph.graph import END, StateGraph

from .config import CLAUDE_MODEL
from .llm import call_llm
from .policy_gate import decide_actions
from .prompts import SYSTEM_PROMPT, build_user_prompt
from .schemas import (
    ActionIntent,
    ActionStatus,
    Assessment,
    CustomerPolicy,
    LLMOutput,
    RiskLevel,
    ScamType,
    Signal,
    TurnRequest,
    TurnResponse,
)
from .scoring import ScoreResult, compute_score, risk_level_for_score
from .sessions import ActionRecord, SessionState

logger = logging.getLogger(__name__)


# ─── Graph State (TypedDict for LangGraph) ───────────────────────────────────

from typing import TypedDict


class GraphState(TypedDict, total=False):
    # Input
    session_state: SessionState
    turn_request: TurnRequest

    # After analyze
    llm_output: Optional[LLMOutput]
    score_result: Optional[ScoreResult]
    risk_score: int
    risk_level: str
    confidence: float
    new_signals: list[Signal]
    scam_type: Optional[str]
    detector: str  # "llm" or "heuristic"

    # After decide
    actions: list[ActionIntent]

    # Control
    has_gated_action: bool
    resume_decision: Optional[str]  # "approve" | "deny"

    # Output
    turn_response: Optional[TurnResponse]
    error: Optional[str]
    latency_ms: int


# ─── Node functions ──────────────────────────────────────────────────────────

async def analyze_node(state: GraphState) -> dict[str, Any]:
    """Stage 1 (Detect via LLM) + Stage 2 (Score via code)."""
    session: SessionState = state["session_state"]
    req: TurnRequest = state["turn_request"]
    start = time.time()

    # Apply prior action outcomes
    for outcome in req.prior_action_outcomes:
        record = next((a for a in session.actions if a.id == outcome.action_id), None)
        if record:
            record.status = outcome.status
            if outcome.outcome_note:
                record.outcome_note = outcome.outcome_note

    session.turns_seen += 1
    chunk = req.chunk
    chunk_seq = req.seq

    # Build prompt and call LLM
    user_prompt = build_user_prompt(
        session, chunk.text, chunk.speaker, chunk_seq,
        [{"speaker": c.speaker, "text": c.text} for c in req.transcript_context],
        chunk.clap,
    )

    detector = "llm"
    try:
        llm_out = await call_llm(SYSTEM_PROMPT, user_prompt)
    except Exception as e:
        logger.warning(f"LLM call failed, falling back to heuristic: {e}")
        from .heuristic import heuristic_detect
        llm_out = heuristic_detect(chunk.text, chunk.speaker, session.signals_seen)
        detector = "heuristic"

    # Stage 2 — Deterministic scoring
    score_result = compute_score(
        prior_score=session.risk_score,
        prior_floor=session.floor,
        llm_out=llm_out,
        context=session.context,
        turn_seq=session.turns_seen,
        signals_seen=session.signals_seen,
    )

    latency_ms = int((time.time() - start) * 1000)

    return {
        "llm_output": llm_out,
        "score_result": score_result,
        "risk_score": score_result.risk_score,
        "risk_level": score_result.risk_level.value,
        "confidence": llm_out.confidence,
        "new_signals": score_result.new_signals,
        "scam_type": llm_out.scam_type,
        "detector": detector,
        "error": None,
        "latency_ms": latency_ms,
    }


def monitor_node(state: GraphState) -> dict[str, Any]:
    """Below threshold — end cheaply, no tool reasoning."""
    return {"actions": [], "has_gated_action": False}


def decide_node(state: GraphState) -> dict[str, Any]:
    """Stages 3+4 — Gate & Decide: deterministic action selection."""
    session: SessionState = state["session_state"]
    score_result: ScoreResult = state["score_result"]
    llm_out: LLMOutput = state["llm_output"]

    result = decide_actions(
        risk_level=score_result.risk_level,
        risk_score=score_result.risk_score,
        confidence=llm_out.confidence,
        signals_this_turn=score_result.new_signals,
        impersonation_claim=score_result.impersonation_claim,
        context=session.context,
        policy=session.policy,
        actions_taken=session.actions_taken,
        action_counter=session.action_counter,
        intervention_tier=session.intervention_tier,
        last_intervention_turn=session.last_intervention_turn,
        score_at_last_intervention=session.score_at_last_intervention,
        turns_seen=session.turns_seen,
    )

    session.action_counter = result.action_counter
    session.intervention_tier = result.intervention_tier
    session.last_intervention_turn = result.last_intervention_turn
    session.score_at_last_intervention = result.score_at_last_intervention

    actions = result.actions
    has_gated = any(a.requires_confirmation for a in actions)

    return {"actions": actions, "has_gated_action": has_gated}


def execute_node(state: GraphState) -> dict[str, Any]:
    """Mark actions proposed/simulated and emit."""
    session: SessionState = state["session_state"]
    actions: list[ActionIntent] = state.get("actions", [])
    now = datetime.now(UTC).timestamp()

    for a in actions:
        if session.execution_mode.value == "simulate":
            a.status = ActionStatus.simulated
        # Record for rate limiting (only non-gated)
        if not a.requires_confirmation:
            session.record_action(a.tool.value, now)
        # Store in session
        session.actions.append(ActionRecord(
            id=a.id, tool=a.tool, args=a.args, reason=a.reason,
            requires_confirmation=a.requires_confirmation,
            status=a.status, proposed_at=now,
        ))

    return {}


def approval_gate_node(state: GraphState) -> dict[str, Any]:
    """Interrupt point — gated actions wait for human approval."""
    # In a real LangGraph deployment this would call interrupt()
    # For our sync HTTP model, gated actions are returned as pending_confirmation
    # and the /confirm endpoint handles the resume
    return {}


def denied_node(state: GraphState) -> dict[str, Any]:
    """Mark denied actions."""
    session: SessionState = state["session_state"]
    actions: list[ActionIntent] = state.get("actions", [])
    for a in actions:
        if a.requires_confirmation:
            a.status = ActionStatus.denied
    return {}


# ─── Routing functions ───────────────────────────────────────────────────────

def route_after_analyze(state: GraphState) -> str:
    if state.get("error"):
        return "monitor"
    risk_score = state.get("risk_score", 0)
    # Use the policy's sensitivity to adjust the threshold
    session: SessionState = state["session_state"]
    from .schemas import Sensitivity
    shift = {"cautious": -10, "balanced": 0, "aggressive": 10}.get(session.policy.sensitivity.value, 0)
    threshold = 25 + shift
    return "decide" if risk_score >= threshold else "monitor"


def route_after_decide(state: GraphState) -> str:
    return "approval_gate" if state.get("has_gated_action") else "execute"


def route_after_gate(state: GraphState) -> str:
    """Route from approval_gate.

    In the HTTP flow, gated actions are emitted as pending_confirmation and
    resolved later by /confirm. Only an explicit deny resume goes to denied.
    """
    return "denied" if state.get("resume_decision") == "deny" else "execute"


# ─── Build the graph ─────────────────────────────────────────────────────────

def build_graph() -> StateGraph:
    graph = StateGraph(GraphState)

    graph.add_node("analyze", analyze_node)
    graph.add_node("monitor", monitor_node)
    graph.add_node("decide", decide_node)
    graph.add_node("execute", execute_node)
    graph.add_node("approval_gate", approval_gate_node)
    graph.add_node("denied", denied_node)

    graph.set_entry_point("analyze")
    graph.add_conditional_edges("analyze", route_after_analyze, {"decide": "decide", "monitor": "monitor"})
    graph.add_edge("monitor", END)
    graph.add_conditional_edges("decide", route_after_decide, {"execute": "execute", "approval_gate": "approval_gate"})
    graph.add_edge("execute", END)
    graph.add_conditional_edges("approval_gate", route_after_gate, {"execute": "execute", "denied": "denied"})
    graph.add_edge("denied", END)

    return graph


# Compiled graph (singleton)
_compiled_graph = None


def _get_graph():
    global _compiled_graph
    if _compiled_graph is None:
        _compiled_graph = build_graph().compile()
    return _compiled_graph


# ─── Public API ──────────────────────────────────────────────────────────────

async def run_turn(session: SessionState, req: TurnRequest) -> TurnResponse:
    """Process one transcript turn through the LangGraph pipeline."""
    graph = _get_graph()

    initial_state: GraphState = {
        "session_state": session,
        "turn_request": req,
        "risk_score": session.risk_score,
        "risk_level": session.risk_level.value,
        "confidence": 0.0,
        "new_signals": [],
        "actions": [],
        "has_gated_action": False,
        "resume_decision": None,
        "turn_response": None,
        "error": None,
        "latency_ms": 0,
    }

    result = await graph.ainvoke(initial_state)

    # Update session state from results
    new_signals = result.get("new_signals", [])
    score_result = result.get("score_result")

    if score_result:
        session.risk_score = score_result.risk_score
        session.risk_level = score_result.risk_level
        session.floor = score_result.floor
        for s in new_signals:
            session.signals_seen.add(s.id)
            session.signals.append(s)

    llm_out = result.get("llm_output")
    if llm_out and llm_out.scam_type:
        session.scam_type = llm_out.scam_type

    # Build response
    actions = result.get("actions", [])
    risk_score = result.get("risk_score", session.risk_score)
    risk_level_str = result.get("risk_level", session.risk_level.value)

    # Determine status
    if actions:
        status = "intervening" if any(a.tool.value in ("play_call_voice_alert", "call_family_member") for a in actions) else "alerting"
    elif risk_score >= 25:
        status = "alerting"
    else:
        status = "monitoring"

    return TurnResponse(
        session_id=session.session_id,
        seq=session.turns_seen,
        assessment=Assessment(
            risk_score=risk_score,
            risk_level=RiskLevel(risk_level_str),
            scam_type=session.scam_type.value if isinstance(session.scam_type, ScamType) else session.scam_type,
            confidence=result.get("confidence"),
            delta=score_result.delta if score_result else 0,
            status=status,
            rationale=llm_out.rationale if llm_out else (result.get("error") or ""),
            signals=new_signals,
            signals_total=len(session.signals),
        ),
        actions=actions,
        meta={
            "detector": result.get("detector", "llm"),
            "model": CLAUDE_MODEL if result.get("detector", "llm") == "llm" else None,
            "latency_ms": result.get("latency_ms", 0),
        },
    )

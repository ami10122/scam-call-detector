"""FastAPI service implementing the ScamShield agent contract."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .schemas import (
    ActionStatus,
    CallSummary,
    ConfirmActionRequest,
    ConfirmActionResponse,
    CreateSessionRequest,
    CreateSessionResponse,
    TurnRequest,
    TurnResponse,
)
from .sessions import create_session, get_session

app = FastAPI(title="ScamShield Agent", version="0.2.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(HTTPException)
async def structured_error_handler(request: Request, exc: HTTPException):
    code_map = {
        400: "bad_request",
        404: "session_not_found",
        409: "bad_request",
        500: "internal",
        503: "agent_unavailable",
    }
    # Distinguish action_not_found from session_not_found
    code = code_map.get(exc.status_code, "internal")
    if exc.status_code == 404 and "Action" in str(exc.detail):
        code = "action_not_found"
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": {
                "code": code,
                "message": str(exc.detail),
                "retryable": exc.status_code in (503,),
            }
        },
    )


@app.get("/v1/healthz")
def healthz():
    from .config import ANTHROPIC_API_KEY, CLAUDE_MODEL
    detector = "llm" if ANTHROPIC_API_KEY else "heuristic"
    return {
        "status": "ok",
        "detector": detector,
        "model": CLAUDE_MODEL if detector == "llm" else None,
        "version": "v1",
    }


@app.post("/v1/sessions", response_model=CreateSessionResponse)
def open_session(req: CreateSessionRequest):
    session_id = req.session_id or f"sess_{uuid.uuid4().hex[:12]}"
    if get_session(session_id):
        raise HTTPException(409, "Session already exists")
    create_session(session_id, req.call_context, req.policy, req.execution_mode)
    return CreateSessionResponse(
        session_id=session_id,
        created_at=datetime.now(UTC).isoformat() + "Z",
        execution_mode=req.execution_mode.value,
    )


@app.get("/v1/sessions/{session_id}")
def get_session_state(session_id: str):
    state = get_session(session_id)
    if not state:
        raise HTTPException(404, "Session not found")
    return {
        "session_id": state.session_id,
        "risk_score": state.risk_score,
        "risk_level": state.risk_level.value if hasattr(state.risk_level, 'value') else state.risk_level,
        "scam_type": state.scam_type,
        "signals_total": len(state.signals),
        "actions_total": len(state.actions),
        "turns_seen": state.turns_seen,
        "closed": state.closed,
    }


@app.post("/v1/sessions/{session_id}/turns", response_model=TurnResponse)
async def process_turn(session_id: str, req: TurnRequest):
    state = get_session(session_id)
    if not state:
        raise HTTPException(404, "Session not found")
    if state.closed:
        raise HTTPException(400, "Session is closed")

    from .engine import run_turn

    return await run_turn(state, req)


@app.post(
    "/v1/sessions/{session_id}/confirm",
    response_model=ConfirmActionResponse,
)
def confirm_action(session_id: str, req: ConfirmActionRequest):
    state = get_session(session_id)
    if not state:
        raise HTTPException(404, "Session not found")

    action_id = req.action_id
    record = next((a for a in state.actions if a.id == action_id), None)
    if not record:
        raise HTTPException(404, "Action not found")
    if record.status != ActionStatus.pending_confirmation:
        raise HTTPException(400, f"Action is not pending confirmation (status={record.status.value})")

    now = datetime.now(UTC).timestamp()
    if req.decision == "approve":
        record.status = ActionStatus.executed
        record.confirmed_at = now
        state.record_action(record.tool.value, now)
    else:
        record.status = ActionStatus.denied

    return ConfirmActionResponse(action_id=action_id, status=record.status)


@app.post("/v1/sessions/{session_id}/close", response_model=CallSummary)
def close_session(session_id: str):
    state = get_session(session_id)
    if not state:
        raise HTTPException(404, "Session not found")

    state.closed = True
    return CallSummary(
        session_id=session_id,
        final_risk_score=state.risk_score,
        final_risk_level=state.risk_level,
        scam_type=state.scam_type.value if hasattr(state.scam_type, 'value') else state.scam_type,
        signals_total=len(state.signals),
        actions_total=len(state.actions),
        duration_chunks=state.turns_seen,
    )

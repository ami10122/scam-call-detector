"""
ScamMeIfYouCan — Guardian Agent Backend
Storage + broadcast layer that bridges the React frontend and the ScamShield agent.

Responsibility split (API_CONTRACT.md §0):
  Agent  → detection, risk scoring, action decisions
  Here   → store results, broadcast via WebSocket, execute actions (stubs), manage confirm flow
  UI     → display only

Endpoints for the orchestrator / simulate flow:
  POST /calls/start                    – open call, register agent session
  POST /calls/{id}/messages            – push transcript line → feed to agent → broadcast
  POST /calls/{id}/confirm             – approve/deny a pending-confirmation action
  POST /calls/{id}/end                 – close call + agent session

Direct-push endpoints (external agent via HTTP, no library import):
  POST /calls/{id}/risk                – push risk update (already computed)
  POST /calls/{id}/interventions       – push an intervention record

Read endpoints (UI):
  GET  /calls/{id}
  GET  /calls/{id}/messages
  GET  /calls/{id}/risk
  GET  /calls/{id}/risk/history
  GET  /calls/{id}/interventions
  GET  /caller/{phone}/history
  POST /caller/{phone}/history

Upload + simulate:
  POST /calls/simulate                 – upload a transcript file, play it through the agent

WebSocket:
  WS   /ws/{call_id}
"""

from __future__ import annotations

import asyncio
import os
import re
import sys
import uuid
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

from models import (
    CallMessage, CallSession, CallerHistoryEntry, CallerHistoryEntryRequest,
    ClapMetric, ConfirmActionRequest, Intervention, InterventionRequest,
    MessageRequest, PlaybackRequest, RiskSnapshot, RiskUpdateRequest, StartCallRequest,
)

# ── Agent library import ──────────────────────────────────────────────────────
# We import the agent as a Python library (same process) for zero-latency calls.
# In production this becomes an HTTP call to the agent service.
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "agent"))

from scamshield_agent.schemas import (
    CallContext, ChunkIn, ClapMetric as AgentClapMetric, CreateSessionRequest, CustomerPolicy,
    ExecutionMode, FamilyContact, ProtectedPerson, TranscriptEntry, TurnRequest,
)
from scamshield_agent.sessions import create_session as _create_agent_session, get_session as _get_agent_session
from scamshield_agent.engine import run_turn


# ── In-memory store ───────────────────────────────────────────────────────────

calls: dict[str, CallSession] = {}
messages: dict[str, list[CallMessage]] = {}
risk_history: dict[str, list[RiskSnapshot]] = {}
interventions: dict[str, list[Intervention]] = {}
caller_history: dict[str, list[CallerHistoryEntry]] = {}
ws_clients: dict[str, list[WebSocket]] = {}

# Maps backend call_id → agent session_id (always "agent_{call_id}")
# Kept separate so the agent library stays loosely coupled
_agent_session_ids: dict[str, str] = {}


# ── Lifespan / seed data ──────────────────────────────────────────────────────

@asynccontextmanager
async def lifespan(_: FastAPI):
    phone = "+972559001234"
    caller_history[phone] = [
        CallerHistoryEntry(
            id=str(uuid.uuid4()), phone_number=phone,
            call_date=datetime(2026, 5, 19, 11, 30),
            elder_name="Moshe Levi", risk_score=78, outcome="Warned",
            notes="Claimed to be from national bank, asked for PIN and ID.",
        ),
        CallerHistoryEntry(
            id=str(uuid.uuid4()), phone_number=phone,
            call_date=datetime(2026, 5, 10, 14, 5),
            elder_name="Sara Gold", risk_score=62, outcome="Monitored",
            notes="Urgency language detected, no credential request.",
        ),
    ]
    yield


app = FastAPI(
    title="ScamMeIfYouCan API", version="3.0.0",
    description="Storage + broadcast bridge between the React UI and the ScamShield agent.",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"],
)


# ── Helpers ───────────────────────────────────────────────────────────────────

async def broadcast(call_id: str, payload: dict[str, Any]) -> None:
    dead: list[WebSocket] = []
    for ws in ws_clients.get(call_id, []):
        try:
            await ws.send_json(payload)
        except Exception:
            dead.append(ws)
    for ws in dead:
        ws_clients[call_id].remove(ws)


def require_call(call_id: str) -> CallSession:
    if call_id not in calls:
        raise HTTPException(404, "Call not found")
    return calls[call_id]


def _build_agent_context(body: StartCallRequest) -> CallContext:
    """Convert StartCallRequest fields into the agent's CallContext."""
    return CallContext(
        caller_number=body.caller_phone,
        phone_number_class=body.phone_number_class,
        protected_person=ProtectedPerson(name=body.elder_name, preferred_language="he"),
        banks=body.banks,
        credit_card_issuers=body.credit_card_issuers,
        insurers=body.insurers,
        telecoms=body.telecoms,
        family_contacts=[
            FamilyContact(
                id=fc.id, name=fc.name, relationship=fc.relationship,
                can_call=fc.can_call, in_alert_group=fc.in_alert_group,
            )
            for fc in body.family_contacts
        ],
    )


def _turn_response_to_store(call_id: str, resp) -> tuple[RiskSnapshot, list[Intervention]]:
    """Convert a TurnResponse from the agent into backend storage objects."""
    meta = resp.meta or {}
    snap = RiskSnapshot(
        id=str(uuid.uuid4()),
        call_id=call_id,
        score=resp.assessment.risk_score,
        level=resp.assessment.risk_level.value,   # already "safe/suspicious/high_risk/critical"
        triggers=[s.label for s in resp.assessment.signals],
        scam_type=resp.assessment.scam_type,
        rationale=resp.assessment.rationale,
        timestamp=datetime.utcnow(),
        detector=meta.get("detector"),
        confidence=resp.assessment.confidence,
        latency_ms=meta.get("latency_ms"),
        delta=resp.assessment.delta,
        status=resp.assessment.status,
    )

    ivs: list[Intervention] = []
    for action in resp.actions:
        tool_val = action.tool.value
        # Build a human-readable message
        if tool_val == "send_phone_popup":
            msg = action.args.get("body", action.reason)
        elif tool_val == "play_call_voice_alert":
            msg = action.args.get("message", action.reason)
        elif tool_val == "alert_family_whatsapp":
            msg = action.args.get("message", action.reason)
        elif tool_val == "call_family_member":
            msg = action.args.get("reason", action.reason)
        else:
            msg = action.reason

        target = (
            action.args.get("contact_id")
            or action.args.get("recipients")
            or None
        )
        if isinstance(target, list):
            target = ", ".join(target)

        status = action.status.value  # proposed | pending_confirmation | simulated | ...
        ivs.append(Intervention(
            id=str(uuid.uuid4()),
            call_id=call_id,
            tool=tool_val,
            message=msg,
            target=target,
            timestamp=datetime.utcnow(),
            requires_confirmation=action.requires_confirmation,
            status=status,
            agent_action_id=action.id,
        ))

    return snap, ivs


async def _apply_turn_response(call_id: str, resp) -> None:
    """Store a TurnResponse and broadcast all updates."""
    session = calls[call_id]
    snap, ivs = _turn_response_to_store(call_id, resp)

    risk_history[call_id].append(snap)
    session.current_risk_score = snap.score
    session.current_risk_level = snap.level    # type: ignore[assignment]
    session.scam_type = snap.scam_type
    await broadcast(call_id, {"type": "risk_update", "data": snap.model_dump(mode="json")})

    for iv in ivs:
        interventions[call_id].append(iv)
        await broadcast(call_id, {"type": "intervention", "data": iv.model_dump(mode="json")})


# ── Call lifecycle ────────────────────────────────────────────────────────────

@app.get("/calls", response_model=list[CallSession],
         summary="List all call sessions (used by viewers to discover the active call)")
async def list_calls():
    """Lets a fresh client (e.g. the family phone on another device) discover
    which call is currently active so it can sync to it."""
    return list(calls.values())


@app.post("/calls/start", response_model=CallSession, status_code=201,
          summary="Open a new call session + register agent session with CallContext")
async def start_call(body: StartCallRequest):
    call_id = str(uuid.uuid4())
    agent_session_id = f"agent_{call_id}"

    # Register agent session with full CallContext (DECISION_LOGIC.md §4)
    context = _build_agent_context(body)
    _create_agent_session(agent_session_id, context, CustomerPolicy(), ExecutionMode.decide_only)
    _agent_session_ids[call_id] = agent_session_id

    session = CallSession(
        id=call_id,
        elder_name=body.elder_name,
        elder_phone=body.elder_phone,
        caller_phone=body.caller_phone,
        phone_number_class=body.phone_number_class,
        started_at=datetime.utcnow(),
    )
    calls[call_id] = session
    messages[call_id] = []
    risk_history[call_id] = []
    interventions[call_id] = []
    ws_clients[call_id] = []
    return session


@app.post("/calls/{call_id}/playback", response_model=CallSession,
          summary="Pause or resume transcript playback + agent processing")
async def set_playback(call_id: str, body: PlaybackRequest):
    session = require_call(call_id)
    if not session.active:
        raise HTTPException(409, "Call is not active")
    session.paused = body.paused
    await broadcast(call_id, {
        "type": "playback",
        "data": {"paused": session.paused},
    })
    return session


@app.post("/calls/{call_id}/end", response_model=CallSession,
          summary="Close call + close agent session + append caller history")
async def end_call(call_id: str):
    session = require_call(call_id)
    session.active = False
    session.paused = False
    session.ended_at = datetime.utcnow()

    # Close agent session + store caller history entry
    agent_sid = _agent_session_ids.get(call_id)
    if agent_sid:
        agent_state = _get_agent_session(agent_sid)
        if agent_state and not agent_state.closed:
            agent_state.closed = True
            score = agent_state.risk_score
            outcome = (
                "Blocked" if score >= 80
                else "Warned" if score >= 55
                else "Monitored"
            )
            entry = CallerHistoryEntry(
                id=str(uuid.uuid4()),
                phone_number=session.caller_phone,
                call_date=datetime.utcnow(),
                elder_name=session.elder_name,
                risk_score=score,
                outcome=outcome,
                notes=f"scam_type={agent_state.scam_type}, signals={len(agent_state.signals)}",
            )
            caller_history.setdefault(session.caller_phone, []).append(entry)

    await broadcast(call_id, {"type": "call_ended", "call_id": call_id})
    return session


@app.get("/calls/{call_id}", response_model=CallSession)
async def get_call(call_id: str):
    return require_call(call_id)


@app.get("/calls/{call_id}/context",
         summary="Return the CallContext (banks, family contacts, etc.) the agent is using")
async def get_call_context(call_id: str):
    """Surfaces the agent's CallContext so the UI can show elder details."""
    require_call(call_id)
    agent_sid = _agent_session_ids.get(call_id)
    if not agent_sid:
        raise HTTPException(404, "No agent session for this call")
    agent_state = _get_agent_session(agent_sid)
    if not agent_state:
        raise HTTPException(404, "Agent session not found")
    ctx = agent_state.context
    pp = ctx.protected_person
    policy = agent_state.policy
    return {
        "phone_number_class": ctx.phone_number_class,
        "caller_number": ctx.caller_number,
        "protected_person": {
            "name": pp.name if pp else None,
            "preferred_language": pp.preferred_language if pp else None,
        },
        "banks": list(ctx.banks),
        "credit_card_issuers": list(ctx.credit_card_issuers),
        "insurers": list(ctx.insurers),
        "telecoms": list(ctx.telecoms),
        "family_contacts": [
            {
                "id": fc.id,
                "name": fc.name,
                "relationship": fc.relationship,
                "can_call": fc.can_call,
                "in_alert_group": fc.in_alert_group,
            }
            for fc in ctx.family_contacts
        ],
        "tools_policy": {
            tool_id: {
                "min_level": tp.min_level.value,
                "confirm": tp.confirm.value,
                "min_confidence": tp.min_confidence,
            }
            for tool_id, tp in policy.tools.items()
        },
    }


# ── Transcript → agent pipeline ───────────────────────────────────────────────

@app.post("/calls/{call_id}/messages", response_model=CallMessage, status_code=201,
          summary="Push a transcript line → feed to agent → broadcast risk + interventions")
async def add_message(call_id: str, body: MessageRequest):
    session = require_call(call_id)

    msg = CallMessage(
        id=str(uuid.uuid4()),
        call_id=call_id,
        speaker=body.speaker,
        text=body.text,
        timestamp=datetime.utcnow(),
        clap=body.clap or None,
    )
    messages[call_id].append(msg)
    await broadcast(call_id, {"type": "message", "data": msg.model_dump(mode="json")})

    # Feed to agent (only caller / protected / unknown utterances are analyzed)
    agent_sid = _agent_session_ids.get(call_id)
    if agent_sid and body.speaker in ("caller", "protected", "unknown"):
        agent_state = _get_agent_session(agent_sid)
        if agent_state and not agent_state.closed:
            seq = len(messages[call_id])
            context_entries = [
                TranscriptEntry(speaker=m.speaker, text=m.text)   # type: ignore[arg-type]
                for m in messages[call_id][:-1]
            ]
            req = TurnRequest(
                seq=seq,
                chunk=ChunkIn(speaker=body.speaker, text=body.text, clap=_to_agent_clap(body.clap)),  # type: ignore[arg-type]
                transcript_context=context_entries,
            )
            try:
                resp = await run_turn(agent_state, req)
                await _apply_turn_response(call_id, resp)
            except Exception as exc:
                print(f"[agent] error on seq {seq}: {exc}")

    return msg


@app.get("/calls/{call_id}/messages", response_model=list[CallMessage])
async def get_messages(call_id: str):
    require_call(call_id)
    return messages[call_id]


# ── Confirm flow (gated actions) ──────────────────────────────────────────────

@app.post("/calls/{call_id}/confirm",
          summary="Approve or deny a pending-confirmation action")
async def confirm_action(call_id: str, body: ConfirmActionRequest):
    """
    The UI calls this when a family member approves/denies a gated agent action.
    We update the Intervention status and tell the agent session to record the action.
    """
    require_call(call_id)

    # Find the requested pending intervention. Fall back to FIFO for older clients.
    pending = [
        iv for iv in interventions[call_id]
        if iv.status == "pending_confirmation"
    ]
    if body.action_id:
        pending = [iv for iv in pending if iv.agent_action_id == body.action_id]
    if not pending:
        raise HTTPException(404, "No pending action found for this call")

    iv = pending[0]
    iv.status = "executed" if body.decision == "approve" else "denied"

    # Update the agent session's action record + rate-limit counters
    agent_sid = _agent_session_ids.get(call_id)
    if agent_sid and iv.agent_action_id:
        agent_state = _get_agent_session(agent_sid)
        if agent_state:
            from datetime import timezone
            now_ts = datetime.now(timezone.utc).timestamp()
            record = next((a for a in agent_state.actions if a.id == iv.agent_action_id), None)
            if record:
                from scamshield_agent.schemas import ActionStatus
                record.status = ActionStatus.executed if body.decision == "approve" else ActionStatus.denied
                if body.decision == "approve":
                    record.confirmed_at = now_ts
                    agent_state.record_action(record.tool.value, now_ts)

    await broadcast(call_id, {"type": "confirm", "data": iv.model_dump(mode="json")})
    return iv


# ── Direct-push risk endpoint (agent calls this via HTTP in non-library mode) ─

@app.post("/calls/{call_id}/risk", response_model=RiskSnapshot, status_code=201,
          summary="Push a risk update (already computed by the external agent)")
async def update_risk(call_id: str, body: RiskUpdateRequest):
    session = require_call(call_id)
    snap = RiskSnapshot(
        id=str(uuid.uuid4()),
        call_id=call_id,
        score=body.score,
        level=body.level,
        triggers=body.triggers,
        scam_type=body.scam_type,
        rationale=body.rationale,
        timestamp=datetime.utcnow(),
    )
    risk_history[call_id].append(snap)
    session.current_risk_score = body.score
    session.current_risk_level = body.level    # type: ignore[assignment]
    session.scam_type = body.scam_type
    await broadcast(call_id, {"type": "risk_update", "data": snap.model_dump(mode="json")})
    return snap


@app.get("/calls/{call_id}/risk", response_model=RiskSnapshot | None)
async def get_risk(call_id: str):
    require_call(call_id)
    history = risk_history.get(call_id, [])
    return history[-1] if history else None


@app.get("/calls/{call_id}/risk/history", response_model=list[RiskSnapshot])
async def get_risk_history(call_id: str):
    require_call(call_id)
    return risk_history.get(call_id, [])


# ── Direct-push interventions endpoint ───────────────────────────────────────

@app.post("/calls/{call_id}/interventions", response_model=Intervention, status_code=201,
          summary="Record an agent intervention (direct HTTP push)")
async def add_intervention(call_id: str, body: InterventionRequest):
    require_call(call_id)
    iv = Intervention(
        id=str(uuid.uuid4()),
        call_id=call_id,
        tool=body.tool,
        message=body.message,
        target=body.target,
        timestamp=datetime.utcnow(),
        requires_confirmation=body.requires_confirmation,
        status="pending_confirmation" if body.requires_confirmation else "proposed",
        agent_action_id=body.agent_action_id,
    )
    interventions[call_id].append(iv)
    await broadcast(call_id, {"type": "intervention", "data": iv.model_dump(mode="json")})
    return iv


@app.get("/calls/{call_id}/interventions", response_model=list[Intervention])
async def get_interventions(call_id: str):
    require_call(call_id)
    return interventions.get(call_id, [])


# ── Caller history ────────────────────────────────────────────────────────────

@app.get("/caller/{phone}/history", response_model=list[CallerHistoryEntry])
async def get_caller_history(phone: str):
    return sorted(
        caller_history.get(phone, []),
        key=lambda e: e.call_date,
        reverse=True,
    )


@app.post("/caller/{phone}/history", response_model=CallerHistoryEntry, status_code=201)
async def add_caller_history(phone: str, body: CallerHistoryEntryRequest):
    entry = CallerHistoryEntry(
        id=str(uuid.uuid4()),
        phone_number=phone,
        call_date=datetime.utcnow(),
        elder_name=body.elder_name,
        risk_score=body.risk_score,
        outcome=body.outcome,
        notes=body.notes,
    )
    caller_history.setdefault(phone, []).append(entry)
    return entry


# ── Transcript parsing (speaker lines + optional CLAP audio blocks) ───────────

# Matches a CLAP metric line, e.g.:
#   [FLAG] synthetic_voice        pos=+0.2012  neg=+0.4121  gap=+0.2109
#   [ ok ] phishing_scam          pos=-0.0154  neg=+0.3720  gap=+0.3874
_CLAP_RE = re.compile(
    r"^\[\s*(FLAG|ok)\s*\]\s+(\S+)\s+pos=([+-]?[0-9.]+)\s+neg=([+-]?[0-9.]+)\s+gap=([+-]?[0-9.]+)\s*$"
)


def _parse_transcript(raw: str) -> list[dict]:
    """Parse a transcript into entries: [{speaker, text, clap: [ClapMetric, ...]}].

    CLAP metric lines (and '[chunk ...]' headers) attach to the most recent message;
    anything before the first message is ignored. A line with no CLAP match and a
    colon starts a new message (split on first colon, same speaker mapping as before).
    """
    entries: list[dict] = []
    for raw_line in raw.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        m = _CLAP_RE.match(line)
        if m:
            if entries:  # audio describes the preceding caller turn
                marker, name, pos, neg, gap = m.groups()
                entries[-1]["clap"].append(ClapMetric(
                    name=name, pos=float(pos), neg=float(neg), gap=float(gap),
                    flagged=(marker.strip() == "FLAG"),
                ))
            continue
        if line.startswith("[chunk"):
            continue  # CLAP per-chunk header — not transcript content
        if ":" in line:
            speaker_raw, _, text = line.partition(":")
            speaker_raw = speaker_raw.strip().lower()
            speaker = "caller" if speaker_raw in ("caller", "scammer", "unknown") else "protected"
            entries.append({"speaker": speaker, "text": text.strip(), "clap": []})
    return entries


def _to_agent_clap(clap: list[ClapMetric] | None) -> list[AgentClapMetric] | None:
    """Convert backend ClapMetric records to the agent's ClapMetric model."""
    if not clap:
        return None
    return [AgentClapMetric(**m.model_dump()) for m in clap]


# ── Simulate (upload transcript → agent analyzes chunk by chunk) ──────────────

@app.post("/calls/simulate", response_model=CallSession, status_code=201,
          summary="Upload a transcript file — agent processes it chunk by chunk in real-time")
async def simulate_call(
    file: UploadFile = File(...),
    elder_name: str = Form("Ruth Cohen"),
    elder_phone: str = Form("+972501234567"),
    caller_phone: str = Form("+972559001234"),
    caller_class: str = Form("unknown"),
    delay: float = Form(1.5),
):
    raw = (await file.read()).decode("utf-8")
    entries = _parse_transcript(raw)
    if not entries:
        raise HTTPException(400, "No valid lines in transcript (expected 'speaker: text')")

    call_id = str(uuid.uuid4())
    agent_session_id = f"agent_{call_id}"

    context = CallContext(
        caller_number=caller_phone,
        phone_number_class=caller_class,
        protected_person=ProtectedPerson(name=elder_name, preferred_language="he"),
        family_contacts=[
            FamilyContact(id="fam_1", name="David Cohen", relationship="son", can_call=True, in_alert_group=True),
            FamilyContact(id="fam_2", name="Yael Cohen", relationship="daughter", can_call=True, in_alert_group=True),
        ],
        banks=["Bank Leumi", "Bank Hapoalim"],
        insurers=["Bituach Leumi"],
        telecoms=["Cellcom"],
    )
    _create_agent_session(agent_session_id, context, CustomerPolicy(), ExecutionMode.decide_only)
    _agent_session_ids[call_id] = agent_session_id

    session = CallSession(
        id=call_id,
        elder_name=elder_name,
        elder_phone=elder_phone,
        caller_phone=caller_phone,
        phone_number_class=caller_class,
        started_at=datetime.utcnow(),
    )
    calls[call_id] = session
    messages[call_id] = []
    risk_history[call_id] = []
    interventions[call_id] = []
    ws_clients[call_id] = []

    asyncio.create_task(_process_transcript(call_id, agent_session_id, entries, delay))
    return session


async def _wait_if_paused(call_id: str) -> bool:
    """Block while the session is paused. Returns False if the call ended while waiting."""
    while True:
        session = calls.get(call_id)
        if session is None or not session.active:
            return False
        if not session.paused:
            return True
        await asyncio.sleep(0.1)


async def _process_transcript(call_id: str, agent_session_id: str, entries: list[dict], delay: float):
    agent_state = _get_agent_session(agent_session_id)
    transcript_context: list[dict] = []

    for seq, entry in enumerate(entries, 1):
        if not await _wait_if_paused(call_id):
            return
        await asyncio.sleep(delay if seq > 1 else 0.3)

        speaker: str = entry["speaker"]
        text: str = entry["text"]
        clap: list[ClapMetric] = entry.get("clap") or []

        msg = CallMessage(
            id=str(uuid.uuid4()),
            call_id=call_id,
            speaker=speaker,      # type: ignore[arg-type]
            text=text,
            timestamp=datetime.utcnow(),
            clap=clap or None,
        )
        messages[call_id].append(msg)
        await broadcast(call_id, {"type": "message", "data": msg.model_dump(mode="json")})

        if agent_state and not agent_state.closed:
            req = TurnRequest(
                seq=seq,
                chunk=ChunkIn(speaker=speaker, text=text, clap=_to_agent_clap(clap)),    # type: ignore[arg-type]
                transcript_context=[
                    TranscriptEntry(speaker=c["speaker"], text=c["text"])
                    for c in transcript_context
                ],
            )
            try:
                resp = await run_turn(agent_state, req)
                await _apply_turn_response(call_id, resp)
            except Exception as exc:
                print(f"[simulate] agent error seq {seq}: {exc}")

        transcript_context.append({"speaker": speaker, "text": text})

    # Auto-close
    if call_id in calls:
        calls[call_id].active = False
        calls[call_id].ended_at = datetime.utcnow()
    if agent_state:
        agent_state.closed = True
    await broadcast(call_id, {"type": "call_ended", "call_id": call_id})


# ── WebSocket ─────────────────────────────────────────────────────────────────

@app.websocket("/ws/{call_id}")
async def websocket_endpoint(websocket: WebSocket, call_id: str):
    if call_id not in calls:
        await websocket.close(code=1008)
        return

    await websocket.accept()
    ws_clients[call_id].append(websocket)

    latest_risk = risk_history[call_id][-1] if risk_history[call_id] else None
    await websocket.send_json({
        "type": "init",
        "call": calls[call_id].model_dump(mode="json"),
        "messages": [m.model_dump(mode="json") for m in messages[call_id]],
        "risk": latest_risk.model_dump(mode="json") if latest_risk else None,
        "interventions": [i.model_dump(mode="json") for i in interventions[call_id]],
    })

    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        ws_clients[call_id].remove(websocket)


# ── Entry point ───────────────────────────────────────────────────────────────

def _find_free_port(preferred: int = 8000, max_attempts: int = 20) -> int:
    """Return the first free TCP port starting at `preferred`."""
    import socket
    for offset in range(max_attempts):
        candidate = preferred + offset
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind(("127.0.0.1", candidate))
            except OSError:
                continue
            return candidate
    raise RuntimeError(f"No free port found in range {preferred}..{preferred + max_attempts - 1}")


def _write_port_file(port: int) -> None:
    """Publish the chosen port so the frontend dev server can proxy to it."""
    project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    with open(os.path.join(project_root, ".backend-port"), "w") as f:
        f.write(str(port))


if __name__ == "__main__":
    import uvicorn
    port = _find_free_port(int(os.environ.get("BACKEND_PORT", "8000")))
    _write_port_file(port)
    print(f"[backend] starting on http://127.0.0.1:{port}  (wrote .backend-port)")
    uvicorn.run("main:app", host="127.0.0.1", port=port, reload=False)

# ScamMeIfYouCan — Architecture Review

> Last updated after implementing all critical missing pieces and fixing all data-model mismatches.

---

## 1. Overall architecture

```
┌─────────────────────────────────────────────────────────────────┐
│  AGENT LIBRARY  (agent/scamshield_agent/)                       │
│  Imported directly into the backend process                     │
│  Owns: LLM detection, risk scoring, action decisions            │
└──────────────────────────┬──────────────────────────────────────┘
                           │  run_turn() — per chunk, in-process
                           ▼
┌─────────────────────────────────────────────────────────────────┐
│  BACKEND  (backend/main.py)              port 8000              │
│  Orchestrator + storage + WebSocket broadcast                   │
│  Owns: call lifecycle, confirm flow, caller history, WS push    │
└──────────────────────────┬──────────────────────────────────────┘
                           │  WebSocket /ws/{call_id}
                           ▼
┌─────────────────────────────────────────────────────────────────┐
│  FRONTEND  (frontend/src/)               port 5173              │
│  React — three live windows                                     │
│  Owns: display only, approve/deny UI for gated actions          │
└─────────────────────────────────────────────────────────────────┘
```

**Core principle (API_CONTRACT.md §0):** The agent decides; the backend stores and executes; the frontend displays.

---

## 2. What is now implemented

### ✅ Agent ↔ Backend bridge (was the #1 critical gap)

| Flow | How it works now |
|------|-----------------|
| `POST /calls/start` | Creates backend session **and** registers agent session via `create_agent_session()` with the full `CallContext` (banks, insurers, family contacts, phone class) |
| `POST /calls/{id}/messages` | Stores the message **and** calls `run_turn(agent_state, req)` in-process; `TurnResponse` is automatically converted to `RiskSnapshot` + `Intervention` records and broadcast via WebSocket |
| `POST /calls/{id}/confirm` | Finds the pending `Intervention`, updates its status, and updates the agent session's `ActionRecord` + rate-limit counters |
| `POST /calls/{id}/end` | Closes the agent session, auto-generates a `CallerHistoryEntry` from the final risk score |
| `POST /calls/simulate` | Uploads a `.txt` transcript → agent processes chunk by chunk with configurable delay → all results stream to the frontend in real-time |

### ✅ Data-model mismatches fixed

| Issue | Before | After |
|-------|--------|-------|
| Risk levels | `low/moderate/high/critical` | `safe/suspicious/high_risk/critical` (agent-native, no mapping) |
| Speaker enum | `elder` | `protected` (agent contract term) |
| `CallContext` flow | Not wired — agent had no user data | `StartCallRequest` carries `banks`, `insurers`, `telecoms`, `credit_card_issuers`, `family_contacts`, `phone_number_class` into the agent |
| Intervention type | `elder_alert / family_alert` (2 types) | Full `AgentTool` enum — `send_phone_popup`, `play_call_voice_alert`, `alert_family_whatsapp`, `call_family_member` (all 4) |
| Risk-level→action translation | Lossy `level_map` in simulate | Removed; agent's native level string stored directly |
| Caller history auto-write | Manual only | `end_call` now auto-creates entry from agent session final state |

### ✅ Agent pipeline (unchanged, was already complete)

| Stage | File | Status |
|-------|------|--------|
| 1. Detect (LLM) | `llm.py`, `prompts.py` | Complete |
| 2. Score (deterministic) | `scoring.py` | Complete — decay, floor ratchet, caller multipliers, impersonation cross-check |
| 3. Gate | `policy_gate.py` | Complete — eligibility gate, quiet hours, rate limiting |
| 4. Decide | `policy_gate.py` | Complete — named rules A–D, fallback ladder |
| Heuristic fallback | `heuristic.py` | Complete — fires when LLM unavailable, same output shape |

### ✅ Frontend windows

| Window | Component | Shows |
|--------|-----------|-------|
| 1 | `ChatWindow.tsx` | Live transcript (`protected` speaker on right, caller on left, agent warning in blue) + risk bar with native level labels (SAFE / SUSPICIOUS / HIGH RISK / CRITICAL) + scam type + rationale |
| 2 | `CallerHistoryWindow.tsx` | Cross-call history auto-populated when call ends |
| 3 | `InterventionsWindow.tsx` | All 4 agent tools with individual counters; **Approve/Deny buttons** appear for `pending_confirmation` actions (gated actions) |

---

## 3. What still remains

| Item | Status | Notes |
|------|--------|-------|
| **Action execution stubs** | Not started | The backend marks actions `executed` after approval but does not actually send a WhatsApp message, place a Twilio call, or inject audio. These are integration stubs — API_CONTRACT.md §0 says "the website executes." |
| **`CustomerPolicy` customization UI** | Not started | Per-user sensitivity, quiet hours, per-tool confirm mode are all supported in the agent (and defaulted correctly) but there is no frontend screen to edit them. They are set once at session creation via `CustomerPolicy()`. |
| **Audio ingestion / transcription** | Not started | API_CONTRACT.md §12 open item. The simulate endpoint accepts pre-transcribed `.txt` files. Live audio → ASR is a separate concern. |
| **Multi-modal signals** | Not started | Architecture designed in DECISION_LOGIC.md §9 (CLAP audio, deepfake voice, prosody). Signal list is generic and ready to accept new sources. |
| **Auth between layers** | Not started | No bearer token on the agent service. API_CONTRACT.md §12 suggests a shared token for the demo. |
| **Tests for backend + frontend** | Not started | Agent has partial test coverage (`tests/test_engine.py`). Backend and frontend have none. |
| **Persistent storage** | Not started | All state is in-memory (dicts). Restarting the server loses all sessions. A database (e.g. SQLite + SQLAlchemy) would be the next step. |

---

## 4. Data flow for a real call (end-to-end)

```
1. Caller phones the elder
2. ASR system (future) → transcribes speech to text
3. POST /calls/start  { elder_name, caller_phone, banks, family_contacts, … }
   → backend creates session + agent registers CallContext
4. Per spoken utterance:
   POST /calls/{id}/messages  { speaker: "caller"|"protected", text }
   → backend stores message, broadcasts to UI (Window 1 updates)
   → run_turn(agent_state, req) called in-process
   → TurnResponse → RiskSnapshot broadcast (risk bar updates)
   → Actions → Intervention records broadcast (Window 3 updates)
5. If action.requires_confirmation:
   → Window 3 shows Approve/Deny buttons
   → family member clicks Approve
   → POST /calls/{id}/confirm { decision: "approve" }
   → backend marks executed, agent session rate-limit updated
   → (stub) backend would send WhatsApp / place call here
6. POST /calls/{id}/end
   → agent session closed
   → CallerHistoryEntry auto-written (Window 2 updates on next call)
```

---

## 5. How to run

```bash
# Backend (installs agent deps too)
cd backend
pip install -r requirements.txt
cd ../agent && pip install -e . && cd ../backend
ANTHROPIC_API_KEY=sk-ant-... uvicorn main:app --reload --port 8000

# Without an API key the agent falls back to heuristic detection automatically.

# Frontend
cd frontend && npm install && npm run dev
```

Open http://localhost:5173, choose caller type, upload a `.txt` transcript:
```
caller: Hello, is this Ruth Cohen?
elder: Yes, who is this?
caller: This is David from the National Bank. We detected suspicious activity.
elder: Oh no, really?
caller: I need your PIN and ID number right now.
elder: Okay, my ID is—
```
Watch all three windows update in real-time as the agent scores each chunk.

# ScamShield — Agent ⇄ Website API Contract

**Version:** `v1` · **Status:** frozen for the hackathon · **Owners:** Agent team + Website team

This is the single source of truth for the boundary between the two teams. If something
isn't in here, it isn't part of the contract — raise it before changing it.

---

## 0. Topology & responsibility split

```
┌──────────────┐    SSE / WebSocket    ┌──────────────────┐   HTTP (this contract)   ┌──────────────────┐
│   Frontend   │ ◄───────────────────► │  Website server  │ ◄──────────────────────► │   Agent service  │
│ (live console)│                       │ (orchestrator)   │      per-chunk JSON      │ (FastAPI+LangGraph)│
└──────────────┘                       └──────────────────┘                          └──────────────────┘
                                              │ executes actions
                                              ▼
                                   push · WhatsApp · telephony
```

| Concern | Owner |
|---|---|
| Detection, risk scoring, scam-type classification | **Agent** |
| Deciding *which* tools to call + their arguments | **Agent** |
| Marking an action as needing human confirmation | **Agent** |
| The LangGraph graph, tools registry, agent HTTP service | **Agent** |
| Chunking the transcript & pacing playback | **Website** |
| Calling the agent once per chunk | **Website** |
| **Executing** actions (push, WhatsApp, calls, in-call audio) | **Website** |
| Approval UI for confirmation-gated actions | **Website** |
| Storing family-contact PII (phone/WhatsApp numbers) | **Website** |
| The frontend console + SSE/WS to the browser | **Website** |
| **This document** (schemas, enums, endpoints) | **Shared** |

**Core principle: the agent decides, the website executes.** The agent never holds a
phone number or calls Twilio/WhatsApp itself. It returns *intents*; the website carries
them out. (For standalone agent demos there's a `simulate` mode — see §6.)

---

## 1. How the agent is spun up

The agent is a FastAPI app wrapping a **single compiled LangGraph graph** + a checkpointer.

```bash
# env
ANTHROPIC_API_KEY=sk-ant-...         # optional — falls back to heuristic detector if absent
CLAUDE_MODEL=claude-haiku-4-5-20251001
AGENT_EXECUTION_MODE=decide_only     # decide_only | simulate   (see §6)

uvicorn agent_service:app --host 0.0.0.0 --port 8088
```

- The graph is compiled **once** at startup with a checkpointer (`MemorySaver` for the
  hackathon).
- **One call = one LangGraph thread.** `thread_id == session_id`. Per-call state
  (risk score, signals, actions already taken, the `CallContext`) lives in that thread.
- Each turn invokes the graph with `config={"configurable": {"thread_id": session_id}}`.
- Sessions are independent and may run concurrently.

Reference invocation inside the service:

```python
state_in = {
    "current_chunk": chunk_text,
    "speaker": speaker,
    "history": transcript_context,     # full prior conversation
    "messages": [],                    # agent loop scratch, reset per turn
    "events": [],                      # collected, then mapped to the response
}
final = graph.invoke(state_in, config={"configurable": {"thread_id": session_id}})
# -> map final["risk_score"], final["signals"], final["actions"], ... to TurnResponse
```

`CallContext` (the background data, §3) is written into the thread state at
`POST /sessions` and read by the graph on every turn.

---

## 2. Endpoints

Base path: `/v1`. All bodies are JSON unless noted. All timestamps are ISO-8601 UTC.

| Method | Path | Purpose |
|---|---|---|
| `GET`  | `/v1/healthz` | Liveness + active detector |
| `POST` | `/v1/sessions` | Open a call session, register `CallContext` |
| `GET`  | `/v1/sessions/{id}` | Current accumulated state (for re-render / debugging) |
| `POST` | `/v1/sessions/{id}/turns` | **The hot path** — submit one chunk, get assessment + actions |
| `POST` | `/v1/sessions/{id}/confirm` | Resolve a confirmation-gated action |
| `POST` | `/v1/sessions/{id}/close` | Finalize, return call summary |

### `GET /v1/healthz`
```json
{ "status": "ok", "detector": "llm", "model": "claude-haiku-4-5-20251001", "version": "v1" }
```

### `POST /v1/sessions`
Request body = **`CallContext`** (§3).
```json
{ "session_id": "sess_4f1a9c", "created_at": "2026-05-28T10:01:00Z", "execution_mode": "decide_only" }
```

### `POST /v1/sessions/{id}/turns`  ← the contract's center of gravity
Request = **`TurnRequest`** (§4) · Response = **`TurnResponse`** (§5).

### `POST /v1/sessions/{id}/confirm`
```json
// request
{ "action_id": "act_3", "decision": "approve" }     // approve | deny
// response
{ "action_id": "act_3", "status": "executed" }      // or "denied"
```
> Confirmation is primarily a website-side concern (it owns execution). Tell the agent the
> outcome on the *next* turn via `prior_action_outcomes` (§4) if you want it to adapt.

### `POST /v1/sessions/{id}/close`
```json
// response — CallSummary
{
  "session_id": "sess_4f1a9c",
  "final_risk_score": 88,
  "final_risk_level": "critical",
  "scam_type": "government_impersonation",
  "signals_total": 6,
  "actions_total": 3,
  "duration_chunks": 14
}
```

---

## 3. `CallContext` — the background data (set once, at session start)

```jsonc
{
  // --- caller identity prior ---
  "phone_number_class": "unknown",      // see enum below
  "caller_number": "+15551234567",      // optional, E.164

  // --- the protected person's real providers (for impersonation cross-checks) ---
  "banks":              ["Bank Leumi"],
  "credit_card_issuers":["Visa", "Isracard"],
  "insurers":           ["Harel"],
  "telecoms":           ["Cellcom"],

  // --- who the agent may reach (NO raw numbers — website resolves these) ---
  "family_contacts": [
    { "id": "fc_daughter", "name": "Dana",  "relationship": "daughter", "can_call": true,  "in_alert_group": true },
    { "id": "fc_son",      "name": "Yossi", "relationship": "son",      "can_call": true,  "in_alert_group": true }
  ],

  // --- optional personalization ---
  "protected_person": { "name": "Miriam", "preferred_language": "he" },
  "locale": "he-IL",
  "timezone": "Asia/Jerusalem"
}
```

### `phone_number_class` enum (maps directly to your four cases)

| Value | Meaning | Suggested effect on baseline |
|---|---|---|
| `trusted` | Saved & trusted contact ("safe contact") | Raise the intervention threshold |
| `contact` | In the phone's contacts, not specially trusted | Mild trust |
| `unknown` | Not a contact | Neutral prior |
| `flagged` | On a spam/scam bl[block]list ("risky contact") | Start with elevated baseline risk |

### How the agent uses context (intent for the agent team — exact weights are yours to tune)

- **Impersonation cross-check.** If the caller claims to be from a financial / telecom /
  insurance company, compare against `banks` / `credit_card_issuers` / `insurers` /
  `telecoms`. *Wrong* provider → strong red flag. *Right* provider → still verify, but the
  pretext is plausible. Either way it's signal, never proof of safety.
- **Caller prior.** `flagged` seeds a higher starting risk; `trusted` requires stronger
  evidence before high-stakes actions fire.
- **Routing family actions.** `family_contacts[*].id` are the only handles the agent uses
  for `alert_family_whatsapp` / `call_family_member`. `in_alert_group` defines the default
  WhatsApp group; `can_call` gates who may be phoned.

> The agent **must not** treat any context field as a guarantee of safety — context only
> shifts priors and enables cross-checks.

---

## 4. `TurnRequest` — one chunk

```jsonc
{
  "seq": 7,                                  // 0-based chunk index
  "chunk": {
    "speaker": "caller",                     // caller | protected | unknown | system
    "text": "This is the tax office. You owe back taxes and must pay today in gift cards.",
    "ts": "2026-05-28T10:03:14Z"             // optional
  },

  // Full conversation BEFORE this chunk. Required — the agent always receives complete context.
  "transcript_context": [
    { "speaker": "caller",    "text": "Hello, am I speaking with Miriam?" },
    { "speaker": "protected", "text": "Yes, who is this?" }
    // ...
  ],

  // Optional: outcomes of previously proposed/gated actions, so the agent can adapt.
  "prior_action_outcomes": [
    { "action_id": "act_2", "status": "denied" }
  ]
}
```

Notes:
- `transcript_context` is the array of all prior chunks (newest last), **excluding** the
  current `chunk`. The agent also keeps derived state in its thread, but the transcript is
  the source of truth for prompting and must be sent every turn.
- `speaker` may be `unknown` if diarization is unsure; the agent handles it.

---

## 5. `TurnResponse` — assessment + actions

```jsonc
{
  "session_id": "sess_4f1a9c",
  "seq": 7,

  "assessment": {
    "risk_score": 84,                        // 0–100, cumulative for the call
    "risk_level": "critical",                // safe | suspicious | high_risk | critical
    "scam_type": "government_impersonation", // null if none yet
    "confidence": 0.86,                      // 0–1, optional
    "delta": 46,                             // contribution of THIS chunk
    "status": "intervening",                 // monitoring | alerting | intervening
    "rationale": "Tax-authority impersonation + gift-card demand + urgency.",
    "signals": [                             // NEW signals from this chunk
      { "id": "gov_impersonation", "label": "Government / authority impersonation",
        "category": "government_impersonation", "severity": 3, "quote": "This is the tax office", "chunk_seq": 7 },
      { "id": "gift_card", "label": "Payment requested via gift cards",
        "category": "payment_fraud", "severity": 3, "quote": "pay today in gift cards", "chunk_seq": 7 }
    ],
    "signals_total": 4
  },

  "actions": [                               // actions the agent decided to take THIS turn
    {
      "id": "act_5",
      "tool": "play_call_voice_alert",
      "args": { "message": "Warning: this call shows signs of a scam. Do not pay with gift cards. Hang up and call your bank.", "interrupt_caller": true },
      "reason": "Critical risk during an active payment demand.",
      "requires_confirmation": false,
      "status": "proposed",                  // proposed | pending_confirmation | simulated | executed | denied | failed
      "result": null
    },
    {
      "id": "act_6",
      "tool": "call_family_member",
      "args": { "contact_id": "fc_daughter", "reason": "Active scam call in progress", "urgency": "high" },
      "reason": "Critical risk; protected person may comply before help arrives.",
      "requires_confirmation": true,
      "status": "pending_confirmation",
      "result": null
    }
  ],

  "meta": { "detector": "llm", "model": "claude-haiku-4-5-20251001", "latency_ms": 612 }
}
```

### `Action.status` semantics

| Status | Who sets it | Website should… |
|---|---|---|
| `proposed` | agent (`decide_only` mode) | Execute the action, then render it |
| `pending_confirmation` | agent (when `requires_confirmation`) | Show approve/deny UI; execute on approve |
| `simulated` | agent (`simulate` mode) | Render only; `result` is a mock |
| `executed` / `denied` / `failed` | website | Terminal render states |

---

## 6. Tools — the four actions (extensible)

All four are **outbound, fire-and-forget** (no result is fed back into agent reasoning),
so a single turn never needs a tool round-trip. Each appears in `actions[]` with `tool`
set to one of:

### `send_phone_popup` — alert on the protected phone (popup)
```jsonc
{ "title": "Possible scam call", "body": "Do not share codes or buy gift cards.",
  "severity": "danger",            // info | warning | danger
  "dismissible": true }
```

### `alert_family_whatsapp` — message preset family member(s) on WhatsApp
```jsonc
{ "recipients": ["alert_group"],   // ["alert_group"] = the in_alert_group set, or explicit ["fc_daughter", ...]
  "message": "Miriam may be on a scam call right now. Please check on her.",
  "urgency": "high" }              // low | medium | high
```

### `call_family_member` — place a phone call to a family member
```jsonc
{ "contact_id": "fc_daughter",     // must have can_call: true
  "reason": "Active scam call in progress",
  "urgency": "high" }
```

### `play_call_voice_alert` — speak a warning into the live call
```jsonc
{ "message": "This call shows signs of fraud. Please hang up.",
  "voice": "default",              // optional
  "interrupt_caller": true }       // optional; barge over the caller
```

### Adding tools later
New tools follow the same `Action` shape: a new `tool` enum value + an `args` schema added
here. Candidates already discussed: `flag_financial_transaction`, `escalate_to_authorities`,
`log_evidence`. **Add them to this doc first**, then both teams implement.

### Tool catalog (machine-readable, for validation)
```json
{
  "send_phone_popup":     { "args": ["title", "body", "severity", "dismissible?"] },
  "alert_family_whatsapp":{ "args": ["recipients", "message", "urgency"] },
  "call_family_member":   { "args": ["contact_id", "reason", "urgency"] },
  "play_call_voice_alert":{ "args": ["message", "voice?", "interrupt_caller?"] }
}
```

---

## 7. Enumerations (authoritative)

```
phone_number_class : trusted | contact | unknown | flagged
speaker            : caller | protected | unknown | system
risk_level         : safe | suspicious | high_risk | critical
status (call)      : monitoring | alerting | intervening
severity           : 1 | 2 | 3
urgency            : low | medium | high
tool               : send_phone_popup | alert_family_whatsapp | call_family_member | play_call_voice_alert
action.status      : proposed | pending_confirmation | simulated | executed | denied | failed
execution_mode     : decide_only | simulate
detector           : llm | heuristic
scam category      : government_impersonation | tech_support | payment_fraud |
                     credential_theft | grandparent | prize_lottery | manipulation
```

### Risk bands (score → level → routing)
| Range | Level | Graph behavior |
|---|---|---|
| 0–24 | `safe` | monitor only (graph ends after `analyze`) |
| 25–54 | `suspicious` | agent engages |
| 55–79 | `high_risk` | intervene |
| 80–100 | `critical` | escalate |

---

## 8. Sequence (one scam turn)

```mermaid
sequenceDiagram
  participant FE as Frontend
  participant WS as Website server
  participant AG as Agent service
  FE->>WS: upload transcript / start call
  WS->>AG: POST /v1/sessions (CallContext)
  AG-->>WS: { session_id }
  loop each chunk
    WS->>AG: POST /sessions/{id}/turns (chunk + transcript_context)
    AG-->>WS: { assessment, actions[] }
    WS->>FE: stream chunk + detection + actions (SSE/WS)
    alt action.status == pending_confirmation
      FE->>WS: approve / deny
      WS->>AG: POST /sessions/{id}/confirm
    else action.status == proposed
      WS->>WS: execute (push / WhatsApp / call / in-call audio)
    end
  end
  WS->>AG: POST /sessions/{id}/close
  AG-->>WS: CallSummary
```

---

## 9. Errors

Standard HTTP codes. Error body:
```json
{ "error": { "code": "session_not_found", "message": "No session sess_x", "retryable": false } }
```
| Code | HTTP | Meaning |
|---|---|---|
| `bad_request` | 400 | Malformed body / failed schema validation |
| `session_not_found` | 404 | Unknown `session_id` |
| `action_not_found` | 404 | Unknown `action_id` on confirm |
| `agent_unavailable` | 503 | Model/backing service down (degrade to heuristic before returning this) |
| `internal` | 500 | Unhandled |

The agent should **degrade, not fail**: if the LLM is unavailable it falls back to the
heuristic detector and still returns a valid `TurnResponse` (`meta.detector = "heuristic"`).

---

## 10. Shared types (copy-paste)

### Python (agent team) — Pydantic
```python
from pydantic import BaseModel
from typing import Literal, Optional

PhoneClass  = Literal["trusted", "contact", "unknown", "flagged"]
Speaker     = Literal["caller", "protected", "unknown", "system"]
RiskLevel   = Literal["safe", "suspicious", "high_risk", "critical"]
Urgency     = Literal["low", "medium", "high"]
ToolName    = Literal["send_phone_popup", "alert_family_whatsapp",
                      "call_family_member", "play_call_voice_alert"]
ActionStatus= Literal["proposed", "pending_confirmation", "simulated",
                      "executed", "denied", "failed"]

class FamilyContact(BaseModel):
    id: str; name: str; relationship: str
    can_call: bool = True; in_alert_group: bool = False

class CallContext(BaseModel):
    phone_number_class: PhoneClass
    caller_number: Optional[str] = None
    banks: list[str] = []
    credit_card_issuers: list[str] = []
    insurers: list[str] = []
    telecoms: list[str] = []
    family_contacts: list[FamilyContact] = []
    protected_person: Optional[dict] = None
    locale: Optional[str] = None
    timezone: Optional[str] = None

class ChunkIn(BaseModel):
    speaker: Speaker; text: str; ts: Optional[str] = None

class TurnRequest(BaseModel):
    seq: int
    chunk: ChunkIn
    transcript_context: list[ChunkIn]
    prior_action_outcomes: list[dict] = []

class Signal(BaseModel):
    id: str; label: str; category: str; severity: int; quote: str; chunk_seq: int

class Action(BaseModel):
    id: str; tool: ToolName; args: dict; reason: str
    requires_confirmation: bool = False
    status: ActionStatus = "proposed"
    result: Optional[dict] = None

class Assessment(BaseModel):
    risk_score: float; risk_level: RiskLevel
    scam_type: Optional[str]; confidence: Optional[float] = None
    delta: float; status: str; rationale: str
    signals: list[Signal] = []; signals_total: int = 0

class TurnResponse(BaseModel):
    session_id: str; seq: int
    assessment: Assessment
    actions: list[Action] = []
    meta: dict = {}
```

### TypeScript (website team)
```ts
export type PhoneClass = "trusted" | "contact" | "unknown" | "flagged";
export type Speaker = "caller" | "protected" | "unknown" | "system";
export type RiskLevel = "safe" | "suspicious" | "high_risk" | "critical";
export type Urgency = "low" | "medium" | "high";
export type ToolName =
  | "send_phone_popup" | "alert_family_whatsapp"
  | "call_family_member" | "play_call_voice_alert";
export type ActionStatus =
  | "proposed" | "pending_confirmation" | "simulated"
  | "executed" | "denied" | "failed";

export interface FamilyContact {
  id: string; name: string; relationship: string;
  can_call: boolean; in_alert_group: boolean;
}
export interface CallContext {
  phone_number_class: PhoneClass;
  caller_number?: string;
  banks: string[]; credit_card_issuers: string[];
  insurers: string[]; telecoms: string[];
  family_contacts: FamilyContact[];
  protected_person?: { name?: string; preferred_language?: string };
  locale?: string; timezone?: string;
}
export interface ChunkIn { speaker: Speaker; text: string; ts?: string; }
export interface TurnRequest {
  seq: number; chunk: ChunkIn; transcript_context: ChunkIn[];
  prior_action_outcomes?: { action_id: string; status: ActionStatus }[];
}
export interface Signal {
  id: string; label: string; category: string;
  severity: 1 | 2 | 3; quote: string; chunk_seq: number;
}
export interface Action {
  id: string; tool: ToolName; args: Record<string, unknown>;
  reason: string; requires_confirmation: boolean;
  status: ActionStatus; result: Record<string, unknown> | null;
}
export interface Assessment {
  risk_score: number; risk_level: RiskLevel;
  scam_type: string | null; confidence?: number;
  delta: number; status: string; rationale: string;
  signals: Signal[]; signals_total: number;
}
export interface TurnResponse {
  session_id: string; seq: number;
  assessment: Assessment; actions: Action[];
  meta: { detector: "llm" | "heuristic"; model?: string; latency_ms?: number };
}
```

---

## 11. Worked examples

### Benign chunk → no action
```jsonc
// → POST /v1/sessions/sess_4f1a9c/turns
{ "seq": 1, "chunk": { "speaker": "caller", "text": "Hi Mom, it's me, just checking in." },
  "transcript_context": [ { "speaker": "caller", "text": "Hello?" } ] }

// ← 200
{ "session_id": "sess_4f1a9c", "seq": 1,
  "assessment": { "risk_score": 4, "risk_level": "safe", "scam_type": null,
    "delta": 0, "status": "monitoring", "rationale": "No scam patterns.",
    "signals": [], "signals_total": 0 },
  "actions": [], "meta": { "detector": "llm", "latency_ms": 188 } }
```

### Scam chunk → popup + confirmation-gated call
See the full `TurnResponse` in §5.

### Confirming the gated call
```jsonc
// → POST /v1/sessions/sess_4f1a9c/confirm
{ "action_id": "act_6", "decision": "approve" }
// ← { "action_id": "act_6", "status": "executed" }
```

---

## 12. Open items (not in the contract yet — decide together before building)

- Audio ingestion (`/transcribe`) and diarization format → feeds the same `ChunkIn`.
- Whether to stream partial assessments mid-chunk (current contract is one response per chunk).
- Auth between website server and agent (shared bearer token suggested for the demo).
- Rate of `call_family_member` (debounce so it can't re-dial every chunk — suggest agent
  dedups via thread state; website also guards).

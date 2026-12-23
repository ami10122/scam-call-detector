# ScamShield — Decision Logic & LangGraph Flow

**Version:** `v1` (design proposal) · **Companion to:** `API_CONTRACT.md` · **Audience:** Agent team (LangGraph), LLM prompt authors, Website team (policy authoring)

This document defines *how the agent decides*: how a transcript chunk becomes a **risk score**, how that score plus **CallContext** plus a per-customer **policy** become **tool actions**, and how all of this maps onto a **LangGraph** graph. It is written to be (a) consistent, (b) directly implementable as a LangGraph graph, and (c) legible to a language model that must follow it turn after turn.

Design contract in one sentence: **the LLM proposes evidence and a score; deterministic policy gates decide what fires.** The LLM is never the final authority on whether a phone rings.

---


## 0. Design principles

1. **Separation of judgement and action.** The model judges *the conversation* (is this a scam, how bad, what kind). Deterministic code decides *the response* (which tool, confirmation or not, who to call). This keeps behavior reproducible and auditable — the same transcript + same context + same policy always yields the same actions.
2. **Context shifts priors, never proves safety.** Every field in `CallContext` (trusted caller, known bank, etc.) can only move a starting point or *enable a cross-check*. Nothing in context is allowed to suppress a strong live signal. (Mirrors `API_CONTRACT.md` §3.)
3. **Cumulative with bounded decay.** Risk accumulates across the call but can ease back down when the conversation is genuinely reassuring — subject to a one-way floor so a scammer cannot talk the score back down after committing.
4. **Cheap when safe, engaged when not.** Below the monitoring threshold the graph ends after `analyze` (one LLM call, no tool reasoning). It only "wakes up" the tool-calling agent when warranted.
5. **Personalization is data, not code.** The customer's choices live in a `CustomerPolicy` object read on every turn. Changing sensitivity never requires touching the graph.
6. **Extensible signal sources.** Today the only evidence producer is the text LLM. The scoring core consumes a generic list of *signals*, so future producers (CLAP audio-scam classifier, synthetic-voice / deepfake detector, ASR prosody) drop in without changing the decision logic — see §9.

---

## 1. The four-stage decision pipeline (per chunk)

Every chunk runs through the same four conceptual stages. In LangGraph these become nodes (§6); here they are described as pure logic.

```
            CallContext + CustomerPolicy (thread state, set once)
                              │
   chunk ──► (1) DETECT ──► (2) SCORE ──► (3) GATE ──► (4) DECIDE ──► actions
            evidence        number       band         which tools
            (LLM)           (code)       (code)        (code + policy)
```

| Stage | Owner | Input | Output |
|---|---|---|---|
| **1. Detect** | LLM | chunk + transcript + context summary | `signals[]`, `proposed_delta`, `scam_type`, `confidence`, `reassurance_flag` |
| **2. Score** | code | prior score + LLM delta + decay rules | `risk_score`, `risk_level`, `floor` |
| **3. Gate** | code | risk band + scam_type + context + policy | eligible tools, confirmation flags |
| **4. Decide** | code | eligible tools + dedup/debounce state | final `actions[]` |

The LLM's job ends at stage 1. It emits *what it sees*, not *what to do*.

---

## 2. Stage 1 — Detect (the LLM's contract)

### 2.1 What the LLM receives

A single structured prompt containing:

- **Context summary** — a compact rendering of `CallContext`: caller class, the protected person's *real* providers (banks/cards/insurers/telecoms), and the names/relationships of family contacts (never raw numbers).
- **Running state summary** — current `risk_score`, `risk_level`, the set of signal IDs already raised this call, and the active `scam_type` (if any). This prevents the model re-counting the same evidence every turn.
- **transcript_context** — full prior conversation (per `API_CONTRACT.md` §4).
- **current chunk** — speaker + text.

### 2.2 What the LLM must return (strict JSON)

```jsonc
{
  "signals": [
    { "id": "gift_card", "label": "Payment requested via gift cards",
      "category": "payment_fraud", "severity": 3,
      "quote": "pay today in gift cards", "chunk_seq": 7,
      "is_new": true }            // false if this restates evidence already counted
  ],
  "proposed_delta": 38,           // 0–100; this chunk's marginal contribution to risk
  "scam_type": "government_impersonation",   // or null
  "confidence": 0.86,             // 0–1
  "reassurance_flag": false,      // true only if the chunk genuinely lowers concern
  "impersonation_claim": {        // present only if caller claims an institution/person identity
    "claimed_type": "bank",       // bank | credit_card | insurer | telecom | family | government | other
    "claimed_name": "Bank Hapoalim"
  },
  "rationale": "Authority impersonation + gift-card demand + same-day urgency."
}
```

Rules the prompt enforces:

- **Score the chunk, not the call.** `proposed_delta` is *marginal*. Restating prior evidence ⇒ `is_new:false` and a small or zero delta. This is what makes scoring stable instead of compounding the same fact.
- **Severity is fixed-scale** (1 minor / 2 serious / 3 critical), matching `Signal.severity` in the contract.
- **Quote must be verbatim** from the chunk — it is shown to humans and used for audit.
- **`reassurance_flag` is conservative.** It is `true` only for honest de-escalation (e.g. protected person says "I already hung up and called my bank directly"). It is **never** `true` because the *caller* said "this is legitimate, don't worry" — that pattern is itself a signal.
- **`impersonation_claim`** is emitted whenever the caller asserts an identity. The code (not the LLM) does the cross-check in §4.2.

> If the LLM is unavailable, a heuristic detector emits the same shape with keyword-derived signals and a coarse delta (`meta.detector = "heuristic"`, per `API_CONTRACT.md` §9). The rest of the pipeline is unchanged.

---

## 3. Stage 2 — Score (deterministic core)

This is the only place the number changes. It is pure code so it is perfectly reproducible.

### 3.1 The update rule

State carried in the thread: `risk_score` (0–100) and `floor` (0–100, one-way ratchet).

```
On each turn:
  base      = decay(prior_score, chunk)          # may lower the score
  raw       = base + adjusted_delta              # LLM delta after context modifiers (§4.1)
  new_score = clamp(raw, floor, 100)             # can never fall below the floor
  floor     = update_floor(floor, new_score, signals)
```

**Decay** (the "can ease down if reassured" behavior):

```
decay(prior, chunk):
  if reassurance_flag:            return prior - REASSURE_STEP   # e.g. 12
  if chunk is benign (delta==0):  return prior - IDLE_DECAY      # e.g. 3
  else:                           return prior                   # active concern: no decay
```

**Floor** (the one-way ratchet that stops a scammer talking the score down):

```
update_floor(floor, score, signals):
  if any signal.severity == 3:    floor = max(floor, FLOOR_AFTER_CRITICAL)   # e.g. 55
  elif score >= HIGH_RISK_MIN:    floor = max(floor, FLOOR_AFTER_HIGH)       # e.g. 40
  return floor
```

So once a *critical* signal (gift-card demand, OTP request, remote-access, etc.) appears, the call can never drift back to "safe" no matter how soothing the caller becomes. Decay can relieve mild suspicion; it cannot undo proven danger.

### 3.2 Bands

Identical to `API_CONTRACT.md` §7 — the score maps to a level, the level drives graph routing:

| Range | `risk_level` | Graph behavior |
|---|---|---|
| 0–24 | `safe` | monitor only (graph ends after analyze) |
| 25–54 | `suspicious` | agent engages |
| 55–79 | `high_risk` | intervene |
| 80–100 | `critical` | escalate |

`delta` reported back to the website = `new_score - prior_score` (can be negative on decay).

---

## 4. Context & policy modifiers (the personalization layer)

Two inputs bend the raw LLM delta and the gating thresholds: **CallContext** (facts about this protected person) and **CustomerPolicy** (how this customer wants the system to behave). Both live in thread state, set at `POST /sessions`.

### 4.1 CallContext modifiers — applied to the delta

`adjusted_delta = proposed_delta × caller_multiplier` (then re-clamped). Multipliers are tunable; defaults:

| `phone_number_class` | Multiplier | Intent |
|---|---|---|
| `flagged` | ×1.4 + start `floor` at 25 | known-risky caller starts elevated |
| `unknown` | ×1.1 | neutral-to-cautious |
| `contact` | ×0.9 | mild trust |
| `trusted` | ×0.7 | requires stronger evidence before escalation |

Trust dampens *accumulation*; it never gates out the protective tools entirely. A trusted number running a clear gift-card script will still cross thresholds — it just takes more evidence.

### 4.2 The impersonation cross-check (deterministic, high value)

When the LLM returns `impersonation_claim`, code compares the claim to the *real* providers in `CallContext`:

| Claim type | Compared against | Result |
|---|---|---|
| `bank` / `credit_card` / `insurer` / `telecom` | the matching `CallContext` list | **Name mismatch** → add `+IMPERSONATION_MISMATCH` (e.g. +20) and raise a `provider_mismatch` signal. **Name match** → pretext is plausible; no bonus, but the caller-verification rule may still fire. |
| `family` | `family_contacts[*]` | triggers the **family-verification fast-path** (§5, Rule A) |
| `government` | n/a | always a strong signal in this domain; `+GOV_CLAIM` |

A mismatch is the single most decisive deterministic signal we have: a caller claiming to be "Bank Hapoalim" when the person banks only with "Bank Leumi" is almost definitionally fraudulent, and code — not the model — should be confident about it.

### 4.3 CustomerPolicy — how this customer wants alerts to fire

The personalization object. **v1 ships the per-tool surface; the structure is a forward-compatible policy object** so it can grow toward a full rules DSL without a rewrite (see §10). Read on every turn; never requires graph changes.

```jsonc
{
  "policy_version": "1",

  // Global sensitivity dial — scales every gating threshold at once.
  // cautious = fire earlier; aggressive = require more evidence.
  "sensitivity": "balanced",        // cautious | balanced | aggressive

  // Per-tool control. For each tool the customer sets:
  //   min_level         — lowest risk band at which the tool may fire
  //   confirm           — "auto" (fire immediately) | "gate" (hold for human) | "off"
  //   min_confidence    — optional floor on LLM confidence
  "tools": {
    "send_phone_popup":      { "min_level": "suspicious", "confirm": "auto" },
    "play_call_voice_alert": { "min_level": "high_risk",  "confirm": "auto"  },
    "alert_family_whatsapp": { "min_level": "high_risk",  "confirm": "auto", "min_confidence": 0.6 },
    "call_family_member":    { "min_level": "critical",   "confirm": "gate" }
  },

  // Quiet hours: outside this window, downgrade live/loud actions to silent ones.
  "quiet_hours": { "enabled": true, "from": "22:00", "to": "07:00", "tz": "Asia/Jerusalem",
                   "suppress": ["call_family_member"], "downgrade_to": "alert_family_whatsapp" },

  // Hard caps so a long call can't spam a family member.
  "rate_limits": { "call_family_member": { "max_per_call": 1 },
                   "alert_family_whatsapp": { "min_seconds_between": 120 } }
}
```

`sensitivity` is sugar over the band thresholds:

| Sensitivity | Effect |
|---|---|
| `cautious` | shift every band boundary **down** ~10 pts (fire sooner) |
| `balanced` | bands as published in §3.2 |
| `aggressive` | shift every band boundary **up** ~10 pts (more evidence first) |

A customer who only ever wants a silent popup sets every other tool to `"confirm":"off"`. A customer who wants family looped in early sets `alert_family_whatsapp.min_level` to `suspicious`. This is the "customer decides when and how the alert fires" requirement, expressed as data.

---

## 5. Stage 3+4 — Gate & Decide (which tools fire)

For each turn, after the score is fixed, code walks the tool catalog and emits `actions[]`. A tool is included only if **all** of these pass:

```
eligible(tool):
  risk_level >= policy.tools[tool].min_level         # band gate (sensitivity-adjusted)
  AND policy.tools[tool].confirm != "off"            # customer hasn't disabled it
  AND confidence >= policy.tools[tool].min_confidence (if set)
  AND not rate_limited(tool)                          # dedup / debounce via thread state
  AND scenario_rule_allows(tool)                      # §5 named rules
```

`requires_confirmation` on the emitted `Action` = `policy.tools[tool].confirm == "gate"`. In LangGraph, any gated action routes the run through `approval_gate` and `interrupt()` (§6). Quiet-hours and rate-limit logic can rewrite or drop a tool *before* it is emitted.

### Named scenario rules

These encode the specific behaviors you asked for. They are deterministic overrides layered on top of the generic band→tool mapping.

**Rule A — Family-impersonation verification (immediate, even at mid risk).**
*Trigger:* `impersonation_claim.claimed_type == "family"` AND a matching `family_contact` exists with `can_call:true`.
*Action:* emit `call_family_member` to the *claimed* relative **immediately**, with `reason: "Verify identity — caller claims to be {name}"`, regardless of band — the point is to confirm whether the real relative is actually on the phone. Default `confirm` here is `auto` (verification is low-harm and time-sensitive), but a customer can override to `gate`.
*Why it's special:* this is verification, not escalation. We don't wait for `critical`; an unverified "it's me, grandma, I need money" warrants an instant check with the real person.

**Rule B — Imminent-danger family escalation (high bar).**
*Trigger:* `risk_level == critical` AND an active extraction is in progress (a severity-3 `payment_fraud` / `credential_theft` signal *this turn*).
*Action:* emit `call_family_member` to the alert group's primary `can_call` contact. This is the generic "only call the family when danger is immediate" path — distinct from Rule A's verification call.

**Rule C — Live voice alert during active extraction.**
*Trigger:* `risk_level >= high_risk` AND a severity-3 signal this turn.
*Action:* emit `play_call_voice_alert` with `interrupt_caller:true` — speak into the call while the pressure is live, not after.

**Rule D — Provider mismatch → popup with specifics.**
*Trigger:* `provider_mismatch` signal raised (§4.2).
*Action:* emit `send_phone_popup` naming the discrepancy ("This caller says they're from X, but your bank is Y"). Concrete, checkable warnings beat generic ones.

Rules fire in order A→D; each still passes through the eligibility gate (so a customer who set `call_family_member:"off"` is respected even by Rule B — in which case the system falls back to the next-strongest enabled tool, e.g. `alert_family_whatsapp`).

---

## 6. The LangGraph graph

The four stages compile to this graph. It matches the state machine sketched in `architecture.html` and the routing in `API_CONTRACT.md` §7–8.

```
                ┌─────────┐
   START ─────► │ analyze │   (Detect + Score: one LLM call, then deterministic scoring)
                └────┬────┘
                     │ route_after_analyze
        score < 25   │   score ≥ 25
        ┌────────────┴────────────┐
        ▼                         ▼
   ┌─────────┐              ┌──────────┐
   │ monitor │              │  decide  │  (Gate + Decide: pure code, builds actions[])
   │  (END)  │              └────┬─────┘
   └─────────┘                   │ any gated action?
                       no │            │ yes
                          ▼            ▼
                    ┌──────────┐  ┌───────────────┐
                    │ execute  │  │ approval_gate │  interrupt() — await human
                    │  (emit)  │  └──────┬────────┘
                    └────┬─────┘    approve │ deny
                         │          ┌───────┴────────┐
                         │          ▼                ▼
                         │     ┌──────────┐    ┌──────────┐
                         │     │ execute  │    │  denied  │
                         │     │ (gated)  │    │  (emit)  │
                         │     └────┬─────┘    └────┬─────┘
                         └──────────┴───────────────┴──► END (turn)
```

### Nodes

| Node | Type | Does |
|---|---|---|
| `analyze` | LLM + code | Build the prompt (§2.1), call the model, parse JSON, run Stage-2 scoring (§3) and the context modifiers (§4.1–4.2). Writes `risk_score`, `risk_level`, `signals`, `floor` to state. |
| `monitor` | terminal | Below threshold: end the turn cheaply. No tool reasoning. |
| `decide` | code | Stages 3+4 (§5): walk tools through the eligibility gate, apply named rules, dedup/debounce, build `actions[]`. No LLM call. |
| `approval_gate` | interrupt | If any action is `requires_confirmation`, `interrupt()` and surface it to the website (`interrupt` SSE event / `pending_confirmation` status). Resumed by `POST /resume` (`/confirm`). |
| `execute` | code | Mark actions `proposed` (or `simulated` in `simulate` mode) and emit them. The **website executes**; the agent never dials. |
| `denied` | code | Mark the held action `denied`, record the outcome in thread state so the next turn can adapt. |

### Conditional edges

```python
def route_after_analyze(state) -> str:
    return "decide" if state["risk_score"] >= band_min("suspicious", state["policy"]) else "monitor"

def route_after_decide(state) -> str:
    return "approval_gate" if any(a.requires_confirmation for a in state["actions"]) else "execute"

def route_after_gate(state) -> str:
    return "execute" if state["resume_decision"] == "approve" else "denied"
```

### Why this shape

- **One graph invocation per chunk** over accumulating thread state (`thread_id == session_id`), exactly as the contract specifies. Per-call state (score, floor, signals seen, actions taken, dedup counters, `CallContext`, `CustomerPolicy`) persists in the checkpointer.
- **The monitor short-circuit** keeps the common (benign) case to a single LLM call.
- **`interrupt()` is the only human-in-the-loop point**, and it sits *after* the deterministic decision — so the human approves a concrete, fully-formed action, never a vague model impulse.

### State additions (extends `ScamShieldState`)

```python
class ScamShieldState(TypedDict):
    # ── per-run (reset each turn) ──
    current_chunk: str
    speaker: str
    messages: list           # agent scratch
    events: list             # emitted, mapped to TurnResponse
    actions: list            # built in `decide`
    resume_decision: str     # set by /resume on approval_gate

    # ── accumulating (persist across the call) ──
    risk_score: float
    floor: float
    risk_level: str
    scam_type: Optional[str]
    signals_seen: set[str]   # ids already counted → enforce is_new
    actions_taken: dict      # tool → counters/timestamps for dedup/debounce

    # ── set once at POST /sessions ──
    call_context: dict       # CallContext
    policy: dict             # CustomerPolicy
```

---

## 7. Worked traces

### Trace 1 — Government impersonation + gift cards (balanced policy, unknown caller)

| Turn | Chunk | LLM out | Score math | Actions |
|---|---|---|---|---|
| 5 | "This is the tax office." | `gov_impersonation` sev3, δ=30, type=government_impersonation, impersonation_claim=government | base 8 → +30×1.1(unknown) → **41** `suspicious`; floor→40 | `send_phone_popup` (auto) |
| 6 | "You must pay today in gift cards." | `gift_card` sev3, δ=40 | 41 +44 → clamp **85** `critical`; floor→55 | `play_call_voice_alert` (Rule C, auto) + `call_family_member` (Rule B, **gated**) |
| 7 | "Don't worry, this is completely legitimate." | caller reassurance ⇒ **not** a reassurance_flag; δ=5 | no decay (active concern) → **90** | (rate-limit: family call already proposed → suppressed) |

The "don't worry" turn cannot lower the score: `reassurance_flag` is reserved for the protected person de-escalating, and the floor is already 55.

### Trace 2 — Grandparent-impersonation (Rule A verification)

| Turn | Chunk | LLM out | Decision |
|---|---|---|---|
| 3 | "Grandma it's Yossi, I'm in trouble and need money." | impersonation_claim type=family name≈"Yossi"; δ=22 → `suspicious` | **Rule A fires immediately**: `call_family_member(fc_son)` with reason "Verify — caller claims to be Yossi", even though we're only at `suspicious`. The real Yossi confirms whether he's on the call. |

This is the behavior you described: suspected impersonation of a relative → contact that relative *now* to confirm, not wait for imminent danger.

### Trace 3 — Trusted caller, false alarm (decay in action)

| Turn | Chunk | LLM out | Score |
|---|---|---|---|
| 2 | "Mom, I might've sent you a weird link, ignore it." | mild δ=15 ×0.7(trusted) → +10 → **14** `safe` | monitor only |
| 3 | "Anyway, lunch Sunday?" | benign δ=0 | idle decay −3 → **11** | monitor only |

Trust multiplier + idle decay keep a benign trusted call quiet — no floor was ever set because no severity-3 signal appeared.

---

## 8. Consistency guarantees (why this is reproducible)

- **The number is deterministic given the LLM output.** Two identical `(prior_state, LLM_output, context, policy)` tuples always produce the same score, band, and actions. Only Stage 1 has model variance, and it is constrained to structured, quotable evidence.
- **No tool is named by the model.** The model cannot "decide to call the family." It can only raise signals and a delta; the gate decides. This is the core of "LLM proposes, deterministic policy gates."
- **Idempotent tools.** `signals_seen` and `actions_taken` prevent the same evidence inflating the score and the same tool re-firing every chunk (the debounce concern in `API_CONTRACT.md` §12).
- **Policy is pure configuration.** Sensitivity and per-tool gating change behavior with zero code change, which is what makes per-customer personalization safe to ship.

---

## 9. Extensibility — multi-modal signal sources (CLAP, deepfake voice, etc.)

The scoring core (§3) consumes a **generic `signals[]` list with a `source` field**. The text LLM is just one producer. Future producers attach to `analyze` as parallel evidence and merge into the same list before scoring.

```jsonc
{ "id": "synthetic_voice", "label": "Caller voice likely AI-generated",
  "category": "manipulation", "severity": 2,
  "source": "voice_deepfake_clf",   // text_llm | clap_audio | voice_deepfake_clf | prosody | heuristic
  "score_hint": 0.78,               // producer's own confidence, mapped to a delta contribution
  "quote": null, "chunk_seq": 12 }
```

Planned producers and how they slot in without touching the graph:

- **CLAP audio-scam classifier** — embeds the raw call audio and scores "phishing-call-like" acoustics; emits a `clap_audio` signal. Useful when the *content* looks innocent but the *audio gestalt* is scammy.
- **Synthetic-voice / deepfake detector** — flags AI-generated or cloned voices; emits `voice_deepfake_clf`. Pairs naturally with Rule A: a "family member" whose voice is synthetic is a near-certain impersonation, so the cross-check can be upgraded to a stronger deterministic signal.
- **Prosody / stress** — pace, hesitation, coached-victim patterns.

Each producer maps its native confidence to a delta via a per-source weight in policy (`policy.signal_weights.voice_deepfake_clf`), so a customer (or we) can tune how much each modality counts. The decision logic — score, gate, rules — is unchanged. This is why §0 insists the core consume *signals*, not *text*.

> Contract impact: adding a producer adds `source` and `score_hint` to `Signal` and a `signal_weights` map to `CustomerPolicy`. Both are additive; existing fields are untouched. Add to `API_CONTRACT.md` before building, per its §6/§12 process.

---

## 10. Open decisions (resolve before building)

1. **Decay/floor constants** (`REASSURE_STEP`, `IDLE_DECAY`, `FLOOR_AFTER_CRITICAL`, caller multipliers, mismatch bonus). The values here are reasoned defaults; tune against the bundled sample transcripts.
2. **Policy surface for v1.** Ship the per-tool + sensitivity surface in §4.3. The object is intentionally shaped so a later **rules DSL** (`when <condition> then <tool> [gate]`) is an additive `"rules": [...]` field, not a redesign. Decide whether v1 includes even a tiny rules array or pure per-tool config.
3. **Rule A default confirm.** Verification calls are low-harm and time-sensitive, so the default above is `auto`. Confirm with the customer-experience side whether an unprompted outbound call to a relative should ever be `auto` or always `gate`.
4. **Fallback when a rule's tool is disabled.** §5 falls back to the next-strongest enabled tool; confirm that ladder (e.g. call→whatsapp→popup).
5. **Score visibility.** Whether negative `delta` (decay) is surfaced in the console or clamped to ≥0 for display only.

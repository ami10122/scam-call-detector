// ── Enums aligned with agent contract (API_CONTRACT.md §7) ───────────────────

// "protected" = the elderly person being protected (agent contract term)
// "agent"     = guardian agent speaking into the call
export type Speaker = "caller" | "protected" | "unknown" | "system" | "agent";

// Risk levels exactly as the agent uses them (DECISION_LOGIC.md §3.2)
export type RiskLevel = "safe" | "suspicious" | "high_risk" | "critical";

// The four tools the agent can use (API_CONTRACT.md §6)
export type AgentTool =
  | "send_phone_popup"
  | "play_call_voice_alert"
  | "alert_family_whatsapp"
  | "call_family_member";

export type ActionStatus =
  | "proposed"
  | "pending_confirmation"
  | "simulated"
  | "executed"
  | "denied"
  | "failed";

// ── CallContext (sent at start_call, mirrors agent CallContext) ───────────────

export interface FamilyContact {
  id: string;
  name: string;
  relationship: string;
  can_call: boolean;
  in_alert_group: boolean;
}

export interface CallContext {
  phone_number_class: "trusted" | "contact" | "unknown" | "flagged";
  banks: string[];
  credit_card_issuers: string[];
  insurers: string[];
  telecoms: string[];
  family_contacts: FamilyContact[];
}

// ── Core data shapes ─────────────────────────────────────────────────────────

// CLAP audio-classifier metric for a caller turn (gap = neg - pos; higher leans malicious)
export interface ClapMetric {
  name: string;        // synthetic_voice | phishing_scam | manipulation_urgency
  pos: number;
  neg: number;
  gap: number;
  flagged: boolean;
}

export interface CallMessage {
  id: string;
  call_id: string;
  speaker: Speaker;
  text: string;
  timestamp: string;
  clap?: ClapMetric[];   // audio analysis of this turn (caller only)
}

export interface RiskSnapshot {
  id: string;
  call_id: string;
  score: number;          // 0–100, set by the agent
  level: RiskLevel;
  triggers: string[];     // signal labels for display
  scam_type?: string;
  rationale?: string;
  timestamp: string;
  // Agent reasoning metrics
  detector?: "llm" | "heuristic";
  confidence?: number;    // 0–1
  latency_ms?: number;
  delta?: number;
  status?: "monitoring" | "alerting" | "intervening";
}

export interface ToolPolicy {
  min_level: RiskLevel;
  confirm: "auto" | "gate" | "notify";
  min_confidence?: number | null;
}

export interface CallContextResponse {
  phone_number_class: string;
  caller_number?: string;
  protected_person: {
    name?: string;
    preferred_language?: string;
  };
  banks: string[];
  credit_card_issuers: string[];
  insurers: string[];
  telecoms: string[];
  family_contacts: FamilyContact[];
  tools_policy?: Partial<Record<AgentTool, ToolPolicy>>;
}

export interface Intervention {
  id: string;
  call_id: string;
  tool: AgentTool;        // the agent tool that was invoked
  message: string;
  target?: string;        // contact name / contact_id
  timestamp: string;
  requires_confirmation: boolean;
  status: ActionStatus;
  agent_action_id?: string;
}

export interface CallerHistoryEntry {
  id: string;
  phone_number: string;
  call_date: string;
  elder_name: string;
  risk_score: number;
  outcome: string;
  notes?: string;
}

export interface CallSession {
  id: string;
  elder_name: string;
  elder_phone: string;
  caller_phone: string;
  phone_number_class: string;
  started_at: string;
  ended_at?: string;
  active: boolean;
  paused?: boolean;
  current_risk_score: number;
  current_risk_level: RiskLevel;
  scam_type?: string;
}

// ── WebSocket event union ────────────────────────────────────────────────────

export interface WsEvent {
  type: "init" | "message" | "risk_update" | "intervention" | "confirm" | "call_ended" | "playback";
  // init payload (full snapshot of current call state)
  call?: CallSession;
  messages?: CallMessage[];
  risk?: RiskSnapshot;
  interventions?: Intervention[];   // all interventions so far (phone uses last 30 s)
  // incremental payloads
  data?: CallMessage | RiskSnapshot | Intervention;
  call_id?: string;
}

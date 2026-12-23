import type { CallSession, CallMessage, RiskSnapshot, Intervention, CallerHistoryEntry, CallContextResponse } from "../types";

async function post<T>(path: string, body: unknown): Promise<T> {
  const res = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) throw new Error(await res.text());
  return res.json();
}

async function get<T>(path: string): Promise<T> {
  const res = await fetch(path);
  if (!res.ok) throw new Error(await res.text());
  return res.json();
}

export const api = {
  // ── Call lifecycle ────────────────────────────────────────────────────────
  listCalls: () => get<CallSession[]>("/calls"),

  startCall: (body: {
    elder_name: string;
    elder_phone: string;
    caller_phone: string;
    phone_number_class?: string;
    banks?: string[];
    credit_card_issuers?: string[];
    insurers?: string[];
    telecoms?: string[];
    family_contacts?: object[];
  }) => post<CallSession>("/calls/start", body),

  endCall: (callId: string) =>
    post<CallSession>(`/calls/${callId}/end`, {}),

  setPlayback: (callId: string, paused: boolean) =>
    post<CallSession>(`/calls/${callId}/playback`, { paused }),

  getCall: (callId: string) =>
    get<CallSession>(`/calls/${callId}`),

  getCallContext: (callId: string) =>
    get<CallContextResponse>(`/calls/${callId}/context`),

  // ── Transcript ────────────────────────────────────────────────────────────
  sendMessage: (callId: string, body: { speaker: string; text: string }) =>
    post<CallMessage>(`/calls/${callId}/messages`, body),

  getMessages: (callId: string) =>
    get<CallMessage[]>(`/calls/${callId}/messages`),

  // ── Risk ──────────────────────────────────────────────────────────────────
  getRisk: (callId: string) =>
    get<RiskSnapshot | null>(`/calls/${callId}/risk`),

  // ── Interventions ─────────────────────────────────────────────────────────
  getInterventions: (callId: string) =>
    get<Intervention[]>(`/calls/${callId}/interventions`),

  // ── Confirm flow ──────────────────────────────────────────────────────────
  confirmAction: (callId: string, decision: "approve" | "deny", actionId?: string) =>
    post<Intervention>(`/calls/${callId}/confirm`, { decision, action_id: actionId }),

  // ── Caller history ────────────────────────────────────────────────────────
  getCallerHistory: (phone: string) =>
    get<CallerHistoryEntry[]>(`/caller/${encodeURIComponent(phone)}/history`),

  // ── Simulate (file upload) ────────────────────────────────────────────────
  simulateCall: (file: File, callerClass = "unknown", delay = 1.5) => {
    const form = new FormData();
    form.append("file", file);
    form.append("caller_class", callerClass);
    form.append("delay", String(delay));
    return fetch("/calls/simulate", { method: "POST", body: form })
      .then((r) => {
        if (!r.ok) throw new Error("Simulate failed");
        return r.json() as Promise<CallSession>;
      });
  },
};

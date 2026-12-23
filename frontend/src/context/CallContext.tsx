/**
 * CallContext — shared call state that lives above the router.
 *
 * Both the Dashboard (/dashboard) and the Family Phone (/phone) consume
 * from this context, so navigating between the two routes does NOT lose
 * the active session, messages, risk, or interventions.
 *
 * The WebSocket is managed here (not inside any route component), so it
 * stays connected while the user switches pages.
 */

import {
  createContext, useContext, useState, useCallback, useEffect,
  type ReactNode,
} from "react";
import { useCallSocket } from "../hooks/useCallSocket";
import { api } from "../hooks/useApi";
import type {
  CallSession, CallMessage, RiskSnapshot, Intervention,
  CallContextResponse, WsEvent,
} from "../types";

// ── shape ─────────────────────────────────────────────────────────────────────

interface CallState {
  session: CallSession | null;
  messages: CallMessage[];
  risk: RiskSnapshot | null;
  interventions: Intervention[];
  callContext: CallContextResponse | null;
  /** Call this after simulateCall / startCall to register the new session. */
  setSession: (s: CallSession | null) => void;
  /** Optimistic helpers used by the dashboard. */
  updateIntervention: (iv: Intervention) => void;
  setSessionPaused: (paused: boolean) => void;
}

// ── context ───────────────────────────────────────────────────────────────────

const Ctx = createContext<CallState | null>(null);

export function useCallState(): CallState {
  const v = useContext(Ctx);
  if (!v) throw new Error("useCallState must be used inside <CallProvider>");
  return v;
}

// ── provider ──────────────────────────────────────────────────────────────────

export function CallProvider({ children }: { children: ReactNode }) {
  const [session, setSessionRaw] = useState<CallSession | null>(null);
  const [messages, setMessages] = useState<CallMessage[]>([]);
  const [risk, setRisk] = useState<RiskSnapshot | null>(null);
  const [interventions, setInterventions] = useState<Intervention[]>([]);
  const [callContext, setCallContext] = useState<CallContextResponse | null>(null);

  // ── continuously follow the active call ──────────────────────────────────
  // Cross-device sync (e.g. a judge opening /phone on their own phone) relies
  // entirely on the backend WebSocket keyed by call_id. A fresh browser has no
  // shared context, so we must poll the backend to discover the active call —
  // not just once at load, but continuously, so the phone picks up a call that
  // starts later and re-points when one call ends and another begins.
  useEffect(() => {
    let stop = false;
    const poll = async () => {
      try {
        const calls = await api.listCalls();
        const active = calls.filter((c) => c.active);
        // Keep our current call if it's still active; otherwise adopt the
        // newest active one. Never null the session, and never yank away from
        // a still-active call — so the operator dashboard is unaffected.
        const currentStillActive = active.some((c) => c.id === session?.id);
        if (!currentStillActive) {
          const target = [...active].sort(
            (a, b) => +new Date(b.started_at) - +new Date(a.started_at),
          )[0];
          if (target && target.id !== session?.id) setSessionRaw(target);
        }
      } catch {/* backend not yet up */}
    };
    poll();
    const id = setInterval(() => { if (!stop) poll(); }, 2500);
    return () => { stop = true; clearInterval(id); };
  }, [session?.id]);

  // ── fetch call context whenever session changes ───────────────────────────
  useEffect(() => {
    if (!session?.id) { setCallContext(null); return; }
    api.getCallContext(session.id).then(setCallContext).catch(() => setCallContext(null));
  }, [session?.id]);

  // ── WebSocket event handler ──────────────────────────────────────────────
  const handleWsEvent = useCallback((event: WsEvent) => {
    if (event.type === "init") {
      // Full sync from server — authoritative
      if (event.call) setSessionRaw(event.call);
      if (event.messages) setMessages(event.messages);
      if (event.risk) setRisk(event.risk);
      if (event.interventions) setInterventions(event.interventions);
    } else if (event.type === "message") {
      setMessages((p) => [...p, event.data as CallMessage]);
    } else if (event.type === "risk_update") {
      const snap = event.data as RiskSnapshot;
      setRisk(snap);
      setSessionRaw((p) =>
        p ? { ...p, current_risk_score: snap.score, current_risk_level: snap.level, scam_type: snap.scam_type ?? p.scam_type } : p
      );
    } else if (event.type === "intervention") {
      setInterventions((p) => [...p, event.data as Intervention]);
    } else if (event.type === "confirm") {
      const updated = event.data as Intervention;
      setInterventions((p) => p.map((iv) => iv.id === updated.id ? updated : iv));
    } else if (event.type === "call_ended") {
      setSessionRaw((p) => p ? { ...p, active: false, paused: false } : p);
    } else if (event.type === "playback") {
      const paused = (event.data as { paused: boolean } | undefined)?.paused ?? false;
      setSessionRaw((p) => p ? { ...p, paused } : p);
    }
  }, []);

  useCallSocket(session?.id ?? null, handleWsEvent);

  // ── public setters ────────────────────────────────────────────────────────

  const setSession = useCallback((s: CallSession | null) => {
    setSessionRaw(s);
    if (!s) {
      setMessages([]);
      setRisk(null);
      setInterventions([]);
      setCallContext(null);
    }
  }, []);

  const updateIntervention = useCallback((iv: Intervention) => {
    setInterventions((p) => p.map((x) => x.id === iv.id ? iv : x));
  }, []);

  const setSessionPaused = useCallback((paused: boolean) => {
    setSessionRaw((p) => p ? { ...p, paused } : p);
  }, []);

  return (
    <Ctx.Provider value={{
      session, messages, risk, interventions, callContext,
      setSession, updateIntervention, setSessionPaused,
    }}>
      {children}
    </Ctx.Provider>
  );
}

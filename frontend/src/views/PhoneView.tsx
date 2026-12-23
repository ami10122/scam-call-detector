/**
 * PhoneView — family member's phone.
 * Full-screen mobile UI with iOS-style glassmorphism.
 */

import { useState, useEffect, useRef } from "react";
import { Link } from "react-router-dom";
import { useCallState } from "../context/CallContext";
import type { Intervention } from "../types";

// ── helpers ───────────────────────────────────────────────────────────────────

function fmtTime(d: Date) {
  return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}
function fmtDate(d: Date) {
  return d.toLocaleDateString([], { weekday: "long", month: "long", day: "numeric" });
}
function fmtShort(d: Date) {
  return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

type Screen = "lockscreen" | "whatsapp" | "incoming_call";
interface ChatMsg { id: string; text: string; ts: Date; }

// ── component ─────────────────────────────────────────────────────────────────

export function PhoneView() {
  const { session, interventions } = useCallState();

  const [tick, setTick]       = useState(new Date());
  const [screen, setScreen]   = useState<Screen>("lockscreen");
  const [chatMsgs, setChatMsgs] = useState<ChatMsg[]>([]);
  const [notifications, setNotifications] = useState<ChatMsg[]>([]);

  const incomingTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const delivered    = useRef(new Set<string>());

  useEffect(() => {
    const id = setInterval(() => setTick(new Date()), 1000);
    return () => clearInterval(id);
  }, []);

  // An alert reaches the family only when it's actually sent — i.e. a non-confirm
  // action, or a confirm-required one the operator has approved (status flips to
  // "executed"). It stays hidden while "pending_confirmation" and never shows if
  // "denied". The effect re-runs when a pending alert later flips status, because
  // CallContext replaces the interventions array on the "confirm" WS event.
  useEffect(() => {
    const isSent = (iv: Intervention) =>
      iv.status !== "pending_confirmation" && iv.status !== "denied";
    for (const iv of interventions) {
      if (delivered.current.has(iv.id)) continue;
      if (!isSent(iv)) continue;
      delivered.current.add(iv.id);
      if (iv.tool === "alert_family_whatsapp") receiveWhatsApp(iv);
      else if (iv.tool === "call_family_member") receiveCall();
    }
  }, [interventions]); // eslint-disable-line react-hooks/exhaustive-deps

  // When auto-follow switches to a different call, clear stale alerts so the
  // previous call's notifications don't linger on the phone.
  useEffect(() => {
    delivered.current = new Set();
    setChatMsgs([]);
    setNotifications([]);
    setScreen("lockscreen");
  }, [session?.id]);

  useEffect(() => {
    if (!session?.active) setScreen("lockscreen");
  }, [session?.active]);

  function receiveWhatsApp(iv: Intervention) {
    const msg: ChatMsg = { id: iv.id, text: iv.message, ts: new Date(iv.timestamp) };
    setChatMsgs(p => [...p, msg]);
    setScreen(cur => {
      if (cur !== "whatsapp") {
        setNotifications(p => [...p, msg]);
      }
      return cur;
    });
  }

  function receiveCall() {
    setScreen("incoming_call");
    if (incomingTimer.current) clearTimeout(incomingTimer.current);
    incomingTimer.current = setTimeout(() => setScreen("lockscreen"), 20_000);
  }

  return (
    <div style={r.page}>
      <div style={r.device}>
      {/* Wallpaper */}
      <div style={r.wallpaper} />

      {/* Status bar */}
      <div style={r.statusBar}>
        <span style={r.statusTime}>{fmtTime(tick)}</span>
        <div style={r.statusRight}>
          <SignalIcon />
          <WifiIcon />
          <BatteryIcon />
          <Link to="/dashboard" style={r.backLink}>← Dashboard</Link>
        </div>
      </div>

      {/* Screen */}
      <div style={r.screen}>
        {screen === "lockscreen" && (
          <LockScreen
            tick={tick}
            notifications={notifications}
            onOpenWhatsApp={() => setScreen("whatsapp")}
          />
        )}
        {screen === "whatsapp" && (
          <WhatsAppScreen
            msgs={chatMsgs}
            elderName={session?.elder_name ?? "Your relative"}
            onBack={() => setScreen("lockscreen")}
          />
        )}
        {screen === "incoming_call" && (
          <IncomingCallScreen
            onAnswer={() => setScreen("whatsapp")}
            onDecline={() => setScreen("lockscreen")}
          />
        )}
      </div>
      </div>
    </div>
  );
}

// ── Lockscreen ────────────────────────────────────────────────────────────────

function LockScreen({ tick, notifications, onOpenWhatsApp }: {
  tick: Date;
  notifications: ChatMsg[];
  onOpenWhatsApp: () => void;
}) {
  return (
    <div style={lock.root}>
      {/* Time + date */}
      <div style={lock.timeBlock}>
        <div style={lock.time}>{fmtTime(tick)}</div>
        <div style={lock.date}>{fmtDate(tick)}</div>
      </div>

      {/* Notification cards */}
      <div style={lock.notifArea}>
        {notifications.length === 0 && (
          <div style={lock.hint}>↑ Swipe up to unlock</div>
        )}

        {/* Stacked notification pills */}
        {notifications.map((n, i) => (
          <button key={n.id} style={{ ...lock.notifCard, marginTop: i > 0 ? 8 : 0 }} onClick={onOpenWhatsApp}>
            <div style={lock.notifHeader}>
              <div style={lock.notifAppDot} />
              <span style={lock.notifApp}>WhatsApp</span>
              <span style={lock.notifTime}>{fmtShort(n.ts)}</span>
            </div>
            <div style={lock.notifTitle}>Guardian Shield</div>
            <div style={lock.notifBody}>{n.text}</div>
          </button>
        ))}

      </div>
    </div>
  );
}

// ── WhatsApp ──────────────────────────────────────────────────────────────────

function WhatsAppScreen({ msgs, elderName, onBack }: {
  msgs: ChatMsg[]; elderName: string; onBack: () => void;
}) {
  const endRef = useRef<HTMLDivElement>(null);
  useEffect(() => { endRef.current?.scrollIntoView({ behavior: "smooth" }); }, [msgs]);

  return (
    <div style={wa.root}>
      <div style={wa.header}>
        <button style={wa.back} onClick={onBack}>‹</button>
        <div style={wa.avatar}>GS</div>
        <div>
          <div style={wa.name}>Guardian Shield</div>
          <div style={wa.sub}>Protecting {elderName}</div>
        </div>
      </div>

      <div style={wa.chat}>
        {msgs.length === 0
          ? <div style={wa.empty}>No alerts yet</div>
          : msgs.map(m => (
            <div key={m.id} style={wa.row}>
              <div style={wa.bubble}>
                <div style={wa.bubbleText}>{m.text}</div>
                <div style={wa.bubbleTime}>{fmtShort(m.ts)}</div>
              </div>
            </div>
          ))
        }
        <div ref={endRef} />
      </div>

      <div style={wa.bar}>
        <div style={wa.inputStub}>Message</div>
      </div>
    </div>
  );
}

// ── Incoming call ─────────────────────────────────────────────────────────────

function IncomingCallScreen({ onAnswer, onDecline }: {
  onAnswer: () => void; onDecline: () => void;
}) {
  return (
    <div style={call.root}>
      <div style={call.top}>
        <div style={call.avatar}>GS</div>
        <div style={call.label}>Incoming Call</div>
        <div style={call.name}>Guardian Shield</div>
        <div style={call.sub}>Calling about a family alert</div>
      </div>

      <div style={call.actions}>
        {/* Decline */}
        <div style={call.btnGroup}>
          <button style={{ ...call.btn, background: "rgba(239,68,68,0.85)" }} onClick={onDecline}>
            <EndIcon />
          </button>
          <span style={call.btnLabel}>Decline</span>
        </div>
        {/* Answer */}
        <div style={call.btnGroup}>
          <button style={{ ...call.btn, background: "rgba(22,163,74,0.85)" }} onClick={onAnswer}>
            <CallIcon />
          </button>
          <span style={call.btnLabel}>Accept</span>
        </div>
      </div>
    </div>
  );
}

// ── SVG icons ─────────────────────────────────────────────────────────────────

function SignalIcon() {
  return (
    <svg width="16" height="12" viewBox="0 0 16 12">
      <rect x="0" y="8" width="3" height="4" rx="1" fill="white" />
      <rect x="4.5" y="5" width="3" height="7" rx="1" fill="white" />
      <rect x="9" y="2" width="3" height="10" rx="1" fill="white" />
      <rect x="13.5" y="0" width="3" height="12" rx="1" fill="white" />
    </svg>
  );
}
function WifiIcon() {
  return (
    <svg width="16" height="12" viewBox="0 0 16 12" fill="none">
      <path d="M8 10a1.2 1.2 0 1 1 0 2.4A1.2 1.2 0 0 1 8 10z" fill="white"/>
      <path d="M4.5 7.5C5.5 6.5 6.7 6 8 6s2.5.5 3.5 1.5" stroke="white" strokeWidth="1.5" strokeLinecap="round" fill="none"/>
      <path d="M2 5C3.7 3.3 5.7 2.4 8 2.4s4.3.9 6 2.6" stroke="white" strokeWidth="1.5" strokeLinecap="round" fill="none" opacity="0.6"/>
    </svg>
  );
}
function BatteryIcon() {
  return (
    <svg width="25" height="12" viewBox="0 0 25 12" fill="none">
      <rect x="0.5" y="0.5" width="21" height="11" rx="3" stroke="rgba(255,255,255,0.7)" strokeWidth="1"/>
      <rect x="2" y="2" width="16" height="8" rx="2" fill="white"/>
      <path d="M22.5 4.5v3a1.5 1.5 0 0 0 0-3z" fill="rgba(255,255,255,0.7)"/>
    </svg>
  );
}
function CallIcon() {
  return (
    <svg width="28" height="28" viewBox="0 0 24 24" fill="white">
      <path d="M6.6 10.8c1.4 2.8 3.8 5.1 6.6 6.6l2.2-2.2c.3-.3.7-.4 1-.2 1.1.4 2.3.6 3.6.6.6 0 1 .4 1 1V20c0 .6-.4 1-1 1-9.4 0-17-7.6-17-17 0-.6.4-1 1-1h3.5c.6 0 1 .4 1 1 0 1.3.2 2.5.6 3.6.1.3 0 .7-.2 1L6.6 10.8z"/>
    </svg>
  );
}
function EndIcon() {
  return (
    <svg width="28" height="28" viewBox="0 0 24 24" fill="white">
      <path d="M12 9c-1.6 0-3.15.25-4.6.72v3.1c0 .39-.23.74-.56.9-.98.49-1.87 1.12-2.66 1.85-.18.18-.43.28-.7.28-.28 0-.53-.11-.71-.29L.29 13.08C.11 12.9 0 12.65 0 12.37c0-.28.11-.53.29-.71C3.34 8.78 7.46 7 12 7s8.66 1.78 11.71 4.66c.18.18.29.43.29.71 0 .28-.11.53-.29.71l-2.48 2.48c-.18.18-.43.29-.71.29-.27 0-.52-.1-.7-.28-.79-.73-1.68-1.36-2.66-1.85-.33-.16-.56-.51-.56-.9v-3.1C15.15 9.25 13.6 9 12 9z"/>
    </svg>
  );
}

// ── Styles ────────────────────────────────────────────────────────────────────

const FONT = "'Inter', -apple-system, BlinkMacSystemFont, 'SF Pro Text', sans-serif";

const r = {
  // Outer page — centers the phone on a neutral backdrop.
  page: {
    minHeight: "100dvh",
    display: "flex", alignItems: "center", justifyContent: "center",
    background: "radial-gradient(circle at 50% 35%, #20202a 0%, #0a0a0d 70%)",
    padding: 20,
    fontFamily: FONT,
  },
  // The phone itself — fixed handset proportions with a bezel.
  device: {
    position: "relative" as const,
    width: 380,
    height: "min(820px, 92vh)",
    maxWidth: "92vw",
    display: "flex", flexDirection: "column" as const,
    overflow: "hidden",
    fontFamily: FONT,
    background: "#000",
    borderRadius: 46,
    border: "11px solid #0b0b0d",
    boxShadow: "0 30px 80px rgba(0,0,0,0.55), 0 0 0 1px rgba(255,255,255,0.06)",
  },
  wallpaper: {
    position: "absolute" as const, inset: 0, zIndex: 0,
    background: "linear-gradient(160deg, #1a0533 0%, #2e0a6e 25%, #0c3b7a 55%, #0a1628 100%)",
  },
  statusBar: {
    position: "relative" as const, zIndex: 10,
    display: "flex", justifyContent: "space-between", alignItems: "center",
    padding: "14px 20px 8px",
  },
  statusTime: { color: "white", fontSize: 15, fontWeight: 600, letterSpacing: 0.2 },
  statusRight: { display: "flex", alignItems: "center", gap: 7 },
  backLink: {
    color: "rgba(255,255,255,0.7)", textDecoration: "none",
    fontSize: 12, fontWeight: 500, marginLeft: 6,
  },
  screen: { flex: 1, position: "relative" as const, zIndex: 1, overflow: "hidden" },
} as const;

const lock = {
  root: {
    position: "absolute" as const, inset: 0,
    display: "flex", flexDirection: "column" as const,
    alignItems: "center", paddingTop: "10vh",
  },
  timeBlock: { textAlign: "center" as const, marginBottom: 32 },
  time: {
    fontSize: 80, fontWeight: 100, color: "#fff",
    letterSpacing: -4, lineHeight: 1,
    fontVariantNumeric: "tabular-nums",
  },
  date: { fontSize: 17, color: "rgba(255,255,255,0.8)", marginTop: 6, fontWeight: 400 },
  hint: {
    position: "absolute" as const, bottom: 36,
    color: "rgba(255,255,255,0.5)", fontSize: 13, letterSpacing: 0.3,
  },

  notifArea: {
    width: "100%", paddingLeft: 16, paddingRight: 16,
    display: "flex", flexDirection: "column" as const, gap: 8,
  },

  // iOS-style notification card
  notifCard: {
    width: "100%", border: "none", cursor: "pointer",
    background: "rgba(255,255,255,0.18)",
    backdropFilter: "blur(24px)",
    WebkitBackdropFilter: "blur(24px)",
    borderRadius: 18,
    padding: "12px 14px",
    textAlign: "left" as const,
    boxShadow: "0 4px 24px rgba(0,0,0,0.3), inset 0 1px 0 rgba(255,255,255,0.25)",
    border_: "1px solid rgba(255,255,255,0.2)",
  },
  notifHeader: { display: "flex", alignItems: "center", gap: 6, marginBottom: 4 },
  notifAppDot: { width: 14, height: 14, borderRadius: 4, background: "#25D366", flexShrink: 0 },
  notifApp: { fontSize: 12, color: "rgba(255,255,255,0.7)", fontWeight: 500, flex: 1 },
  notifTime: { fontSize: 12, color: "rgba(255,255,255,0.5)" },
  notifTitle: { fontSize: 14, fontWeight: 700, color: "#fff", marginBottom: 2 },
  notifBody: {
    fontSize: 13, color: "rgba(255,255,255,0.85)", lineHeight: 1.4,
    display: "-webkit-box", WebkitLineClamp: 2,
    WebkitBoxOrient: "vertical" as const, overflow: "hidden",
  },

} as const;

const wa = {
  root: { position: "absolute" as const, inset: 0, display: "flex", flexDirection: "column" as const, background: "#ece5dd" },
  header: {
    display: "flex", alignItems: "center", gap: 12,
    background: "#075e54", padding: "14px 16px", flexShrink: 0,
  },
  back: { background: "none", border: "none", color: "#fff", fontSize: 28, cursor: "pointer", padding: 0, lineHeight: 1, marginRight: 2 },
  avatar: {
    width: 42, height: 42, borderRadius: "50%",
    background: "#128c7e",
    display: "flex", alignItems: "center", justifyContent: "center",
    color: "#fff", fontWeight: 800, fontSize: 14, flexShrink: 0, fontFamily: FONT,
  },
  name: { color: "#fff", fontSize: 16, fontWeight: 700 },
  sub: { color: "rgba(255,255,255,0.65)", fontSize: 12, marginTop: 1 },
  chat: { flex: 1, overflowY: "auto" as const, padding: "16px 12px", display: "flex", flexDirection: "column" as const, gap: 10 },
  empty: { color: "#9ca3af", fontSize: 14, textAlign: "center" as const, marginTop: 60 },
  row: { display: "flex", justifyContent: "flex-start" },
  bubble: {
    background: "#fff", borderRadius: "2px 16px 16px 16px",
    padding: "10px 13px", maxWidth: "82%",
    boxShadow: "0 1px 3px rgba(0,0,0,0.1)",
  },
  bubbleText: { fontSize: 14, color: "#111827", lineHeight: 1.5, fontFamily: FONT },
  bubbleTime: { fontSize: 11, color: "#9ca3af", textAlign: "right" as const, marginTop: 4 },
  bar: { background: "#f0f0f0", padding: "10px 12px 20px", flexShrink: 0 },
  inputStub: {
    background: "#fff", borderRadius: 24, padding: "11px 18px",
    fontSize: 15, color: "#9ca3af", fontFamily: FONT,
  },
} as const;

const call = {
  root: {
    position: "absolute" as const, inset: 0,
    background: "linear-gradient(180deg, #0f0a2e 0%, #1a0533 100%)",
    display: "flex", flexDirection: "column" as const,
    alignItems: "center", justifyContent: "space-between",
    padding: "10vh 32px 14vh",
  },
  top: { display: "flex", flexDirection: "column" as const, alignItems: "center", gap: 10 },
  avatar: {
    width: 96, height: 96, borderRadius: "50%",
    background: "rgba(255,255,255,0.15)",
    backdropFilter: "blur(12px)",
    WebkitBackdropFilter: "blur(12px)",
    border: "1px solid rgba(255,255,255,0.25)",
    display: "flex", alignItems: "center", justifyContent: "center",
    color: "#fff", fontWeight: 800, fontSize: 28, marginBottom: 8,
    fontFamily: FONT,
    boxShadow: "0 8px 32px rgba(0,0,0,0.4)",
  },
  label: { color: "rgba(255,255,255,0.6)", fontSize: 15, letterSpacing: 0.3 },
  name: { color: "#fff", fontSize: 28, fontWeight: 700, letterSpacing: -0.5 },
  sub: { color: "rgba(255,255,255,0.5)", fontSize: 14, textAlign: "center" as const, lineHeight: 1.5 },
  actions: { display: "flex", gap: 72, alignItems: "flex-start" },
  btnGroup: { display: "flex", flexDirection: "column" as const, alignItems: "center", gap: 10 },
  btn: {
    width: 72, height: 72, borderRadius: "50%", border: "none", cursor: "pointer",
    display: "flex", alignItems: "center", justifyContent: "center",
    boxShadow: "0 8px 24px rgba(0,0,0,0.4)",
    backdropFilter: "blur(8px)",
    WebkitBackdropFilter: "blur(8px)",
  },
  btnLabel: { color: "rgba(255,255,255,0.7)", fontSize: 13, fontWeight: 500 },
} as const;

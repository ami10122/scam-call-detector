import { useState, useEffect, useRef } from "react";
import { Link } from "react-router-dom";
import { useCallState } from "./context/CallContext";
import { api } from "./hooks/useApi";
import { ChatWindow } from "./components/ChatWindow";
import { AgentReasoningWindow } from "./components/AgentReasoningWindow";
import { InterventionsWindow } from "./components/InterventionsWindow";
import { Icon } from "./components/Icon";
import { theme } from "./theme";

function formatDuration(ms: number): string {
  const total = Math.max(0, Math.floor(ms / 1000));
  const m = Math.floor(total / 60);
  const s = total % 60;
  return `${m.toString().padStart(2, "0")}:${s.toString().padStart(2, "0")}`;
}

export default function App() {
  // All call state lives in CallContext (above the router) — survives navigation
  const {
    session, messages, risk, interventions, callContext: context,
    setSession, updateIntervention, setSessionPaused,
  } = useCallState();

  const [loading, setLoading] = useState(false);
  const [callerClass, setCallerClass] = useState("unknown");
  const [now, setNow] = useState(Date.now());
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  // Tick once a second so the call-duration pill updates.
  useEffect(() => {
    if (!session?.active) return;
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [session?.active]);

  async function endCall() {
    if (!session) return;
    await api.endCall(session.id);
  }

  async function togglePlayback() {
    if (!session) return;
    const next = !session.paused;
    setSessionPaused(next);
    try {
      await api.setPlayback(session.id, next);
    } catch (e) {
      setSessionPaused(!next);
      console.error("Playback toggle failed:", e);
    }
  }

  async function handleConfirm(decision: "approve" | "deny", actionId?: string) {
    if (!session) return;
    try {
      const updated = await api.confirmAction(session.id, decision, actionId);
      updateIntervention(updated);
    } catch (e) {
      console.error("Confirm failed:", e);
    }
  }

  async function handleFileUpload(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (!file) return;
    setLoading(true);
    try {
      const s = await api.simulateCall(file, callerClass);
      setSession(s);
    } finally {
      setLoading(false);
      e.target.value = "";
    }
  }

  const isCritical = risk?.level === "critical";
  const isActive = session?.active;
  const isPaused = !!session?.paused;

  // Live call duration
  const durationMs = session?.started_at
    ? now - new Date(session.started_at).getTime()
    : 0;

  return (
    <div
      style={{
        height: "100vh",
        overflow: "hidden",
        background: theme.surface,
        color: theme.ink,
        fontFamily: theme.font.body,
        display: "flex",
        flexDirection: "column",
      }}
    >
      {/* Top bar */}
      <header
        style={{
          padding: "14px 28px",
          borderBottom: `1px solid ${theme.border}`,
          display: "flex",
          alignItems: "center",
          gap: 18,
          background: theme.raised,
          boxShadow: theme.shadow,
          zIndex: 1,
        }}
      >
        {/* Wordmark */}
        <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
          <span
            aria-hidden
            style={{
              width: 24, height: 24, borderRadius: 7,
              background: `linear-gradient(135deg, ${theme.brand} 0%, #B6A8FF 100%)`,
              boxShadow: "inset 0 0 0 1px rgba(255,255,255,0.4), 0 2px 4px rgba(122,108,232,0.3)",
              display: "inline-flex", alignItems: "center", justifyContent: "center",
              color: "#FFFFFF",
            }}
          >
            <Icon name="brand-shield" size={14} stroke="#FFFFFF" strokeWidth={1.8} />
          </span>
          <span
            style={{
              fontFamily: theme.font.display,
              fontSize: 18,
              fontWeight: 500,
              color: theme.ink,
              letterSpacing: "-0.01em",
            }}
          >
            ScamMeIfYouCan
          </span>
          <span
            style={{
              fontSize: 11,
              color: theme.inkSoft,
              fontFamily: theme.font.mono,
              textTransform: "uppercase",
              letterSpacing: "0.1em",
            }}
          >
            guardian
          </span>
        </div>

        <div style={{ flex: 1 }} />

        {/* Active call pill */}
        {session && (
          <div
            style={{
              display: "flex",
              alignItems: "center",
              gap: 10,
              padding: "6px 14px",
              borderRadius: 999,
              background: !isActive
                ? theme.surface
                : isPaused
                ? theme.surface
                : isCritical
                ? theme.risk.critical.bg
                : theme.brandSoft,
              border: `1px solid ${
                !isActive
                  ? theme.border
                  : isPaused
                  ? theme.borderStrong
                  : isCritical
                  ? theme.risk.critical.solid
                  : theme.brand
              }`,
            }}
          >
            <span
              aria-hidden
              style={{
                width: 8, height: 8, borderRadius: "50%",
                background: !isActive
                  ? theme.inkSoft
                  : isPaused
                  ? theme.inkSoft
                  : isCritical
                  ? theme.risk.critical.fg
                  : theme.risk.safe.fg,
                animation: isActive && !isPaused ? "pulse 1.4s ease-in-out infinite" : undefined,
              }}
            />
            <span
              style={{
                fontSize: 12,
                fontWeight: 500,
                color: isActive ? theme.ink : theme.inkMuted,
              }}
            >
              {!isActive ? "Ended" : isPaused ? "Paused" : "Monitoring"} · {session.elder_name}
            </span>
            {session.scam_type && (
              <span
                style={{
                  fontSize: 11,
                  fontWeight: 600,
                  fontFamily: theme.font.mono,
                  textTransform: "uppercase",
                  letterSpacing: "0.06em",
                  color: theme.risk.critical.fg,
                }}
              >
                {session.scam_type.replace(/_/g, " ")}
              </span>
            )}
            {isActive && (
              <span
                style={{
                  fontFamily: theme.font.mono,
                  fontSize: 12,
                  color: theme.inkMuted,
                  fontVariantNumeric: "tabular-nums",
                  paddingLeft: 4,
                  borderLeft: `1px solid ${theme.border}`,
                }}
              >
                {formatDuration(durationMs)}
              </span>
            )}
          </div>
        )}

        {/* View Phone button */}
        <Link
          to="/phone"
          style={{
            padding: "8px 14px",
            borderRadius: 10,
            background: "transparent",
            color: theme.inkMuted,
            border: `1px solid ${theme.border}`,
            fontSize: 13,
            fontWeight: 500,
            textDecoration: "none",
            display: "flex",
            alignItems: "center",
            gap: 6,
          }}
          title="View family member's phone"
        >
          📱 Family Phone
        </Link>

        {/* Controls */}
        {!session || !session.active ? (
          <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
            <select
              value={callerClass}
              onChange={(e) => setCallerClass(e.target.value)}
              style={{
                padding: "8px 12px",
                borderRadius: 10,
                background: theme.raised,
                color: theme.ink,
                border: `1px solid ${theme.border}`,
                fontSize: 13,
                fontFamily: theme.font.body,
                cursor: "pointer",
              }}
            >
              <option value="unknown">Unknown caller</option>
              <option value="flagged">Flagged caller</option>
              <option value="contact">Known contact</option>
              <option value="trusted">Trusted caller</option>
            </select>
            <button
              onClick={() => fileInputRef.current?.click()}
              disabled={loading}
              style={{
                padding: "8px 18px",
                borderRadius: 10,
                background: theme.brand,
                color: "#FFFFFF",
                border: "none",
                fontSize: 13,
                fontWeight: 600,
                cursor: loading ? "not-allowed" : "pointer",
                opacity: loading ? 0.6 : 1,
                boxShadow: "0 1px 2px rgba(122, 108, 232, 0.3)",
              }}
            >
              {loading ? "Processing…" : "Upload transcript"}
            </button>
            <input
              ref={fileInputRef}
              type="file" accept=".txt,.csv"
              style={{ display: "none" }}
              onChange={handleFileUpload}
            />
          </div>
        ) : (
          <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
            <button
              onClick={togglePlayback}
              aria-label={isPaused ? "Resume call" : "Pause call"}
              style={{
                padding: "8px 14px",
                borderRadius: 10,
                background: isPaused ? theme.brand : theme.raised,
                color: isPaused ? "#FFFFFF" : theme.ink,
                border: `1px solid ${isPaused ? theme.brand : theme.borderStrong}`,
                fontSize: 13,
                fontWeight: isPaused ? 600 : 500,
                cursor: "pointer",
                display: "inline-flex",
                alignItems: "center",
                gap: 7,
                boxShadow: isPaused ? "0 1px 2px rgba(122, 108, 232, 0.3)" : undefined,
              }}
            >
              <Icon
                name={isPaused ? "play" : "pause"}
                size={13}
                stroke={isPaused ? "#FFFFFF" : theme.ink}
                strokeWidth={1.8}
              />
              {isPaused ? "Resume" : "Pause"}
            </button>
            <button
              onClick={endCall}
              style={{
                padding: "8px 16px",
                borderRadius: 10,
                background: theme.raised,
                color: theme.risk.critical.fg,
                border: `1px solid ${theme.risk.critical.solid}`,
                fontSize: 13,
                fontWeight: 500,
                cursor: "pointer",
              }}
            >
              End call
            </button>
          </div>
        )}
      </header>

      {/* Three-panel grid */}
      <main
        style={{
          flex: 1,
          display: "grid",
          gridTemplateColumns: "1fr 1.1fr 1fr",
          minHeight: 0,
          overflow: "hidden",
        }}
      >
        <section
          style={{
            borderRight: `1px solid ${theme.border}`,
            padding: 24,
            display: "flex",
            flexDirection: "column",
            minHeight: 0,
          }}
        >
          <ChatWindow
            session={session}
            messages={messages}
            risk={risk}
            interventions={interventions}
          />
        </section>
        <section
          style={{
            borderRight: `1px solid ${theme.border}`,
            padding: 24,
            display: "flex",
            flexDirection: "column",
            minHeight: 0,
            background: "linear-gradient(180deg, #FDFBF7 0%, #FAF7F2 100%)",
          }}
        >
          <AgentReasoningWindow
            session={session}
            risk={risk}
            interventions={interventions}
            context={context}
          />
        </section>
        <section
          style={{
            padding: 24,
            display: "flex",
            flexDirection: "column",
            minHeight: 0,
          }}
        >
          <InterventionsWindow
            interventions={interventions}
            onConfirm={handleConfirm}
          />
        </section>
      </main>

      <style>{`
        @keyframes pulse { 0%,100%{opacity:1} 50%{opacity:0.35} }
        * { box-sizing: border-box; }
        html, body, #root { margin: 0; height: 100%; overflow: hidden; }
        body {
          -webkit-font-smoothing: antialiased;
          -moz-osx-font-smoothing: grayscale;
          background: ${theme.surface};
        }
        /* Scrollbars hidden everywhere — scrolling still works via wheel/touch/keys */
        *::-webkit-scrollbar { width: 0; height: 0; display: none; }
        * { scrollbar-width: none; -ms-overflow-style: none; }
        select:focus, button:focus { outline: 2px solid ${theme.brand}; outline-offset: 2px; }
      `}</style>
    </div>
  );
}

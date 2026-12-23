import { useEffect, useMemo, useRef } from "react";
import type { CallSession, CallMessage, RiskSnapshot, Intervention, ClapMetric } from "../types";
import { RiskBar } from "./RiskBar";
import { theme } from "../theme";
import { Icon } from "./Icon";

interface Props {
  session: CallSession | null;
  messages: CallMessage[];
  risk: RiskSnapshot | null;
  interventions: Intervention[];
}

function ts(iso: string) {
  return new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

// Friendly labels for the CLAP audio categories.
const CLAP_LABELS: Record<string, string> = {
  synthetic_voice: "AI voice",
  phishing_scam: "Phishing tone",
  manipulation_urgency: "Urgency",
};

// Color a CLAP chip by how strongly the audio leans "malicious" (gap).
function clapPalette(gap: number) {
  if (gap >= 0.3) return theme.risk.high_risk;
  if (gap >= 0.15) return theme.risk.suspicious;
  return theme.risk.safe;
}

// Compact, non-intrusive row of audio signals under a caller bubble.
function ClapChips({ clap, isProtected }: { clap: ClapMetric[]; isProtected: boolean }) {
  const flagged = clap.filter((m) => m.flagged);
  const shown = flagged.length ? flagged : clap;
  if (!shown.length) return null;

  return (
    <div
      style={{
        display: "flex",
        alignItems: "center",
        flexWrap: "wrap",
        gap: 5,
        justifyContent: isProtected ? "flex-end" : "flex-start",
        maxWidth: "85%",
      }}
    >
      <Icon name="signal" size={11} stroke={theme.inkSoft} strokeWidth={1.8} />
      {shown.map((m) => {
        const palette = clapPalette(m.gap);
        return (
          <span
            key={m.name}
            title={`pos ${m.pos.toFixed(4)} · neg ${m.neg.toFixed(4)} · gap ${m.gap.toFixed(4)}`}
            style={{
              fontFamily: theme.font.mono,
              fontSize: 10,
              fontWeight: 600,
              letterSpacing: "0.04em",
              padding: "2px 8px",
              borderRadius: 999,
              background: palette.bg,
              color: palette.fg,
              cursor: "default",
            }}
          >
            {CLAP_LABELS[m.name] ?? m.name}
          </span>
        );
      })}
    </div>
  );
}

function Bubble({ msg, elderName }: { msg: CallMessage; elderName: string }) {
  const isProtected = msg.speaker === "protected";
  const isAgent     = msg.speaker === "agent";

  const speakerLabel = isAgent
    ? "Guardian Agent"
    : isProtected
    ? elderName
    : msg.speaker === "unknown"
    ? "Unknown"
    : "Caller";

  const bg = isAgent
    ? theme.brandSoft
    : isProtected
    ? "#F1ECE2"
    : theme.raised;

  const fg = isAgent ? theme.brandInk : theme.ink;
  const border = isAgent ? "transparent" : theme.border;

  return (
    <div
      style={{
        display: "flex",
        flexDirection: "column",
        alignItems: isProtected ? "flex-end" : "flex-start",
        gap: 4,
      }}
    >
      <span
        style={{
          fontSize: 10,
          fontFamily: theme.font.mono,
          color: theme.inkSoft,
          textTransform: "uppercase",
          letterSpacing: "0.08em",
        }}
      >
        {speakerLabel}
      </span>
      <div
        style={{
          maxWidth: "78%",
          padding: "10px 14px",
          fontSize: 14,
          lineHeight: 1.55,
          borderRadius: isProtected ? "14px 14px 4px 14px" : "14px 14px 14px 4px",
          background: bg,
          color: fg,
          border: `1px solid ${border}`,
          boxShadow: theme.shadow,
        }}
      >
        {msg.text}
      </div>
      {msg.clap?.length ? <ClapChips clap={msg.clap} isProtected={isProtected} /> : null}
      <span style={{ fontSize: 10, color: theme.inkSoft, fontFamily: theme.font.mono }}>
        {ts(msg.timestamp)}
      </span>
    </div>
  );
}

function ToolMarker({ iv, isProtected }: { iv: Intervention; isProtected: boolean }) {
  const palette = theme.tool[iv.tool] ?? {
    fg: theme.inkMuted, bg: theme.border, solid: theme.borderStrong,
    label: iv.tool, iconKey: "popup" as const,
  };
  return (
    <div
      style={{
        display: "flex",
        alignItems: "center",
        justifyContent: isProtected ? "flex-end" : "flex-start",
        margin: "2px 0",
      }}
    >
      <div
        style={{
          display: "flex",
          alignItems: "center",
          gap: 8,
          padding: "6px 10px",
          borderRadius: 999,
          background: palette.bg,
          border: `1px solid ${palette.solid}`,
          color: palette.fg,
          fontSize: 11,
          fontWeight: 500,
          maxWidth: "85%",
          boxShadow: theme.shadow,
          animation: "tool-marker-in 360ms cubic-bezier(.2,.7,.3,1.2)",
        }}
      >
        <span
          aria-hidden
          style={{
            width: 18, height: 18, borderRadius: 999,
            background: palette.solid,
            display: "inline-flex", alignItems: "center", justifyContent: "center",
          }}
        >
          <Icon name={palette.iconKey} size={11} stroke={palette.fg} strokeWidth={1.8} />
        </span>
        <span style={{ fontFamily: theme.font.mono, letterSpacing: "0.04em", textTransform: "uppercase", fontSize: 10 }}>
          {palette.label}
        </span>
        <span style={{ color: theme.inkMuted, fontWeight: 400 }}>
          {iv.message.length > 80 ? `${iv.message.slice(0, 78)}…` : iv.message}
        </span>
      </div>
    </div>
  );
}

type FeedItem =
  | { kind: "msg"; data: CallMessage }
  | { kind: "tool"; data: Intervention };

function buildFeed(messages: CallMessage[], interventions: Intervention[]): FeedItem[] {
  // Attach each intervention to the latest message with timestamp <= intervention timestamp.
  const grouped: Record<string, Intervention[]> = {};
  const orphans: Intervention[] = [];

  const msgIndexByTime = messages
    .map((m, idx) => ({ idx, t: new Date(m.timestamp).getTime(), id: m.id }))
    .sort((a, b) => a.t - b.t);

  for (const iv of interventions) {
    const ivTime = new Date(iv.timestamp).getTime();
    let parent: { id: string } | null = null;
    for (let i = msgIndexByTime.length - 1; i >= 0; i--) {
      if (msgIndexByTime[i].t <= ivTime) {
        parent = msgIndexByTime[i];
        break;
      }
    }
    if (parent) {
      (grouped[parent.id] = grouped[parent.id] ?? []).push(iv);
    } else {
      orphans.push(iv);
    }
  }

  const feed: FeedItem[] = [];
  for (const iv of orphans) feed.push({ kind: "tool", data: iv });
  for (const m of messages) {
    feed.push({ kind: "msg", data: m });
    for (const iv of grouped[m.id] ?? []) {
      feed.push({ kind: "tool", data: iv });
    }
  }
  return feed;
}

export function ChatWindow({ session, messages, risk, interventions }: Props) {
  const scrollRef = useRef<HTMLDivElement>(null);

  const feed = useMemo(() => buildFeed(messages, interventions), [messages, interventions]);

  useEffect(() => {
    // Scroll the inner container only — never the page.
    const el = scrollRef.current;
    if (!el) return;
    el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
  }, [feed.length]);

  const isActive   = session?.active;
  const isCritical = risk?.level === "critical";

  return (
    <div style={{ display: "flex", flexDirection: "column", height: "100%", gap: 14, minHeight: 0 }}>
      <div style={{ display: "flex", alignItems: "baseline", justifyContent: "space-between" }}>
        <h2
          style={{
            margin: 0,
            fontFamily: theme.font.display,
            fontSize: 22,
            fontWeight: 500,
            color: theme.ink,
            letterSpacing: "-0.01em",
          }}
        >
          Live call
        </h2>
        <span
          style={{
            fontSize: 10,
            padding: "4px 10px",
            borderRadius: 999,
            fontWeight: 600,
            fontFamily: theme.font.mono,
            letterSpacing: "0.1em",
            textTransform: "uppercase",
            background: isActive
              ? (isCritical ? theme.risk.critical.bg : theme.risk.safe.bg)
              : theme.border,
            color: isActive
              ? (isCritical ? theme.risk.critical.fg : theme.risk.safe.fg)
              : theme.inkMuted,
          }}
        >
          {isActive ? (isCritical ? "Critical" : "Live") : "Ended"}
        </span>
      </div>

      {risk
        ? <RiskBar score={risk.score} level={risk.level} />
        : <div style={{ height: 8, borderRadius: 999, background: theme.border }} />
      }

      <div
        ref={scrollRef}
        style={{
          flex: 1,
          overflowY: "auto",
          background: theme.surface,
          border: `1px solid ${theme.border}`,
          borderRadius: 14,
          padding: 14,
          display: "flex",
          flexDirection: "column",
          gap: 12,
          minHeight: 0,
        }}
      >
        {feed.length === 0 ? (
          <span
            style={{
              color: theme.inkSoft,
              fontSize: 13,
              margin: "auto",
              textAlign: "center",
              fontFamily: theme.font.display,
              fontStyle: "italic",
            }}
          >
            Waiting for call…
          </span>
        ) : (
          feed.map((item, idx) =>
            item.kind === "msg" ? (
              <Bubble
                key={`m-${item.data.id}`}
                msg={item.data}
                elderName={session?.elder_name ?? "Elder"}
              />
            ) : (
              <ToolMarker
                key={`t-${item.data.id}-${idx}`}
                iv={item.data}
                isProtected={false}
              />
            ),
          )
        )}
      </div>

      <style>{`
        @keyframes tool-marker-in {
          0%   { opacity: 0; transform: translateY(-6px) scale(0.96); }
          100% { opacity: 1; transform: translateY(0)    scale(1); }
        }
      `}</style>
    </div>
  );
}

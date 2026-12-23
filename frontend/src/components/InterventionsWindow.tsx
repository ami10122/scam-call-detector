import type { Intervention } from "../types";
import { theme } from "../theme";
import { Icon } from "./Icon";

// Convert a hex like "#F5D58A" to "rgba(245, 213, 138, alpha)"
function hexToRgba(hex: string, alpha: number): string {
  const h = hex.replace("#", "");
  const n = parseInt(h.length === 3
    ? h.split("").map((c) => c + c).join("")
    : h, 16);
  const r = (n >> 16) & 255, g = (n >> 8) & 255, b = n & 255;
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

interface Props {
  interventions: Intervention[];
  onConfirm: (decision: "approve" | "deny", actionId?: string) => void;
}

function ts(iso: string) {
  return new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

function statusLabel(status: string): { text: string; tone: "ok" | "warn" | "bad" | "neutral" } {
  switch (status) {
    case "proposed":             return { text: "Sent",              tone: "ok" };
    case "executed":             return { text: "Delivered",         tone: "ok" };
    case "pending_confirmation": return { text: "Awaiting approval", tone: "warn" };
    case "denied":               return { text: "Denied",            tone: "bad" };
    case "simulated":            return { text: "Simulated",         tone: "neutral" };
    case "failed":               return { text: "Failed",            tone: "bad" };
    default:                     return { text: status,              tone: "neutral" };
  }
}

function statusStyle(tone: "ok" | "warn" | "bad" | "neutral") {
  switch (tone) {
    case "ok":      return { bg: theme.risk.safe.bg,       fg: theme.risk.safe.fg };
    case "warn":    return { bg: theme.risk.suspicious.bg, fg: theme.risk.suspicious.fg };
    case "bad":     return { bg: theme.risk.critical.bg,   fg: theme.risk.critical.fg };
    case "neutral": return { bg: theme.surface,            fg: theme.inkMuted };
  }
}

function InterventionCard({
  item,
  onConfirm,
}: {
  item: Intervention;
  onConfirm: (decision: "approve" | "deny", actionId?: string) => void;
}) {
  const fallback = {
    fg: theme.inkMuted, bg: theme.surface, solid: theme.borderStrong,
    label: item.tool, iconKey: "popup" as const,
  };
  const palette = theme.tool[item.tool] ?? fallback;
  const status = statusLabel(item.status);
  const stStyle = statusStyle(status.tone);
  const isPending = item.status === "pending_confirmation";

  return (
    <div
      style={{
        background: theme.raised,
        border: `1px solid ${theme.border}`,
        borderRadius: 14,
        padding: "14px 16px 14px 22px",
        display: "flex",
        flexDirection: "column",
        gap: 12,
        boxShadow: theme.shadow,
        position: "relative",
      }}
    >
      {/* Floating accent pill (category tab marker) */}
      <span
        aria-hidden
        style={{
          position: "absolute",
          left: 10, top: 16,
          width: 4, height: 28,
          borderRadius: 999,
          background: palette.solid,
          boxShadow: `0 0 12px ${hexToRgba(palette.solid, 0.55)}`,
        }}
      />

      <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
        <span
          aria-hidden
          style={{
            width: 36, height: 36,
            borderRadius: 10,
            background: palette.bg,
            border: `1px solid ${palette.solid}`,
            display: "inline-flex",
            alignItems: "center",
            justifyContent: "center",
            flexShrink: 0,
          }}
        >
          <Icon name={palette.iconKey} size={18} stroke={palette.fg} strokeWidth={1.6} />
        </span>

        <div style={{ flex: 1, display: "flex", flexDirection: "column", gap: 2, minWidth: 0 }}>
          <span
            style={{
              fontFamily: theme.font.display,
              fontSize: 15,
              fontWeight: 500,
              color: theme.ink,
              letterSpacing: "-0.005em",
            }}
          >
            {palette.label}
          </span>
          {item.target && (
            <span
              style={{
                fontSize: 11,
                color: theme.inkMuted,
                fontFamily: theme.font.mono,
                overflow: "hidden",
                textOverflow: "ellipsis",
                whiteSpace: "nowrap",
              }}
            >
              → {item.target}
            </span>
          )}
        </div>

        <span
          style={{
            fontSize: 10,
            fontWeight: 600,
            fontFamily: theme.font.mono,
            padding: "4px 10px",
            borderRadius: 999,
            background: stStyle.bg,
            color: stStyle.fg,
            textTransform: "uppercase",
            letterSpacing: "0.06em",
            whiteSpace: "nowrap",
          }}
        >
          {status.text}
        </span>
      </div>

      <p
        style={{
          margin: 0,
          fontSize: 14,
          lineHeight: 1.55,
          color: theme.ink,
          fontFamily: theme.font.body,
        }}
      >
        {item.message}
      </p>

      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
        <span
          style={{
            fontSize: 11,
            color: theme.inkSoft,
            fontFamily: theme.font.mono,
          }}
        >
          {ts(item.timestamp)}
        </span>
      </div>

      {isPending && (
        <div style={{ display: "flex", gap: 8 }}>
          <button
            onClick={() => onConfirm("approve", item.agent_action_id)}
            style={{
              flex: 1, padding: "10px 0",
              borderRadius: 10,
              background: theme.brand,
              color: "#FFFFFF",
              border: "none",
              fontSize: 13,
              fontWeight: 600,
              fontFamily: theme.font.body,
              cursor: "pointer",
              boxShadow: "0 1px 2px rgba(122, 108, 232, 0.3)",
            }}
          >
            Approve
          </button>
          <button
            onClick={() => onConfirm("deny", item.agent_action_id)}
            style={{
              flex: 1, padding: "10px 0",
              borderRadius: 10,
              background: theme.raised,
              color: theme.ink,
              border: `1px solid ${theme.borderStrong}`,
              fontSize: 13,
              fontWeight: 500,
              fontFamily: theme.font.body,
              cursor: "pointer",
            }}
          >
            Deny
          </button>
        </div>
      )}
    </div>
  );
}

export function InterventionsWindow({ interventions, onConfirm }: Props) {
  const pending = interventions.filter((i) => i.status === "pending_confirmation").length;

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
          Interventions
        </h2>
        {pending > 0 ? (
          <span
            style={{
              fontFamily: theme.font.mono,
              fontSize: 10,
              padding: "4px 10px",
              borderRadius: 999,
              background: theme.risk.suspicious.bg,
              color: theme.risk.suspicious.fg,
              fontWeight: 600,
              letterSpacing: "0.08em",
              textTransform: "uppercase",
            }}
          >
            {pending} awaiting
          </span>
        ) : (
          <span
            style={{
              fontFamily: theme.font.mono,
              fontSize: 10,
              color: theme.inkSoft,
              textTransform: "uppercase",
              letterSpacing: "0.1em",
            }}
          >
            {interventions.length} total
          </span>
        )}
      </div>

      <div
        style={{
          flex: 1,
          overflowY: "auto",
          display: "flex",
          flexDirection: "column",
          gap: 12,
          paddingRight: 4,
          minHeight: 0,
        }}
      >
        {interventions.length === 0 ? (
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
            No interventions yet.
          </span>
        ) : (
          [...interventions].reverse().map((item) => (
            <InterventionCard key={item.id} item={item} onConfirm={onConfirm} />
          ))
        )}
      </div>
    </div>
  );
}

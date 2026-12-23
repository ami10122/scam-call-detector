import type {
  AgentTool,
  CallSession,
  CallContextResponse,
  Intervention,
  RiskLevel,
  RiskSnapshot,
  ToolPolicy,
} from "../types";
import { theme } from "../theme";
import { Icon, type IconName } from "./Icon";

interface Props {
  session: CallSession | null;
  risk: RiskSnapshot | null;
  interventions: Intervention[];
  context: CallContextResponse | null;
}

// ─── LangGraph: derived active path ──────────────────────────────────────────

type NodeId = "analyze" | "monitor" | "decide" | "approval_gate" | "execute" | "denied";

function computeActivePath(risk: RiskSnapshot | null, ivs: Intervention[]): Set<NodeId> {
  const active = new Set<NodeId>();
  if (!risk) return active;
  active.add("analyze");

  const above = risk.score >= 25 || ivs.length > 0;
  if (above) {
    active.add("decide");
    const hasPending = ivs.some((i) => i.status === "pending_confirmation");
    const hasDenied = ivs.some((i) => i.status === "denied");
    const hasExecuted = ivs.some((i) => ["executed", "proposed", "simulated"].includes(i.status));
    if (hasPending) active.add("approval_gate");
    if (hasDenied) {
      active.add("approval_gate");
      active.add("denied");
    }
    if (hasExecuted) active.add("execute");
  } else {
    active.add("monitor");
  }
  return active;
}

function GraphNode({
  id, label, x, y, active, accent,
}: {
  id: NodeId; label: string; x: number; y: number; active: boolean; accent: string;
}) {
  const bg = active ? accent : theme.raised;
  const border = active ? accent : theme.border;
  const color = active ? "#FFFFFF" : theme.inkMuted;
  return (
    <g transform={`translate(${x},${y})`}>
      {active && (
        <rect
          x={-58} y={-18} width={116} height={36} rx={18}
          fill={accent}
          opacity={0.18}
          style={{ filter: "blur(6px)" }}
        />
      )}
      <rect
        x={-54} y={-14} width={108} height={28} rx={14}
        fill={bg}
        stroke={border}
        strokeWidth={1}
      />
      <text
        textAnchor="middle"
        dominantBaseline="central"
        fontFamily={theme.font.mono}
        fontSize={10}
        fontWeight={600}
        letterSpacing={1}
        fill={color}
        style={{ textTransform: "uppercase" }}
      >
        {label}
      </text>
      {active && (
        <circle
          cx={48} cy={0} r={3.2}
          fill="#FFFFFF"
          stroke={accent}
          strokeWidth={1.5}
        >
          <animate attributeName="opacity" values="0.4;1;0.4" dur="1.6s" repeatCount="indefinite" />
        </circle>
      )}
      <title>{id}</title>
    </g>
  );
}

function GraphEdge({
  from, to, active, accent,
}: {
  from: [number, number]; to: [number, number]; active: boolean; accent: string;
}) {
  const stroke = active ? accent : theme.borderStrong;
  return (
    <line
      x1={from[0]} y1={from[1]} x2={to[0]} y2={to[1]}
      stroke={stroke}
      strokeWidth={active ? 1.8 : 1}
      strokeDasharray={active ? undefined : "3 3"}
      markerEnd={`url(#arrow-${active ? "on" : "off"})`}
    />
  );
}

function LangGraphCard({ active }: { active: Set<NodeId> }) {
  const accent = theme.brand;

  // Repositioned so the direct decide → execute edge has clear space.
  const nodes: { id: NodeId; label: string; x: number; y: number }[] = [
    { id: "analyze",       label: "analyze",  x: 50,  y: 110 },
    { id: "monitor",       label: "monitor",  x: 175, y: 50  },
    { id: "decide",        label: "decide",   x: 175, y: 170 },
    { id: "approval_gate", label: "gate",     x: 300, y: 105 },
    { id: "execute",       label: "execute",  x: 425, y: 170 },
    { id: "denied",        label: "denied",   x: 425, y: 40  },
  ];

  const edges: { from: NodeId; to: NodeId; kind?: "direct" | "gated" }[] = [
    { from: "analyze",       to: "monitor" },
    { from: "analyze",       to: "decide" },
    { from: "decide",        to: "execute", kind: "direct" },
    { from: "decide",        to: "approval_gate", kind: "gated" },
    { from: "approval_gate", to: "execute" },
    { from: "approval_gate", to: "denied" },
  ];

  function pos(id: NodeId): [number, number] {
    const n = nodes.find((nn) => nn.id === id)!;
    return [n.x, n.y];
  }

  // The direct `decide → execute` lights only when execute fires WITHOUT the gate.
  const gateOn = active.has("approval_gate");
  const edgeActive = (e: typeof edges[number]) => {
    if (e.kind === "direct") {
      return active.has("execute") && !gateOn;
    }
    return active.has(e.from) && active.has(e.to);
  };

  return (
    <div
      style={{
        background: theme.raised,
        border: `1px solid ${theme.border}`,
        borderRadius: 14,
        padding: "14px 16px 10px",
        boxShadow: theme.shadow,
      }}
    >
      <div style={{ display: "flex", alignItems: "baseline", justifyContent: "space-between", marginBottom: 6 }}>
        <span
          style={{
            fontFamily: theme.font.display,
            fontSize: 15,
            fontWeight: 500,
            color: theme.ink,
            letterSpacing: "-0.01em",
          }}
        >
          Reasoning pipeline
        </span>
        <span
          style={{
            fontFamily: theme.font.mono,
            fontSize: 10,
            color: theme.inkSoft,
            textTransform: "uppercase",
            letterSpacing: "0.1em",
          }}
        >
          LangGraph
        </span>
      </div>
      <svg viewBox="0 0 490 220" width="100%" preserveAspectRatio="xMidYMid meet" style={{ display: "block" }}>
        <defs>
          <marker id="arrow-on"  viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto">
            <path d="M 0 0 L 10 5 L 0 10 z" fill={accent} />
          </marker>
          <marker id="arrow-off" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto">
            <path d="M 0 0 L 10 5 L 0 10 z" fill={theme.borderStrong} />
          </marker>
        </defs>

        {edges.map((e) => {
          const [fx, fy] = pos(e.from);
          const [tx, ty] = pos(e.to);
          const dx = tx - fx, dy = ty - fy;
          const len = Math.sqrt(dx * dx + dy * dy);
          const startOffset = 56, endOffset = 60;
          const start: [number, number] = [fx + (dx / len) * startOffset, fy + (dy / len) * startOffset];
          const end:   [number, number] = [tx - (dx / len) * endOffset,   ty - (dy / len) * endOffset];
          return (
            <GraphEdge
              key={`${e.from}-${e.to}`}
              from={start}
              to={end}
              active={edgeActive(e)}
              accent={accent}
            />
          );
        })}

        {nodes.map((n) => (
          <GraphNode
            key={n.id}
            id={n.id}
            label={n.label}
            x={n.x}
            y={n.y}
            active={active.has(n.id)}
            accent={accent}
          />
        ))}
      </svg>
      <div style={{ display: "flex", gap: 12, fontSize: 10, color: theme.inkSoft, fontFamily: theme.font.mono, marginTop: 2 }}>
        <span>● active path</span>
        <span style={{ color: theme.borderStrong }}>— inactive</span>
      </div>
    </div>
  );
}

// ─── Assessment card ─────────────────────────────────────────────────────────

function Stat({ label, value, mono = true }: { label: string; value: string; mono?: boolean }) {
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 2 }}>
      <span
        style={{
          fontFamily: theme.font.mono,
          fontSize: 9,
          color: theme.inkSoft,
          textTransform: "uppercase",
          letterSpacing: "0.1em",
        }}
      >
        {label}
      </span>
      <span
        style={{
          fontFamily: mono ? theme.font.mono : theme.font.body,
          fontSize: 14,
          fontWeight: 500,
          color: theme.ink,
          fontVariantNumeric: "tabular-nums",
        }}
      >
        {value}
      </span>
    </div>
  );
}

function AssessmentCard({ risk }: { risk: RiskSnapshot | null }) {
  if (!risk) {
    return (
      <div
        style={{
          background: theme.raised,
          border: `1px solid ${theme.border}`,
          borderRadius: 14,
          padding: 16,
          boxShadow: theme.shadow,
          color: theme.inkSoft,
          fontFamily: theme.font.display,
          fontStyle: "italic",
          fontSize: 13,
        }}
      >
        No assessment yet.
      </div>
    );
  }

  const palette = theme.risk[risk.level] ?? theme.risk.safe;
  const triggers = risk.triggers ?? [];

  return (
    <div
      style={{
        background: theme.raised,
        border: `1px solid ${theme.border}`,
        borderRadius: 14,
        padding: 18,
        boxShadow: theme.shadow,
        display: "flex",
        flexDirection: "column",
        gap: 14,
      }}
    >
      <div style={{ display: "flex", alignItems: "baseline", justifyContent: "space-between", gap: 12 }}>
        <span
          style={{
            fontFamily: theme.font.mono,
            fontSize: 10,
            color: theme.inkSoft,
            textTransform: "uppercase",
            letterSpacing: "0.1em",
          }}
        >
          Latest assessment
        </span>
        {risk.scam_type && (
          <span
            style={{
              fontSize: 10,
              fontWeight: 600,
              fontFamily: theme.font.mono,
              padding: "3px 9px",
              borderRadius: 999,
              background: palette.bg,
              color: palette.fg,
              textTransform: "uppercase",
              letterSpacing: "0.06em",
              whiteSpace: "nowrap",
            }}
          >
            {risk.scam_type.replace(/_/g, " ")}
          </span>
        )}
      </div>

      {risk.rationale && (
        <p
          style={{
            margin: 0,
            fontFamily: theme.font.display,
            fontSize: 19,
            lineHeight: 1.4,
            fontWeight: 500,
            color: theme.ink,
            letterSpacing: "-0.01em",
          }}
        >
          {risk.rationale}
        </p>
      )}

      <div style={{ display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gap: 12 }}>
        <Stat
          label="Score"
          value={`${Math.round(risk.score)}${
            typeof risk.delta === "number" && risk.delta !== 0
              ? ` (${risk.delta > 0 ? "+" : ""}${risk.delta})`
              : ""
          }`}
        />
        <Stat
          label="Confidence"
          value={typeof risk.confidence === "number" ? `${Math.round(risk.confidence * 100)}%` : "—"}
        />
        <Stat
          label="Detector"
          value={risk.detector ?? "—"}
          mono={false}
        />
      </div>

      {triggers.length > 0 && (
        <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
          <span
            style={{
              fontFamily: theme.font.mono,
              fontSize: 9,
              color: theme.inkSoft,
              textTransform: "uppercase",
              letterSpacing: "0.1em",
            }}
          >
            Signals
          </span>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
            {triggers.map((t, i) => (
              <span
                key={`${t}-${i}`}
                style={{
                  fontSize: 11,
                  padding: "3px 9px",
                  borderRadius: 999,
                  background: palette.bg,
                  color: palette.fg,
                  fontWeight: 500,
                }}
              >
                {t}
              </span>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

// ─── Elder context card ──────────────────────────────────────────────────────

function Chip({
  children,
  icon,
  tone = "neutral",
}: {
  children: React.ReactNode;
  icon?: IconName;
  tone?: "neutral" | "brand";
}) {
  const bg = tone === "brand" ? theme.brandSoft : theme.surface;
  const fg = tone === "brand" ? theme.brandInk : theme.inkMuted;
  return (
    <span
      style={{
        display: "inline-flex",
        alignItems: "center",
        gap: 6,
        padding: "4px 10px",
        borderRadius: 999,
        background: bg,
        color: fg,
        fontSize: 11,
        fontWeight: 500,
        border: `1px solid ${theme.border}`,
      }}
    >
      {icon && <Icon name={icon} size={12} stroke={fg} strokeWidth={1.6} />}
      {children}
    </span>
  );
}

function Section({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
      <span
        style={{
          fontFamily: theme.font.mono,
          fontSize: 9,
          color: theme.inkSoft,
          textTransform: "uppercase",
          letterSpacing: "0.1em",
        }}
      >
        {label}
      </span>
      {children}
    </div>
  );
}

// Canonical order in which tools are listed under "Allowed actions".
const TOOL_ORDER: AgentTool[] = [
  "send_phone_popup",
  "play_call_voice_alert",
  "alert_family_whatsapp",
  "call_family_member",
];

const RISK_LABEL: Record<RiskLevel, string> = {
  safe:       "Safe",
  suspicious: "Suspicious",
  high_risk:  "High risk",
  critical:   "Critical",
};

function confirmCopy(confirm: "auto" | "gate" | "notify"): { text: string; brand: boolean } {
  switch (confirm) {
    case "gate":   return { text: "needs consent", brand: true };
    case "notify": return { text: "notify only",   brand: false };
    case "auto":   return { text: "auto",          brand: false };
  }
}

function ToolPolicyRow({ tool, policy }: { tool: AgentTool; policy: ToolPolicy }) {
  const palette = theme.tool[tool];
  const confirm = confirmCopy(policy.confirm);
  return (
    <div
      style={{
        display: "flex",
        alignItems: "center",
        gap: 10,
        padding: "8px 10px",
        borderRadius: 10,
        background: theme.surface,
        border: `1px solid ${theme.border}`,
      }}
    >
      <span
        aria-hidden
        style={{
          width: 26, height: 26,
          borderRadius: 8,
          background: palette.bg,
          border: `1px solid ${palette.solid}`,
          display: "inline-flex",
          alignItems: "center",
          justifyContent: "center",
          flexShrink: 0,
        }}
      >
        <Icon name={palette.iconKey} size={14} stroke={palette.fg} strokeWidth={1.7} />
      </span>
      <div style={{ display: "flex", flexDirection: "column", gap: 1, flex: 1, minWidth: 0 }}>
        <span style={{ fontSize: 13, fontWeight: 500, color: theme.ink }}>
          {palette.label}
        </span>
        <span style={{ fontSize: 11, color: theme.inkMuted }}>
          From <strong style={{ color: theme.ink, fontWeight: 500 }}>{RISK_LABEL[policy.min_level]}</strong>
          {typeof policy.min_confidence === "number" && (
            <span style={{ fontFamily: theme.font.mono, marginLeft: 6 }}>
              · ≥ {Math.round(policy.min_confidence * 100)}%
            </span>
          )}
        </span>
      </div>
      <Chip tone={confirm.brand ? "brand" : "neutral"}>{confirm.text}</Chip>
    </div>
  );
}

function ElderContextCard({
  session,
  context,
}: {
  session: CallSession | null;
  context: CallContextResponse | null;
}) {
  if (!session) {
    return (
      <div
        style={{
          background: theme.raised,
          border: `1px solid ${theme.border}`,
          borderRadius: 14,
          padding: 16,
          boxShadow: theme.shadow,
          color: theme.inkSoft,
          fontFamily: theme.font.display,
          fontStyle: "italic",
          fontSize: 13,
        }}
      >
        Protected person details will appear here once a call starts.
      </div>
    );
  }

  const name = context?.protected_person?.name ?? session.elder_name;
  const language = context?.protected_person?.preferred_language;
  const banks = context?.banks ?? [];
  const insurers = context?.insurers ?? [];
  const telecoms = context?.telecoms ?? [];
  const cards = context?.credit_card_issuers ?? [];
  const family = context?.family_contacts ?? [];
  const toolsPolicy = context?.tools_policy ?? {};

  return (
    <div
      style={{
        background: theme.raised,
        border: `1px solid ${theme.border}`,
        borderRadius: 14,
        padding: 16,
        boxShadow: theme.shadow,
        display: "flex",
        flexDirection: "column",
        gap: 14,
      }}
    >
      <div style={{ display: "flex", alignItems: "baseline", justifyContent: "space-between" }}>
        <span
          style={{
            fontFamily: theme.font.display,
            fontSize: 15,
            fontWeight: 500,
            color: theme.ink,
            letterSpacing: "-0.01em",
          }}
        >
          Protected person
        </span>
        <span
          style={{
            fontFamily: theme.font.mono,
            fontSize: 10,
            color: theme.inkSoft,
            textTransform: "uppercase",
            letterSpacing: "0.1em",
          }}
        >
          context
        </span>
      </div>

      <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
        <span style={{ fontSize: 18, fontWeight: 500, color: theme.ink, fontFamily: theme.font.display }}>
          {name}
        </span>
        <div style={{ display: "flex", gap: 10, flexWrap: "wrap", color: theme.inkMuted, fontSize: 12, fontFamily: theme.font.mono }}>
          <span>{session.elder_phone}</span>
          {language && <span>· lang {language}</span>}
          <span>· caller {session.phone_number_class}</span>
        </div>
      </div>

      {family.length > 0 && (
        <Section label="Family">
          <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
            {family.map((f) => (
              <div
                key={f.id}
                style={{
                  display: "flex",
                  alignItems: "center",
                  gap: 8,
                  padding: "6px 10px",
                  borderRadius: 10,
                  background: theme.surface,
                  border: `1px solid ${theme.border}`,
                }}
              >
                <span style={{ fontSize: 13, color: theme.ink, fontWeight: 500, flex: 1 }}>
                  {f.name}
                </span>
                <span style={{ fontSize: 11, color: theme.inkMuted }}>{f.relationship}</span>
                {f.can_call && <Chip tone="brand">can call</Chip>}
                {f.in_alert_group && <Chip>in group</Chip>}
              </div>
            ))}
          </div>
        </Section>
      )}

      {Object.keys(toolsPolicy).length > 0 && (
        <Section label="Allowed actions">
          <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
            {TOOL_ORDER.filter((t) => toolsPolicy[t]).map((t) => (
              <ToolPolicyRow key={t} tool={t} policy={toolsPolicy[t]!} />
            ))}
          </div>
        </Section>
      )}

      {(banks.length > 0 || cards.length > 0 || insurers.length > 0 || telecoms.length > 0) && (
        <Section label="Providers">
          <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
            {banks.map((b)    => <Chip key={`b-${b}`} icon="bank">{b}</Chip>)}
            {cards.map((c)    => <Chip key={`c-${c}`} icon="card">{c}</Chip>)}
            {insurers.map((i) => <Chip key={`i-${i}`} icon="shield">{i}</Chip>)}
            {telecoms.map((t) => <Chip key={`t-${t}`} icon="signal">{t}</Chip>)}
          </div>
        </Section>
      )}
    </div>
  );
}

// ─── Window root ─────────────────────────────────────────────────────────────

export function AgentReasoningWindow({ session, risk, interventions, context }: Props) {
  const active = computeActivePath(risk, interventions);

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
          Agent reasoning
        </h2>
        <span
          style={{
            fontFamily: theme.font.mono,
            fontSize: 10,
            color: theme.inkSoft,
            textTransform: "uppercase",
            letterSpacing: "0.1em",
          }}
        >
          {risk?.status ?? "idle"}
        </span>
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
        <LangGraphCard active={active} />
        <AssessmentCard risk={risk} />
        <ElderContextCard session={session} context={context} />
      </div>
    </div>
  );
}

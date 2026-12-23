import type { RiskLevel } from "../types";
import { theme } from "../theme";

interface Props {
  score: number;
  level: RiskLevel;
}

const LABEL: Record<RiskLevel, string> = {
  safe:       "Safe",
  suspicious: "Suspicious",
  high_risk:  "High risk",
  critical:   "Critical",
};

export function RiskBar({ score, level }: Props) {
  const palette = theme.risk[level] ?? theme.risk.safe;
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline" }}>
        <span
          style={{
            fontSize: 11,
            fontFamily: theme.font.mono,
            color: theme.inkMuted,
            letterSpacing: "0.08em",
            textTransform: "uppercase",
          }}
        >
          Risk
        </span>
        <span style={{ display: "flex", alignItems: "baseline", gap: 8 }}>
          <span
            style={{
              fontSize: 11,
              fontWeight: 600,
              padding: "2px 8px",
              borderRadius: 999,
              background: palette.bg,
              color: palette.fg,
              letterSpacing: "0.02em",
            }}
          >
            {LABEL[level]}
          </span>
          <span
            style={{
              fontFamily: theme.font.mono,
              fontSize: 15,
              fontWeight: 600,
              color: theme.ink,
              fontVariantNumeric: "tabular-nums",
            }}
          >
            {Math.round(score)}
          </span>
        </span>
      </div>
      <div
        style={{
          height: 8,
          borderRadius: 999,
          background: theme.border,
          overflow: "hidden",
          position: "relative",
        }}
      >
        <div
          style={{
            height: "100%",
            width: `${Math.max(2, score)}%`,
            background: palette.solid,
            borderRadius: 999,
            transition: "width 0.5s cubic-bezier(.4,.0,.2,1), background 0.3s ease",
          }}
        />
      </div>
    </div>
  );
}

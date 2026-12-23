// Pastel-minimal theme tokens. Imported by all UI components.

import type { AgentTool, RiskLevel } from "./types";
import type { IconName } from "./components/Icon";

export const theme = {
  surface: "#FAF7F2",           // warm off-white page bg
  raised:  "#FFFFFF",           // card bg
  border:  "#ECE7DE",           // soft hairline border
  borderStrong: "#DCD5C7",
  shadow:  "0 1px 2px rgba(28, 25, 18, 0.04), 0 1px 1px rgba(28, 25, 18, 0.03)",
  shadowLg: "0 8px 24px rgba(28, 25, 18, 0.06), 0 2px 6px rgba(28, 25, 18, 0.04)",

  ink:     "#1B1B1F",           // primary text
  inkMuted:"#6B6B73",           // secondary text
  inkSoft: "#9A9AA3",           // tertiary / placeholder

  brand:        "#7A6CE8",      // soft indigo accent
  brandSoft:    "#EEEBFD",      // tinted bg
  brandInk:     "#3E2FB5",      // text-on-tint

  // Risk pastels
  risk: {
    safe:       { fg: "#2F7A52", bg: "#E6F3EC", solid: "#9FD8B7" },
    suspicious: { fg: "#8A6A1F", bg: "#FAF1D9", solid: "#F5D58A" },
    high_risk:  { fg: "#A05323", bg: "#FBE6D5", solid: "#F4B584" },
    critical:   { fg: "#A23A3A", bg: "#FADADA", solid: "#E89A9A" },
  } as Record<RiskLevel, { fg: string; bg: string; solid: string }>,

  // Tool accents (pastel)
  tool: {
    send_phone_popup:      { fg: "#8A6A1F", bg: "#FAF1D9", solid: "#F5D58A", label: "Phone popup",     iconKey: "popup"    },
    play_call_voice_alert: { fg: "#A05323", bg: "#FBE6D5", solid: "#F4B584", label: "Voice alert",     iconKey: "voice"    },
    alert_family_whatsapp: { fg: "#1E4E7A", bg: "#DDE9F5", solid: "#A9CDE8", label: "Family WhatsApp", iconKey: "whatsapp" },
    call_family_member:    { fg: "#4E3A8C", bg: "#E8E2F5", solid: "#C6B4E0", label: "Call family",     iconKey: "phone"    },
  } as Record<AgentTool, { fg: string; bg: string; solid: string; label: string; iconKey: IconName }>,

  font: {
    body: "'Inter', system-ui, sans-serif",
    display: "'Fraunces', 'Iowan Old Style', Georgia, serif",
    mono: "'JetBrains Mono', ui-monospace, SFMono-Regular, monospace",
  },
};

export type Theme = typeof theme;

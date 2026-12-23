// Inline-SVG icon set. Lucide-style: 24×24 viewBox, 1.5px stroke, rounded
// caps/joins, fill="none". Pass `stroke` to recolor. No external dependency.

export type IconName =
  | "popup"          // phone with notification rectangle
  | "voice"          // megaphone
  | "whatsapp"       // speech bubble with dots
  | "phone"          // handset
  | "bank"           // columns
  | "card"           // credit card
  | "shield"         // insurance
  | "signal"         // telecom bars / antenna
  | "brand-shield"   // top-bar wordmark mark
  | "pause"          // two vertical bars
  | "play";          // triangle pointing right

interface Props {
  name: IconName;
  size?: number;
  stroke?: string;
  strokeWidth?: number;
  style?: React.CSSProperties;
}

export function Icon({
  name,
  size = 16,
  stroke = "currentColor",
  strokeWidth = 1.5,
  style,
}: Props) {
  const common = {
    width: size,
    height: size,
    viewBox: "0 0 24 24",
    fill: "none",
    stroke,
    strokeWidth,
    strokeLinecap: "round" as const,
    strokeLinejoin: "round" as const,
    style: { display: "block", ...style },
    "aria-hidden": true,
  };

  switch (name) {
    case "popup":
      return (
        <svg {...common}>
          {/* phone outline */}
          <rect x="6" y="2.5" width="12" height="19" rx="2.5" />
          <line x1="10" y1="18.5" x2="14" y2="18.5" />
          {/* notification rectangle on top */}
          <rect x="8" y="5" width="8" height="5" rx="1" />
          <line x1="9.5" y1="7.2" x2="14.5" y2="7.2" />
        </svg>
      );

    case "voice":
      return (
        <svg {...common}>
          {/* megaphone */}
          <path d="M3.5 10v4l3 .5v-5l-3 .5z" />
          <path d="M6.5 9.5l11-5v15l-11-5" />
          <path d="M9 15.5l.7 4.2a1 1 0 0 0 1 .8h1.3" />
        </svg>
      );

    case "whatsapp":
      return (
        <svg {...common}>
          {/* rounded speech bubble with a small tail */}
          <path d="M4 11.5a7.5 7.5 0 1 1 3.4 6.3L4 19l1-3.2A7.5 7.5 0 0 1 4 11.5z" />
          <circle cx="9" cy="11.5" r="0.6" fill={stroke} stroke="none" />
          <circle cx="12" cy="11.5" r="0.6" fill={stroke} stroke="none" />
          <circle cx="15" cy="11.5" r="0.6" fill={stroke} stroke="none" />
        </svg>
      );

    case "phone":
      return (
        <svg {...common}>
          {/* handset */}
          <path d="M5 4.5l3.5-.5 1.5 4-2 1.5a10 10 0 0 0 5 5l1.5-2 4 1.5-.5 3.5a2 2 0 0 1-2.1 1.7C10.6 19 5 13.4 4.5 6.6A2 2 0 0 1 5 4.5z" />
        </svg>
      );

    case "bank":
      return (
        <svg {...common}>
          {/* columns */}
          <path d="M3 9l9-5 9 5" />
          <line x1="3" y1="10" x2="21" y2="10" />
          <line x1="5.5" y1="10" x2="5.5" y2="17" />
          <line x1="10" y1="10" x2="10" y2="17" />
          <line x1="14" y1="10" x2="14" y2="17" />
          <line x1="18.5" y1="10" x2="18.5" y2="17" />
          <line x1="3" y1="17" x2="21" y2="17" />
          <line x1="2.5" y1="20" x2="21.5" y2="20" />
        </svg>
      );

    case "card":
      return (
        <svg {...common}>
          <rect x="2.5" y="5.5" width="19" height="13" rx="2" />
          <line x1="2.5" y1="10" x2="21.5" y2="10" />
          <line x1="6" y1="15" x2="9" y2="15" />
          <line x1="11.5" y1="15" x2="13" y2="15" />
        </svg>
      );

    case "shield":
      return (
        <svg {...common}>
          <path d="M12 3l8 3v5.5c0 4.7-3.2 8.5-8 9.5-4.8-1-8-4.8-8-9.5V6l8-3z" />
        </svg>
      );

    case "signal":
      return (
        <svg {...common}>
          <line x1="5" y1="19" x2="5" y2="15" />
          <line x1="10" y1="19" x2="10" y2="12" />
          <line x1="15" y1="19" x2="15" y2="9" />
          <line x1="20" y1="19" x2="20" y2="5" />
        </svg>
      );

    case "brand-shield":
      return (
        <svg {...common}>
          <path d="M12 2.5l8 3v6c0 4.5-3.2 8.2-8 9.5-4.8-1.3-8-5-8-9.5v-6l8-3z" />
          <path d="M8.5 12l2.5 2.5L16 9.5" />
        </svg>
      );

    case "pause":
      return (
        <svg {...common}>
          <rect x="6"    y="4.5" width="3.5" height="15" rx="1.2" fill={stroke} />
          <rect x="14.5" y="4.5" width="3.5" height="15" rx="1.2" fill={stroke} />
        </svg>
      );

    case "play":
      return (
        <svg {...common}>
          <path d="M7.5 4.5l12 7.5-12 7.5z" fill={stroke} />
        </svg>
      );
  }
}

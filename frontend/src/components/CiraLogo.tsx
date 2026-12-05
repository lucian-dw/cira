import { useId } from "react";

export type CiraLogoVariant = "hero" | "compact" | "mark";

export type CiraLogoProps = {
  /**
   * - `hero`: Full display CIRA wordmark (4x4 pixel grid + fan-beam cone, viewBox 0 0 412 220).
   * - `compact`: Bolded small-size fused CIRA wordmark (omits sub-pixel grid, viewBox 0 0 412 220).
   *   Never place visible "CIRA" text beside this variant (avoids duplicate "C CIRA").
   * - `mark`: Standalone square C-gantry mark without IRA (viewBox 4 4 222 212).
   */
  variant?: CiraLogoVariant;
  height?: number;
  className?: string;
  label?: string;
  decorative?: boolean;
};

const GANTRY_PATH =
  "M 192.9 54.1 A 100 100 0 1 0 192.9 165.9 L 169.5 149.8 C 178.5 138.5 193.5 126.8 221.1 119.2 A 0.8 0.8 0 0 0 220.8 117.7 C 188.5 123.6 164.5 145.0 152.8 157.6 A 64 64 0 1 1 152.8 62.4 C 164.5 75.0 188.5 96.4 220.8 102.3 A 0.8 0.8 0 0 0 221.1 100.8 C 193.5 93.2 178.5 81.5 169.5 70.2 Z";

const R_PATH =
  "M 271 73 H 302.5 C 318.2 73 328.2 81.8 328.2 95.8 C 328.2 106.5 322.2 114.2 312.2 117.2 L 330.8 147 H 312.8 L 296.4 119.5 H 286.2 V 147 H 271 Z M 286.2 86.2 V 106.8 H 301 C 308.6 106.8 312.8 102.8 312.8 96.4 C 312.8 90 308.6 86.2 301 86.2 Z";

const A_PATH =
  "M 361.5 72.5 H 377.5 L 404.5 147 H 388 L 382 129.5 H 356.5 L 350.5 147 H 334.5 Z M 369.3 90.8 L 360.8 116.5 H 377.8 Z";

export default function CiraLogo({
  variant = "compact",
  height,
  className = "",
  label = "CIRA",
  decorative = false,
}: CiraLogoProps) {
  const uid = useId().replace(/:/g, "");
  const coneId = `cira-cone-${uid}`;
  const a11y = decorative
    ? ({ "aria-hidden": true } as const)
    : ({ role: "img", "aria-label": label } as const);

  if (variant === "mark") {
    const h = height ?? 28;
    const w = Math.round((h * 222) / 212);
    return (
      <svg
        className={`cira-logo cira-logo-mark ${className}`.trim()}
        viewBox="4 4 222 212"
        width={w}
        height={h}
        fill="none"
        {...a11y}
      >
        <g
          stroke="var(--cira-logo-bracket, #12523b)"
          strokeWidth="10.5"
          strokeLinecap="round"
          strokeLinejoin="round"
        >
          <path d="M 73 95 V 75 H 93" />
          <path d="M 127 75 H 147 V 95" />
          <path d="M 147 125 V 145 H 127" />
        </g>
        <path
          stroke="var(--cira-logo-accent, #3ea87a)"
          strokeWidth="11"
          strokeLinecap="round"
          strokeLinejoin="round"
          d="M 93 145 H 73 V 125"
        />
        <path fill="var(--cira-logo-ink, #17694c)" d={GANTRY_PATH} />
        <path
          fill="var(--cira-logo-ink, #17694c)"
          d="M 146.5 103.0 Q 182 107.2 218.5 108.9 A 1.1 1.1 0 0 1 218.5 111.1 Q 182 112.8 146.5 117.0 Z"
        />
      </svg>
    );
  }

  if (variant === "hero") {
    const h = height ?? 64;
    const w = Math.round((h * 412) / 220);
    return (
      <svg
        className={`cira-logo cira-logo-hero ${className}`.trim()}
        viewBox="0 0 412 220"
        width={w}
        height={h}
        fill="none"
        {...a11y}
      >
        <defs>
          <linearGradient
            id={coneId}
            x1="146"
            y1="110"
            x2="80"
            y2="110"
            gradientUnits="userSpaceOnUse"
          >
            <stop offset="0%" stopColor="var(--cira-logo-ink, #17694c)" stopOpacity="0.22" />
            <stop offset="55%" stopColor="var(--cira-logo-accent, #52b788)" stopOpacity="0.10" />
            <stop offset="100%" stopColor="var(--cira-logo-cell-bg, #e8f2ec)" stopOpacity="0" />
          </linearGradient>
        </defs>
        <g>
          <rect
            x="78"
            y="78"
            width="64"
            height="64"
            rx="2"
            fill="var(--cira-logo-cell-bg, #f7fbf9)"
          />
          <g stroke="var(--cira-logo-cell-hi, #d4e4dc)" strokeWidth="1">
            <line x1="78" y1="94" x2="142" y2="94" />
            <line x1="78" y1="110" x2="142" y2="110" />
            <line x1="78" y1="126" x2="142" y2="126" />
            <line x1="94" y1="78" x2="94" y2="142" />
            <line x1="110" y1="78" x2="110" y2="142" />
            <line x1="126" y1="78" x2="126" y2="142" />
            <rect x="78" y="78" width="64" height="64" rx="2" fill="none" />
          </g>
        </g>
        <polygon points="146.5,103.6 92,86 92,134 146.5,116.4" fill={`url(#${coneId})`} />
        <g strokeWidth="5.2" strokeLinecap="round" strokeLinejoin="round" fill="none">
          <path
            stroke="var(--cira-logo-bracket, #12523b)"
            d="M 73 91 V 75 Q 73 73 75 73 H 91"
          />
          <path
            stroke="var(--cira-logo-bracket, #12523b)"
            d="M 129 73 H 145 Q 147 73 147 75 V 91"
          />
          <path
            stroke="var(--cira-logo-bracket, #12523b)"
            d="M 147 129 V 145 Q 147 147 145 147 H 129"
          />
          <path
            stroke="var(--cira-logo-accent, #3ea87a)"
            d="M 91 147 H 75 Q 73 147 73 145 V 129"
          />
        </g>
        <path fill="var(--cira-logo-ink, #17694c)" d={GANTRY_PATH} />
        <path
          fill="var(--cira-logo-ink, #17694c)"
          d="M 146.5 103.6 Q 182 107.6 218.5 109.1 A 0.9 0.9 0 0 1 218.5 110.9 Q 182 112.4 146.5 116.4 Z"
        />
        <g fill="var(--cira-logo-ink, #17694c)">
          <rect x="239" y="73" width="15.5" height="74" rx="1.2" />
          <path fillRule="evenodd" d={R_PATH} />
          <path fillRule="evenodd" d={A_PATH} />
        </g>
      </svg>
    );
  }

  const h = height ?? 26;
  const w = Math.round((h * 412) / 220);
  return (
    <svg
      className={`cira-logo cira-logo-compact ${className}`.trim()}
      viewBox="0 0 412 220"
      width={w}
      height={h}
      fill="none"
      {...a11y}
    >
      <g
        stroke="var(--cira-logo-bracket, #12523b)"
        strokeWidth="8.5"
        strokeLinecap="round"
        strokeLinejoin="round"
      >
        <path d="M 73 94 V 74 H 93" />
        <path d="M 127 74 H 147 V 94" />
        <path d="M 147 126 V 146 H 127" />
      </g>
      <path
        stroke="var(--cira-logo-accent, #3ea87a)"
        strokeWidth="9"
        strokeLinecap="round"
        strokeLinejoin="round"
        d="M 93 146 H 73 V 126"
      />
      <path fill="var(--cira-logo-ink, #17694c)" d={GANTRY_PATH} />
      <path
        fill="var(--cira-logo-ink, #17694c)"
        d="M 146.5 103.0 Q 182 107.2 218.5 108.9 A 1.1 1.1 0 0 1 218.5 111.1 Q 182 112.8 146.5 117.0 Z"
      />
      <g fill="var(--cira-logo-ink, #17694c)">
        <rect x="239" y="73" width="16.5" height="74" rx="1.2" />
        <path fillRule="evenodd" d={R_PATH} />
        <path fillRule="evenodd" d={A_PATH} />
      </g>
    </svg>
  );
}

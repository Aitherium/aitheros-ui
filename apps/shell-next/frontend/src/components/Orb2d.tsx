import type { JSX } from "@solidjs/web";

export interface Orb2dProps {
  size?: number;
  status?: "online" | "busy" | "offline";
  label?: string;
  class?: string;
}

export function Orb2d(props: Orb2dProps): JSX.Element {
  const px = () => props.size ?? 44;
  const status = () => props.status ?? "online";

  return (
    <div
      data-testid="orb-2d"
      role="img"
      aria-label={props.label ?? `Aither 2D Fairy Orb (${status()})`}
      class={`relative inline-flex items-center justify-center shrink-0 select-none ${props.class ?? ""}`}
      style={{ width: `${px()}px`, height: `${px()}px` }}
    >
      <svg
        viewBox="0 0 64 64"
        width={px()}
        height={px()}
        class={status() === "offline" ? "opacity-60" : "obs-orb-pulse"}
        aria-hidden="true"
      >
        <defs>
          <radialGradient id="aitherOrbCore" cx="38%" cy="34%" r="65%">
            <stop offset="0%" stop-color="#ffffff" stop-opacity="0.92" />
            <stop offset="38%" stop-color="var(--accent-primary)" stop-opacity="0.95" />
            <stop offset="100%" stop-color="var(--accent-secondary)" stop-opacity="0.22" />
          </radialGradient>
        </defs>
        <circle
          cx="32"
          cy="32"
          r="28"
          fill="none"
          stroke="var(--accent-primary)"
          stroke-opacity="0.32"
          stroke-width="1.2"
          stroke-dasharray="6 4"
        />
        <circle
          cx="32"
          cy="32"
          r="21"
          fill="none"
          stroke="var(--accent-secondary)"
          stroke-opacity="0.45"
          stroke-width="1"
        />
        <circle
          cx="32"
          cy="32"
          r="15"
          fill="url(#aitherOrbCore)"
        />
      </svg>
    </div>
  );
}

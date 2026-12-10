/**
 * Original abstract geometric artwork in the RaaS palette (no third-party imagery).
 * Used on marketing pages in place of photography.
 */
import { cn } from "@/lib/utils";

export function HeroArt({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 560 520" aria-hidden="true" className={cn("h-auto w-full", className)}>
      <rect x="300" y="0" width="260" height="260" fill="var(--color-ember-600)" />
      <rect x="380" y="80" width="180" height="180" fill="var(--color-ember-700)" />
      <g stroke="var(--color-line-strong)" strokeWidth="1">
        {Array.from({ length: 6 }).map((_, i) => (
          <line key={`h${i}`} x1="40" x2="250" y1={48 + i * 32} y2={48 + i * 32} />
        ))}
      </g>
      <rect x="40" y="40" width="64" height="8" fill="var(--color-ember-600)" />
      <rect x="430" y="300" width="130" height="220" fill="var(--color-ink-900)" />
      <rect x="490" y="400" width="70" height="120" fill="var(--color-ink-700)" />
      <circle cx="470" cy="300" r="46" fill="none" stroke="var(--color-ember-300)" strokeWidth="2" />
      <rect x="40" y="460" width="120" height="3" fill="var(--color-ink-900)" />
    </svg>
  );
}

const VARIANTS = {
  a: (
    <>
      <rect width="400" height="200" fill="var(--color-ink-900)" />
      <rect x="240" width="160" height="200" fill="var(--color-ember-600)" />
      <circle cx="240" cy="100" r="56" fill="var(--color-ember-200)" />
      <rect x="32" y="32" width="96" height="6" fill="#fff" />
    </>
  ),
  b: (
    <>
      <rect width="400" height="200" fill="var(--color-ember-50)" />
      <rect x="0" y="120" width="400" height="80" fill="var(--color-ember-600)" />
      <rect x="60" y="40" width="80" height="80" fill="var(--color-ink-900)" />
      <rect x="180" y="72" width="48" height="48" fill="var(--color-ember-300)" />
      <rect x="268" y="56" width="64" height="64" fill="none" stroke="var(--color-ink-900)" strokeWidth="2" />
    </>
  ),
  c: (
    <>
      <rect width="400" height="200" fill="var(--color-surface)" />
      {Array.from({ length: 8 }).map((_, i) => (
        <rect key={i} x={24 + i * 46} y={160 - (i + 2) * 14} width="28" height={(i + 2) * 14} fill={i === 7 ? "var(--color-ember-600)" : "var(--color-ink-300)"} />
      ))}
      <rect x="24" y="172" width="352" height="2" fill="var(--color-ink-900)" />
    </>
  ),
} as const;

export function CardArt({ variant, className }: { variant: keyof typeof VARIANTS; className?: string }) {
  return (
    <svg viewBox="0 0 400 200" preserveAspectRatio="xMidYMid slice" aria-hidden="true" className={cn("block h-auto w-full", className)}>
      {VARIANTS[variant]}
    </svg>
  );
}

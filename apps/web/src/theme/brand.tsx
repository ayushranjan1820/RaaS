/**
 * Brand pack — product identity lives here and in tokens.css only.
 * The mark is original to RaaS (an answered-list glyph); swap these components to re-brand.
 */
import type { SVGProps } from "react";
import { cn } from "@/lib/utils";

export const BRAND = {
  name: "RaaS",
  longName: "RaaS — Response as a Service",
  tagline: "Security questionnaires, answered with evidence.",
  description:
    "RaaS drafts every answer in your RFPs and security questionnaires with exact citations, live-system verification and human review where it matters.",
} as const;

export function BrandMark({ className, ...props }: SVGProps<SVGSVGElement>) {
  return (
    <svg
      viewBox="0 0 32 32"
      role="img"
      aria-hidden="true"
      className={cn("h-7 w-7 shrink-0", className)}
      {...props}
    >
      <rect width="32" height="32" fill="var(--color-ember-600)" />
      <rect x="7" y="8" width="18" height="2.5" fill="#ffffff" />
      <path
        d="M8.5 18.5 13.5 23.5 24 13"
        fill="none"
        stroke="#ffffff"
        strokeWidth="3"
        strokeLinecap="square"
      />
    </svg>
  );
}

export function BrandLogo({ className, inverted = false }: { className?: string; inverted?: boolean }) {
  return (
    <span className={cn("inline-flex items-center gap-2.5", className)}>
      <BrandMark />
      <span
        className={cn(
          "font-serif text-[1.375rem] leading-none font-semibold tracking-tight",
          inverted ? "text-white" : "text-ink-900",
        )}
      >
        {BRAND.name}
      </span>
      <span className="sr-only">{BRAND.longName}</span>
    </span>
  );
}

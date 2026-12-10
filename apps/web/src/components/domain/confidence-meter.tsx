import { cn, formatPercent } from "@/lib/utils";

/**
 * Confidence meter: a thin bar with a tick at the routing threshold. The fill is ember above the
 * threshold and amber below it, and the number is always printed — the bar is never the only cue.
 * v1 confidence is a heuristic routing score, not a calibrated probability (see LLD agent-harness).
 */
export function ConfidenceMeter({
  value,
  threshold = 0.9,
  size = "md",
  className,
}: {
  value: number | null;
  threshold?: number;
  size?: "sm" | "md";
  className?: string;
}) {
  if (value === null) {
    return <span className={cn("text-xs text-ink-500", className)}>Pending</span>;
  }
  const above = value >= threshold;
  return (
    <div
      className={cn("flex items-center gap-2", className)}
      role="meter"
      aria-valuemin={0}
      aria-valuemax={1}
      aria-valuenow={Number(value.toFixed(2))}
      aria-label={`Confidence ${formatPercent(value)}, ${above ? "at or above" : "below"} the ${formatPercent(threshold)} review threshold`}
    >
      <div className={cn("relative w-full min-w-12 bg-surface", size === "sm" ? "h-1.5" : "h-2")}>
        <div
          className={cn("h-full", above ? "bg-ember-600" : "bg-warning-600")}
          style={{ width: `${Math.round(value * 100)}%` }}
        />
        <span
          aria-hidden="true"
          className="absolute -top-1 -bottom-1 w-px bg-ink-900"
          style={{ left: `${Math.round(threshold * 100)}%` }}
        />
      </div>
      <span className={cn("tabular shrink-0 font-semibold text-ink-900", size === "sm" ? "text-xs" : "text-sm")}>
        {formatPercent(value)}
      </span>
    </div>
  );
}

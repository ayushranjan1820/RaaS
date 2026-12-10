import { ArrowDownRight, ArrowUpRight } from "lucide-react";
import { cn } from "@/lib/utils";

/**
 * KPI stat tile: label, headline number (sans, tabular), delta with direction icon, optional
 * sparkline in a muted hue. A sparkline is decoration for the trend — the number is the message.
 */
export function StatTile({
  label,
  value,
  unit,
  delta,
  deltaLabel,
  goodDirection = "up",
  context,
  trend,
}: {
  label: string;
  value: string;
  unit?: string;
  delta?: number;
  deltaLabel?: string;
  goodDirection?: "up" | "down";
  context?: string;
  trend?: number[];
}) {
  const improving = delta === undefined ? undefined : goodDirection === "up" ? delta >= 0 : delta <= 0;
  const DeltaIcon = delta !== undefined && delta < 0 ? ArrowDownRight : ArrowUpRight;
  return (
    <div className="flex flex-col gap-3 border border-line bg-canvas p-5">
      <p className="text-[0.8125rem] font-medium text-ink-700">{label}</p>
      <div className="flex items-end justify-between gap-3">
        <p className="tabular text-[2rem] leading-none font-semibold tracking-tight text-ink-950">
          {value}
          {unit ? <span className="ml-1 text-base font-medium text-ink-500">{unit}</span> : null}
        </p>
        {trend && trend.length > 1 ? <Sparkline values={trend} /> : null}
      </div>
      {delta !== undefined || context ? (
        <p className="flex items-center gap-1.5 text-xs text-ink-500">
          {delta !== undefined ? (
            <span
              className={cn(
                "inline-flex items-center gap-0.5 font-semibold",
                improving ? "text-success-700" : "text-danger-700",
              )}
            >
              <DeltaIcon aria-hidden="true" className="size-3.5" />
              {deltaLabel}
            </span>
          ) : null}
          {context ? <span>{context}</span> : null}
        </p>
      ) : null}
    </div>
  );
}

function Sparkline({ values }: { values: number[] }) {
  const width = 88;
  const height = 28;
  const min = Math.min(...values);
  const max = Math.max(...values);
  const span = max - min || 1;
  const points = values.map((v, i) => {
    const x = (i / (values.length - 1)) * (width - 4) + 2;
    const y = height - 2 - ((v - min) / span) * (height - 4);
    return [x, y] as const;
  });
  const d = points.map(([x, y], i) => `${i === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`).join(" ");
  const last = points[points.length - 1];
  return (
    <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} aria-hidden="true" className="shrink-0">
      <path d={d} fill="none" stroke="var(--color-ember-300)" strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
      {last ? <circle cx={last[0]} cy={last[1]} r={2.5} fill="var(--color-ember-600)" /> : null}
    </svg>
  );
}

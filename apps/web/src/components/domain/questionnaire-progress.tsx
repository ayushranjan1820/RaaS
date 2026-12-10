import type { Questionnaire } from "@/lib/api/types";
import { cn, formatPercent } from "@/lib/utils";

const SEGMENTS = [
  { key: "approved", label: "Approved", className: "bg-ink-900" },
  { key: "ready", label: "Ready", className: "bg-ember-600" },
  { key: "needsReview", label: "Needs review", className: "bg-warning-600" },
  { key: "inProgress", label: "In progress", className: "bg-ink-300" },
] as const;

/** Part-to-whole progress for a questionnaire: four labelled segments with a legend (never color alone). */
export function QuestionnaireProgress({
  totals,
  showLegend = true,
  className,
}: {
  totals: Questionnaire["totals"];
  showLegend?: boolean;
  className?: string;
}) {
  const total = Math.max(totals.questions, 1);
  const done = (totals.approved + totals.ready) / total;
  return (
    <div className={cn("flex flex-col gap-2", className)}>
      <div className="flex items-baseline justify-between gap-3 text-xs">
        <span className="text-ink-700">
          <span className="tabular font-semibold text-ink-950">{formatPercent(done)}</span> answered
        </span>
        <span className="tabular text-ink-500">{totals.questions} questions</span>
      </div>
      <div
        className="flex h-2 w-full gap-[2px] bg-surface"
        role="img"
        aria-label={SEGMENTS.map((s) => `${totals[s.key]} ${s.label.toLowerCase()}`).join(", ")}
      >
        {SEGMENTS.map((s) =>
          totals[s.key] > 0 ? (
            <span key={s.key} className={s.className} style={{ width: `${(totals[s.key] / total) * 100}%` }} />
          ) : null,
        )}
      </div>
      {showLegend ? (
        <ul className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-ink-700">
          {SEGMENTS.map((s) => (
            <li key={s.key} className="flex items-center gap-1.5">
              <span className={cn("size-2", s.className)} aria-hidden="true" />
              {s.label} <span className="tabular font-semibold text-ink-900">{totals[s.key]}</span>
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

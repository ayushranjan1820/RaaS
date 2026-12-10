import { AlertOctagon, CheckCircle2, FileText } from "lucide-react";
import type { Citation, Evidence } from "@/lib/api/types";
import { cn, formatRelative } from "@/lib/utils";

const CONNECTOR_NAME: Record<Evidence["connector"], string> = {
  entra: "Entra ID",
  github: "GitHub",
  azure: "Azure",
};

/** Citation chip, e.g. "[1] SOC 2 · CC6.1 · p.42". Opens the source pane. */
export function CitationChip({
  index,
  citation,
  active,
  onSelect,
}: {
  index: number;
  citation: Citation;
  active?: boolean;
  onSelect?: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onSelect}
      aria-pressed={active}
      className={cn(
        "inline-flex max-w-full items-center gap-1.5 rounded-sm border px-2 py-1 text-left text-xs transition-colors",
        active
          ? "border-ember-600 bg-ember-50 text-ink-950"
          : "border-line bg-canvas text-ink-800 hover:border-ink-400",
      )}
    >
      <span className="tabular font-mono text-[0.6875rem] font-semibold text-ember-700">[{index}]</span>
      <FileText aria-hidden="true" className="size-3.5 shrink-0 text-ink-500" />
      <span className="truncate">
        {citation.documentTitle} · <span className="font-mono text-[0.6875rem]">{citation.locator}</span>
      </span>
      {citation.verified ? (
        <CheckCircle2 aria-label="Quote verified in source" className="size-3.5 shrink-0 text-success-700" />
      ) : null}
    </button>
  );
}

/** Live evidence from a connected system, with agreement state as icon + text. */
export function EvidenceCard({ evidence }: { evidence: Evidence }) {
  return (
    <div
      className={cn(
        "flex gap-3 border-l-[3px] bg-surface px-3.5 py-3",
        evidence.agrees ? "border-success-700" : "border-danger-700",
      )}
    >
      {evidence.agrees ? (
        <CheckCircle2 aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-success-700" />
      ) : (
        <AlertOctagon aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-danger-700" />
      )}
      <div className="flex min-w-0 flex-col gap-1">
        <p className="text-sm font-semibold text-ink-900">
          {evidence.agrees ? "Live check agrees" : "Live check disagrees"} · {evidence.claim}
        </p>
        <p className="text-sm text-ink-700">{evidence.value}</p>
        <p className="text-xs text-ink-500">
          {CONNECTOR_NAME[evidence.connector]} · <span className="font-mono">{evidence.tool}</span> · checked{" "}
          {formatRelative(evidence.checkedAt)}
        </p>
      </div>
    </div>
  );
}

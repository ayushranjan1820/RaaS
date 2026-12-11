"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, FileCheck2, Loader2, Play, Settings2, Square, TriangleAlert } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import {
  type EstimateWire,
  type ExportWire,
  money,
  type QuestionnaireWire,
  type RunWire,
} from "@/lib/api/questionnaire-wire";
import { problemMessage } from "@/lib/api/wire";
import { cn, formatCurrency } from "@/lib/utils";

async function getJson<T>(url: string): Promise<T> {
  const res = await fetch(url, { cache: "no-store" });
  if (!res.ok) throw new Error(await problemMessage(res, `Request failed (${res.status})`));
  return (await res.json()) as T;
}

async function postJson<T>(url: string, body: unknown): Promise<T> {
  const res = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) throw new Error(await problemMessage(res, `Request failed (${res.status})`));
  return (await res.json()) as T;
}

const RUNNABLE = new Set(["ready", "in_review", "completed", "exported", "failed"]);

/**
 * Run and export controls for one questionnaire (live API). Estimates before running, starts and
 * cancels runs, and builds an export of the original file with the approved answers filled in.
 */
export function RunPanel({
  questionnaire,
  canRun,
}: {
  questionnaire: QuestionnaireWire;
  canRun: boolean;
}) {
  const router = useRouter();
  const client = useQueryClient();
  const base = `/api/v1/questionnaires/${encodeURIComponent(questionnaire.id)}`;
  const [scope, setScope] = useState<"unanswered" | "all">("unanswered");

  const runs = useQuery({
    queryKey: ["runs", questionnaire.id],
    queryFn: () => getJson<RunWire[]>(`${base}/runs`),
    refetchInterval: (query) => (query.state.data?.some((r) => r.status === "running") ? 3000 : false),
  });
  const active = runs.data?.find((r) => r.status === "running") ?? null;
  const last = runs.data?.[0] ?? null;

  const runnable = RUNNABLE.has(questionnaire.status) && questionnaire.structure_confirmed;
  const estimate = useQuery({
    queryKey: ["estimate", questionnaire.id, scope, questionnaire.updated_at],
    queryFn: () => getJson<EstimateWire>(`${base}/estimate?scope=${scope}`),
    enabled: canRun && runnable && !active,
  });

  const start = useMutation({
    mutationFn: () => postJson<RunWire>(`${base}/runs`, { scope }),
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: ["runs", questionnaire.id] });
      router.refresh();
    },
  });
  const cancel = useMutation({
    mutationFn: (runId: string) => postJson<RunWire>(`/api/v1/runs/${encodeURIComponent(runId)}/cancel`, {}),
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: ["runs", questionnaire.id] });
      router.refresh();
    },
  });

  const exports = useQuery({
    queryKey: ["exports", questionnaire.id],
    queryFn: () => getJson<ExportWire[]>(`${base}/exports`),
    refetchInterval: (query) =>
      query.state.data?.some((e) => e.status === "queued" || e.status === "running") ? 2000 : false,
  });
  const latestExport = exports.data?.[0] ?? null;
  const exporting = latestExport?.status === "queued" || latestExport?.status === "running";
  const startExport = useMutation({
    mutationFn: (includeUnapproved: boolean) =>
      postJson<ExportWire>(`${base}/exports`, { include_unapproved: includeUnapproved }),
    onSuccess: () => client.invalidateQueries({ queryKey: ["exports", questionnaire.id] }),
  });

  const t = questionnaire.totals;
  const done = t.approved + t.skipped;
  const allSignedOff = t.questions > 0 && done === t.questions;

  return (
    <section aria-label="Run and export" className="grid gap-4 border border-line bg-canvas p-5 lg:grid-cols-2">
      <div className="flex flex-col gap-3">
        <h2 className="font-sans text-xs font-semibold tracking-[0.08em] text-ink-500 uppercase">Drafting run</h2>
        {!questionnaire.structure_confirmed ? (
          <div className="flex flex-col items-start gap-2">
            <p className="text-sm text-ink-700">Confirm which columns hold the questions and answers before drafting.</p>
            <Button asChild variant="primary">
              <Link href={`/questionnaires/${questionnaire.id}/mapping`}>
                <Settings2 aria-hidden="true" /> Review mapping
              </Link>
            </Button>
          </div>
        ) : active ? (
          <div className="flex flex-col gap-2" aria-live="polite">
            <p className="flex items-center gap-2 text-sm text-ink-800">
              <Loader2 aria-hidden="true" className="size-4 animate-spin text-ember-700 motion-reduce:animate-none" />
              Drafting {active.completed + active.failed} of {active.total} questions · spent{" "}
              <span className="tabular">{formatCurrency(money(active.spent_usd))}</span> of{" "}
              <span className="tabular">{formatCurrency(money(active.budget_usd))}</span>
            </p>
            <div className="h-1.5 w-full bg-surface" aria-hidden="true">
              <div
                className="h-full bg-ember-600 transition-[width]"
                style={{ width: `${active.total ? ((active.completed + active.failed) / active.total) * 100 : 0}%` }}
              />
            </div>
            {canRun ? (
              <Button variant="subtle" size="sm" className="self-start" onClick={() => cancel.mutate(active.id)} disabled={cancel.isPending}>
                <Square aria-hidden="true" /> Cancel run
              </Button>
            ) : null}
          </div>
        ) : (
          <div className="flex flex-col gap-3">
            {last ? (
              <p className="text-sm text-ink-700">
                Last run {last.status}: {last.completed} answered, {last.failed} failed, spent{" "}
                <span className="tabular">{formatCurrency(money(last.spent_usd))}</span>.
                {last.error ? <span className="text-danger-700"> {last.error}</span> : null}
              </p>
            ) : null}
            {canRun ? (
              <>
                <fieldset className="flex flex-wrap gap-4 text-sm text-ink-800">
                  <legend className="sr-only">Which questions to draft</legend>
                  {(
                    [
                      ["unanswered", "Unanswered and failed"],
                      ["all", "Redraft everything not approved"],
                    ] as const
                  ).map(([value, label]) => (
                    <label key={value} className="flex items-center gap-2">
                      <input type="radio" name="scope" value={value} checked={scope === value} onChange={() => setScope(value)} />
                      {label}
                    </label>
                  ))}
                </fieldset>
                {estimate.data?.questions === 0 ? (
                  <p className="text-sm text-ink-700">
                    Nothing left to draft in this scope.
                    {scope === "unanswered" ? " Choose “Redraft everything not approved” to draft again." : ""}
                  </p>
                ) : estimate.data ? (
                  <p className="text-sm text-ink-700">
                    <span className="tabular font-semibold text-ink-950">{estimate.data.questions}</span> questions (
                    {estimate.data.unique} unique) · about{" "}
                    <span className="tabular font-semibold text-ink-950">{formatCurrency(money(estimate.data.estimate_usd))}</span> and{" "}
                    {estimate.data.minutes} min · budget cap {formatCurrency(money(estimate.data.suggested_budget_usd))}
                  </p>
                ) : estimate.isError ? (
                  <p className="text-sm text-danger-700">{estimate.error.message}</p>
                ) : null}
                <Button
                  className="self-start"
                  onClick={() => start.mutate()}
                  disabled={!runnable || start.isPending || estimate.data?.questions === 0}
                >
                  {start.isPending ? <Loader2 aria-hidden="true" className="animate-spin motion-reduce:animate-none" /> : <Play aria-hidden="true" />}
                  Draft answers
                </Button>
                {start.isError ? (
                  <p role="alert" className="text-sm text-danger-700">
                    {start.error.message}
                  </p>
                ) : null}
              </>
            ) : (
              <p className="text-xs text-ink-500">Your role can follow runs but not start them.</p>
            )}
          </div>
        )}
      </div>

      <div className="flex flex-col gap-3 lg:border-l lg:border-line lg:pl-5">
        <h2 className="font-sans text-xs font-semibold tracking-[0.08em] text-ink-500 uppercase">Export</h2>
        <p className="text-sm text-ink-700">
          <span className="tabular font-semibold text-ink-950">{done}</span> of {t.questions} signed off. The export fills only the
          answer cells of your original {questionnaire.format.toUpperCase()}; everything else stays byte for byte.
        </p>
        {latestExport ? <ExportStatus item={latestExport} /> : null}
        {canRun ? (
          <div className="flex flex-wrap gap-2">
            <Button
              variant={allSignedOff ? "primary" : "secondary"}
              onClick={() => startExport.mutate(false)}
              disabled={startExport.isPending || exporting || t.questions === 0}
              title={allSignedOff ? undefined : "Answers not yet approved are left blank (or blocked if sign-off is required)"}
            >
              <Download aria-hidden="true" /> Export {questionnaire.format.toUpperCase()}
            </Button>
            {!allSignedOff ? (
              <Button variant="ghost" onClick={() => startExport.mutate(true)} disabled={startExport.isPending || exporting}>
                Draft export (include unapproved)
              </Button>
            ) : null}
          </div>
        ) : null}
        {startExport.isError ? (
          <p role="alert" className="text-sm text-danger-700">
            {startExport.error.message}
          </p>
        ) : null}
      </div>
    </section>
  );
}

function ExportStatus({ item }: { item: ExportWire }) {
  if (item.status === "ready") {
    return (
      <div className="flex flex-wrap items-center gap-3 border border-line bg-surface-warm px-4 py-3 text-sm">
        <FileCheck2 aria-hidden="true" className="size-4 text-success-700" />
        <span className="text-ink-800">
          {item.filename} · {item.cells_written} cells written
          {item.include_unapproved ? " · draft (includes unapproved answers)" : ""}
          {item.skipped.length ? ` · ${item.skipped.length} skipped` : ""}
        </span>
        <a
          href={`/api/v1/exports/${encodeURIComponent(item.id)}/download`}
          className="font-semibold text-ember-700 hover:underline"
          download
        >
          Download
        </a>
      </div>
    );
  }
  const failed = item.status === "failed";
  return (
    <p className={cn("flex items-center gap-2 text-sm", failed ? "text-danger-700" : "text-ink-700")} aria-live="polite">
      {failed ? (
        <TriangleAlert aria-hidden="true" className="size-4" />
      ) : (
        <Loader2 aria-hidden="true" className="size-4 animate-spin motion-reduce:animate-none" />
      )}
      {failed ? `Export failed: ${item.error ?? "unknown error"}` : "Building the export…"}
    </p>
  );
}

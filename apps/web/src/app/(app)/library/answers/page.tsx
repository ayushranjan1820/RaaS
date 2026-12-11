import { AlertTriangle, Search } from "lucide-react";
import type { Metadata } from "next";
import Link from "next/link";
import { ClassificationBadge } from "@/components/domain/status";
import { PageHeader } from "@/components/layout/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { api, apiMode } from "@/lib/api/client";
import { formatDate } from "@/lib/utils";

export const metadata: Metadata = { title: "Answer library" };

export default async function AnswerLibraryPage({ searchParams }: { searchParams: Promise<{ q?: string }> }) {
  const { q } = await searchParams;
  const needle = q?.trim().toLowerCase() ?? "";
  // Live: the API searches (within what this viewer may read); mock: filter the fixtures here.
  const live = apiMode() === "live";
  const library = await api.library(live ? q?.trim() || undefined : undefined);
  const results = needle && !live
    ? library.filter((a) =>
        [a.question, a.answer, ...a.topics, ...a.frameworks].some((field) => field.toLowerCase().includes(needle)),
      )
    : library;
  const stale = library.filter((a) => a.status === "stale").length;

  return (
    <>
      <PageHeader
        eyebrow="Knowledge"
        title="Answer library"
        description="Approved answers, reused only when the question means the same thing and every source is still current. Each answer inherits the strictest classification of its sources."
      />

      <form method="get" role="search" className="flex max-w-xl gap-2">
        <div className="relative flex-1">
          <Search aria-hidden="true" className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-ink-500" />
          <Input name="q" defaultValue={q} aria-label="Search the answer library" placeholder="Search questions, answers, frameworks" className="pl-9" />
        </div>
        <Button type="submit" variant="secondary">
          Search
        </Button>
      </form>

      <div className="flex flex-wrap items-center gap-3 text-sm text-ink-700">
        <span>
          <span className="tabular font-semibold text-ink-950">{results.length}</span> of {library.length} answers
          {needle ? (
            <>
              {" "}
              matching “{q}” ·{" "}
              <Link href="/library/answers" className="text-ember-700 hover:underline">
                Clear
              </Link>
            </>
          ) : null}
        </span>
        {stale > 0 ? (
          <Badge tone="warning">
            <AlertTriangle aria-hidden="true" className="size-3.5" /> {stale} stale — a source changed
          </Badge>
        ) : null}
      </div>

      <ul className="flex flex-col gap-4">
        {results.map((a) => (
          <li key={a.id}>
            <article className="relative flex flex-col gap-3 border border-line bg-canvas p-6">
              <div className="flex flex-wrap items-center gap-2">
                <ClassificationBadge value={a.classification} />
                {a.status === "stale" ? (
                  <Badge tone="warning">
                    <AlertTriangle aria-hidden="true" className="size-3.5" /> Stale
                  </Badge>
                ) : a.status === "archived" ? (
                  <Badge tone="neutral">Archived</Badge>
                ) : (
                  <Badge tone="success">Active</Badge>
                )}
                {a.topics.map((t) => (
                  <Badge key={t} tone="neutral">
                    {t}
                  </Badge>
                ))}
              </div>
              <h2 className="text-lg leading-snug text-ink-950">{a.question}</h2>
              <p className="text-[0.9375rem] leading-relaxed text-ink-800">
                {a.shortValue ? <span className="mr-2 font-semibold text-ink-950">{a.shortValue}.</span> : null}
                {a.answer.replace(/^(Yes|No)\.\s*/, "")}
              </p>
              {a.staleReason ? (
                <p className="border-l-[3px] border-warning-600 bg-warning-50 px-3 py-2 text-sm text-ink-800">{a.staleReason}</p>
              ) : null}
              <div className="flex flex-wrap items-center gap-x-5 gap-y-1 border-t border-line pt-3 text-xs text-ink-500">
                {a.frameworks.length ? <span className="font-mono">{a.frameworks.join(" · ")}</span> : null}
                {a.usedCount !== undefined ? (
                  <span>
                    Reused <span className="tabular font-semibold text-ink-800">{a.usedCount}</span> times
                  </span>
                ) : null}
                {a.version !== undefined ? <span>Version {a.version}</span> : null}
                <span>
                  Approved {a.approvedBy ? `by ${a.approvedBy} ` : ""}on {formatDate(a.approvedAt)}
                </span>
              </div>
            </article>
          </li>
        ))}
      </ul>
      {results.length === 0 ? (
        <p className="border border-dashed border-line p-12 text-center text-sm text-ink-500">
          No approved answers match. New answers are added here when reviewers approve them.
        </p>
      ) : null}
    </>
  );
}

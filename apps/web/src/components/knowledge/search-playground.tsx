"use client";

import { AlertTriangle, CalendarX2, CheckCircle2, Loader2, Search, ShieldAlert, Sparkles } from "lucide-react";
import { type FormEvent, useEffect, useId, useState } from "react";
import { ClassificationBadge } from "@/components/domain/status";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input, Label, Select } from "@/components/ui/input";
import { Switch } from "@/components/ui/misc";
import type { Classification, Passage, SearchHit, SearchResponse } from "@/lib/api/types";
import { type ChunkWire, problemMessage, type SearchOutWire, toPassage, toSearchResponse } from "@/lib/api/wire";
import { highlightSegments } from "@/lib/highlight";
import { CLASSIFICATION_LABEL, DOCUMENT_KIND_LABEL } from "@/lib/labels";
import { cn, formatDate } from "@/lib/utils";
import { CLASSIFICATIONS } from "./fields";

export const EXAMPLE_QUERIES = [
  "Is customer data encrypted at rest?",
  "How quickly is access revoked for leavers?",
  "What are your RPO and RTO targets?",
];

function Highlighted({ text, query }: { text: string; query: string }) {
  return (
    <>
      {highlightSegments(text, query).map((s, i) =>
        s.match ? (
          <mark key={i} className="rounded-xs bg-ember-100 text-ink-950">
            {s.text}
          </mark>
        ) : (
          <span key={i}>{s.text}</span>
        ),
      )}
    </>
  );
}

function pageLabel(p: Pick<Passage, "pageStart" | "pageEnd">): string | null {
  if (p.pageStart === null) return null;
  return p.pageEnd !== null && p.pageEnd !== p.pageStart ? `pp. ${p.pageStart}–${p.pageEnd}` : `p. ${p.pageStart}`;
}

function PassageFlags({ passage }: { passage: Passage }) {
  return (
    <span className="flex flex-wrap items-center gap-1.5">
      <ClassificationBadge value={passage.classification} />
      {passage.controlId ? <Badge tone="outline" className="font-mono">{passage.controlId}</Badge> : null}
      {passage.exceptionNoted ? (
        <Badge tone="warning">
          <ShieldAlert aria-hidden="true" className="size-3.5" /> Exception noted
        </Badge>
      ) : null}
      {passage.expired ? (
        <Badge tone="danger">
          <CalendarX2 aria-hidden="true" className="size-3.5" /> Expired source
        </Badge>
      ) : null}
    </span>
  );
}

/** Response of POST /answer-preview (apps/api/src/raas_api/routers/answers.py). */
interface AnswerPreviewWire {
  question: string;
  short_value: string | null;
  answer: string;
  insufficient_evidence: boolean;
  assumptions: string[];
  flags: string[];
  citations: {
    ref: string;
    chunk_id: string | null;
    document_title: string | null;
    locator: string | null;
    quote: string;
    valid: boolean;
    reason: string;
  }[];
  usage: { provider: string; model: string; fell_back: boolean; cost_usd: string };
  took_ms: number;
}

function DraftAnswer({ draft }: { draft: AnswerPreviewWire }) {
  return (
    <section aria-label="Drafted answer" className="flex flex-col gap-4 border border-line bg-canvas p-5">
      <div className="flex flex-wrap items-center gap-3">
        <h2 className="font-sans text-xs font-semibold tracking-[0.08em] text-ink-500 uppercase">Drafted answer</h2>
        {draft.insufficient_evidence ? (
          <Badge tone="warning">
            <AlertTriangle aria-hidden="true" className="size-3.5" /> Insufficient evidence: the draft abstains
          </Badge>
        ) : null}
        {draft.flags
          .filter((f) => f !== "insufficient_evidence")
          .map((f) => (
            <Badge key={f} tone="outline">
              {f.replaceAll("_", " ")}
            </Badge>
          ))}
      </div>
      <p className="text-[0.9375rem] leading-relaxed text-ink-800">
        {draft.short_value ? <span className="mr-2 font-semibold text-ink-950">{draft.short_value}.</span> : null}
        {draft.answer}
      </p>
      {draft.citations.length ? (
        <ol className="flex flex-col gap-2">
          {draft.citations.map((c, i) => (
            <li key={`${c.ref}-${i}`} className="flex flex-col gap-1 border-l-[3px] border-ember-600 bg-surface-warm px-3 py-2 text-sm">
              <span className="flex flex-wrap items-center gap-2 text-xs text-ink-500">
                <span className="font-mono">[{c.ref}]</span>
                <span className="font-semibold text-ink-800">{c.document_title ?? "Unknown source"}</span>
                {c.locator ? <span className="font-mono">{c.locator}</span> : null}
                {c.valid ? (
                  <span className="flex items-center gap-1 text-success-700">
                    <CheckCircle2 aria-hidden="true" className="size-3.5" /> verified
                  </span>
                ) : (
                  <span className="flex items-center gap-1 text-warning-800">
                    <AlertTriangle aria-hidden="true" className="size-3.5" /> {c.reason.replaceAll("_", " ")}
                  </span>
                )}
              </span>
              <q className="font-serif text-ink-800">{c.quote}</q>
            </li>
          ))}
        </ol>
      ) : null}
      {draft.assumptions.length ? (
        <p className="text-xs text-ink-500">Assumptions: {draft.assumptions.join(" · ")}</p>
      ) : null}
      <p className="text-xs text-ink-500">
        {draft.usage.model}
        {draft.usage.fell_back ? " (fallback)" : ""} · ${Number.parseFloat(draft.usage.cost_usd).toFixed(4)} · {draft.took_ms} ms
      </p>
    </section>
  );
}

/**
 * Retrieval playground: runs POST /search exactly as the agent will (hybrid + rerank + server-side
 * access scope) and opens each hit through GET /chunks/{id}, the endpoint citations resolve through.
 */
export function SearchPlayground() {
  const id = useId();
  const [query, setQuery] = useState("");
  const [limit, setLimit] = useState(8);
  const [maxClassification, setMaxClassification] = useState<Classification | "">("");
  const [external, setExternal] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [response, setResponse] = useState<SearchResponse | null>(null);
  const [selected, setSelected] = useState<SearchHit | null>(null);
  const [draft, setDraft] = useState<AnswerPreviewWire | null>(null);
  const [drafting, setDrafting] = useState(false);

  async function draftAnswer() {
    const text = query.trim();
    if (text.length < 3) return setError("Enter a question to draft an answer for.");
    setDrafting(true);
    setError(null);
    setDraft(null);
    try {
      const res = await fetch("/api/v1/answer-preview", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question: text, external, max_classification: maxClassification || null }),
      });
      if (!res.ok) {
        setError(await problemMessage(res, `Drafting failed (${res.status}).`));
        return;
      }
      setDraft((await res.json()) as AnswerPreviewWire);
    } catch {
      setError("Drafting failed: the server could not be reached.");
    } finally {
      setDrafting(false);
    }
  }

  async function run(q: string) {
    const text = q.trim();
    if (!text) return setError("Enter a question to search for.");
    setBusy(true);
    setError(null);
    try {
      const res = await fetch("/api/v1/search", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ query: text, limit, max_classification: maxClassification || null, external }),
      });
      if (!res.ok) {
        setError(await problemMessage(res, `Search failed (${res.status}).`));
        return;
      }
      const out = toSearchResponse((await res.json()) as SearchOutWire);
      setResponse(out);
      setSelected(out.results[0] ?? null);
    } catch {
      setError("Search failed: the server could not be reached.");
    } finally {
      setBusy(false);
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    void run(query);
  }

  return (
    <div className="flex flex-col gap-6">
      <form onSubmit={submit} role="search" aria-label="Search the knowledge base" className="flex flex-col gap-4 border border-line p-5">
        <div className="flex flex-col gap-1.5">
          <Label htmlFor={`${id}-q`}>Question</Label>
          <div className="flex flex-col gap-2 sm:flex-row">
            <Input
              id={`${id}-q`}
              value={query}
              maxLength={1000}
              placeholder="e.g. Is customer data encrypted at rest?"
              onChange={(e) => setQuery(e.target.value)}
            />
            <Button type="submit" disabled={busy} className="shrink-0">
              {busy ? <Loader2 aria-hidden="true" className="animate-spin motion-reduce:animate-none" /> : <Search aria-hidden="true" />}
              Search
            </Button>
            <Button type="button" variant="secondary" disabled={drafting} className="shrink-0" onClick={() => void draftAnswer()}>
              {drafting ? <Loader2 aria-hidden="true" className="animate-spin motion-reduce:animate-none" /> : <Sparkles aria-hidden="true" />}
              Draft answer
            </Button>
          </div>
        </div>
        <div className="flex flex-wrap items-end gap-x-6 gap-y-4">
          <div className="flex flex-col gap-1.5">
            <Label htmlFor={`${id}-limit`}>Results</Label>
            <Select id={`${id}-limit`} value={limit} onChange={(e) => setLimit(Number(e.target.value))} className="w-24">
              {[5, 8, 12, 20].map((n) => (
                <option key={n} value={n}>
                  {n}
                </option>
              ))}
            </Select>
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor={`${id}-max`}>Highest classification</Label>
            <Select
              id={`${id}-max`}
              value={maxClassification}
              onChange={(e) => setMaxClassification(e.target.value as Classification | "")}
              className="w-44"
            >
              <option value="">Any I can see</option>
              {CLASSIFICATIONS.map((c) => (
                <option key={c} value={c}>
                  Up to {CLASSIFICATION_LABEL[c]}
                </option>
              ))}
            </Select>
          </div>
          <div className="flex items-center gap-3 pb-2">
            <Switch id={`${id}-external`} checked={external} onCheckedChange={setExternal} aria-describedby={`${id}-external-hint`} />
            <div className="flex flex-col">
              <Label htmlFor={`${id}-external`}>Questionnaire preview</Label>
              <span id={`${id}-external-hint`} className="text-xs text-ink-500">
                Only disclosable groups and unexpired sources, as a questionnaire run sees them.
              </span>
            </div>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2 text-xs text-ink-500">
          <span>Try:</span>
          {EXAMPLE_QUERIES.map((q) => (
            <button
              key={q}
              type="button"
              className="rounded-xs border border-line px-2 py-1 text-ink-700 hover:border-ink-400 hover:bg-surface"
              onClick={() => {
                setQuery(q);
                void run(q);
              }}
            >
              {q}
            </button>
          ))}
        </div>
      </form>

      {error ? (
        <p role="alert" className="flex items-center gap-2 border border-danger-700/20 bg-danger-50 px-4 py-3 text-sm font-medium text-danger-700">
          <AlertTriangle aria-hidden="true" className="size-4" /> {error}
        </p>
      ) : null}

      {draft ? <DraftAnswer draft={draft} /> : null}

      <p role="status" aria-live="polite" className="text-sm text-ink-600">
        {response
          ? `${response.results.length} ${response.results.length === 1 ? "passage" : "passages"} from ${response.candidates} candidates · ${
              response.reranked ? "reranked" : "fused ranking (reranker off)"
            } · ${response.tookMs} ms`
          : ""}
      </p>

      {response && response.results.length === 0 ? (
        <div className="border border-dashed border-line-strong px-6 py-10 text-center">
          <p className="font-semibold text-ink-900">No passages matched</p>
          <p className="mt-1 text-sm text-ink-600">
            Try other wording, widen the classification, or check that the document is indexed and shared with your groups.
          </p>
        </div>
      ) : null}

      {response && response.results.length > 0 ? (
        <div className="grid gap-6 xl:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
          <ol aria-label="Search results" className="flex flex-col gap-3">
            {response.results.map((hit, i) => {
              const active = selected?.chunkId === hit.chunkId;
              const page = pageLabel(hit);
              return (
                <li key={hit.chunkId}>
                  <button
                    type="button"
                    aria-pressed={active}
                    onClick={() => setSelected(hit)}
                    className={cn(
                      "flex w-full flex-col gap-2 border border-line bg-canvas p-4 text-left transition-colors hover:border-ink-400",
                      active && "border-ember-600 bg-ember-50/40",
                    )}
                  >
                    <span className="flex items-start justify-between gap-3">
                      <span className="flex flex-col gap-0.5">
                        <span className="text-sm font-semibold text-ink-950">
                          <span className="tabular mr-2 text-ink-500">[{i + 1}]</span>
                          {hit.documentTitle}
                        </span>
                        <span className="text-xs text-ink-500">
                          {[hit.headingPath.join(" › "), page].filter(Boolean).join(" · ")}
                        </span>
                      </span>
                      <span className="tabular shrink-0 text-xs text-ink-500" title="Relevance score">
                        {(hit.rerankScore ?? hit.score).toFixed(3)}
                      </span>
                    </span>
                    <span className="line-clamp-3 text-sm leading-relaxed text-ink-800">
                      <Highlighted text={hit.text} query={response.query} />
                    </span>
                    <PassageFlags passage={hit} />
                  </button>
                </li>
              );
            })}
          </ol>
          {selected ? <PassageViewer key={selected.chunkId} hit={selected} query={response.query} /> : null}
        </div>
      ) : null}
    </div>
  );
}

/** Loads the passage through GET /chunks/{id}, which re-checks the viewer's access, as citations do. */
function PassageViewer({ hit, query }: { hit: SearchHit; query: string }) {
  const [passage, setPassage] = useState<Passage | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    fetch(`/api/v1/chunks/${encodeURIComponent(hit.chunkId)}`, { signal: controller.signal })
      .then(async (res) => {
        if (!res.ok) throw new Error(await problemMessage(res, `Could not load the passage (${res.status}).`));
        setPassage(toPassage((await res.json()) as ChunkWire));
      })
      .catch((err: unknown) => {
        if (!controller.signal.aborted) setError(err instanceof Error ? err.message : "Could not load the passage.");
      });
    return () => controller.abort();
  }, [hit.chunkId]);

  const page = pageLabel(hit);
  return (
    <aside aria-label="Passage" className="flex flex-col gap-4 self-start border border-line bg-canvas p-5 xl:sticky xl:top-24">
      <div className="flex flex-col gap-1">
        <p className="eyebrow">{DOCUMENT_KIND_LABEL[hit.documentKind]}</p>
        <h2 className="text-xl text-ink-900">{hit.documentTitle}</h2>
        <p className="text-xs text-ink-500">
          {[`v${hit.docVersion}`, hit.headingPath.join(" › "), page, `passage ${hit.ordinal + 1}`].filter(Boolean).join(" · ")}
        </p>
      </div>
      <PassageFlags passage={passage ?? hit} />
      {error ? (
        <p role="alert" className="text-sm font-medium text-danger-700">
          {error}
        </p>
      ) : passage ? (
        <blockquote className="border-l-2 border-ember-600 pl-4 text-[0.9375rem] leading-relaxed whitespace-pre-line text-ink-900">
          <Highlighted text={passage.text} query={query} />
        </blockquote>
      ) : (
        <p className="flex items-center gap-2 text-sm text-ink-500">
          <Loader2 aria-hidden="true" className="size-4 animate-spin motion-reduce:animate-none" /> Loading passage…
        </p>
      )}
      {passage?.validUntil ? (
        <p className="text-xs text-ink-500">
          Source valid until {formatDate(passage.validUntil)}
          {passage.tscRefs.length ? ` · Trust Services Criteria ${passage.tscRefs.join(", ")}` : ""}
        </p>
      ) : passage?.tscRefs.length ? (
        <p className="text-xs text-ink-500">Trust Services Criteria {passage.tscRefs.join(", ")}</p>
      ) : null}
    </aside>
  );
}

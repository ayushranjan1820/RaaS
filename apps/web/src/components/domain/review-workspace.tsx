"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { AlertTriangle, BookOpenCheck, Check, FileSearch, Info, Pencil, Search, SkipForward, X } from "lucide-react";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input, Label, Textarea } from "@/components/ui/input";
import {
  type AnswerWire,
  type ReviewInWire,
  type ReviewOutWire,
  type RunEventWire,
  withAnswerDetail,
} from "@/lib/api/questionnaire-wire";
import type { Citation, Question, QuestionStatus, ReviewFlag } from "@/lib/api/types";
import { type ChunkWire, problemMessage } from "@/lib/api/wire";
import { FLAG_LABEL } from "@/lib/labels";
import { cn, formatPercent } from "@/lib/utils";
import { ConfidenceMeter } from "./confidence-meter";
import { CitationChip, EvidenceCard } from "./evidence";
import { QuestionStatusPill } from "./status";

type Filter = "all" | "needs_review" | "ready" | "approved" | "in_progress";

const FILTERS: { id: Filter; label: string; match: (s: QuestionStatus) => boolean }[] = [
  { id: "all", label: "All", match: () => true },
  { id: "needs_review", label: "Needs review", match: (s) => s === "needs_review" || s === "rejected" || s === "failed" },
  { id: "ready", label: "Ready", match: (s) => s === "ready" },
  { id: "approved", label: "Approved", match: (s) => s === "approved" || s === "skipped" },
  { id: "in_progress", label: "In progress", match: (s) => s === "queued" || s === "drafting" || s === "verifying" },
];

const REVIEWABLE: QuestionStatus[] = ["ready", "needs_review", "approved", "rejected", "skipped", "failed", "pending"];
/** Statuses with no answer yet: edit (write one) and skip are the only actions. */
const UNANSWERED: QuestionStatus[] = ["pending", "failed"];

type ReviewAction =
  | { type: "approve" }
  | { type: "skip" }
  | { type: "reject"; note: string }
  | { type: "edit"; shortValue: string; answer: string };

function toReviewIn(action: ReviewAction, version: number): ReviewInWire {
  switch (action.type) {
    case "edit":
      return { action: "edit", expected_version: version, short_value: action.shortValue || undefined, answer_text: action.answer };
    case "reject":
      return { action: "reject", expected_version: version, note: action.note };
    default:
      return { action: action.type, expected_version: version };
  }
}

async function postReview(question: Question, action: ReviewAction): Promise<Question> {
  const res = await fetch(`/api/v1/questions/${encodeURIComponent(question.id)}/review`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(toReviewIn(action, question.answerVersion ?? 1)),
  });
  if (!res.ok) throw new Error(await problemMessage(res, `Request failed (${res.status})`));
  const out = (await res.json()) as ReviewOutWire;
  const edited = action.type === "edit";
  return {
    ...question,
    status: out.status,
    answerVersion: out.answer_version,
    ...(edited ? { shortValue: action.shortValue || null, answer: action.answer, source: "human" as const, confidence: null } : {}),
    ...(action.type === "reject" ? { reviewNote: action.note } : {}),
  };
}

async function fetchAnswers(questionId: string): Promise<AnswerWire[]> {
  const res = await fetch(`/api/v1/questions/${encodeURIComponent(questionId)}/answers`, { cache: "no-store" });
  if (!res.ok) throw new Error(await problemMessage(res, "Could not load the answer"));
  return (await res.json()) as AnswerWire[];
}

const EVENT_TYPES = ["question_started", "question_answered", "question_failed", "question_reviewed"] as const;
const REFRESH_EVENTS = ["run_started", "run_finished", "questionnaire_completed", "export_ready", "export_failed"] as const;

/**
 * Live grid: follows GET /questionnaires/{id}/events (SSE through the BFF; EventSource resumes with
 * Last-Event-ID) and patches question rows as the worker and other reviewers change them.
 */
function useQuestionnaireEvents(questionnaireId: string | undefined, onEvent: (e: RunEventWire) => void) {
  const handler = useRef(onEvent);
  handler.current = onEvent;
  useEffect(() => {
    if (!questionnaireId || typeof EventSource === "undefined") return;
    const source = new EventSource(`/api/v1/questionnaires/${encodeURIComponent(questionnaireId)}/events`);
    const listener = (msg: MessageEvent<string>) => {
      try {
        handler.current(JSON.parse(msg.data) as RunEventWire);
      } catch {
        /* ignore malformed frames */
      }
    };
    for (const type of [...EVENT_TYPES, ...REFRESH_EVENTS]) source.addEventListener(type, listener);
    return () => source.close();
  }, [questionnaireId]);
}

export function applyEvent(questions: Question[], event: RunEventWire): Question[] {
  const p = event.payload as { question_id?: string; status?: QuestionStatus; confidence?: number; version?: number; error?: string };
  if (!p.question_id) return questions;
  return questions.map((q) => {
    if (q.id !== p.question_id) return q;
    if (event.type === "question_started") return { ...q, status: "drafting" };
    if (event.type === "question_failed") return { ...q, status: "failed", ...(p.error ? { error: p.error } : {}) };
    const version = p.version ?? q.answerVersion ?? 0;
    const changed = version !== (q.answerVersion ?? 0);
    return {
      ...q,
      status: p.status ?? q.status,
      confidence: p.confidence ?? q.confidence,
      answerVersion: version,
      // A new answer version: reload its text and citations when the row is opened.
      ...(changed ? { detailPending: true } : {}),
    };
  });
}

export function ReviewWorkspace({
  initialQuestions,
  threshold,
  canReview,
  initialFilter = "all",
  showQuestionnaire = false,
  questionnaireNames = {},
  liveQuestionnaireId,
}: {
  initialQuestions: Question[];
  threshold: number;
  canReview: boolean;
  initialFilter?: Filter;
  showQuestionnaire?: boolean;
  questionnaireNames?: Record<string, string>;
  /** Follow this questionnaire's event stream (live API only). */
  liveQuestionnaireId?: string;
}) {
  const router = useRouter();
  const [questions, setQuestions] = useState(initialQuestions);
  useQuestionnaireEvents(liveQuestionnaireId, (event) => {
    if ((REFRESH_EVENTS as readonly string[]).includes(event.type)) router.refresh();
    else setQuestions((prev) => applyEvent(prev, event));
  });
  const [filter, setFilter] = useState<Filter>(initialFilter);
  const [query, setQuery] = useState("");
  const [selectedId, setSelectedId] = useState<string | null>(
    () => initialQuestions.find((q) => FILTERS.find((f) => f.id === initialFilter)?.match(q.status))?.id ?? initialQuestions[0]?.id ?? null,
  );

  const counts = useMemo(
    () => Object.fromEntries(FILTERS.map((f) => [f.id, questions.filter((q) => f.match(q.status)).length])) as Record<Filter, number>,
    [questions],
  );

  const visible = useMemo(() => {
    const matcher = FILTERS.find((f) => f.id === filter)?.match ?? (() => true);
    const needle = query.trim().toLowerCase();
    return questions.filter(
      (q) =>
        matcher(q.status) &&
        (!needle || q.text.toLowerCase().includes(needle) || q.ref.toLowerCase().includes(needle) || q.topic.toLowerCase().includes(needle)),
    );
  }, [questions, filter, query]);

  const selected = questions.find((q) => q.id === selectedId) ?? visible[0] ?? null;

  const onUpdated = useCallback(
    (updated: Question) => setQuestions((prev) => prev.map((q) => (q.id === updated.id ? updated : q))),
    [],
  );

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-col gap-3 border-b border-line lg:flex-row lg:items-end lg:justify-between">
        <div role="group" aria-label="Filter questions by status" className="-mb-px flex flex-wrap gap-6">
          {FILTERS.map((f) => (
            <button
              key={f.id}
              type="button"
              aria-pressed={filter === f.id}
              onClick={() => setFilter(f.id)}
              className={cn(
                "flex items-center gap-2 border-b-[3px] pb-3 text-sm font-medium transition-colors",
                filter === f.id ? "border-ember-600 text-ink-950" : "border-transparent text-ink-500 hover:text-ink-900",
              )}
            >
              {f.label}
              <span className="tabular rounded-sm bg-surface px-1.5 text-xs text-ink-700">{counts[f.id]}</span>
            </button>
          ))}
        </div>
        <div className="relative mb-3 w-full lg:w-72">
          <Search aria-hidden="true" className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-ink-500" />
          <Input
            aria-label="Filter questions"
            placeholder="Filter by text, ref or topic"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            className="pl-9"
          />
        </div>
      </div>

      <div className="grid gap-4 xl:grid-cols-[minmax(300px,0.9fr)_minmax(0,1.5fr)_minmax(280px,1fr)]">
        <QuestionList
          questions={visible}
          selectedId={selected?.id ?? null}
          onSelect={setSelectedId}
          threshold={threshold}
          showQuestionnaire={showQuestionnaire}
          questionnaireNames={questionnaireNames}
        />
        {selected ? (
          <AnswerAndSource key={selected.id} question={selected} threshold={threshold} canReview={canReview} onUpdated={onUpdated} />
        ) : (
          <div className="col-span-2 flex items-center justify-center border border-dashed border-line p-12 text-sm text-ink-500">
            No questions match this filter.
          </div>
        )}
      </div>
    </div>
  );
}

function QuestionList({
  questions,
  selectedId,
  onSelect,
  threshold,
  showQuestionnaire,
  questionnaireNames,
}: {
  questions: Question[];
  selectedId: string | null;
  onSelect: (id: string) => void;
  threshold: number;
  showQuestionnaire: boolean;
  questionnaireNames: Record<string, string>;
}) {
  return (
    <section aria-label="Questions" className="border border-line bg-canvas xl:max-h-[calc(100dvh-15rem)] xl:overflow-y-auto">
      <ul className="divide-y divide-line">
        {questions.map((q) => {
          const active = q.id === selectedId;
          return (
            <li key={q.id}>
              <button
                type="button"
                onClick={() => onSelect(q.id)}
                aria-current={active ? "true" : undefined}
                className={cn(
                  "relative flex w-full flex-col gap-2 px-4 py-3 text-left transition-colors",
                  "before:absolute before:inset-y-0 before:left-0 before:w-[3px] before:bg-ember-600 before:opacity-0",
                  active ? "bg-surface-warm before:opacity-100" : "hover:bg-surface",
                )}
              >
                <span className="flex items-center justify-between gap-2">
                  <span className="font-mono text-[0.6875rem] text-ink-500">
                    {showQuestionnaire ? `${questionnaireNames[q.questionnaireId] ?? q.questionnaireId} · ` : ""}
                    {q.ref}
                  </span>
                  <QuestionStatusPill status={q.status} />
                </span>
                <span className="line-clamp-2 text-sm leading-snug text-ink-900">{q.text}</span>
                <span className="flex items-center gap-3">
                  <span className="truncate text-xs text-ink-500">{q.topic}</span>
                  <ConfidenceMeter value={q.confidence} threshold={threshold} size="sm" className="ml-auto w-28" />
                </span>
              </button>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

function AnswerAndSource({
  question,
  threshold,
  canReview,
  onUpdated,
}: {
  question: Question;
  threshold: number;
  canReview: boolean;
  onUpdated: (q: Question) => void;
}) {
  const [mode, setMode] = useState<"view" | "edit" | "reject">("view");
  const [activeCitation, setActiveCitation] = useState<string | null>(question.citations[0]?.id ?? null);
  const [shortValue, setShortValue] = useState(question.shortValue ?? "");
  const [answer, setAnswer] = useState(question.answer ?? "");
  const [note, setNote] = useState("");

  const detail = useQuery({
    queryKey: ["answers", question.id, question.answerVersion],
    queryFn: () => fetchAnswers(question.id),
    enabled: question.detailPending === true,
    staleTime: 30_000,
  });
  useEffect(() => {
    if (detail.data && question.detailPending) {
      const merged = withAnswerDetail(question, detail.data);
      onUpdated(merged);
      setActiveCitation(merged.citations[0]?.id ?? null);
      setShortValue(merged.shortValue ?? "");
      setAnswer(merged.answer ?? "");
    }
  }, [detail.data, question, onUpdated]);

  const mutation = useMutation({
    mutationFn: (action: ReviewAction) => postReview(question, action),
    onSuccess: (updated) => {
      setMode("view");
      onUpdated(updated);
    },
  });

  const inFlight = !REVIEWABLE.includes(question.status);
  const unanswered = UNANSWERED.includes(question.status);
  const citation = question.citations.find((c) => c.id === activeCitation) ?? null;

  return (
    <>
      <article aria-labelledby="answer-title" className="flex flex-col gap-5 border border-line bg-canvas p-6">
        <header className="flex flex-col gap-2">
          <p className="eyebrow">
            {question.section ? `${question.section} · ` : ""}
            <span className="font-mono normal-case">{question.ref}</span>
          </p>
          <h2 id="answer-title" className="text-xl leading-snug text-ink-950">
            {question.text}
          </h2>
          <div className="flex flex-wrap items-center gap-3 pt-1">
            <QuestionStatusPill status={question.status} />
            {question.assignee ? <span className="text-xs text-ink-500">Assigned to {question.assignee}</span> : null}
          </div>
        </header>

        {question.flags.filter((f) => f !== "library_reuse").map((flag) => (
          <FlagBanner key={flag} flag={flag} note={question.reviewNote} />
        ))}

        {inFlight ? (
          <div className="flex flex-col gap-3" aria-live="polite">
            <p className="text-sm text-ink-700">
              {question.status === "verifying"
                ? "Checking the draft against live systems and verifying citations…"
                : "Retrieving sources and drafting an answer…"}
            </p>
            <div className="h-4 w-1/3 animate-pulse bg-surface motion-reduce:animate-none" />
            <div className="h-4 w-full animate-pulse bg-surface motion-reduce:animate-none" />
            <div className="h-4 w-5/6 animate-pulse bg-surface motion-reduce:animate-none" />
          </div>
        ) : mode === "edit" ? (
          <form
            className="flex flex-col gap-4"
            onSubmit={(e) => {
              e.preventDefault();
              mutation.mutate({ type: "edit", shortValue, answer });
            }}
          >
            <div className="flex flex-col gap-1.5">
              <Label htmlFor="short-value">Short answer</Label>
              {question.answerFormat.allowedValues ? (
                <select
                  id="short-value"
                  value={shortValue}
                  onChange={(e) => setShortValue(e.target.value)}
                  className="h-10 w-48 rounded-sm border border-line bg-canvas px-3 text-sm focus:border-ink-400 focus:outline-none"
                >
                  <option value="">Choose…</option>
                  {question.answerFormat.allowedValues.map((v) => (
                    <option key={v}>{v}</option>
                  ))}
                </select>
              ) : (
                <Input id="short-value" value={shortValue} onChange={(e) => setShortValue(e.target.value)} />
              )}
            </div>
            <div className="flex flex-col gap-1.5">
              <Label htmlFor="answer-text">Answer</Label>
              <Textarea id="answer-text" rows={6} value={answer} onChange={(e) => setAnswer(e.target.value)} />
            </div>
            <div className="flex gap-2">
              <Button
                type="submit"
                disabled={mutation.isPending || !answer.trim() || (!!question.answerFormat.allowedValues && !shortValue)}
              >
                <Check aria-hidden="true" /> Save &amp; approve
              </Button>
              <Button type="button" variant="ghost" onClick={() => setMode("view")}>
                Cancel
              </Button>
            </div>
          </form>
        ) : (
          <div className="flex flex-col gap-4">
            <div className="flex items-baseline gap-3">
              <span className="text-xs font-semibold tracking-[0.08em] text-ink-500 uppercase">Short answer</span>
              <span className="text-2xl font-semibold text-ink-950">{question.shortValue ?? "—"}</span>
              {question.flags.includes("library_reuse") ? (
                <Badge tone="neutral">
                  <BookOpenCheck aria-hidden="true" className="size-3.5" /> From library
                </Badge>
              ) : null}
            </div>
            <p className="text-[0.9375rem] leading-relaxed text-ink-800">
              {question.answer ?? (question.status === "failed" ? "Drafting failed." : "No answer drafted.")}
            </p>
            {question.error ? <p className="text-sm text-danger-700">{question.error}</p> : null}
            {question.detailPending && detail.isFetching ? <p className="text-xs text-ink-500">Loading sources…</p> : null}
            {detail.isError ? <p className="text-xs text-danger-700">{detail.error.message}</p> : null}
          </div>
        )}

        {!inFlight && question.citations.length > 0 ? (
          <section aria-label="Citations" className="flex flex-col gap-2">
            <h3 className="font-sans text-xs font-semibold tracking-[0.08em] text-ink-500 uppercase">Sources</h3>
            <div className="flex flex-wrap gap-2">
              {question.citations.map((c, i) => (
                <CitationChip
                  key={c.id}
                  index={i + 1}
                  citation={c}
                  active={c.id === activeCitation}
                  onSelect={() => setActiveCitation(c.id)}
                />
              ))}
            </div>
          </section>
        ) : null}

        {!inFlight && question.evidence.length > 0 ? (
          <section aria-label="Live evidence" className="flex flex-col gap-2">
            <h3 className="font-sans text-xs font-semibold tracking-[0.08em] text-ink-500 uppercase">Live evidence</h3>
            {question.evidence.map((e) => (
              <EvidenceCard key={e.id} evidence={e} />
            ))}
          </section>
        ) : null}

        {!inFlight && question.breakdown ? (
          <ConfidenceBreakdownView question={question} threshold={threshold} />
        ) : null}

        {mode === "reject" ? (
          <form
            className="flex flex-col gap-3 border-t border-line pt-5"
            onSubmit={(e) => {
              e.preventDefault();
              mutation.mutate({ type: "reject", note: note.trim() });
            }}
          >
            <Label htmlFor="reject-note">Why is this answer wrong? The note is sent back to the drafter.</Label>
            <Textarea id="reject-note" rows={3} value={note} onChange={(e) => setNote(e.target.value)} />
            <div className="flex gap-2">
              <Button type="submit" variant="danger" disabled={mutation.isPending || !note.trim()}>
                <X aria-hidden="true" /> Reject answer
              </Button>
              <Button type="button" variant="ghost" onClick={() => setMode("view")}>
                Cancel
              </Button>
            </div>
          </form>
        ) : null}

        {canReview && !inFlight && mode === "view" ? (
          <footer className="flex flex-wrap items-center gap-2 border-t border-line pt-5">
            {!unanswered ? (
              <Button
                onClick={() => mutation.mutate({ type: "approve" })}
                disabled={
                  mutation.isPending ||
                  question.status === "approved" ||
                  question.status === "skipped" ||
                  question.status === "rejected" ||
                  question.flags.includes("insufficient_evidence")
                }
              >
                <Check aria-hidden="true" /> {question.status === "approved" ? "Approved" : "Approve"}
              </Button>
            ) : null}
            <Button variant={unanswered ? "primary" : "secondary"} onClick={() => setMode("edit")} disabled={mutation.isPending}>
              <Pencil aria-hidden="true" /> {unanswered ? "Write answer" : "Edit"}
            </Button>
            {!unanswered && question.status !== "rejected" && question.status !== "skipped" ? (
              <Button variant="subtle" onClick={() => setMode("reject")} disabled={mutation.isPending}>
                <X aria-hidden="true" /> Reject
              </Button>
            ) : null}
            {question.status !== "skipped" && question.status !== "approved" ? (
              <Button variant="ghost" onClick={() => mutation.mutate({ type: "skip" })} disabled={mutation.isPending}>
                <SkipForward aria-hidden="true" /> Skip
              </Button>
            ) : null}
            {question.flags.includes("insufficient_evidence") ? (
              <p className="text-xs text-ink-500">Approval is disabled until an answer is written or a source is added.</p>
            ) : null}
          </footer>
        ) : null}
        {!canReview ? <p className="text-xs text-ink-500">Your role can read answers but not review them.</p> : null}
        {mutation.isError ? (
          <p role="alert" className="text-sm text-danger-700">
            {mutation.error.message}
          </p>
        ) : null}
      </article>

      <SourcePane citation={citation} />
    </>
  );
}

function FlagBanner({ flag, note }: { flag: ReviewFlag; note?: string }) {
  const spec = FLAG_LABEL[flag];
  const severe = flag === "doc_live_conflict" || flag === "soc2_exception" || flag === "insufficient_evidence";
  return (
    <div
      className={cn(
        "flex gap-3 border-l-[3px] px-4 py-3",
        severe ? "border-danger-700 bg-danger-50" : "border-warning-600 bg-warning-50",
      )}
    >
      <AlertTriangle aria-hidden="true" className={cn("mt-0.5 size-4 shrink-0", severe ? "text-danger-700" : "text-warning-800")} />
      <div className="flex flex-col gap-1">
        <p className="text-sm font-semibold text-ink-900">{spec.label}</p>
        <p className="text-sm text-ink-700">{note ?? spec.description}</p>
      </div>
    </div>
  );
}

const BREAKDOWN_LABEL: Record<keyof NonNullable<Question["breakdown"]>, string> = {
  retrieval: "Retrieval relevance",
  citations: "Citation validity",
  judge: "Groundedness (judge model)",
  liveEvidence: "Live evidence agreement",
  library: "Library match",
};

function ConfidenceBreakdownView({ question, threshold }: { question: Question; threshold: number }) {
  const breakdown = question.breakdown;
  if (!breakdown) return null;
  return (
    <section aria-label="Confidence" className="flex flex-col gap-3 border-t border-line pt-5">
      <div className="flex items-center justify-between gap-4">
        <h3 className="font-sans text-xs font-semibold tracking-[0.08em] text-ink-500 uppercase">Confidence</h3>
        <span className="flex items-center gap-1 text-xs text-ink-500">
          <Info aria-hidden="true" className="size-3.5" /> Review threshold {formatPercent(threshold)}
        </span>
      </div>
      <ConfidenceMeter value={question.confidence} threshold={threshold} />
      <dl className="grid grid-cols-1 gap-x-6 gap-y-1.5 sm:grid-cols-2">
        {(Object.keys(BREAKDOWN_LABEL) as (keyof typeof BREAKDOWN_LABEL)[]).map((key) => (
          <div key={key} className="flex items-center justify-between gap-3 text-xs">
            <dt className="text-ink-700">{BREAKDOWN_LABEL[key]}</dt>
            <dd className="tabular font-semibold text-ink-900">
              {breakdown[key] === null ? <span className="font-normal text-ink-500">Not used</span> : formatPercent(breakdown[key])}
            </dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

async function fetchContext(chunkId: string): Promise<string> {
  const res = await fetch(`/api/v1/chunks/${encodeURIComponent(chunkId)}`, { cache: "no-store" });
  if (res.status === 403 || res.status === 404) return "";
  if (!res.ok) throw new Error(await problemMessage(res, "Could not load the passage"));
  return ((await res.json()) as ChunkWire).text;
}

function SourcePane({ citation }: { citation: Citation | null }) {
  const chunkId = citation && !citation.context ? (citation.chunkId ?? null) : null;
  const loaded = useQuery({
    queryKey: ["chunk", chunkId],
    queryFn: () => fetchContext(chunkId as string),
    enabled: chunkId !== null,
    staleTime: 300_000,
  });
  const context = citation?.context || loaded.data || citation?.quote || "";
  return (
    <aside aria-label="Source" className="flex flex-col border border-line bg-surface-warm xl:max-h-[calc(100dvh-15rem)] xl:overflow-y-auto">
      <div className="flex items-center gap-2 border-b border-line px-5 py-3">
        <FileSearch aria-hidden="true" className="size-4 text-ember-700" />
        <h3 className="font-sans text-xs font-semibold tracking-[0.08em] text-ink-700 uppercase">Source viewer</h3>
      </div>
      {citation ? (
        <div className="flex flex-col gap-4 p-5">
          <div className="flex flex-col gap-1">
            <p className="font-serif text-base font-semibold text-ink-950">{citation.documentTitle}</p>
            <p className="font-mono text-xs text-ink-500">{citation.locator}</p>
          </div>
          <blockquote className="border-l-[3px] border-ember-600 bg-canvas p-4 font-serif text-[0.9375rem] leading-relaxed text-ink-800">
            <HighlightedContext context={context} quote={citation.quote} />
          </blockquote>
          {chunkId && loaded.data === "" ? (
            <p className="text-xs text-ink-500">You cannot open this source: it is restricted to other groups.</p>
          ) : null}
          <p className="flex items-center gap-1.5 text-xs text-ink-500">
            {citation.verified ? (
              <>
                <Check aria-hidden="true" className="size-3.5 text-success-700" /> Quote found verbatim in the indexed
                source version.
              </>
            ) : (
              <>
                <AlertTriangle aria-hidden="true" className="size-3.5 text-warning-800" /> Quote could not be verified.
              </>
            )}
          </p>
        </div>
      ) : (
        <p className="p-5 text-sm text-ink-500">Select a citation to see the exact passage it came from.</p>
      )}
    </aside>
  );
}

function HighlightedContext({ context, quote }: { context: string; quote: string }) {
  const at = context.indexOf(quote);
  if (at < 0) return <>{context}</>;
  return (
    <>
      {context.slice(0, at)}
      <mark className="bg-ember-100 px-0.5 text-ink-950">{quote}</mark>
      {context.slice(at + quote.length)}
    </>
  );
}

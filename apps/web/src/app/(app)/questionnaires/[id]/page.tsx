import { ArrowLeft, Download, TableProperties } from "lucide-react";
import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import { DemoNote } from "@/components/domain/demo-note";
import { QuestionnaireProgress } from "@/components/domain/questionnaire-progress";
import { ReviewWorkspace } from "@/components/domain/review-workspace";
import { ClassificationBadge, QuestionnaireStatusPill } from "@/components/domain/status";
import { PageHeader } from "@/components/layout/page-header";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api/client";
import { can } from "@/lib/authz";
import { getSession } from "@/lib/session";
import { formatCurrency, formatDate } from "@/lib/utils";

export async function generateMetadata({ params }: { params: Promise<{ id: string }> }): Promise<Metadata> {
  const { id } = await params;
  const q = await api.questionnaire(id);
  return { title: q?.name ?? "Questionnaire" };
}

export default async function QuestionnairePage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const [session, questionnaire, questions, settings] = await Promise.all([
    getSession(),
    api.questionnaire(id),
    api.questions(id),
    api.settings(),
  ]);
  if (!questionnaire) notFound();
  const exportReady = questionnaire.totals.approved === questionnaire.totals.questions && questionnaire.totals.questions > 0;

  return (
    <>
      <div>
        <Link href="/questionnaires" className="inline-flex items-center gap-1.5 text-sm text-ink-700 hover:text-ember-700">
          <ArrowLeft aria-hidden="true" className="size-4" /> All questionnaires
        </Link>
      </div>
      <PageHeader
        eyebrow={`${questionnaire.framework} · ${questionnaire.customer}`}
        title={questionnaire.name}
        description={
          <span className="flex flex-wrap items-center gap-x-4 gap-y-2">
            <QuestionnaireStatusPill status={questionnaire.status} />
            <span className="flex items-center gap-1.5">
              Disclosure <ClassificationBadge value={questionnaire.disclosureLevel} />
            </span>
            <span>Due {formatDate(questionnaire.dueDate)}</span>
            <span>Owner {questionnaire.owner}</span>
            <span className="tabular">Cost so far {formatCurrency(questionnaire.costUsd)}</span>
          </span>
        }
        actions={
          <Button
            variant={exportReady ? "primary" : "secondary"}
            disabled={!exportReady}
            title={exportReady ? undefined : "Export unlocks when every answer is approved"}
          >
            <Download aria-hidden="true" /> Export {questionnaire.format.toUpperCase()}
          </Button>
        }
      />

      {questionnaire.status !== "mapping_review" ? (
        <QuestionnaireProgress totals={questionnaire.totals} className="max-w-3xl" />
      ) : null}

      {questions.length > 0 && questions.length < questionnaire.totals.questions ? (
        <DemoNote resource="questionnaires">
          Demo workspace: question-level detail is included for {questions.length} of {questionnaire.totals.questions} questions.
        </DemoNote>
      ) : null}

      {questions.length > 0 ? (
        <ReviewWorkspace
          initialQuestions={questions}
          threshold={settings.confidenceThreshold}
          canReview={session ? can.review(session.user.role) : false}
        />
      ) : (
        <div className="flex flex-col items-start gap-4 border border-line bg-surface-warm p-8">
          <TableProperties aria-hidden="true" className="size-7 text-ember-700" strokeWidth={1.5} />
          <h2 className="text-xl text-ink-950">
            {questionnaire.status === "mapping_review" ? "Confirm the column mapping to start the run" : "No questions to show yet"}
          </h2>
          <p className="max-w-2xl text-sm text-ink-700">
            {questionnaire.status === "mapping_review"
              ? `We detected ${questionnaire.totals.questions} questions in this ${questionnaire.format.toUpperCase()}. Check which columns hold the question, the answer and any comments before RaaS drafts answers.`
              : "This sample questionnaire has no question-level data in the demo workspace. Open Meridian Bank to explore the review workspace."}
          </p>
          {questionnaire.status === "mapping_review" ? (
            <Button disabled title="Mapping UI arrives in Phase 2">
              Review mapping
            </Button>
          ) : (
            <Button asChild variant="secondary">
              <Link href="/questionnaires/q-meridian">Open Meridian Bank</Link>
            </Button>
          )}
        </div>
      )}
    </>
  );
}

import { ArrowLeft, Download, Settings2, TableProperties } from "lucide-react";
import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import { DemoNote } from "@/components/domain/demo-note";
import { QuestionnaireProgress } from "@/components/domain/questionnaire-progress";
import { ReviewWorkspace } from "@/components/domain/review-workspace";
import { ClassificationBadge, QuestionnaireStatusPill } from "@/components/domain/status";
import { PageHeader } from "@/components/layout/page-header";
import { RunPanel } from "@/components/questionnaires/run-panel";
import { Button } from "@/components/ui/button";
import { api, apiMode } from "@/lib/api/client";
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
  const live = apiMode() === "live";
  const [session, questionnaire, wire, questions, settings] = await Promise.all([
    getSession(),
    api.questionnaire(id),
    api.questionnaireWire(id),
    api.questions(id),
    api.settings(),
  ]);
  if (!questionnaire) notFound();
  const role = session?.user.role;
  const needsMapping = wire ? !wire.structure_confirmed : questionnaire.status === "mapping_review";
  const mockExportReady =
    questionnaire.totals.approved === questionnaire.totals.questions && questionnaire.totals.questions > 0;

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
            <span>{live ? `File ${wire?.filename ?? ""}` : `Owner ${questionnaire.owner}`}</span>
            {!live ? <span className="tabular">Cost so far {formatCurrency(questionnaire.costUsd)}</span> : null}
          </span>
        }
        actions={
          live ? (
            wire?.structure_confirmed && role && can.runQuestionnaires(role) ? (
              <Button asChild variant="subtle">
                <Link href={`/questionnaires/${id}/mapping`}>
                  <Settings2 aria-hidden="true" /> Mapping
                </Link>
              </Button>
            ) : null
          ) : (
            <Button
              variant={mockExportReady ? "primary" : "secondary"}
              disabled
              title="Exports need the live API (./run.sh --live)"
            >
              <Download aria-hidden="true" /> Export {questionnaire.format.toUpperCase()}
            </Button>
          )
        }
      />

      {wire?.error ? (
        <p role="alert" className="border-l-[3px] border-danger-700 bg-danger-50 px-4 py-3 text-sm text-ink-800">
          {wire.error}
        </p>
      ) : null}

      {!needsMapping ? <QuestionnaireProgress totals={questionnaire.totals} className="max-w-3xl" /> : null}

      {wire ? <RunPanel questionnaire={wire} canRun={!!role && can.runQuestionnaires(role)} /> : null}

      {!live && questions.length > 0 && questions.length < questionnaire.totals.questions ? (
        <DemoNote resource="questionnaires">
          Demo workspace: question-level detail is included for {questions.length} of {questionnaire.totals.questions} questions.
        </DemoNote>
      ) : null}

      {questions.length > 0 ? (
        <ReviewWorkspace
          // Run start/finish refreshes the page; remount so the grid takes the fresh rows.
          key={wire ? `${wire.status}:${wire.updated_at}` : "mock"}
          initialQuestions={questions}
          threshold={settings.confidenceThreshold}
          canReview={role ? can.review(role) : false}
          liveQuestionnaireId={live ? id : undefined}
        />
      ) : (
        <div className="flex flex-col items-start gap-4 border border-line bg-surface-warm p-8">
          <TableProperties aria-hidden="true" className="size-7 text-ember-700" strokeWidth={1.5} />
          <h2 className="text-xl text-ink-950">
            {needsMapping ? "Confirm the column mapping to start the run" : "No questions to show yet"}
          </h2>
          <p className="max-w-2xl text-sm text-ink-700">
            {needsMapping
              ? `Check which columns hold the question, the answer and any comments in this ${questionnaire.format.toUpperCase()} before RaaS drafts answers.`
              : live
                ? "The file is still being read. This page updates when its questions are ready."
                : "This sample questionnaire has no question-level data in the demo workspace. Open Meridian Bank to explore the review workspace."}
          </p>
          {needsMapping ? (
            live ? (
              <Button asChild>
                <Link href={`/questionnaires/${id}/mapping`}>Review mapping</Link>
              </Button>
            ) : (
              <Button disabled title="The mapping screen needs the live API (./run.sh --live)">
                Review mapping
              </Button>
            )
          ) : !live ? (
            <Button asChild variant="secondary">
              <Link href="/questionnaires/q-meridian">Open Meridian Bank</Link>
            </Button>
          ) : null}
        </div>
      )}
    </>
  );
}

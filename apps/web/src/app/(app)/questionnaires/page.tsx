import type { Metadata } from "next";
import Link from "next/link";
import { QuestionnaireProgress } from "@/components/domain/questionnaire-progress";
import { ClassificationBadge, QuestionnaireStatusPill } from "@/components/domain/status";
import { PageHeader } from "@/components/layout/page-header";
import { UploadQuestionnaire } from "@/components/questionnaires/upload-questionnaire";
import { Table, TBody, TD, TH, THead, TR } from "@/components/ui/table";
import { api, apiMode } from "@/lib/api/client";
import { can } from "@/lib/authz";
import { getSession } from "@/lib/session";
import { formatCurrency, formatDate } from "@/lib/utils";

export const metadata: Metadata = { title: "Questionnaires" };

export default async function QuestionnairesPage() {
  const [session, questionnaires] = await Promise.all([getSession(), api.questionnaires()]);
  const canUpload = apiMode() === "live" && !!session && can.runQuestionnaires(session.user.role);
  return (
    <>
      <PageHeader
        eyebrow="Workspace"
        title="Questionnaires"
        description="Every RFP, security questionnaire and DDQ your team is answering, with live progress."
      />

      <UploadQuestionnaire enabled={canUpload} />

      <Table aria-label="Questionnaires">
        <THead>
          <TR>
            <TH>Questionnaire</TH>
            <TH>Status</TH>
            <TH className="w-[22rem]">Progress</TH>
            <TH>Disclosure</TH>
            <TH>Due</TH>
            <TH className="text-right">LLM cost</TH>
          </TR>
        </THead>
        <TBody>
          {questionnaires.map((q) => (
            <TR key={q.id}>
              <TD>
                <Link
                  href={q.status === "mapping_review" ? `/questionnaires/${q.id}/mapping` : `/questionnaires/${q.id}`}
                  className="group flex flex-col gap-0.5"
                >
                  <span className="font-semibold text-ink-950 group-hover:text-ember-700 group-hover:underline">{q.name}</span>
                  <span className="text-xs text-ink-500">
                    {q.framework} · {q.format.toUpperCase()} · {q.owner}
                  </span>
                </Link>
              </TD>
              <TD>
                <QuestionnaireStatusPill status={q.status} />
              </TD>
              <TD>
                {q.status === "mapping_review" || q.status === "uploaded" || q.status === "analyzing" ? (
                  <span className="text-xs text-ink-500">
                    {q.status === "mapping_review" ? "Waiting for mapping confirmation" : "Reading the file…"}
                  </span>
                ) : (
                  <QuestionnaireProgress totals={q.totals} showLegend={false} />
                )}
              </TD>
              <TD>
                <ClassificationBadge value={q.disclosureLevel} />
              </TD>
              <TD className="tabular whitespace-nowrap">{formatDate(q.dueDate)}</TD>
              <TD className="tabular text-right">{q.costUsd > 0 ? formatCurrency(q.costUsd) : "—"}</TD>
            </TR>
          ))}
        </TBody>
      </Table>
    </>
  );
}

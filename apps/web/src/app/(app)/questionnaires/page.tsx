import { FileSpreadsheet, FileUp } from "lucide-react";
import type { Metadata } from "next";
import Link from "next/link";
import { QuestionnaireProgress } from "@/components/domain/questionnaire-progress";
import { ClassificationBadge, QuestionnaireStatusPill } from "@/components/domain/status";
import { PageHeader } from "@/components/layout/page-header";
import { Button } from "@/components/ui/button";
import { Table, TBody, TD, TH, THead, TR } from "@/components/ui/table";
import { api } from "@/lib/api/client";
import { formatCurrency, formatDate } from "@/lib/utils";

export const metadata: Metadata = { title: "Questionnaires" };

export default async function QuestionnairesPage() {
  const questionnaires = await api.questionnaires();
  return (
    <>
      <PageHeader
        eyebrow="Workspace"
        title="Questionnaires"
        description="Every RFP, security questionnaire and DDQ your team is answering, with live progress."
        actions={
          <Button disabled title="Upload arrives with the questionnaire API (Phase 2)">
            <FileUp aria-hidden="true" /> New questionnaire
          </Button>
        }
      />

      <div className="flex flex-col items-center gap-3 border border-dashed border-line-strong bg-surface-warm px-6 py-10 text-center">
        <FileSpreadsheet aria-hidden="true" className="size-8 text-ember-700" strokeWidth={1.5} />
        <p className="font-serif text-lg font-semibold text-ink-950">Drop a questionnaire to start a run</p>
        <p className="max-w-lg text-sm text-ink-700">
          XLSX, DOCX or CSV up to 5,000 rows. Known templates such as CAIQ v4 are parsed instantly; anything else gets a
          proposed column mapping for you to confirm.
        </p>
      </div>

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
                <Link href={`/questionnaires/${q.id}`} className="group flex flex-col gap-0.5">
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
                {q.status === "mapping_review" ? (
                  <span className="text-xs text-ink-500">Waiting for mapping confirmation</span>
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

import { FileText, ShieldAlert, Upload } from "lucide-react";
import type { Metadata } from "next";
import { ClassificationBadge, DocumentStatusPill } from "@/components/domain/status";
import { PageHeader } from "@/components/layout/page-header";
import { Button } from "@/components/ui/button";
import { Table, TBody, TD, TH, THead, TR } from "@/components/ui/table";
import { api } from "@/lib/api/client";
import { can } from "@/lib/authz";
import { DOCUMENT_KIND_LABEL } from "@/lib/labels";
import { getSession } from "@/lib/session";
import { cn, formatCount, formatDate } from "@/lib/utils";

export const metadata: Metadata = { title: "Documents" };

export default async function DocumentsPage() {
  const [session, documents] = await Promise.all([getSession(), api.documents()]);
  const indexed = documents.filter((d) => d.status === "indexed");
  const processing = documents.filter((d) => ["uploaded", "scanning", "parsing"].includes(d.status));
  const chunks = indexed.reduce((sum, d) => sum + d.chunks, 0);
  const canManage = session ? can.manageKnowledge(session.user.role) : false;

  return (
    <>
      <PageHeader
        eyebrow="Knowledge"
        title="Documents"
        description="The sources every answer is drafted and cited from. Classification and access groups decide which questionnaires may use each document."
        actions={
          <Button disabled title={canManage ? "Upload arrives with the ingestion API (Phase 1)" : "Only knowledge managers and admins can upload"}>
            <Upload aria-hidden="true" /> Upload documents
          </Button>
        }
      />

      <dl className="grid gap-px border border-line bg-line sm:grid-cols-3">
        {[
          ["Indexed documents", formatCount(indexed.length)],
          ["Searchable passages", formatCount(chunks)],
          ["Processing now", formatCount(processing.length)],
        ].map(([label, value]) => (
          <div key={label} className="flex flex-col gap-1 bg-canvas px-5 py-4">
            <dt className="text-xs font-medium text-ink-500">{label}</dt>
            <dd className="tabular text-2xl font-semibold text-ink-950">{value}</dd>
          </div>
        ))}
      </dl>

      <Table aria-label="Documents">
        <THead>
          <TR>
            <TH>Document</TH>
            <TH>Type</TH>
            <TH>Classification</TH>
            <TH>Access groups</TH>
            <TH>Status</TH>
            <TH className="text-right">Passages</TH>
            <TH>Updated</TH>
          </TR>
        </THead>
        <TBody>
          {documents.map((d) => (
            <TR key={d.id} className={cn(d.status === "superseded" && "text-ink-500")}>
              <TD>
                <div className="flex gap-3">
                  <FileText aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-ink-500" />
                  <div className="flex flex-col gap-0.5">
                    <span className="font-semibold text-ink-950">{d.title}</span>
                    <span className="text-xs text-ink-500">
                      v{d.version}{d.pages > 0 ? ` · ${d.pages} pages` : ""} · {d.owner}
                      {d.validUntil ? ` · valid until ${formatDate(d.validUntil)}` : ""}
                    </span>
                    {d.note ? (
                      <span className="mt-1 flex items-center gap-1 text-xs text-ink-700">
                        {d.kind === "soc2_report" ? <ShieldAlert aria-hidden="true" className="size-3.5 text-warning-800" /> : null}
                        {d.note}
                      </span>
                    ) : null}
                  </div>
                </div>
              </TD>
              <TD className="whitespace-nowrap">{DOCUMENT_KIND_LABEL[d.kind]}</TD>
              <TD>
                <ClassificationBadge value={d.classification} />
              </TD>
              <TD>
                <span className="flex flex-wrap gap-1">
                  {d.aclGroups.map((g) => (
                    <span key={g} className="rounded-xs bg-surface px-1.5 py-0.5 font-mono text-[0.6875rem] text-ink-700">
                      {g}
                    </span>
                  ))}
                </span>
              </TD>
              <TD>
                <DocumentStatusPill status={d.status} />
              </TD>
              <TD className="tabular text-right">{d.chunks > 0 ? formatCount(d.chunks) : "—"}</TD>
              <TD className="tabular whitespace-nowrap">{formatDate(d.updatedAt)}</TD>
            </TR>
          ))}
        </TBody>
      </Table>
    </>
  );
}

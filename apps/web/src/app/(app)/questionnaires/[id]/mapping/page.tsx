import { ArrowLeft } from "lucide-react";
import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import { DemoNote } from "@/components/domain/demo-note";
import { PageHeader } from "@/components/layout/page-header";
import { MappingEditor } from "@/components/questionnaires/mapping-editor";
import { api, apiMode } from "@/lib/api/client";
import { can } from "@/lib/authz";
import { getSession } from "@/lib/session";

export const metadata: Metadata = { title: "Column mapping" };

export default async function MappingPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const [session, questionnaire, structure] = await Promise.all([getSession(), api.questionnaire(id), api.structure(id)]);
  if (!questionnaire || (apiMode() === "live" && !structure)) notFound();
  const canEdit = !!session && can.runQuestionnaires(session.user.role);

  return (
    <>
      <div>
        <Link href={`/questionnaires/${id}`} className="inline-flex items-center gap-1.5 text-sm text-ink-700 hover:text-ember-700">
          <ArrowLeft aria-hidden="true" className="size-4" /> {questionnaire.name}
        </Link>
      </div>
      <PageHeader
        eyebrow={`${questionnaire.customer} · ${questionnaire.format.toUpperCase()}`}
        title="Column mapping"
        description="Tell RaaS which columns hold each question and where its answer goes. Answers are written back into exactly these cells on export."
      />
      {apiMode() !== "live" || !structure ? (
        <DemoNote resource="questionnaires">
          The mapping screen reads the uploaded file, so it needs the live API (./run.sh --live).
        </DemoNote>
      ) : (
        <MappingEditor questionnaireId={id} initial={structure} canEdit={canEdit} />
      )}
    </>
  );
}

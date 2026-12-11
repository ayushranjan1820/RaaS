import type { Metadata } from "next";
import { DocumentLibrary } from "@/components/knowledge/document-library";
import { api } from "@/lib/api/client";
import { can } from "@/lib/authz";
import { getSession } from "@/lib/session";

export const metadata: Metadata = { title: "Documents" };
export const dynamic = "force-dynamic";

export default async function DocumentsPage() {
  const [session, documents, groups] = await Promise.all([getSession(), api.documents(), api.groups()]);
  const canManage = session ? can.manageKnowledge(session.user.role) : false;
  return <DocumentLibrary documents={documents} groups={groups} canManage={canManage} />;
}

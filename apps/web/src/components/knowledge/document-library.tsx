"use client";

import { AlertOctagon, FileText, Loader2, Pencil, ShieldAlert, Trash2, Upload } from "lucide-react";
import { useRouter } from "next/navigation";
import { type FormEvent, useEffect, useId, useState } from "react";
import { ClassificationBadge, DocumentStatusPill } from "@/components/domain/status";
import { PageHeader } from "@/components/layout/page-header";
import { Button } from "@/components/ui/button";
import { Input, Label } from "@/components/ui/input";
import { Table, TBody, TD, TH, THead, TR } from "@/components/ui/table";
import {
  type Classification,
  type DocumentKind,
  type KnowledgeDocument,
  PROCESSING_STATUSES,
  type WorkspaceGroup,
} from "@/lib/api/types";
import { problemMessage } from "@/lib/api/wire";
import { DOCUMENT_KIND_LABEL } from "@/lib/labels";
import { cn, formatCount, formatDate } from "@/lib/utils";
import { ClassificationSelect, GroupPicker, KindSelect } from "./fields";
import { UploadPanel } from "./upload-panel";

export const POLL_INTERVAL_MS = 2500;
/** Stop polling if nothing has changed for this long (e.g. a stuck job); a reload starts it again. */
export const POLL_MAX_MS = 5 * 60 * 1000;

/** Refresh the server-rendered list while ingestion is running. */
function useProcessingPoll(documents: KnowledgeDocument[]) {
  const router = useRouter();
  const active = documents.some((d) => PROCESSING_STATUSES.includes(d.status));
  const signature = documents.map((d) => `${d.id}:${d.status}`).join(",");
  useEffect(() => {
    if (!active) return;
    const started = Date.now();
    const timer = setInterval(() => {
      if (Date.now() - started > POLL_MAX_MS) clearInterval(timer);
      else router.refresh();
    }, POLL_INTERVAL_MS);
    return () => clearInterval(timer);
  }, [active, signature, router]);
  return active;
}

export function DocumentLibrary({
  documents,
  groups,
  canManage,
}: {
  documents: KnowledgeDocument[];
  groups: WorkspaceGroup[];
  canManage: boolean;
}) {
  const router = useRouter();
  const [uploading, setUploading] = useState(false);
  const [editing, setEditing] = useState<string | null>(null);
  const [announcement, setAnnouncement] = useState("");
  const polling = useProcessingPoll(documents);

  const indexed = documents.filter((d) => d.status === "indexed");
  const processing = documents.filter((d) => PROCESSING_STATUSES.includes(d.status) && d.status !== "deleting");
  const chunks = indexed.reduce((sum, d) => sum + d.chunks, 0);

  return (
    <>
      <PageHeader
        eyebrow="Knowledge"
        title="Documents"
        description="The sources every answer is drafted and cited from. Classification and access groups decide which questionnaires may use each document."
        actions={
          <Button
            onClick={() => setUploading(true)}
            disabled={!canManage || uploading}
            title={canManage ? undefined : "Only knowledge managers and admins can upload"}
          >
            <Upload aria-hidden="true" /> Upload documents
          </Button>
        }
      />

      <p role="status" aria-live="polite" className="sr-only">
        {announcement}
      </p>

      {uploading ? (
        <UploadPanel
          groups={groups}
          onClose={() => setUploading(false)}
          onUploaded={(doc) => {
            setUploading(false);
            setAnnouncement(`${doc.title} uploaded. Scanning and indexing has started.`);
            router.refresh();
          }}
        />
      ) : null}

      <dl className="grid gap-px border border-line bg-line sm:grid-cols-3">
        {[
          ["Indexed documents", formatCount(indexed.length)],
          ["Searchable passages", formatCount(chunks)],
          ["Processing now", formatCount(processing.length)],
        ].map(([label, value]) => (
          <div key={label} className="flex flex-col gap-1 bg-canvas px-5 py-4">
            <dt className="text-xs font-medium text-ink-500">{label}</dt>
            <dd className="tabular flex items-center gap-2 text-2xl font-semibold text-ink-950">
              {value}
              {label === "Processing now" && polling ? (
                <Loader2 aria-label="Refreshing" className="size-4 animate-spin text-ink-400 motion-reduce:animate-none" />
              ) : null}
            </dd>
          </div>
        ))}
      </dl>

      {documents.length === 0 ? (
        <div className="border border-dashed border-line-strong px-6 py-12 text-center">
          <p className="font-semibold text-ink-900">No documents yet</p>
          <p className="mt-1 text-sm text-ink-600">
            Upload your SOC 2 report, policies and certificates to start answering questionnaires.
          </p>
        </div>
      ) : (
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
              {canManage ? <TH className="text-right">Actions</TH> : null}
            </TR>
          </THead>
          <TBody>
            {documents.map((d) => (
              <DocumentRows
                key={d.id}
                doc={d}
                groups={groups}
                canManage={canManage}
                editing={editing === d.id}
                onEdit={(open) => setEditing(open ? d.id : null)}
                onChanged={(message) => {
                  setAnnouncement(message);
                  router.refresh();
                }}
              />
            ))}
          </TBody>
        </Table>
      )}
    </>
  );
}

function DocumentRows({
  doc: d,
  groups,
  canManage,
  editing,
  onEdit,
  onChanged,
}: {
  doc: KnowledgeDocument;
  groups: WorkspaceGroup[];
  canManage: boolean;
  editing: boolean;
  onEdit: (open: boolean) => void;
  onChanged: (message: string) => void;
}) {
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const locked = d.status === "deleting";
  const expired = d.validUntil !== undefined && d.validUntil < new Date().toISOString().slice(0, 10);
  const meta = [
    `v${d.version}`,
    d.pages > 0 ? `${d.pages} pages` : null,
    d.owner ?? null,
    d.validUntil ? `valid until ${formatDate(d.validUntil)}` : null,
  ].filter(Boolean);

  async function remove() {
    setBusy(true);
    setError(null);
    try {
      const res = await fetch(`/api/v1/documents/${encodeURIComponent(d.id)}`, { method: "DELETE" });
      if (!res.ok) {
        setError(await problemMessage(res, `Delete failed (${res.status}).`));
        return;
      }
      setConfirming(false);
      onChanged(`${d.title} is being deleted.`);
    } catch {
      setError("Delete failed: the server could not be reached.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <TR className={cn((d.status === "superseded" || locked) && "text-ink-500")} data-selected={editing}>
        <TD>
          <div className="flex gap-3">
            <FileText aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-ink-500" />
            <div className="flex flex-col gap-0.5">
              <span className="font-semibold text-ink-950">{d.title}</span>
              <span className="text-xs text-ink-500">
                {meta.join(" · ")}
                {expired ? <span className="font-medium text-danger-700"> · expired, not used in answers</span> : null}
              </span>
              {d.note ? (
                <span className="mt-1 flex items-center gap-1 text-xs text-ink-700">
                  {d.kind === "soc2_report" ? <ShieldAlert aria-hidden="true" className="size-3.5 text-warning-800" /> : null}
                  {d.note}
                </span>
              ) : null}
              {d.error && (d.status === "failed" || d.status === "quarantined") ? (
                <span className="mt-1 flex items-center gap-1 text-xs font-medium text-danger-700">
                  <AlertOctagon aria-hidden="true" className="size-3.5" />
                  {d.error}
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
        {canManage ? (
          <TD className="text-right">
            {confirming ? (
              <div className="flex flex-col items-end gap-1.5">
                <span className="text-xs font-medium text-ink-800">Delete this document and its passages?</span>
                <div className="flex gap-1.5">
                  <Button size="sm" variant="danger" onClick={remove} disabled={busy}>
                    {busy ? "Deleting…" : "Delete"}
                  </Button>
                  <Button size="sm" variant="subtle" onClick={() => setConfirming(false)} disabled={busy}>
                    Cancel
                  </Button>
                </div>
              </div>
            ) : (
              <div className="flex justify-end gap-1">
                <Button
                  size="icon"
                  variant="ghost"
                  aria-label={`Edit access for ${d.title}`}
                  aria-expanded={editing}
                  disabled={locked}
                  onClick={() => onEdit(!editing)}
                >
                  <Pencil aria-hidden="true" />
                </Button>
                <Button
                  size="icon"
                  variant="ghost"
                  aria-label={`Delete ${d.title}`}
                  disabled={locked}
                  onClick={() => setConfirming(true)}
                >
                  <Trash2 aria-hidden="true" />
                </Button>
              </div>
            )}
            {error ? (
              <p role="alert" className="mt-1 text-xs font-medium text-danger-700">
                {error}
              </p>
            ) : null}
          </TD>
        ) : null}
      </TR>
      {editing ? (
        <TR className="bg-surface/60">
          <TD colSpan={8} className="px-5 py-5">
            <EditAccessForm
              doc={d}
              groups={groups}
              onCancel={() => onEdit(false)}
              onSaved={() => {
                onEdit(false);
                onChanged(`Saved changes to ${d.title}.`);
              }}
            />
          </TD>
        </TR>
      ) : null}
    </>
  );
}

function EditAccessForm({
  doc,
  groups,
  onCancel,
  onSaved,
}: {
  doc: KnowledgeDocument;
  groups: WorkspaceGroup[];
  onCancel: () => void;
  onSaved: () => void;
}) {
  const id = useId();
  const [title, setTitle] = useState(doc.title);
  const [kind, setKind] = useState<DocumentKind>(doc.kind);
  const [classification, setClassification] = useState<Classification>(doc.classification);
  const [aclGroups, setAclGroups] = useState<string[]>(doc.aclGroups);
  const [validUntil, setValidUntil] = useState(doc.validUntil ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function save(event: FormEvent) {
    event.preventDefault();
    setError(null);
    if (!title.trim()) return setError("Title is required.");
    if (aclGroups.length === 0) return setError("Choose at least one access group.");
    setBusy(true);
    try {
      const res = await fetch(`/api/v1/documents/${encodeURIComponent(doc.id)}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: title.trim(),
          kind,
          classification,
          acl_groups: aclGroups,
          valid_until: validUntil || null,
        }),
      });
      if (!res.ok) {
        setError(await problemMessage(res, `Save failed (${res.status}).`));
        return;
      }
      onSaved();
    } catch {
      setError("Save failed: the server could not be reached.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={save} aria-label={`Edit ${doc.title}`} className="grid gap-5 md:grid-cols-2" noValidate>
      <div className="flex flex-col gap-1.5">
        <Label htmlFor={`${id}-title`}>Title</Label>
        <Input id={`${id}-title`} value={title} maxLength={300} onChange={(e) => setTitle(e.target.value)} />
      </div>
      <KindSelect id={`${id}-kind`} value={kind} onChange={setKind} />
      <ClassificationSelect id={`${id}-classification`} value={classification} onChange={setClassification} />
      <div className="flex flex-col gap-1.5">
        <Label htmlFor={`${id}-valid`}>Valid until</Label>
        <Input id={`${id}-valid`} type="date" value={validUntil} onChange={(e) => setValidUntil(e.target.value)} />
      </div>
      <div className="md:col-span-2">
        <GroupPicker idPrefix={id} groups={groups} value={aclGroups} onChange={setAclGroups} />
      </div>
      <p className="text-xs text-ink-500 md:col-span-2">
        Changes apply to search and new answers within seconds; existing passages are re-tagged, not re-parsed.
      </p>
      <div className="flex flex-wrap items-center gap-3 md:col-span-2">
        <Button type="submit" disabled={busy}>
          {busy ? "Saving…" : "Save changes"}
        </Button>
        <Button type="button" variant="subtle" onClick={onCancel} disabled={busy}>
          Cancel
        </Button>
        {error ? (
          <p role="alert" className="text-sm font-medium text-danger-700">
            {error}
          </p>
        ) : null}
      </div>
    </form>
  );
}

"use client";

import { Loader2, Upload, X } from "lucide-react";
import { type FormEvent, useId, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input, Label } from "@/components/ui/input";
import type { Classification, DocumentKind, WorkspaceGroup } from "@/lib/api/types";
import { type DocumentWire, problemMessage } from "@/lib/api/wire";
import { formatBytes } from "@/lib/utils";
import { ClassificationSelect, GroupPicker, KindSelect } from "./fields";

export const ACCEPTED_UPLOADS = ".pdf,.docx,.md,.txt";
const MAX_BYTES = 100 * 1024 * 1024;

/**
 * Upload form. Posts multipart/form-data to the BFF, which streams it to POST /api/v1/documents;
 * the API sniffs the file type, stores it and enqueues ingestion in the same transaction.
 */
export function UploadPanel({
  groups,
  onClose,
  onUploaded,
}: {
  groups: WorkspaceGroup[];
  onClose: () => void;
  onUploaded: (doc: DocumentWire) => void;
}) {
  const id = useId();
  const [file, setFile] = useState<File | null>(null);
  const [title, setTitle] = useState("");
  const [kind, setKind] = useState<DocumentKind>("policy");
  const [classification, setClassification] = useState<Classification>("internal");
  const [aclGroups, setAclGroups] = useState<string[]>([]);
  const [validUntil, setValidUntil] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    if (!file) return setError("Choose a file to upload.");
    if (file.size > MAX_BYTES) return setError("Files may be at most 100 MB.");
    if (aclGroups.length === 0) return setError("Choose at least one access group.");
    const form = new FormData();
    form.append("file", file);
    form.append("classification", classification);
    form.append("kind", kind);
    if (title.trim()) form.append("title", title.trim());
    for (const g of aclGroups) form.append("acl_groups", g);
    if (validUntil) form.append("valid_until", validUntil);
    setBusy(true);
    try {
      const res = await fetch("/api/v1/documents", { method: "POST", body: form });
      if (!res.ok) {
        setError(await problemMessage(res, `Upload failed (${res.status}).`));
        return;
      }
      onUploaded((await res.json()) as DocumentWire);
    } catch {
      setError("Upload failed: the server could not be reached.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section aria-labelledby={`${id}-title`} className="border border-line bg-canvas">
      <div className="flex items-center justify-between border-b border-line px-5 py-3">
        <h2 id={`${id}-title`} className="font-sans text-base font-semibold text-ink-900">
          Upload a document
        </h2>
        <Button variant="ghost" size="icon" onClick={onClose} aria-label="Close upload form">
          <X aria-hidden="true" />
        </Button>
      </div>
      <form onSubmit={submit} className="grid gap-5 px-5 py-5 md:grid-cols-2" noValidate>
        <div className="flex flex-col gap-1.5 md:col-span-2">
          <Label htmlFor={`${id}-file`}>File</Label>
          <Input
            id={`${id}-file`}
            type="file"
            accept={ACCEPTED_UPLOADS}
            aria-describedby={`${id}-file-hint`}
            className="h-auto py-2 file:mr-3 file:rounded-xs file:border-0 file:bg-surface file:px-3 file:py-1 file:text-sm file:font-semibold"
            onChange={(e) => {
              const picked = e.target.files?.[0] ?? null;
              setFile(picked);
              if (picked && !title) setTitle(picked.name.replace(/\.[^.]+$/, ""));
            }}
          />
          <p id={`${id}-file-hint`} className="text-xs text-ink-500">
            PDF, DOCX, Markdown or plain text, up to 100 MB. Every file is malware-scanned before it is parsed.
            {file ? ` Selected: ${file.name} (${formatBytes(file.size)}).` : ""}
          </p>
        </div>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor={`${id}-title-input`}>Title</Label>
          <Input id={`${id}-title-input`} value={title} maxLength={300} onChange={(e) => setTitle(e.target.value)} />
        </div>
        <KindSelect id={`${id}-kind`} value={kind} onChange={setKind} />
        <ClassificationSelect id={`${id}-classification`} value={classification} onChange={setClassification} />
        <div className="flex flex-col gap-1.5">
          <Label htmlFor={`${id}-valid`}>Valid until (optional)</Label>
          <Input
            id={`${id}-valid`}
            type="date"
            value={validUntil}
            aria-describedby={`${id}-valid-hint`}
            onChange={(e) => setValidUntil(e.target.value)}
          />
          <p id={`${id}-valid-hint`} className="text-xs text-ink-500">
            Expired sources are never used in questionnaire answers. SOC 2 reports default to 12 months after the period end.
          </p>
        </div>
        <div className="md:col-span-2">
          <GroupPicker idPrefix={id} groups={groups} value={aclGroups} onChange={setAclGroups} />
        </div>
        <div className="flex flex-wrap items-center gap-3 md:col-span-2">
          <Button type="submit" disabled={busy}>
            {busy ? <Loader2 aria-hidden="true" className="animate-spin motion-reduce:animate-none" /> : <Upload aria-hidden="true" />}
            {busy ? "Uploading…" : "Upload and index"}
          </Button>
          <Button type="button" variant="subtle" onClick={onClose} disabled={busy}>
            Cancel
          </Button>
          {error ? (
            <p role="alert" className="text-sm font-medium text-danger-700">
              {error}
            </p>
          ) : null}
        </div>
      </form>
    </section>
  );
}

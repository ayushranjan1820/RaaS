"use client";

import { FileSpreadsheet, FileUp, Loader2, X } from "lucide-react";
import { useRouter } from "next/navigation";
import { type FormEvent, useId, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input, Label, Select } from "@/components/ui/input";
import type { QuestionnaireWire } from "@/lib/api/questionnaire-wire";
import { problemMessage } from "@/lib/api/wire";
import { formatBytes } from "@/lib/utils";

export const ACCEPTED_QUESTIONNAIRES = ".xlsx,.csv";
const MAX_BYTES = 20 * 1024 * 1024;

/** Questionnaires may only draw on documents up to this level; restricted is never disclosed. */
const DISCLOSURE = [
  { value: "public", label: "Public", hint: "Only public documents" },
  { value: "nda", label: "NDA", hint: "Public and NDA documents (typical for a prospect under NDA)" },
  { value: "internal", label: "Internal", hint: "Everything except restricted documents" },
] as const;

/**
 * New questionnaire: posts the file to POST /api/v1/questionnaires through the BFF. The worker
 * parses it and proposes a column mapping, so the next stop is the mapping page.
 */
export function UploadQuestionnaire({ enabled }: { enabled: boolean }) {
  const id = useId();
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [file, setFile] = useState<File | null>(null);
  const [customer, setCustomer] = useState("");
  const [name, setName] = useState("");
  const [disclosure, setDisclosure] = useState<(typeof DISCLOSURE)[number]["value"]>("nda");
  const [dueDate, setDueDate] = useState("");
  const [dealRef, setDealRef] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    if (!file) return setError("Choose an XLSX or CSV file.");
    if (file.size > MAX_BYTES) return setError("Questionnaires may be at most 20 MB.");
    if (!customer.trim()) return setError("Name the customer this questionnaire is for.");
    const form = new FormData();
    form.append("file", file);
    form.append("customer", customer.trim());
    form.append("disclosure_level", disclosure);
    if (name.trim()) form.append("name", name.trim());
    if (dueDate) form.append("due_date", dueDate);
    if (dealRef.trim()) form.append("deal_ref", dealRef.trim());
    setBusy(true);
    try {
      const res = await fetch("/api/v1/questionnaires", { method: "POST", body: form });
      if (!res.ok) {
        setError(await problemMessage(res, `Upload failed (${res.status}).`));
        return;
      }
      const created = (await res.json()) as QuestionnaireWire;
      router.push(`/questionnaires/${created.id}/mapping`);
    } catch {
      setError("Upload failed: the server could not be reached.");
    } finally {
      setBusy(false);
    }
  }

  if (!open) {
    return (
      <div className="flex flex-col items-center gap-3 border border-dashed border-line-strong bg-surface-warm px-6 py-10 text-center">
        <FileSpreadsheet aria-hidden="true" className="size-8 text-ember-700" strokeWidth={1.5} />
        <p className="font-serif text-lg font-semibold text-ink-950">Upload a questionnaire to start a run</p>
        <p className="max-w-lg text-sm text-ink-700">
          XLSX or CSV up to 20 MB. Known templates such as CAIQ v4 are mapped instantly; anything else gets a proposed
          column mapping for you to confirm. DOCX arrives in Phase 4.
        </p>
        <Button
          onClick={() => setOpen(true)}
          disabled={!enabled}
          title={enabled ? undefined : "Uploading needs the live API and an editor role"}
        >
          <FileUp aria-hidden="true" /> New questionnaire
        </Button>
      </div>
    );
  }

  return (
    <section aria-labelledby={`${id}-title`} className="border border-line bg-canvas">
      <div className="flex items-center justify-between border-b border-line px-5 py-3">
        <h2 id={`${id}-title`} className="font-sans text-base font-semibold text-ink-900">
          New questionnaire
        </h2>
        <Button variant="ghost" size="icon" onClick={() => setOpen(false)} aria-label="Close upload form">
          <X aria-hidden="true" />
        </Button>
      </div>
      <form onSubmit={submit} className="grid gap-5 px-5 py-5 md:grid-cols-2" noValidate>
        <div className="flex flex-col gap-1.5 md:col-span-2">
          <Label htmlFor={`${id}-file`}>File</Label>
          <Input
            id={`${id}-file`}
            type="file"
            accept={ACCEPTED_QUESTIONNAIRES}
            aria-describedby={`${id}-file-hint`}
            className="h-auto py-2 file:mr-3 file:rounded-xs file:border-0 file:bg-surface file:px-3 file:py-1 file:text-sm file:font-semibold"
            onChange={(e) => {
              const picked = e.target.files?.[0] ?? null;
              setFile(picked);
              if (picked && !name) setName(picked.name.replace(/\.[^.]+$/, ""));
            }}
          />
          <p id={`${id}-file-hint`} className="text-xs text-ink-500">
            The original file is kept byte for byte; the export only fills the answer cells.
            {file ? ` Selected: ${file.name} (${formatBytes(file.size)}).` : ""}
          </p>
        </div>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor={`${id}-customer`}>Customer</Label>
          <Input id={`${id}-customer`} value={customer} maxLength={200} onChange={(e) => setCustomer(e.target.value)} />
        </div>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor={`${id}-name`}>Name</Label>
          <Input id={`${id}-name`} value={name} maxLength={300} onChange={(e) => setName(e.target.value)} />
        </div>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor={`${id}-disclosure`}>Disclosure level</Label>
          <Select
            id={`${id}-disclosure`}
            value={disclosure}
            aria-describedby={`${id}-disclosure-hint`}
            onChange={(e) => setDisclosure(e.target.value as typeof disclosure)}
          >
            {DISCLOSURE.map((d) => (
              <option key={d.value} value={d.value}>
                {d.label}
              </option>
            ))}
          </Select>
          <p id={`${id}-disclosure-hint`} className="text-xs text-ink-500">
            {DISCLOSURE.find((d) => d.value === disclosure)?.hint}. Answers may only cite these.
          </p>
        </div>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor={`${id}-due`}>Due date (optional)</Label>
          <Input id={`${id}-due`} type="date" value={dueDate} onChange={(e) => setDueDate(e.target.value)} />
        </div>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor={`${id}-deal`}>Deal reference (optional)</Label>
          <Input id={`${id}-deal`} value={dealRef} maxLength={100} onChange={(e) => setDealRef(e.target.value)} />
        </div>
        <div className="flex flex-wrap items-center gap-3 md:col-span-2">
          <Button type="submit" disabled={busy}>
            {busy ? <Loader2 aria-hidden="true" className="animate-spin motion-reduce:animate-none" /> : <FileUp aria-hidden="true" />}
            {busy ? "Uploading…" : "Upload and analyze"}
          </Button>
          <Button type="button" variant="subtle" onClick={() => setOpen(false)} disabled={busy}>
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

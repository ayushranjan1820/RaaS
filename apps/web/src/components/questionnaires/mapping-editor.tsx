"use client";

import { Check, Loader2, Plus, Trash2 } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useId, useMemo, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input, Label, Select } from "@/components/ui/input";
import {
  type MappingResultWire,
  type SheetMappingWire,
  type SheetSummaryWire,
  type StructureOutWire,
  templateLabel,
} from "@/lib/api/questionnaire-wire";
import { problemMessage } from "@/lib/api/wire";
import { cn } from "@/lib/utils";

const letter = (n: number) => String.fromCharCode(64 + n);

type ColumnRole = "question_col" | "id_col" | "section_col" | "answer_col" | "narrative_col";

const ROLES: { key: ColumnRole; label: string; required?: boolean; tone: string }[] = [
  { key: "question_col", label: "Question", required: true, tone: "bg-ember-100" },
  { key: "answer_col", label: "Answer (short value)", tone: "bg-success-50" },
  { key: "narrative_col", label: "Narrative / comment", tone: "bg-info-50" },
  { key: "id_col", label: "Question ID", tone: "bg-surface" },
  { key: "section_col", label: "Section", tone: "bg-surface" },
];

function blankMapping(sheet: SheetSummaryWire): SheetMappingWire {
  return {
    sheet: sheet.name,
    header_row: 1,
    first_row: 2,
    last_row: null,
    question_col: "A",
    id_col: null,
    section_col: null,
    answer_col: "B",
    narrative_col: null,
    allowed_values: null,
  };
}

const POLL_STATUSES = new Set(["uploaded", "analyzing"]);

/**
 * Confirm or correct the proposed mapping (PUT /questionnaires/{id}/structure). The API re-extracts
 * the questions from the stored file and returns a preview; nothing is drafted until a run starts.
 */
export function MappingEditor({
  questionnaireId,
  initial,
  canEdit,
}: {
  questionnaireId: string;
  initial: StructureOutWire;
  canEdit: boolean;
}) {
  const id = useId();
  const router = useRouter();
  const sheets = initial.sheets;
  const [mappings, setMappings] = useState<SheetMappingWire[]>(() =>
    initial.structure?.sheets.length ? initial.structure.sheets : sheets[0] ? [blankMapping(sheets[0])] : [],
  );
  const [active, setActive] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<MappingResultWire | null>(null);

  // The worker is still reading the file: refresh until the proposal arrives.
  useEffect(() => {
    if (!POLL_STATUSES.has(initial.status)) return;
    const timer = setInterval(() => router.refresh(), 2000);
    return () => clearInterval(timer);
  }, [initial.status, router]);

  const mapping = mappings[active] ?? null;
  const sheet = useMemo(() => sheets.find((s) => s.name === mapping?.sheet) ?? null, [sheets, mapping]);
  const columns = sheet ? Array.from({ length: Math.min(sheet.cols, 26) }, (_, i) => letter(i + 1)) : [];

  const update = (patch: Partial<SheetMappingWire>) =>
    setMappings((prev) => prev.map((m, i) => (i === active ? { ...m, ...patch } : m)));

  async function save() {
    setError(null);
    setResult(null);
    setBusy(true);
    try {
      const res = await fetch(`/api/v1/questionnaires/${encodeURIComponent(questionnaireId)}/structure`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          template: initial.structure?.template ?? "manual",
          confidence: 1,
          sheets: mappings,
          notes: initial.structure?.notes ?? [],
        }),
      });
      if (!res.ok) {
        setError(await problemMessage(res, `Saving the mapping failed (${res.status}).`));
        return;
      }
      setResult((await res.json()) as MappingResultWire);
      router.refresh();
    } catch {
      setError("Saving failed: the server could not be reached.");
    } finally {
      setBusy(false);
    }
  }

  if (POLL_STATUSES.has(initial.status)) {
    return (
      <p className="flex items-center gap-2 border border-line bg-surface-warm p-6 text-sm text-ink-700" aria-live="polite">
        <Loader2 aria-hidden="true" className="size-4 animate-spin motion-reduce:animate-none" /> Reading the file and proposing a
        mapping…
      </p>
    );
  }
  if (!sheets.length) {
    return <p className="border border-line bg-danger-50 p-6 text-sm text-ink-800">No readable sheets were found in this file.</p>;
  }

  return (
    <div className="flex flex-col gap-6">
      {initial.structure ? (
        <p className="text-sm text-ink-700">
          Proposed by RaaS: <span className="font-semibold text-ink-950">{templateLabel(initial.structure.template)}</span>
          {initial.structure.template !== "manual" ? " template" : ""} · confidence{" "}
          {Math.round(initial.structure.confidence * 100)}%{initial.confirmed ? " · confirmed" : ""}.
          {initial.structure.notes.length ? ` ${initial.structure.notes.join(" ")}` : ""}
        </p>
      ) : null}

      <div className="flex flex-wrap items-center gap-2" role="tablist" aria-label="Mapped sheets">
        {mappings.map((m, i) => (
          <button
            key={`${m.sheet}-${i}`}
            type="button"
            role="tab"
            aria-selected={i === active}
            onClick={() => setActive(i)}
            className={cn(
              "border-b-[3px] px-1 pb-2 text-sm font-medium",
              i === active ? "border-ember-600 text-ink-950" : "border-transparent text-ink-500 hover:text-ink-900",
            )}
          >
            {m.sheet}
          </button>
        ))}
        {canEdit && mappings.length < Math.min(sheets.length, 20) ? (
          <Button
            variant="ghost"
            size="sm"
            onClick={() => {
              const unused = sheets.find((s) => !mappings.some((m) => m.sheet === s.name)) ?? sheets[0];
              if (!unused) return;
              setMappings((prev) => [...prev, blankMapping(unused)]);
              setActive(mappings.length);
            }}
          >
            <Plus aria-hidden="true" /> Add sheet
          </Button>
        ) : null}
      </div>

      {mapping ? (
        <fieldset disabled={!canEdit || busy} className="grid gap-4 border border-line bg-canvas p-5 md:grid-cols-3 lg:grid-cols-4">
          <legend className="sr-only">Mapping for {mapping.sheet}</legend>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor={`${id}-sheet`}>Sheet</Label>
            <Select id={`${id}-sheet`} value={mapping.sheet} onChange={(e) => update({ sheet: e.target.value })}>
              {sheets.map((s) => (
                <option key={s.name} value={s.name}>
                  {s.name}
                  {s.hidden ? " (hidden)" : ""}
                </option>
              ))}
            </Select>
          </div>
          {(
            [
              ["header_row", "Header row", false],
              ["first_row", "First question row", true],
              ["last_row", "Last row (optional)", false],
            ] as const
          ).map(([key, label, required]) => (
            <div key={key} className="flex flex-col gap-1.5">
              <Label htmlFor={`${id}-${key}`}>{label}</Label>
              <Input
                id={`${id}-${key}`}
                type="number"
                min={1}
                value={mapping[key] ?? ""}
                onChange={(e) => {
                  const n = Number.parseInt(e.target.value, 10);
                  update({ [key]: Number.isFinite(n) && n > 0 ? n : required ? 1 : null });
                }}
              />
            </div>
          ))}
          {ROLES.map((role) => (
            <div key={role.key} className="flex flex-col gap-1.5">
              <Label htmlFor={`${id}-${role.key}`}>{role.label}</Label>
              <Select
                id={`${id}-${role.key}`}
                value={mapping[role.key] ?? ""}
                onChange={(e) => update({ [role.key]: e.target.value || (role.required ? "A" : null) })}
              >
                {!role.required ? <option value="">—</option> : null}
                {columns.map((c) => (
                  <option key={c} value={c}>
                    Column {c}
                    {sheet?.preview[(mapping.header_row ?? 1) - 1]?.[c.charCodeAt(0) - 65]
                      ? ` · ${sheet.preview[(mapping.header_row ?? 1) - 1]?.[c.charCodeAt(0) - 65]?.slice(0, 30)}`
                      : ""}
                  </option>
                ))}
              </Select>
            </div>
          ))}
          <div className="flex flex-col gap-1.5 md:col-span-2">
            <Label htmlFor={`${id}-allowed`}>Allowed answers (optional)</Label>
            <Input
              id={`${id}-allowed`}
              placeholder="Yes, No, N/A"
              aria-describedby={`${id}-allowed-hint`}
              value={mapping.allowed_values?.join(", ") ?? ""}
              onChange={(e) => {
                const values = e.target.value
                  .split(",")
                  .map((v) => v.trim())
                  .filter(Boolean);
                update({ allowed_values: values.length ? values : null });
              }}
            />
            <p id={`${id}-allowed-hint`} className="text-xs text-ink-500">
              Used when the answer cell has no dropdown of its own.
            </p>
          </div>
          {canEdit && mappings.length > 1 ? (
            <div className="flex items-end">
              <Button
                variant="ghost"
                size="sm"
                onClick={() => {
                  setMappings((prev) => prev.filter((_, i) => i !== active));
                  setActive(0);
                }}
              >
                <Trash2 aria-hidden="true" /> Remove sheet
              </Button>
            </div>
          ) : null}
        </fieldset>
      ) : null}

      {sheet && mapping ? <SheetPreview sheet={sheet} mapping={mapping} /> : null}

      <div className="flex flex-wrap items-center gap-3">
        {canEdit ? (
          <Button onClick={save} disabled={busy || mappings.length === 0}>
            {busy ? <Loader2 aria-hidden="true" className="animate-spin motion-reduce:animate-none" /> : <Check aria-hidden="true" />}
            {initial.confirmed ? "Save mapping" : "Confirm mapping"}
          </Button>
        ) : (
          <p className="text-xs text-ink-500">Your role can view the mapping but not change it.</p>
        )}
        <Button asChild variant="subtle">
          <Link href={`/questionnaires/${questionnaireId}`}>Back to questionnaire</Link>
        </Button>
        {error ? (
          <p role="alert" className="text-sm font-medium text-danger-700">
            {error}
          </p>
        ) : null}
      </div>

      {result ? (
        <section aria-label="Extracted questions" className="flex flex-col gap-3 border border-line bg-canvas p-5">
          <p className="text-sm text-ink-800">
            <span className="tabular font-semibold text-ink-950">{result.question_count}</span> questions extracted.{" "}
            <Link href={`/questionnaires/${questionnaireId}`} className="font-semibold text-ember-700 hover:underline">
              Continue to drafting →
            </Link>
          </p>
          <ol className="divide-y divide-line text-sm">
            {result.preview.map((q) => (
              <li key={q.id} className="flex gap-3 py-2">
                <span className="w-24 shrink-0 font-mono text-xs text-ink-500">{q.ref}</span>
                <span className="text-ink-900">{q.text}</span>
                <span className="ml-auto shrink-0 text-xs text-ink-500">
                  {q.answer_format.allowed_values?.join(" / ") || q.answer_format.type.replace("_", " ")}
                </span>
              </li>
            ))}
          </ol>
        </section>
      ) : null}
    </div>
  );
}

function SheetPreview({ sheet, mapping }: { sheet: SheetSummaryWire; mapping: SheetMappingWire }) {
  const width = Math.min(sheet.cols, 26);
  const toneFor = (col: string) => ROLES.find((r) => mapping[r.key] === col)?.tone ?? "";
  const roleFor = (col: string) => ROLES.find((r) => mapping[r.key] === col)?.label;
  return (
    <div className="overflow-x-auto border border-line">
      <table className="min-w-full border-collapse text-xs" aria-label={`First rows of ${sheet.name}`}>
        <thead>
          <tr>
            <th scope="col" className="w-10 border-b border-line bg-surface px-2 py-1.5 text-ink-500">
              #
            </th>
            {Array.from({ length: width }, (_, i) => letter(i + 1)).map((c) => (
              <th key={c} scope="col" className={cn("border-b border-l border-line px-2 py-1.5 text-left font-mono", toneFor(c) || "bg-surface")}>
                {c}
                {roleFor(c) ? <span className="ml-1 font-sans font-semibold text-ink-900">· {roleFor(c)}</span> : null}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {sheet.preview.map((row, r) => {
            const rowNo = r + 1;
            const isHeader = rowNo === mapping.header_row;
            const inRange = rowNo >= mapping.first_row && (mapping.last_row === null || rowNo <= mapping.last_row);
            return (
              <tr key={rowNo} className={cn(isHeader && "font-semibold", !inRange && !isHeader && "text-ink-400")}>
                <th scope="row" className="border-t border-line bg-surface px-2 py-1 text-right font-mono font-normal text-ink-500">
                  {rowNo}
                </th>
                {Array.from({ length: width }, (_, c) => (
                  <td
                    key={c}
                    className={cn("max-w-64 truncate border-t border-l border-line px-2 py-1", inRange && toneFor(letter(c + 1)))}
                    title={row[c] ?? ""}
                  >
                    {row[c] ?? ""}
                  </td>
                ))}
              </tr>
            );
          })}
        </tbody>
      </table>
      {sheet.rows > sheet.preview.length ? (
        <p className="border-t border-line bg-surface px-3 py-1.5 text-xs text-ink-500">
          Showing {sheet.preview.length} of {sheet.rows} rows{sheet.truncated ? " (the sheet was truncated at the row limit)" : ""}.
        </p>
      ) : null}
    </div>
  );
}

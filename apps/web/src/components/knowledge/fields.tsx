"use client";

import { Label, Select } from "@/components/ui/input";
import type { Classification, DocumentKind, WorkspaceGroup } from "@/lib/api/types";
import { CLASSIFICATION_LABEL, DOCUMENT_KIND_LABEL } from "@/lib/labels";

export const CLASSIFICATIONS: Classification[] = ["public", "nda", "internal", "restricted"];
export const DOCUMENT_KINDS: DocumentKind[] = ["soc2_report", "policy", "certificate", "architecture", "procedure", "other"];

export const CLASSIFICATION_HINT: Record<Classification, string> = {
  public: "Safe to share with anyone.",
  nda: "Shareable with prospects under NDA.",
  internal: "Staff only. Never disclosed in a questionnaire above its level.",
  restricted: "Named groups only. Never used in questionnaire answers.",
};

export function KindSelect({ id, value, onChange }: { id: string; value: DocumentKind; onChange: (v: DocumentKind) => void }) {
  return (
    <div className="flex flex-col gap-1.5">
      <Label htmlFor={id}>Document type</Label>
      <Select id={id} value={value} onChange={(e) => onChange(e.target.value as DocumentKind)}>
        {DOCUMENT_KINDS.map((k) => (
          <option key={k} value={k}>
            {DOCUMENT_KIND_LABEL[k]}
          </option>
        ))}
      </Select>
    </div>
  );
}

export function ClassificationSelect({
  id,
  value,
  onChange,
}: {
  id: string;
  value: Classification;
  onChange: (v: Classification) => void;
}) {
  return (
    <div className="flex flex-col gap-1.5">
      <Label htmlFor={id}>Classification</Label>
      <Select
        id={id}
        value={value}
        aria-describedby={`${id}-hint`}
        onChange={(e) => onChange(e.target.value as Classification)}
      >
        {CLASSIFICATIONS.map((c) => (
          <option key={c} value={c}>
            {CLASSIFICATION_LABEL[c]}
          </option>
        ))}
      </Select>
      <p id={`${id}-hint`} className="text-xs text-ink-500">
        {CLASSIFICATION_HINT[value]}
      </p>
    </div>
  );
}

/** Access groups as a checkbox list; at least one is required (the API rejects an empty ACL). */
export function GroupPicker({
  idPrefix,
  groups,
  value,
  onChange,
}: {
  idPrefix: string;
  groups: WorkspaceGroup[];
  value: string[];
  onChange: (v: string[]) => void;
}) {
  const toggle = (name: string, checked: boolean) =>
    onChange(checked ? [...value, name] : value.filter((g) => g !== name));
  return (
    <fieldset className="flex flex-col gap-1.5">
      <legend className="text-sm font-semibold text-ink-800">Access groups</legend>
      <p className="text-xs text-ink-500">
        Who may see and cite this document. <span className="font-mono">all</span> means every member.
      </p>
      <div className="mt-1 flex flex-wrap gap-x-4 gap-y-2">
        {groups.map((g) => {
          const id = `${idPrefix}-group-${g.name}`;
          return (
            <label key={g.name} htmlFor={id} className="flex items-center gap-2 text-sm text-ink-800">
              <input
                id={id}
                type="checkbox"
                className="size-4 accent-ember-600"
                checked={value.includes(g.name)}
                onChange={(e) => toggle(g.name, e.target.checked)}
              />
              <span className="font-mono text-[0.8125rem]">{g.name}</span>
              <span className="text-xs text-ink-500">({g.memberCount})</span>
            </label>
          );
        })}
      </div>
    </fieldset>
  );
}

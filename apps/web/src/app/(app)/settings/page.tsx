import type { Metadata } from "next";
import { PageHeader, SectionHeading } from "@/components/layout/page-header";
import { Badge } from "@/components/ui/badge";
import { Avatar, Switch } from "@/components/ui/misc";
import { Table, TBody, TD, TH, THead, TR } from "@/components/ui/table";
import { api } from "@/lib/api/client";
import { can } from "@/lib/authz";
import { ROLE_LABEL } from "@/lib/labels";
import { getSession } from "@/lib/session";
import { formatPercent } from "@/lib/utils";

export const metadata: Metadata = { title: "Settings" };

export default async function SettingsPage() {
  const [session, settings] = await Promise.all([getSession(), api.settings()]);
  const isAdmin = session ? can.administer(session.user.role) : false;

  return (
    <>
      <PageHeader
        eyebrow="Administration"
        title="Workspace settings"
        description={
          isAdmin
            ? "Review policy, model routing and who owns which topics. Changes are recorded in the audit log."
            : "You can view these settings. Only workspace admins can change them."
        }
      />

      <section aria-labelledby="review-policy" className="flex flex-col gap-5">
        <SectionHeading id="review-policy" title="Review policy" description="How confident an answer must be before it skips human review." />
        <div className="grid gap-px border border-line bg-line md:grid-cols-3">
          <div className="flex flex-col gap-2 bg-canvas p-5">
            <p className="text-sm font-semibold text-ink-900">Confidence threshold</p>
            <p className="tabular text-3xl font-semibold text-ink-950">{formatPercent(settings.confidenceThreshold)}</p>
            <p className="text-xs text-ink-500">Answers below this score are routed to the topic owner.</p>
          </div>
          <SettingToggle
            id="require-signoff"
            label="Require sign-off before export"
            description="Every answer needs a human approval before the file can be exported."
            checked={settings.requireSignoff}
          />
          <SettingToggle
            id="auto-approve"
            label="Auto-approve high-confidence answers"
            description={
              settings.autoApproveAvailable
                ? "Approve answers above the threshold automatically."
                : "Available once confidence is calibrated on at least 500 reviewed answers."
            }
            checked={settings.autoApprove}
            unavailable={!settings.autoApproveAvailable}
          />
        </div>
      </section>

      <section aria-labelledby="model-policy" className="flex flex-col gap-5">
        <SectionHeading id="model-policy" title="Model & disclosure policy" />
        <div className="grid gap-px border border-line bg-line md:grid-cols-2">
          <div className="flex flex-col gap-3 bg-canvas p-5">
            <p className="text-sm font-semibold text-ink-900">Model routing</p>
            <div className="flex flex-col gap-2 text-sm">
              {[
                ["standard", "Standard", "Best model per task across Anthropic, Azure OpenAI and OpenAI."],
                ["azure_only", "Azure only", "All inference stays inside Azure (Azure OpenAI and Claude on Microsoft Foundry)."],
              ].map(([value, label, hint]) => (
                <div
                  key={value}
                  className={`flex flex-col gap-0.5 border p-3 ${settings.modelPolicy === value ? "border-ember-600 bg-ember-50/60" : "border-line"}`}
                >
                  <span className="font-semibold text-ink-900">
                    {label}
                    {settings.modelPolicy === value ? <span className="ml-2 text-xs font-medium text-ember-700">Current</span> : null}
                  </span>
                  <span className="text-xs text-ink-500">{hint}</span>
                </div>
              ))}
            </div>
          </div>
          <div className="flex flex-col gap-3 bg-canvas p-5">
            <p className="text-sm font-semibold text-ink-900">Externally disclosable groups</p>
            <p className="text-xs text-ink-500">
              Questionnaire runs may only draw on documents shared with these groups, up to each questionnaire&apos;s
              disclosure level.
            </p>
            <div className="flex flex-wrap gap-1.5">
              {settings.disclosableGroups.map((g) => (
                <span key={g} className="rounded-xs border border-line bg-surface px-2 py-1 font-mono text-xs text-ink-800">
                  {g}
                </span>
              ))}
            </div>
          </div>
        </div>
      </section>

      <section aria-labelledby="topic-owners" className="grid gap-8 xl:grid-cols-2">
        <div className="flex flex-col gap-5">
          <SectionHeading id="topic-owners" title="Topic owners" description="Who receives review requests for each topic." />
          <Table aria-label="Topic owners">
            <THead>
              <TR>
                <TH>Topic</TH>
                <TH>Owner</TH>
              </TR>
            </THead>
            <TBody>
              {settings.topicOwners.map((t) => (
                <TR key={t.topic}>
                  <TD className="font-medium text-ink-950">{t.topic}</TD>
                  <TD>{t.owner}</TD>
                </TR>
              ))}
            </TBody>
          </Table>
        </div>
        <div className="flex flex-col gap-5">
          <SectionHeading title="Members" description={`${settings.members.length} people in this workspace.`} />
          <Table aria-label="Members">
            <THead>
              <TR>
                <TH>Name</TH>
                <TH>Role</TH>
              </TR>
            </THead>
            <TBody>
              {settings.members.map((m) => (
                <TR key={m.email}>
                  <TD>
                    <span className="flex items-center gap-3">
                      <Avatar name={m.name} className="h-7 w-7 text-[0.625rem]" />
                      <span className="flex flex-col">
                        <span className="font-medium text-ink-950">{m.name}</span>
                        <span className="text-xs text-ink-500">{m.email}</span>
                      </span>
                    </span>
                  </TD>
                  <TD>
                    <Badge tone={m.role === "admin" ? "ink" : "neutral"}>{ROLE_LABEL[m.role]}</Badge>
                  </TD>
                </TR>
              ))}
            </TBody>
          </Table>
        </div>
      </section>
    </>
  );
}

function SettingToggle({
  id,
  label,
  description,
  checked,
  unavailable = false,
}: {
  id: string;
  label: string;
  description: string;
  checked: boolean;
  unavailable?: boolean;
}) {
  return (
    <div className="flex flex-col gap-3 bg-canvas p-5">
      <div className="flex items-center justify-between gap-4">
        <label htmlFor={id} className="text-sm font-semibold text-ink-900">
          {label}
        </label>
        <Switch id={id} checked={checked} disabled aria-describedby={`${id}-hint`} />
      </div>
      <p id={`${id}-hint`} className="text-xs text-ink-500">
        {description}
        {unavailable ? null : " Editing is enabled when the workspace API is connected."}
      </p>
    </div>
  );
}

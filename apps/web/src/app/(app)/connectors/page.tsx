import { CheckCircle2, Clock3, Lock, PlugZap, TriangleAlert } from "lucide-react";
import type { Metadata } from "next";
import { PageHeader } from "@/components/layout/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api/client";
import type { ConnectorStatus } from "@/lib/api/types";
import { CONNECTOR_STATUS_LABEL } from "@/lib/labels";
import { formatCount, formatRelative } from "@/lib/utils";

export const metadata: Metadata = { title: "Connectors" };

const STATUS_BADGE: Record<ConnectorStatus, { tone: "success" | "neutral" | "danger" | "outline"; icon: typeof CheckCircle2 }> = {
  connected: { tone: "success", icon: CheckCircle2 },
  available: { tone: "outline", icon: PlugZap },
  error: { tone: "danger", icon: TriangleAlert },
  coming_soon: { tone: "neutral", icon: Clock3 },
};

export default async function ConnectorsPage() {
  const connectors = await api.connectors();
  return (
    <>
      <PageHeader
        eyebrow="Administration"
        title="Connectors"
        description="Live systems RaaS can check answers against. Every connector is read-only, uses least-privilege scopes, and every call is audited."
      />

      <div className="flex items-start gap-3 border-l-[3px] border-ember-600 bg-surface-warm px-5 py-4 text-sm text-ink-700">
        <Lock aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-ember-700" />
        <p>
          Credentials are envelope-encrypted and only the MCP gateway can decrypt them, for the duration of a single
          questionnaire run. Tools that could write or reach the internet are never exposed to the agent.
        </p>
      </div>

      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
        {connectors.map((c) => {
          const status = STATUS_BADGE[c.status];
          const StatusIcon = status.icon;
          return (
            <article key={c.id} className="flex flex-col gap-4 border border-line bg-canvas p-6">
              <div className="flex items-start justify-between gap-3">
                <div className="flex flex-col gap-1">
                  <p className="eyebrow">{c.category}</p>
                  <h2 className="text-lg text-ink-950">{c.name}</h2>
                </div>
                <Badge tone={status.tone}>
                  <StatusIcon aria-hidden="true" className="size-3.5" /> {CONNECTOR_STATUS_LABEL[c.status]}
                </Badge>
              </div>
              <p className="text-sm leading-relaxed text-ink-700">{c.description}</p>
              <div className="flex flex-wrap gap-1">
                {c.scopes.map((s) => (
                  <span key={s} className="rounded-xs bg-surface px-1.5 py-0.5 font-mono text-[0.6875rem] text-ink-700">
                    {s}
                  </span>
                ))}
              </div>
              <div className="mt-auto flex items-center justify-between gap-3 border-t border-line pt-4 text-xs text-ink-500">
                {c.status === "connected" ? (
                  <span>
                    {c.toolsEnabled > 0 ? `${c.toolsEnabled} tools` : "Notifications"}
                    {c.callsLast30d ? ` · ${formatCount(c.callsLast30d)} calls (30d)` : ""}
                    {c.lastCheckedAt ? ` · ${formatRelative(c.lastCheckedAt)}` : ""}
                  </span>
                ) : (
                  <span>{c.status === "coming_soon" ? "On the roadmap" : "Not connected"}</span>
                )}
                {c.status === "connected" ? (
                  <Button size="sm" variant="subtle" disabled title="Connector management arrives in Phase 3">
                    Manage
                  </Button>
                ) : c.status === "available" ? (
                  <Button size="sm" disabled title="Connector consent flows arrive in Phase 3">
                    Connect
                  </Button>
                ) : null}
              </div>
            </article>
          );
        })}
      </div>
    </>
  );
}

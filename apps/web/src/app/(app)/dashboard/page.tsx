import { FileUp, Upload } from "lucide-react";
import type { Metadata } from "next";
import Link from "next/link";
import { AutoFillTrendChart, CompletedPerWeekChart, ReviewLoadChart } from "@/components/domain/charts";
import { QuestionnaireProgress } from "@/components/domain/questionnaire-progress";
import { StatTile } from "@/components/domain/stat-tile";
import { QuestionnaireStatusPill } from "@/components/domain/status";
import { PageHeader } from "@/components/layout/page-header";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { api } from "@/lib/api/client";
import { getSession } from "@/lib/session";
import { formatCount, formatCurrency, formatDate } from "@/lib/utils";

export const metadata: Metadata = { title: "Dashboard" };

export default async function DashboardPage() {
  const [session, metrics, questionnaires] = await Promise.all([getSession(), api.metrics(), api.questionnaires()]);
  const firstName = session?.user.name.split(" ")[0] ?? "there";
  const active = questionnaires.filter((q) => !["exported", "completed"].includes(q.status));

  return (
    <>
      <PageHeader
        eyebrow={`${session?.user.tenantName ?? "Workspace"} · Overview`}
        title={`Welcome back, ${firstName}`}
        description={`${metrics.openReviews} answers are waiting for review across ${active.length} active questionnaires.`}
        actions={
          <>
            <Button asChild variant="secondary">
              <Link href="/library/documents">
                <Upload aria-hidden="true" /> Add documents
              </Link>
            </Button>
            <Button asChild>
              <Link href="/questionnaires">
                <FileUp aria-hidden="true" /> New questionnaire
              </Link>
            </Button>
          </>
        }
      />

      <section aria-label="Key metrics" className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <StatTile
          label="Hours saved · last 30 days"
          value={formatCount(metrics.hoursSaved30d)}
          unit="h"
          delta={metrics.hoursSavedDelta}
          deltaLabel={`+${Math.round(metrics.hoursSavedDelta * 100)}%`}
          context="vs prior 30 days"
          trend={metrics.hoursSavedTrend}
        />
        <StatTile
          label="Answers accepted without edits"
          value={`${Math.round(metrics.acceptanceRate * 100)}`}
          unit="%"
          delta={metrics.acceptanceDelta}
          deltaLabel={`+${Math.round(metrics.acceptanceDelta * 100)} pts`}
          context="vs prior 30 days"
        />
        <StatTile
          label="Median turnaround"
          value={metrics.medianTurnaroundDays.toFixed(1)}
          unit="days"
          context={`Baseline before RaaS: ${metrics.turnaroundBaselineDays} days`}
        />
        <StatTile
          label="LLM cost per questionnaire"
          value={formatCurrency(metrics.costPerQuestionnaire)}
          delta={metrics.costDelta}
          deltaLabel={`${Math.round(metrics.costDelta * 100)}%`}
          goodDirection="down"
          context="library reuse is rising"
        />
      </section>

      <section className="grid gap-4 xl:grid-cols-3">
        <Card className="xl:col-span-2">
          <CardHeader>
            <CardTitle>Auto-fill rate by week</CardTitle>
            <CardDescription>Share of questions answered at or above the review threshold, last 12 weeks.</CardDescription>
          </CardHeader>
          <CardContent>
            <AutoFillTrendChart data={metrics.autoFillTrend} />
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>Open reviews by topic</CardTitle>
            <CardDescription>Where subject-matter experts are needed now.</CardDescription>
          </CardHeader>
          <CardContent>
            <ReviewLoadChart data={metrics.reviewLoadByTopic} />
          </CardContent>
        </Card>
      </section>

      <section className="grid gap-4 xl:grid-cols-3">
        <Card>
          <CardHeader>
            <CardTitle>Questionnaires completed per week</CardTitle>
            <CardDescription>Exported to customers, last 12 weeks.</CardDescription>
          </CardHeader>
          <CardContent>
            <CompletedPerWeekChart data={metrics.completedPerWeek} />
          </CardContent>
        </Card>
        <Card className="xl:col-span-2">
          <CardHeader className="flex-row items-end justify-between">
            <div className="flex flex-col gap-1.5">
              <CardTitle>Active questionnaires</CardTitle>
              <CardDescription>Runs in progress and awaiting review.</CardDescription>
            </div>
            <Button asChild variant="link" withArrow={false}>
              <Link href="/questionnaires">View all</Link>
            </Button>
          </CardHeader>
          <CardContent className="p-0">
            <ul className="divide-y divide-line border-t border-line">
              {active.map((q) => (
                <li key={q.id}>
                  <Link
                    href={`/questionnaires/${q.id}`}
                    className="grid gap-3 px-5 py-4 transition-colors hover:bg-surface md:grid-cols-[1.3fr_1fr_auto] md:items-center"
                  >
                    <span className="flex flex-col gap-1">
                      <span className="text-sm font-semibold text-ink-950">{q.name}</span>
                      <span className="text-xs text-ink-500">
                        {q.framework} · due {formatDate(q.dueDate)} · {q.owner}
                      </span>
                    </span>
                    <QuestionnaireProgress totals={q.totals} showLegend={false} />
                    <span className="md:justify-self-end">
                      <QuestionnaireStatusPill status={q.status} />
                    </span>
                  </Link>
                </li>
              ))}
            </ul>
          </CardContent>
        </Card>
      </section>
    </>
  );
}

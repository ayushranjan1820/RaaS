import type { Metadata } from "next";
import { DemoNote } from "@/components/domain/demo-note";
import { ReviewWorkspace } from "@/components/domain/review-workspace";
import { PageHeader } from "@/components/layout/page-header";
import { api } from "@/lib/api/client";
import { can } from "@/lib/authz";
import { getSession } from "@/lib/session";

export const metadata: Metadata = { title: "Review queue" };

export default async function ReviewPage() {
  const [session, queue, questionnaires, settings] = await Promise.all([
    getSession(),
    api.reviewQueue(),
    api.questionnaires(),
    api.settings(),
  ]);
  const names = Object.fromEntries(questionnaires.map((q) => [q.id, q.customer]));
  return (
    <>
      <PageHeader
        eyebrow="Workspace"
        title="Review queue"
        description="Answers below the confidence threshold, flagged conflicts and gaps — routed to you and your topics."
      />
      <DemoNote resource="review-queue">Demo workspace: sample review items from Meridian Bank. Dashboard totals cover all questionnaires.</DemoNote>
      {queue.length > 0 ? (
        <ReviewWorkspace
          initialQuestions={queue}
          threshold={settings.confidenceThreshold}
          canReview={session ? can.review(session.user.role) : false}
          initialFilter="needs_review"
          showQuestionnaire
          questionnaireNames={names}
        />
      ) : (
        <p className="border border-dashed border-line p-12 text-center text-sm text-ink-500">
          Nothing to review. New items appear here as runs progress.
        </p>
      )}
    </>
  );
}

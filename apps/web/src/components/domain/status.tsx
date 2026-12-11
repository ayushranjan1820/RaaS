import {
  AlertTriangle,
  CheckCircle2,
  CircleDashed,
  CircleSlash,
  Clock3,
  FileCheck2,
  Loader2,
  type LucideIcon,
  ShieldAlert,
  ShieldCheck,
  XCircle,
} from "lucide-react";
import { Badge, type BadgeProps } from "@/components/ui/badge";
import type { Classification, DocumentStatus, QuestionnaireStatus, QuestionStatus } from "@/lib/api/types";
import {
  CLASSIFICATION_LABEL,
  DOCUMENT_STATUS_LABEL,
  QUESTION_STATUS_LABEL,
  QUESTIONNAIRE_STATUS_LABEL,
} from "@/lib/labels";
import { cn } from "@/lib/utils";

type Tone = NonNullable<BadgeProps["tone"]>;
type Spec = { tone: Tone; icon: LucideIcon; spin?: boolean };

const QUESTION_SPEC: Record<QuestionStatus, Spec> = {
  pending: { tone: "neutral", icon: CircleDashed },
  queued: { tone: "neutral", icon: Clock3 },
  drafting: { tone: "neutral", icon: Loader2, spin: true },
  verifying: { tone: "info", icon: Loader2, spin: true },
  ready: { tone: "success", icon: CheckCircle2 },
  needs_review: { tone: "warning", icon: AlertTriangle },
  approved: { tone: "ink", icon: ShieldCheck },
  rejected: { tone: "danger", icon: XCircle },
  skipped: { tone: "neutral", icon: CircleSlash },
  failed: { tone: "danger", icon: XCircle },
};

/** Status pill: color is always paired with an icon and a text label (never color alone). */
export function QuestionStatusPill({ status, className }: { status: QuestionStatus; className?: string }) {
  const spec = QUESTION_SPEC[status];
  const Icon = spec.icon;
  return (
    <Badge tone={spec.tone} className={className}>
      <Icon aria-hidden="true" className={cn("size-3.5", spec.spin && "animate-spin motion-reduce:animate-none")} />
      {QUESTION_STATUS_LABEL[status]}
    </Badge>
  );
}

const QUESTIONNAIRE_SPEC: Record<QuestionnaireStatus, Spec> = {
  uploaded: { tone: "neutral", icon: Clock3 },
  analyzing: { tone: "info", icon: Loader2, spin: true },
  mapping_review: { tone: "ember", icon: CircleDashed },
  ready: { tone: "neutral", icon: Clock3 },
  queued: { tone: "neutral", icon: Clock3 },
  running: { tone: "info", icon: Loader2, spin: true },
  in_review: { tone: "warning", icon: AlertTriangle },
  completed: { tone: "success", icon: CheckCircle2 },
  exported: { tone: "ink", icon: FileCheck2 },
  failed: { tone: "danger", icon: XCircle },
};

export function QuestionnaireStatusPill({ status }: { status: QuestionnaireStatus }) {
  const spec = QUESTIONNAIRE_SPEC[status];
  const Icon = spec.icon;
  return (
    <Badge tone={spec.tone}>
      <Icon aria-hidden="true" className={cn("size-3.5", spec.spin && "animate-spin motion-reduce:animate-none")} />
      {QUESTIONNAIRE_STATUS_LABEL[status]}
    </Badge>
  );
}

const DOCUMENT_SPEC: Record<DocumentStatus, Spec> = {
  uploaded: { tone: "neutral", icon: Clock3 },
  scanning: { tone: "info", icon: Loader2, spin: true },
  parsing: { tone: "info", icon: Loader2, spin: true },
  indexing: { tone: "info", icon: Loader2, spin: true },
  indexed: { tone: "success", icon: CheckCircle2 },
  failed: { tone: "danger", icon: XCircle },
  quarantined: { tone: "danger", icon: ShieldAlert },
  superseded: { tone: "neutral", icon: CircleSlash },
  deleting: { tone: "neutral", icon: Loader2, spin: true },
};

export function DocumentStatusPill({ status }: { status: DocumentStatus }) {
  const spec = DOCUMENT_SPEC[status];
  const Icon = spec.icon;
  return (
    <Badge tone={spec.tone}>
      <Icon aria-hidden="true" className={cn("size-3.5", spec.spin && "animate-spin motion-reduce:animate-none")} />
      {DOCUMENT_STATUS_LABEL[status]}
    </Badge>
  );
}

const CLASSIFICATION_TONE: Record<Classification, Tone> = {
  public: "outline",
  nda: "info",
  internal: "ember",
  restricted: "danger",
};

/** Disclosure classification. Restricted sources never reach a questionnaire answer. */
export function ClassificationBadge({ value }: { value: Classification }) {
  return (
    <Badge tone={CLASSIFICATION_TONE[value]} className="font-semibold tracking-wide uppercase">
      <span className="sr-only">Classification: </span>
      {CLASSIFICATION_LABEL[value]}
    </Badge>
  );
}

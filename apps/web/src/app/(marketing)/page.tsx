import {
  ArrowRight,
  BadgeCheck,
  BookOpenCheck,
  CheckCircle2,
  FileSpreadsheet,
  Layers3,
  LockKeyhole,
  MessagesSquare,
  Radar,
  ShieldCheck,
} from "lucide-react";
import Link from "next/link";
import { CardArt, HeroArt } from "@/components/marketing/art";
import { Button } from "@/components/ui/button";
import { BRAND } from "@/theme/brand";

const STEPS = [
  {
    title: "Connect your knowledge",
    body: "Upload SOC 2 reports, policies and past questionnaires. Every document carries a classification and access groups from day one.",
  },
  {
    title: "Drop in the questionnaire",
    body: "SIG, CAIQ, HECVAT or a custom spreadsheet. RaaS detects the structure, answer columns and dropdown values for you to confirm.",
  },
  {
    title: "Drafted, cited, verified",
    body: "Each answer is drafted from your sources, cited to the exact paragraph, and checked against live systems such as Entra ID, GitHub and Azure.",
  },
  {
    title: "Review only what matters",
    body: "Low-confidence answers go to the right expert in Slack or the review queue. Export the original file with only the answer cells changed.",
  },
];

const FEATURES = [
  {
    icon: BookOpenCheck,
    eyebrow: "Advanced retrieval",
    title: "Citations you can check in one click",
    body: "Hybrid search with reranking finds the exact passage. Every quote is verified verbatim against the indexed source before it reaches you.",
  },
  {
    icon: Radar,
    eyebrow: "Live verification",
    title: "Answers that match reality",
    body: "A governed, read-only gateway checks claims against your identity, code and cloud systems — and flags drift between documents and live posture.",
  },
  {
    icon: MessagesSquare,
    eyebrow: "Human in the loop",
    title: "Confidence-based routing",
    body: "Answers below your threshold go to topic owners with the evidence attached. Approve, edit or reject without leaving Slack.",
  },
  {
    icon: Layers3,
    eyebrow: "Answer library",
    title: "Approved once, reused safely",
    body: "Approved answers return to a versioned library that inherits source permissions and goes stale automatically when a source changes.",
  },
  {
    icon: FileSpreadsheet,
    eyebrow: "Faithful export",
    title: "The customer's file, untouched",
    body: "Byte-preserving export writes only the answer cells, so formatting, validations and macros survive. DOCX and evidence packs included.",
  },
  {
    icon: LockKeyhole,
    eyebrow: "Enterprise grade",
    title: "Isolation by construction",
    body: "Row-level tenant isolation, mandatory retrieval filters, read-only connectors and full audit trails. Deploy in our cloud or yours.",
  },
];

const INSIGHTS = [
  {
    art: "a" as const,
    eyebrow: "Point of view",
    title: "Why abstaining beats guessing in security questionnaires",
    meta: "6 min read",
  },
  {
    art: "b" as const,
    eyebrow: "Field guide",
    title: "Documents versus live posture: catching drift before your customer does",
    meta: "8 min read",
  },
  {
    art: "c" as const,
    eyebrow: "Benchmark",
    title: "What a 300-question CAIQ really costs — and how to cut it",
    meta: "5 min read",
  },
];

export default function LandingPage() {
  return (
    <>
      {/* Hero */}
      <section className="border-b border-line">
        <div className="mx-auto grid max-w-7xl items-center gap-12 px-6 py-16 lg:grid-cols-[1.1fr_1fr] lg:py-24">
          <div className="flex flex-col gap-7">
            <p className="eyebrow">Trust automation for B2B teams</p>
            <h1 className="text-[2.75rem] leading-[1.1] text-ink-950 md:text-display">
              Security questionnaires,{" "}
              <span className="underline decoration-ember-600 decoration-[5px] underline-offset-[0.18em] [text-decoration-skip-ink:none]">
                answered with evidence.
              </span>
            </h1>
            <p className="max-w-xl text-lg leading-relaxed text-ink-700">{BRAND.description}</p>
            <div className="flex flex-wrap items-center gap-3">
              <Button asChild size="lg">
                <Link href="/login">
                  Book a demo <ArrowRight aria-hidden="true" />
                </Link>
              </Button>
              <Button asChild size="lg" variant="secondary">
                <Link href="/login">Explore the demo workspace</Link>
              </Button>
            </div>
            <ul className="flex flex-wrap gap-x-6 gap-y-2 pt-2 text-sm text-ink-700">
              {["Every answer cited", "Live-system verification", "Human sign-off by default"].map((t) => (
                <li key={t} className="flex items-center gap-2">
                  <CheckCircle2 aria-hidden="true" className="size-4 text-ember-700" /> {t}
                </li>
              ))}
            </ul>
          </div>
          <div className="relative">
            <HeroArt className="max-w-[560px]" />
            <AnswerPreview />
          </div>
        </div>
      </section>

      {/* Value band */}
      <section aria-label="Outcomes" className="bg-surface-warm">
        <dl className="mx-auto grid max-w-7xl gap-px bg-line px-0 sm:grid-cols-2 lg:grid-cols-4">
          {[
            ["Hours, not weeks", "First drafts of a 300-question workbook in under 30 minutes."],
            ["10–20% to review", "Experts see only the answers that need judgement."],
            ["0 unsupported claims", "No citation, no answer — the system abstains instead."],
            ["1 source of truth", "A living library that knows when an answer goes stale."],
          ].map(([title, body]) => (
            <div key={title} className="flex flex-col gap-2 bg-surface-warm px-6 py-10">
              <dt className="font-serif text-2xl font-semibold text-ink-950">{title}</dt>
              <dd className="text-sm leading-relaxed text-ink-700">{body}</dd>
            </div>
          ))}
        </dl>
      </section>

      {/* How it works */}
      <section id="how-it-works" className="scroll-mt-24 border-b border-line">
        <div className="mx-auto flex max-w-7xl flex-col gap-12 px-6 py-20">
          <div className="flex max-w-2xl flex-col gap-3">
            <span className="accent-rule" aria-hidden="true" />
            <h2 className="text-[2.25rem] leading-tight text-ink-950">From inbox to signed-off in four steps</h2>
            <p className="text-lg text-ink-700">
              RaaS runs the whole questionnaire autonomously and brings people in only where their judgement adds value.
            </p>
          </div>
          <ol className="grid gap-px bg-line md:grid-cols-2 lg:grid-cols-4">
            {STEPS.map((step, i) => (
              <li key={step.title} className="flex flex-col gap-4 bg-canvas p-7">
                <span className="tabular font-serif text-5xl font-semibold text-ember-600">{String(i + 1).padStart(2, "0")}</span>
                <h3 className="text-xl text-ink-950">{step.title}</h3>
                <p className="text-[0.9375rem] leading-relaxed text-ink-700">{step.body}</p>
              </li>
            ))}
          </ol>
        </div>
      </section>

      {/* Platform */}
      <section id="platform" className="scroll-mt-24">
        <div className="mx-auto flex max-w-7xl flex-col gap-12 px-6 py-20">
          <div className="flex flex-col justify-between gap-6 md:flex-row md:items-end">
            <div className="flex max-w-2xl flex-col gap-3">
              <p className="eyebrow">The platform</p>
              <h2 className="text-[2.25rem] leading-tight text-ink-950">Built for answers you can defend</h2>
            </div>
            <Button asChild variant="link" withArrow={false}>
              <Link href="/login">
                See it in the demo workspace <ArrowRight aria-hidden="true" />
              </Link>
            </Button>
          </div>
          <div className="grid gap-6 md:grid-cols-2 lg:grid-cols-3">
            {FEATURES.map((f) => (
              <article
                key={f.title}
                className="group relative flex flex-col gap-4 border border-line bg-canvas p-7 transition-colors before:absolute before:inset-x-0 before:-top-px before:h-[3px] before:origin-left before:scale-x-0 before:bg-ember-600 before:transition-transform before:duration-200 hover:border-ink-300 hover:before:scale-x-100"
              >
                <f.icon aria-hidden="true" className="size-6 text-ember-700" strokeWidth={1.75} />
                <p className="eyebrow">{f.eyebrow}</p>
                <h3 className="text-xl leading-snug text-ink-950">{f.title}</h3>
                <p className="text-[0.9375rem] leading-relaxed text-ink-700">{f.body}</p>
              </article>
            ))}
          </div>
        </div>
      </section>

      {/* Trust */}
      <section id="trust" className="scroll-mt-24 bg-ink-900 text-white">
        <div className="mx-auto grid max-w-7xl gap-12 px-6 py-20 lg:grid-cols-[1fr_1.2fr]">
          <div className="flex flex-col gap-4">
            <p className="text-xs font-semibold tracking-[0.08em] text-ember-300 uppercase">Trust & security</p>
            <h2 className="text-[2.25rem] leading-tight text-white">Built to withstand the scrutiny it answers</h2>
            <p className="text-lg leading-relaxed text-ink-300">
              Your security posture is sensitive. RaaS treats every document and every connector with the controls you
              would expect from a vendor on your own approved list.
            </p>
          </div>
          <ul className="grid gap-px bg-white/10 sm:grid-cols-2">
            {[
              [ShieldCheck, "Tenant isolation", "Postgres row-level security and mandatory, server-built retrieval filters."],
              [LockKeyhole, "Least privilege", "Read-only connectors with run-scoped tokens; no tool can write or reach the internet."],
              [BadgeCheck, "Disclosure control", "Classification and group ACLs decide what a prospect can ever see."],
              [Layers3, "Your cloud, your keys", "Run in our Azure region or deploy the Helm chart into your own subscription."],
            ].map(([Icon, title, body]) => {
              const I = Icon as typeof ShieldCheck;
              return (
                <li key={title as string} className="flex flex-col gap-3 bg-ink-900 p-7">
                  <I aria-hidden="true" className="size-5 text-ember-300" />
                  <h3 className="font-sans text-base font-semibold text-white">{title as string}</h3>
                  <p className="text-sm leading-relaxed text-ink-300">{body as string}</p>
                </li>
              );
            })}
          </ul>
        </div>
      </section>

      {/* Insights */}
      <section id="insights" className="scroll-mt-24 border-b border-line">
        <div className="mx-auto flex max-w-7xl flex-col gap-12 px-6 py-20">
          <div className="flex flex-col gap-3">
            <span className="accent-rule" aria-hidden="true" />
            <h2 className="text-[2.25rem] leading-tight text-ink-950">Insights</h2>
          </div>
          <div className="grid gap-8 md:grid-cols-3">
            {INSIGHTS.map((item) => (
              <article key={item.title} className="group flex flex-col gap-4">
                <div className="overflow-hidden border border-line">
                  <CardArt variant={item.art} className="transition-transform duration-300 group-hover:scale-[1.02]" />
                </div>
                <p className="eyebrow">{item.eyebrow}</p>
                <h3 className="text-xl leading-snug text-ink-950 group-hover:text-ember-700">{item.title}</h3>
                <p className="text-sm text-ink-500">{item.meta}</p>
              </article>
            ))}
          </div>
        </div>
      </section>

      {/* CTA */}
      <section className="bg-surface-warm">
        <div className="mx-auto flex max-w-7xl flex-col items-start gap-6 px-6 py-20 md:flex-row md:items-center md:justify-between">
          <div className="flex max-w-2xl flex-col gap-3">
            <h2 className="text-[2rem] leading-tight text-ink-950">Close your next security review in hours.</h2>
            <p className="text-lg text-ink-700">Bring one real questionnaire. We will show you every citation.</p>
          </div>
          <Button asChild size="lg">
            <Link href="/login">
              Book a demo <ArrowRight aria-hidden="true" />
            </Link>
          </Button>
        </div>
      </section>
    </>
  );
}

function AnswerPreview() {
  return (
    <div className="absolute bottom-[14%] left-0 w-[min(100%,26rem)] border border-line bg-canvas p-5 shadow-[0_16px_48px_rgba(20,20,20,0.14)] lg:-left-8">
      <p className="font-mono text-[0.6875rem] text-ink-500">IAM!D14 · Identity &amp; access</p>
      <p className="mt-1.5 font-serif text-[1.0625rem] leading-snug font-semibold text-ink-950">
        Is MFA enforced for all workforce access to production?
      </p>
      <div className="mt-3 flex items-center gap-3">
        <span className="text-xl font-semibold text-ink-950">Yes</span>
        <span className="inline-flex items-center gap-1 border border-success-700/20 bg-success-50 px-2 py-0.5 text-xs font-medium text-success-700">
          <CheckCircle2 aria-hidden="true" className="size-3.5" /> Ready
        </span>
        <span className="tabular ml-auto text-sm font-semibold text-ink-900">96%</span>
      </div>
      <div className="mt-3 flex flex-col gap-2 text-xs">
        <span className="inline-flex items-center gap-1.5 text-ink-700">
          <span className="font-mono font-semibold text-ember-700">[1]</span> Access Control Policy · §4.2 · p.6
        </span>
        <span className="inline-flex items-center gap-1.5 text-ink-700">
          <ShieldCheck aria-hidden="true" className="size-3.5 text-success-700" /> Live check agrees · Entra ID
        </span>
      </div>
    </div>
  );
}

import { ArrowRight, KeyRound } from "lucide-react";
import type { Metadata } from "next";
import { Button } from "@/components/ui/button";
import { Avatar } from "@/components/ui/misc";
import { DEMO_USERS } from "@/lib/api/fixtures";
import { ROLE_LABEL } from "@/lib/labels";

export const metadata: Metadata = { title: "Sign in" };

const ROLE_HINT: Record<string, string> = {
  knowledge_manager: "Owns documents and the answer library; approves answers.",
  editor: "Runs questionnaires for deals and exports the results.",
  admin: "Manages members, connectors and review policy.",
};

export default async function LoginPage({
  searchParams,
}: {
  searchParams: Promise<{ next?: string; error?: string }>;
}) {
  const { next, error } = await searchParams;
  return (
    <section className="border-b border-line bg-surface-warm">
      <div className="mx-auto grid max-w-6xl gap-12 px-6 py-16 lg:grid-cols-[1fr_1.1fr] lg:py-24">
        <div className="flex flex-col gap-5">
          <p className="eyebrow">Sign in</p>
          <h1 className="text-[2.5rem] leading-tight text-ink-950">Welcome back to your trust workspace.</h1>
          <p className="max-w-md text-lg leading-relaxed text-ink-700">
            Pick up where your team left off: questionnaires in flight, answers waiting for review, and a library that
            stays current.
          </p>
          <div className="mt-4 flex max-w-md flex-col gap-2 border-l-[3px] border-ember-600 bg-canvas p-5 text-sm text-ink-700">
            <p className="font-semibold text-ink-900">Demo workspace</p>
            <p>
              This environment uses a fictional company, Acme Cloud, with sample documents and questionnaires. Enterprise
              single sign-on is configured per workspace by your administrator.
            </p>
          </div>
        </div>

        <div className="border border-line bg-canvas p-8">
          <h2 className="text-2xl text-ink-950">Sign in to Acme Cloud</h2>
          <p className="mt-1 text-sm text-ink-500">Choose a demo persona to explore the product.</p>

          {error ? (
            <p role="alert" className="mt-4 border-l-[3px] border-danger-700 bg-danger-50 px-3 py-2 text-sm text-danger-700">
              That account could not be found. Choose one of the demo users below.
            </p>
          ) : null}

          <form action="/api/auth/login" method="post" className="mt-6 flex flex-col gap-5">
            <input type="hidden" name="next" value={next ?? "/dashboard"} />
            <fieldset className="flex flex-col gap-3">
              <legend className="mb-2 text-sm font-semibold text-ink-900">Demo users</legend>
              {DEMO_USERS.map((user, i) => (
                <label
                  key={user.id}
                  className="flex cursor-pointer items-center gap-4 border border-line p-4 transition-colors hover:border-ink-400 has-[:checked]:border-ember-600 has-[:checked]:bg-ember-50/60"
                >
                  <input
                    type="radio"
                    name="userId"
                    value={user.id}
                    defaultChecked={i === 0}
                    className="size-4 accent-[var(--color-ember-600)]"
                  />
                  <Avatar name={user.name} />
                  <span className="flex flex-col">
                    <span className="text-sm font-semibold text-ink-900">
                      {user.name} <span className="font-normal text-ink-500">· {ROLE_LABEL[user.role]}</span>
                    </span>
                    <span className="text-xs text-ink-500">{ROLE_HINT[user.role]}</span>
                  </span>
                </label>
              ))}
            </fieldset>
            <Button type="submit" size="lg">
              Continue <ArrowRight aria-hidden="true" />
            </Button>
          </form>

          <div className="mt-6 flex items-center gap-3 text-xs text-ink-500">
            <span className="h-px flex-1 bg-line" />
            or
            <span className="h-px flex-1 bg-line" />
          </div>
          <Button variant="subtle" size="lg" className="mt-6 w-full" disabled>
            <KeyRound aria-hidden="true" /> Continue with single sign-on
          </Button>
          <p className="mt-2 text-center text-xs text-ink-500">SSO is enabled when your workspace connects an identity provider.</p>
        </div>
      </div>
    </section>
  );
}

import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

/** Editorial page header: eyebrow, serif title, description, right-aligned actions. */
export function PageHeader({
  eyebrow,
  title,
  description,
  actions,
  className,
}: {
  eyebrow?: string;
  title: string;
  description?: ReactNode;
  actions?: ReactNode;
  className?: string;
}) {
  return (
    <header className={cn("flex flex-col gap-4 border-b border-line pb-6 md:flex-row md:items-end md:justify-between", className)}>
      <div className="flex max-w-3xl flex-col gap-2">
        {eyebrow ? <p className="eyebrow">{eyebrow}</p> : null}
        <h1 className="text-[2rem] leading-tight text-ink-900">{title}</h1>
        {description ? <p className="text-[0.9375rem] leading-relaxed text-ink-700">{description}</p> : null}
      </div>
      {actions ? <div className="flex shrink-0 flex-wrap items-center gap-2">{actions}</div> : null}
    </header>
  );
}

/** Section heading inside a page: serif title with the thin accent rule. */
export function SectionHeading({
  title,
  description,
  actions,
  id,
}: {
  title: string;
  description?: ReactNode;
  actions?: ReactNode;
  id?: string;
}) {
  return (
    <div className="flex items-end justify-between gap-4">
      <div className="flex flex-col gap-2">
        <span className="accent-rule" aria-hidden="true" />
        <h2 id={id} className="text-xl text-ink-900">
          {title}
        </h2>
        {description ? <p className="text-sm text-ink-500">{description}</p> : null}
      </div>
      {actions}
    </div>
  );
}

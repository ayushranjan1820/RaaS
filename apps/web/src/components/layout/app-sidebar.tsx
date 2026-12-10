"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { cn } from "@/lib/utils";
import { APP_NAV } from "./nav";

/** Left nav rail. The active item carries the ember left bar used across the system. */
export function AppSidebar({ counts }: { counts: { openReviews: number } }) {
  const pathname = usePathname();
  return (
    <nav aria-label="Primary" className="flex flex-col gap-6 py-6">
      {APP_NAV.map((group) => (
        <div key={group.label} className="flex flex-col gap-1">
          <p className="px-5 pb-1 text-[0.6875rem] font-semibold tracking-[0.08em] text-ink-500 uppercase">
            {group.label}
          </p>
          <ul className="flex flex-col">
            {group.items.map((item) => {
              const active = pathname === item.href || pathname.startsWith(`${item.href}/`);
              const Icon = item.icon;
              const badge = item.badgeKey ? counts[item.badgeKey] : undefined;
              return (
                <li key={item.href}>
                  <Link
                    href={item.href}
                    aria-current={active ? "page" : undefined}
                    className={cn(
                      "relative flex items-center gap-3 px-5 py-2 text-sm transition-colors duration-150",
                      "before:absolute before:inset-y-1 before:left-0 before:w-[3px] before:bg-ember-600 before:opacity-0 before:transition-opacity",
                      active
                        ? "bg-surface-warm font-semibold text-ink-950 before:opacity-100"
                        : "text-ink-700 hover:bg-surface hover:text-ink-950",
                    )}
                  >
                    <Icon aria-hidden="true" className={cn("size-4 shrink-0", active ? "text-ember-700" : "text-ink-500")} />
                    <span className="flex-1">{item.label}</span>
                    {badge ? (
                      <span className="tabular min-w-6 rounded-sm bg-ink-900 px-1.5 py-0.5 text-center text-[0.6875rem] font-semibold text-white">
                        {badge}
                        <span className="sr-only"> open</span>
                      </span>
                    ) : null}
                  </Link>
                </li>
              );
            })}
          </ul>
        </div>
      ))}
    </nav>
  );
}

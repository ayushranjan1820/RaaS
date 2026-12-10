import { Bell } from "lucide-react";
import Link from "next/link";
import type { SessionUser } from "@/lib/api/types";
import { BrandLogo } from "@/theme/brand";
import { GlobalSearch } from "./global-search";
import { UserMenu } from "./user-menu";

/** Sticky white header with the 3px ember top bar, logo, global search and the user menu. */
export function AppHeader({ user, openReviews }: { user: SessionUser; openReviews: number }) {
  return (
    <header className="sticky top-0 z-40 border-b border-line bg-canvas/95 backdrop-blur supports-[backdrop-filter]:bg-canvas/85">
      <div className="h-[3px] bg-ember-600" aria-hidden="true" />
      <div className="flex h-16 items-center gap-6 px-5">
        <Link href="/dashboard" className="flex items-center gap-3" aria-label="RaaS dashboard">
          <BrandLogo />
        </Link>
        <span className="hidden h-6 w-px bg-line md:block" aria-hidden="true" />
        <span className="hidden text-sm font-medium text-ink-700 md:block">{user.tenantName}</span>

        <GlobalSearch />

        <div className="ml-auto flex items-center gap-2">
          <Link
            href="/review"
            className="relative inline-flex h-9 w-9 items-center justify-center rounded-sm text-ink-700 transition-colors hover:bg-surface"
            aria-label={`Review queue: ${openReviews} open`}
          >
            <Bell aria-hidden="true" className="size-[1.125rem]" />
            {openReviews > 0 ? (
              <span
                className="absolute top-1.5 right-1.5 h-2 w-2 rounded-full bg-ember-600 ring-2 ring-canvas"
                aria-hidden="true"
              />
            ) : null}
          </Link>
          <UserMenu user={user} />
        </div>
      </div>
    </header>
  );
}

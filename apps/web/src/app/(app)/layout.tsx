import { redirect } from "next/navigation";
import type { ReactNode } from "react";
import { AppHeader } from "@/components/layout/app-header";
import { AppSidebar } from "@/components/layout/app-sidebar";
import { api } from "@/lib/api/client";
import { getSession } from "@/lib/session";

export default async function AppLayout({ children }: { children: ReactNode }) {
  const session = await getSession();
  if (!session) redirect("/login");
  const openReviews = (await api.reviewQueue()).length;

  return (
    <div className="flex min-h-dvh flex-col bg-canvas">
      <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:top-2 focus:left-2 focus:z-50 focus:bg-canvas focus:px-3 focus:py-2">
        Skip to content
      </a>
      <AppHeader user={session.user} openReviews={openReviews} />
      <div className="flex flex-1">
        <aside className="sticky top-[67px] hidden h-[calc(100dvh-67px)] w-60 shrink-0 overflow-y-auto border-r border-line bg-canvas lg:block">
          <AppSidebar counts={{ openReviews }} />
        </aside>
        <main id="main" className="min-w-0 flex-1 bg-canvas">
          <div className="mx-auto flex max-w-[1600px] flex-col gap-8 px-6 py-8 lg:px-10">{children}</div>
        </main>
      </div>
    </div>
  );
}

import { FlaskConical } from "lucide-react";
import type { ReactNode } from "react";
import { apiMode } from "@/lib/api/client";
import { isLiveResource } from "@/lib/api/live-resources";

/**
 * Shown whenever the page's data comes from the mock backend (mock mode, or a resource the live API
 * does not serve yet), so sample-data gaps are never mistaken for product behaviour.
 */
export function DemoNote({ resource, children }: { resource: string; children: ReactNode }) {
  if (apiMode() === "live" && isLiveResource(resource)) return null;
  return (
    <p className="flex items-center gap-2 text-xs text-ink-500">
      <FlaskConical aria-hidden="true" className="size-3.5 text-ink-500" />
      {children}
    </p>
  );
}

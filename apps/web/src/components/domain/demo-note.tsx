import { FlaskConical } from "lucide-react";
import type { ReactNode } from "react";
import { apiMode } from "@/lib/api/client";

/** Shown only in mock mode, so sample-data gaps are never mistaken for product behaviour. */
export function DemoNote({ children }: { children: ReactNode }) {
  if (apiMode() !== "mock") return null;
  return (
    <p className="flex items-center gap-2 text-xs text-ink-500">
      <FlaskConical aria-hidden="true" className="size-3.5 text-ink-500" />
      {children}
    </p>
  );
}

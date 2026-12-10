import { cva, type VariantProps } from "class-variance-authority";
import type { HTMLAttributes } from "react";
import { cn } from "@/lib/utils";

export const badgeVariants = cva(
  "inline-flex items-center gap-1.5 rounded-sm border px-2 py-0.5 text-xs font-medium whitespace-nowrap",
  {
    variants: {
      tone: {
        neutral: "border-line bg-surface text-ink-700",
        ember: "border-ember-200 bg-ember-50 text-ember-800",
        success: "border-success-700/20 bg-success-50 text-success-700",
        warning: "border-warning-600/25 bg-warning-50 text-warning-800",
        danger: "border-danger-700/20 bg-danger-50 text-danger-700",
        info: "border-info-700/20 bg-info-50 text-info-700",
        ink: "border-ink-900 bg-ink-900 text-white",
        outline: "border-ink-300 bg-transparent text-ink-800",
      },
    },
    defaultVariants: { tone: "neutral" },
  },
);

export interface BadgeProps extends HTMLAttributes<HTMLSpanElement>, VariantProps<typeof badgeVariants> {}

export function Badge({ className, tone, ...props }: BadgeProps) {
  return <span className={cn(badgeVariants({ tone }), className)} {...props} />;
}

import type { HTMLAttributes } from "react";
import { cn } from "@/lib/utils";

/** Flat card: 1px line border; optional accent top bar on hover (interactive cards). */
export function Card({
  className,
  interactive = false,
  ...props
}: HTMLAttributes<HTMLDivElement> & { interactive?: boolean }) {
  return (
    <div
      className={cn(
        "relative border border-line bg-canvas",
        interactive &&
          "transition-colors duration-150 before:absolute before:inset-x-0 before:-top-px before:h-[3px] before:origin-left before:scale-x-0 before:bg-ember-600 before:transition-transform before:duration-200 hover:border-ink-300 hover:before:scale-x-100 focus-within:before:scale-x-100",
        className,
      )}
      {...props}
    />
  );
}

export function CardHeader({ className, ...props }: HTMLAttributes<HTMLDivElement>) {
  return <div className={cn("flex flex-col gap-1.5 p-5 pb-3", className)} {...props} />;
}

export function CardTitle({ className, ...props }: HTMLAttributes<HTMLHeadingElement>) {
  return <h3 className={cn("font-serif text-lg leading-snug text-ink-900", className)} {...props} />;
}

export function CardDescription({ className, ...props }: HTMLAttributes<HTMLParagraphElement>) {
  return <p className={cn("text-sm text-ink-500", className)} {...props} />;
}

export function CardContent({ className, ...props }: HTMLAttributes<HTMLDivElement>) {
  return <div className={cn("p-5 pt-0", className)} {...props} />;
}

export function CardFooter({ className, ...props }: HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      className={cn("flex items-center gap-3 border-t border-line px-5 py-3 text-sm", className)}
      {...props}
    />
  );
}

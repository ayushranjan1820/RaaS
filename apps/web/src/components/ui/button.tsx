import { Slot } from "@radix-ui/react-slot";
import { cva, type VariantProps } from "class-variance-authority";
import { ArrowRight } from "lucide-react";
import type { ButtonHTMLAttributes } from "react";
import { cn } from "@/lib/utils";

export const buttonVariants = cva(
  "inline-flex items-center justify-center gap-2 whitespace-nowrap rounded-sm text-sm font-semibold transition-colors duration-150 ease-out disabled:pointer-events-none disabled:opacity-50 [&_svg]:size-4 [&_svg]:shrink-0",
  {
    variants: {
      variant: {
        primary: "bg-ember-600 text-white hover:bg-ember-700 active:bg-ember-800",
        secondary:
          "border border-ink-900 bg-canvas text-ink-900 hover:bg-ink-900 hover:text-white",
        subtle: "border border-line bg-canvas text-ink-900 hover:border-ink-400 hover:bg-surface",
        ghost: "text-ink-800 hover:bg-surface",
        inverted: "bg-white text-ink-900 hover:bg-ember-50",
        danger: "bg-danger-700 text-white hover:bg-danger-700/90",
        link: "h-auto px-0 text-ember-700 underline-offset-4 hover:underline",
      },
      size: {
        sm: "h-8 px-3 text-xs",
        md: "h-10 px-4",
        lg: "h-12 px-6 text-base",
        icon: "h-9 w-9",
      },
    },
    defaultVariants: { variant: "primary", size: "md" },
  },
);

export interface ButtonProps
  extends ButtonHTMLAttributes<HTMLButtonElement>,
    VariantProps<typeof buttonVariants> {
  asChild?: boolean;
  /** Editorial "read more" arrow, shown after the label. */
  withArrow?: boolean;
}

export function Button({
  className,
  variant,
  size,
  asChild = false,
  withArrow = false,
  children,
  ...props
}: ButtonProps) {
  const Comp = asChild ? Slot : "button";
  return (
    <Comp className={cn(buttonVariants({ variant, size }), className)} {...props}>
      {asChild ? (
        children
      ) : (
        <>
          {children}
          {withArrow ? <ArrowRight aria-hidden="true" /> : null}
        </>
      )}
    </Comp>
  );
}

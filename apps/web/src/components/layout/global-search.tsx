"use client";

import { Search } from "lucide-react";
import { useEffect, useRef } from "react";

/** Header search. ⌘K / Ctrl+K focuses it; submits to the answer library search. */
export function GlobalSearch() {
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        inputRef.current?.focus();
        inputRef.current?.select();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  return (
    <form action="/library/answers" method="get" role="search" className="mx-auto hidden w-full max-w-md md:block">
      <label htmlFor="global-search" className="sr-only">
        Search the answer library
      </label>
      <div className="relative">
        <Search
          aria-hidden="true"
          className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-ink-500"
        />
        <input
          ref={inputRef}
          id="global-search"
          name="q"
          type="search"
          placeholder="Search the answer library"
          className="h-10 w-full rounded-sm border border-line bg-surface pr-14 pl-9 text-sm text-ink-900 placeholder:text-ink-500 focus:border-ink-400 focus:bg-canvas focus:outline-none"
        />
        <kbd className="pointer-events-none absolute top-1/2 right-2.5 -translate-y-1/2 rounded-xs border border-line bg-canvas px-1.5 py-0.5 font-mono text-[0.6875rem] text-ink-500">
          ⌘K
        </kbd>
      </div>
    </form>
  );
}

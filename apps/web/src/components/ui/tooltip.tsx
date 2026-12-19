import React from "react";
import { cn } from "@/lib/utils";

/** Lightweight accessible tooltip using title + aria-description (no JS dependency). */
export function Tooltip({
  label,
  children,
  className,
}: {
  label: string;
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <span
      className={cn("group relative inline-flex items-center", className)}
      title={label}
      aria-label={label}
    >
      {children}
    </span>
  );
}

/** Inline info affordance with visible hover/focus explanation. */
export function InfoHint({ label, text, className }: { label: string; text: string; className?: string }) {
  return (
    <span className={cn("group relative inline-flex", className)}>
      <button
        type="button"
        aria-label={`${label}: ${text}`}
        title={text}
        className="inline-flex h-5 w-5 items-center justify-center rounded-full border border-border bg-card text-2xs font-semibold text-muted-foreground hover:bg-hover hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
      >
        i
      </button>
      <span className="pointer-events-none absolute bottom-full left-1/2 z-40 mb-2 hidden w-64 -translate-x-1/2 rounded-lg border border-border bg-popover px-3 py-2 text-xs font-normal leading-5 text-popover-foreground shadow-lg group-hover:block group-focus-within:block">
        {text}
      </span>
    </span>
  );
}

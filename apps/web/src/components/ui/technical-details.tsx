import React from "react";
import { ChevronDown } from "lucide-react";
import { cn } from "@/lib/utils";

/** Expandable raw technical metadata. Collapsed by default to keep workspaces calm. */
export function TechnicalDetails({
  summary = "Technical details",
  children,
  className,
  defaultOpen = false,
}: {
  summary?: string;
  children: React.ReactNode;
  className?: string;
  defaultOpen?: boolean;
}) {
  return (
    <details
      open={defaultOpen}
      className={cn(
        "group rounded-lg border border-border bg-muted/30 text-xs text-muted-foreground",
        className
      )}
    >
      <summary className="flex cursor-pointer list-none items-center justify-between gap-2 rounded-lg px-3 py-2 font-medium text-muted-foreground transition-colors hover:bg-hover hover:text-foreground [&::-webkit-details-marker]:hidden">
        <span>{summary}</span>
        <ChevronDown className="h-4 w-4 transition-transform group-open:rotate-180" aria-hidden="true" />
      </summary>
      <div className="border-t border-border px-3 py-3 font-mono text-[12px] leading-5 text-foreground/90">
        {children}
      </div>
    </details>
  );
}

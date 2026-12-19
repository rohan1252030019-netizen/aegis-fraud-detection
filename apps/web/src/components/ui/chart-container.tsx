"use client";

import React from "react";
import { cn } from "@/lib/utils";

export interface ChartContainerProps {
  title: React.ReactNode;
  description?: React.ReactNode;
  action?: React.ReactNode;
  children: React.ReactNode;
  className?: string;
  /** Accessible text summary for screen readers (charts are visual). */
  summary?: string;
}

/**
 * Wrapper for Recharts visualizations: consistent title/description, responsive
 * height and a screen-reader summary table alternative.
 */
export function ChartContainer({
  title,
  description,
  action,
  children,
  className,
  summary,
}: ChartContainerProps) {
  return (
    <section
      className={cn("min-w-0 rounded-xl border border-border bg-card shadow-xs", className)}
      aria-label={typeof title === "string" ? title : undefined}
    >
      <div className="px-5 pb-3 pt-5">
        <div className="flex flex-wrap items-start justify-between gap-x-3 gap-y-1">
          <h3 className="min-w-0 text-base font-semibold leading-6 text-foreground">{title}</h3>
          {action && <span className="shrink-0 whitespace-nowrap pt-0.5">{action}</span>}
        </div>
        {description && <p className="mt-0.5 text-[13px] leading-5 text-muted-foreground">{description}</p>}
      </div>
      <div className="px-3 pb-4 sm:px-5">
        <div className="h-[260px] w-full text-xs">
          {children}
        </div>
        {summary && <p className="sr-only">{summary}</p>}
      </div>
    </section>
  );
}

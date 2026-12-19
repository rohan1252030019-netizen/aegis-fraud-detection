import React from "react";
import { cn } from "@/lib/utils";

export interface TimelineItem {
  id: string;
  title: React.ReactNode;
  description?: React.ReactNode;
  timestamp?: React.ReactNode;
  meta?: React.ReactNode;
  tone?: "default" | "info" | "success" | "warning" | "danger";
  icon?: React.ComponentType<{ className?: string; "aria-hidden"?: boolean | "true" | "false" }>;
}

const toneDot: Record<NonNullable<TimelineItem["tone"]>, string> = {
  default: "bg-muted-foreground/50",
  info: "bg-info",
  success: "bg-success",
  warning: "bg-warning",
  danger: "bg-danger",
};

/** Accessible vertical activity/risk timeline. */
export function Timeline({ items, className }: { items: TimelineItem[]; className?: string }) {
  return (
    <ol className={cn("relative space-y-0", className)}>
      {items.map((item, index) => {
        const Icon = item.icon;
        return (
          <li key={item.id} className="relative flex gap-3 pb-5 last:pb-0">
            {index < items.length - 1 && (
              <span
                className="absolute left-[9px] top-5 h-[calc(100%-12px)] w-px bg-border"
                aria-hidden="true"
              />
            )}
            <span
              className={cn(
                "relative mt-1 flex h-5 w-5 shrink-0 items-center justify-center rounded-full border-2 border-card",
                toneDot[item.tone ?? "default"]
              )}
              aria-hidden="true"
            >
              {Icon && <Icon className="h-3 w-3 text-white" aria-hidden="true" />}
            </span>
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-start justify-between gap-x-3 gap-y-0.5">
                <div className="text-[13px] font-medium text-foreground">{item.title}</div>
                {item.timestamp && (
                  <span className="shrink-0 text-xs text-muted-foreground">{item.timestamp}</span>
                )}
              </div>
              {item.description && (
                <div className="mt-1 text-xs leading-5 text-muted-foreground">{item.description}</div>
              )}
              {item.meta && <div className="mt-1.5">{item.meta}</div>}
            </div>
          </li>
        );
      })}
    </ol>
  );
}

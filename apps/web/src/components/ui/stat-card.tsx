import React from "react";
import { cn } from "@/lib/utils";
import type { LucideIcon } from "lucide-react";
import { Skeleton } from "./skeleton";

interface StatCardProps {
  title: string;
  value: string | number;
  /** Kept for API compatibility; KPI cells no longer render decorative icon tiles. */
  icon?: LucideIcon;
  description?: string;
  trend?: {
    value: string;
    positive?: boolean;
    neutral?: boolean;
  };
  loading?: boolean;
  badge?: string;
  badgeVariant?: "default" | "destructive" | "warning" | "success" | "cyan";
  className?: string;
}

const badgeClasses = {
  default: "border-border bg-muted text-muted-foreground",
  destructive: "border-danger/25 bg-danger/[0.07] text-danger",
  warning: "border-warning/25 bg-warning/[0.07] text-warning",
  success: "border-success/25 bg-success/[0.07] text-success",
  cyan: "border-info/25 bg-info/[0.07] text-info",
};

/**
 * One KPI cell. Designed to sit inside <StatGrid>, which draws the shared frame
 * and hairline dividers; used alone it carries its own border.
 */
export function StatCard({
  title,
  value,
  description,
  trend,
  loading = false,
  badge,
  badgeVariant = "default",
  className,
}: StatCardProps) {
  return (
    <div className={cn("min-w-0 bg-card px-5 py-4", className)}>
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs font-medium leading-4 text-muted-foreground">{title}</span>
        {badge && (
          <span
            className={cn(
              "inline-flex h-5 items-center rounded border px-1.5 text-2xs font-medium leading-none",
              badgeClasses[badgeVariant]
            )}
          >
            {badge}
          </span>
        )}
      </div>

      <div className="mt-2 flex h-8 items-end">
        {loading ? (
          <Skeleton className="h-7 w-20" />
        ) : (
          <span className="tabular text-[26px] font-semibold leading-8 tracking-[-0.02em] text-foreground">
            {value}
          </span>
        )}
      </div>

      {(description || trend) && (
        <p className="mt-1.5 flex items-center gap-1.5 text-xs leading-5 text-muted-foreground">
          {trend && (
            <span
              className={cn(
                "font-medium",
                trend.neutral ? "text-muted-foreground" : trend.positive ? "text-success" : "text-danger"
              )}
            >
              {trend.value}
            </span>
          )}
          {description && <span className="line-clamp-2">{description}</span>}
        </p>
      )}
    </div>
  );
}

/** Shared frame for a row of KPIs: one bordered panel split by hairlines, not separate cards. */
export function StatGrid({ children, className }: { children: React.ReactNode; className?: string }) {
  return (
    <div
      className={cn(
        "grid grid-cols-2 gap-px overflow-hidden rounded-lg border border-border bg-border shadow-xs lg:grid-cols-4",
        className
      )}
    >
      {children}
    </div>
  );
}

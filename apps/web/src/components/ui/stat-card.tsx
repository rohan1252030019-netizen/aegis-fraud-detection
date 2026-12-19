import React from "react";
import { cn } from "@/lib/utils";
import type { LucideIcon } from "lucide-react";
import { Skeleton } from "./skeleton";

interface StatCardProps {
  title: string;
  value: string | number;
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
  destructive: "border-danger/25 bg-danger/10 text-danger",
  warning: "border-warning/25 bg-warning/10 text-warning",
  success: "border-success/25 bg-success/10 text-success",
  cyan: "border-info/25 bg-info/10 text-info",
};

/** One KPI card: large readable value, short label, optional context line. */
export function StatCard({
  title,
  value,
  icon: Icon,
  description,
  trend,
  loading = false,
  badge,
  badgeVariant = "default",
  className,
}: StatCardProps) {
  return (
    <div className={cn("min-w-0 rounded-xl border border-border bg-card p-5 shadow-xs", className)}>
      <div className="flex items-start justify-between gap-3">
        <span className="text-[13px] font-medium leading-5 text-muted-foreground">{title}</span>
        <div className="flex items-center gap-2">
          {badge && (
            <span
              className={cn(
                "inline-flex h-6 items-center rounded-full border px-2 text-2xs font-medium leading-none",
                badgeClasses[badgeVariant]
              )}
            >
              {badge}
            </span>
          )}
          {Icon && (
            <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-muted text-muted-foreground">
              <Icon className="h-4 w-4" aria-hidden="true" />
            </span>
          )}
        </div>
      </div>

      <div className="mt-3 flex items-end">
        {loading ? (
          <Skeleton className="h-9 w-24" />
        ) : (
          <span className="tabular text-[32px] font-semibold leading-10 tracking-[-0.03em] text-foreground">
            {value}
          </span>
        )}
      </div>

      {(description || trend) && (
        <p className="mt-2 flex items-center gap-1.5 text-xs leading-5 text-muted-foreground">
          {trend && (
            <span
              className={cn(
                "font-semibold",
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

export function StatGrid({ children, className }: { children: React.ReactNode; className?: string }) {
  return (
    <div className={cn("grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4", className)}>
      {children}
    </div>
  );
}

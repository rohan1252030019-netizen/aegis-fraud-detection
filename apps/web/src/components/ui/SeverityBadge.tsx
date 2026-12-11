import React from "react";
import { severityMeta } from "@/lib/risk";
import { cn } from "@/lib/utils";

/**
 * Alert severity badge. Severity is conveyed by icon + text, not colour alone.
 * Severity is NOT a risk tier: MEDIUM is valid here, ELEVATED is not.
 */
export function SeverityBadge({
  severity,
  className,
}: {
  severity: string | null | undefined;
  className?: string;
}) {
  const meta = severityMeta(severity);
  const Icon = meta.icon;
  return (
    <span
      role="status"
      title={`${meta.label} severity. ${meta.description}`}
      aria-label={`${meta.label} alert severity`}
      className={cn(
        "inline-flex h-5 items-center gap-1 rounded border px-1.5 text-2xs font-medium leading-none",
        meta.bg,
        meta.text,
        meta.border,
        className
      )}
    >
      <Icon className="h-3 w-3 shrink-0" aria-hidden="true" />
      <span>{meta.label}</span>
    </span>
  );
}

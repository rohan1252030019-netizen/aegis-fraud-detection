import React from "react";
import { CheckCircle2, AlertTriangle, XCircle, CircleHelp } from "lucide-react";
import { cn } from "@/lib/utils";
import { serviceStatus, type StatusTone } from "@/lib/status";

const toneClasses: Record<StatusTone, { badge: string; dot: string; Icon: typeof CheckCircle2 }> = {
  ok: { badge: "border-success/25 bg-success/10 text-success", dot: "bg-success", Icon: CheckCircle2 },
  warn: { badge: "border-warning/25 bg-warning/10 text-warning", dot: "bg-warning", Icon: AlertTriangle },
  bad: { badge: "border-danger/25 bg-danger/10 text-danger", dot: "bg-danger", Icon: XCircle },
  unknown: { badge: "border-border bg-muted text-muted-foreground", dot: "bg-muted-foreground/60", Icon: CircleHelp },
};

/**
 * Semantic status pill with text + icon (never colour alone). Displays the raw
 * normalized state by default so operational users can match API diagnostics;
 * pass `label` for a plain-language version.
 */
export function StatusBadge({
  status,
  label,
  tone,
  showIcon = true,
  className,
}: {
  status?: string | null;
  label?: string;
  tone?: StatusTone;
  showIcon?: boolean;
  className?: string;
}) {
  const parsed = serviceStatus(status);
  const resolvedTone = tone ?? parsed.tone;
  const styles = toneClasses[resolvedTone];
  const Icon = styles.Icon;
  const text = label ?? parsed.label;
  return (
    <span
      className={cn(
        "inline-flex h-6 items-center gap-1.5 whitespace-nowrap rounded-full border px-2.5 text-xs font-medium leading-none",
        styles.badge,
        className
      )}
    >
      {showIcon ? (
        <Icon className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
      ) : (
        <span className={cn("h-1.5 w-1.5 rounded-full", styles.dot)} aria-hidden="true" />
      )}
      <span>{text}</span>
    </span>
  );
}

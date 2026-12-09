"use client";

import React from "react";
import { AlertTriangle, RotateCcw } from "lucide-react";
import { Button } from "@/components/ui/button";

export default function DashboardError({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  return (
    <div className="rounded-xl border border-destructive/40 bg-destructive/10 p-6">
      <div className="flex items-center gap-2 text-sm font-semibold text-destructive">
        <AlertTriangle className="h-4 w-4" aria-hidden="true" />
        This console view failed to render
      </div>
      <p className="mt-2 text-xs text-muted-foreground">
        No synthetic value is shown in place of a failed response. Retry after checking the
        backend logs.
      </p>
      <pre className="mt-3 overflow-x-auto rounded bg-background/60 p-3 text-[11px] font-mono">
        {error.digest ? `digest: ${error.digest}\n` : ""}
        {error.message || "Unknown rendering error"}
      </pre>
      <Button onClick={reset} size="sm" className="mt-4 gap-2">
        <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
        Retry
      </Button>
    </div>
  );
}

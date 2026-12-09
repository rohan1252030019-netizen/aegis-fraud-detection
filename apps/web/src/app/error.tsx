"use client";

import React from "react";
import { AlertTriangle, RotateCcw } from "lucide-react";
import { Button } from "@/components/ui/button";

/**
 * Route-level error boundary. It never renders a fake healthy state: the error
 * is shown with the option to retry, and the rest of the shell stays usable.
 */
export default function GlobalError({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  return (
    <div className="flex min-h-[60vh] items-center justify-center p-6">
      <div className="w-full max-w-lg rounded-xl border border-destructive/40 bg-destructive/10 p-6">
        <div className="flex items-center gap-2 text-sm font-semibold text-destructive">
          <AlertTriangle className="h-4 w-4" aria-hidden="true" />
          This view failed to render
        </div>
        <p className="mt-2 text-xs text-muted-foreground">
          The console does not substitute synthetic data for a failed request. Inspect the
          message below, then retry.
        </p>
        <pre className="mt-3 overflow-x-auto rounded bg-background/60 p-3 text-[11px] font-mono text-foreground/90">
          {error.digest ? `digest: ${error.digest}\n` : ""}
          {error.message || "Unknown rendering error"}
        </pre>
        <Button onClick={reset} size="sm" className="mt-4 gap-2">
          <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
          Retry
        </Button>
      </div>
    </div>
  );
}

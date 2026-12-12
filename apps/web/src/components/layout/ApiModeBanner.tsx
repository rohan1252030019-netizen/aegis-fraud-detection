"use client";

import React, { useEffect, useState } from "react";
import { AlertTriangle, FlaskConical, RefreshCw } from "lucide-react";
import Link from "next/link";
import { DEMO_MODE } from "@/lib/api";

/**
 * Explicit demo banner and live-API failure banner.
 * Synthetic data is never presented without this marker.
 */
export function ApiModeBanner() {
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    function onApiError(event: Event) {
      const detail = (event as CustomEvent<{ message?: string }>).detail;
      setError(detail?.message || "The live AEGIS API is unavailable.");
    }
    function onApiOk() {
      setError(null);
    }
    window.addEventListener("aegis:api-error", onApiError);
    window.addEventListener("aegis:api-ok", onApiOk);
    return () => {
      window.removeEventListener("aegis:api-error", onApiError);
      window.removeEventListener("aegis:api-ok", onApiOk);
    };
  }, []);

  if (DEMO_MODE) {
    return (
      <div
        role="note"
        className="flex flex-wrap items-center gap-x-2 gap-y-1 border-b border-warning/20 bg-warning/[0.06] px-4 py-1.5 text-xs text-foreground md:px-6"
      >
        <FlaskConical className="h-3.5 w-3.5 shrink-0 text-warning" aria-hidden="true" />
        <span>
          <span className="font-medium">Demo mode.</span>{" "}
          <span className="text-muted-foreground">
            All figures are synthetic and dossier exports are disabled. Scores are unvalidated risk
            indexes, not calibrated fraud probabilities.
          </span>
        </span>
        <Link href="/models" className="ml-auto font-medium text-link underline-offset-2 hover:underline">
          Model governance
        </Link>
      </div>
    );
  }

  if (!error) return null;

  return (
    <div
      role="alert"
      className="flex items-center justify-between gap-3 border-b border-danger/25 bg-danger/[0.06] px-4 py-1.5 text-xs text-foreground md:px-6"
    >
      <div className="flex min-w-0 items-center gap-2">
        <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-danger" aria-hidden="true" />
        <span className="truncate">{error}</span>
      </div>
      <button
        onClick={() => window.location.reload()}
        className="inline-flex h-7 shrink-0 items-center gap-1.5 rounded-md border border-input bg-card px-2.5 font-medium shadow-xs hover:bg-muted"
      >
        <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
        Retry
      </button>
    </div>
  );
}

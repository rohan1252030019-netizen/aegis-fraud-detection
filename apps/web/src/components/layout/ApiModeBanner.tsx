"use client";

import React, { useEffect, useState } from "react";
import { AlertTriangle, FlaskConical, RefreshCw } from "lucide-react";
import Link from "next/link";
import { DEMO_MODE } from "@/lib/api";

/** Explicit demo banner and live-API failure banner. */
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
        className="border-b border-warning/25 bg-warning/10 px-4 py-2 text-xs text-foreground md:px-8"
      >
        <div className="mx-auto flex max-w-[1600px] flex-wrap items-center gap-x-2 gap-y-1">
          <FlaskConical className="h-3.5 w-3.5 shrink-0 text-warning" aria-hidden="true" />
          <span>
            <span className="font-semibold">Demo mode.</span>{" "}
            <span className="text-muted-foreground">
              All figures are synthetic and dossier exports are disabled. Scores are unvalidated risk
              indexes, not calibrated fraud probabilities.
            </span>
          </span>
          <Link href="/models" className="ml-auto font-medium text-link hover:underline">
            Model governance
          </Link>
        </div>
      </div>
    );
  }

  if (!error) return null;

  return (
    <div role="alert" className="border-b border-danger/25 bg-danger/10 px-4 py-2 text-sm text-foreground md:px-8">
      <div className="mx-auto flex max-w-[1600px] items-center justify-between gap-3">
        <div className="flex min-w-0 items-center gap-2">
          <AlertTriangle className="h-4 w-4 shrink-0 text-danger" aria-hidden="true" />
          <span className="truncate text-[13px]">{error}</span>
        </div>
        <button
          onClick={() => window.location.reload()}
          className="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-lg border border-input bg-card px-3 text-xs font-medium shadow-xs hover:bg-hover"
        >
          <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
          Retry
        </button>
      </div>
    </div>
  );
}

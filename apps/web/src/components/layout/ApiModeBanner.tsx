"use client";

import React, { useEffect, useState } from "react";
import { AlertTriangle, FlaskConical, RefreshCw } from "lucide-react";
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
    window.addEventListener("aegis:api-error", onApiError);
    return () => window.removeEventListener("aegis:api-error", onApiError);
  }, []);

  if (DEMO_MODE) {
    return (
      <div className="border-b border-amber-500/30 bg-amber-500/10 px-6 py-2 text-xs text-amber-200 flex items-center gap-2">
        <FlaskConical className="w-4 h-4 shrink-0" />
        <span>
          <strong>DEMO MODE.</strong> All figures are synthetic. Regulatory dossier exports are disabled.
        </span>
      </div>
    );
  }

  if (!error) return null;

  return (
    <div className="border-b border-rose-500/30 bg-rose-500/10 px-6 py-2 text-xs text-rose-200 flex items-center justify-between gap-3">
      <div className="flex items-center gap-2 min-w-0">
        <AlertTriangle className="w-4 h-4 shrink-0" />
        <span className="truncate">{error}</span>
      </div>
      <button
        onClick={() => window.location.reload()}
        className="flex items-center gap-1.5 px-2.5 py-1 rounded border border-rose-500/40 bg-rose-500/10 hover:bg-rose-500/20 font-semibold shrink-0"
      >
        <RefreshCw className="w-3.5 h-3.5" />
        Retry
      </button>
    </div>
  );
}

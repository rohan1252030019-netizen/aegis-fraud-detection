"use client";

import React from "react";
import { DEMO_MODE } from "@/lib/api";
import Link from "next/link";
import { Info } from "lucide-react";

/**
 * Persistent, non-dismissable disclosure in a calm one-line strip.
 * Composite scores are an evidence-weighted risk index, never a calibrated
 * fraud probability; the full explanation lives in an expandable disclosure.
 */
export function RiskIndexDisclosure() {
  if (DEMO_MODE) return null;
  return (
    <div
      role="note"
      aria-label="Risk index disclosure"
      className="border-b border-border bg-card px-4 py-2 text-xs text-muted-foreground md:px-8"
    >
      <div className="mx-auto flex max-w-[1600px] flex-wrap items-center gap-x-2 gap-y-1">
        <Info className="h-3.5 w-3.5 shrink-0 text-info" aria-hidden="true" />
        <span>
          <strong className="font-medium text-foreground">Risk index notice:</strong>{" "}
          scores prioritize investigations and are not calibrated fraud probabilities.
        </span>
        <details className="inline-block">
          <summary className="cursor-pointer font-medium text-link hover:underline">
            How to read scores
          </summary>
          <div className="mt-1 max-w-2xl rounded-lg border border-border bg-popover p-3 text-xs leading-5 text-popover-foreground shadow-lg">
            Composite scores summarize evidence on a 0-100 scale. Fraud probabilities require separate
            calibration. When AEGIS abstains, an analyst reviews the case. Model limitations are
            documented in Model governance.
          </div>
        </details>
        <Link href="/models" className="ml-auto font-medium text-link hover:underline">
          Model governance
        </Link>
      </div>
    </div>
  );
}

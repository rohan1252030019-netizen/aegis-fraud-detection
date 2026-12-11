"use client";

import React from "react";
import { DEMO_MODE } from "@/lib/api";
import Link from "next/link";
import { Info } from "lucide-react";

/**
 * Persistent, non-dismissable disclosure.
 *
 * The composite score is an evidence-weighted risk *index*. Backend
 * `intelligence_v2.score_type` is `UNVALIDATED_RISK_INDEX` unless a validated
 * model is active, and the fusion layer may abstain rather than decide.
 * Analysts must never read the number as a calibrated fraud probability.
 */
export function RiskIndexDisclosure() {
  // In demo mode the same disclosure is carried by the demo banner row.
  if (DEMO_MODE) return null;
  return (
    <div
      role="note"
      aria-label="Risk index disclosure"
      className="border-b border-border bg-card px-4 py-1.5 text-xs text-muted-foreground md:px-6"
    >
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <Info className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
        <span>
          Unvalidated risk index: composite scores are evidence-weighted indexes, not calibrated fraud probabilities.
          Fusion abstentions appear as{" "}
          <span className="font-mono text-2xs text-foreground">ABSTAIN_HUMAN_REVIEW</span>.
        </span>
        <Link
          href="/models"
          className="ml-auto font-medium text-link underline-offset-2 hover:underline"
        >
          Model governance
        </Link>
      </div>
    </div>
  );
}

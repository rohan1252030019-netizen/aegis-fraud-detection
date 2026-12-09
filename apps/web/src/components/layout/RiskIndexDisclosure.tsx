"use client";

import React from "react";
import Link from "next/link";
import { FlaskConical, ShieldQuestion } from "lucide-react";

/**
 * Persistent, non-dismissable disclosure.
 *
 * The composite score is an evidence-weighted risk *index*. Backend
 * `intelligence_v2.score_type` is `UNVALIDATED_RISK_INDEX` unless a validated
 * model is active, and the fusion layer may abstain rather than decide.
 * Analysts must never read the number as a calibrated fraud probability.
 */
export function RiskIndexDisclosure() {
  return (
    <div
      role="note"
      aria-label="Risk index disclosure"
      className="border-b border-violet-500/25 bg-violet-500/[0.07] px-4 py-1.5 text-[11px] text-violet-200/90 md:px-6"
    >
      <div className="mx-auto flex max-w-7xl flex-wrap items-center gap-x-3 gap-y-1">
        <span className="inline-flex items-center gap-1.5 font-semibold uppercase tracking-wider">
          <FlaskConical className="h-3.5 w-3.5" aria-hidden="true" />
          UNVALIDATED_RISK_INDEX
        </span>
        <span className="text-violet-200/70">
          Composite scores are evidence-weighted risk indexes, not calibrated fraud probabilities.
        </span>
        <span className="inline-flex items-center gap-1 text-violet-200/70">
          <ShieldQuestion className="h-3.5 w-3.5" aria-hidden="true" />
          Fusion abstentions are shown as{" "}
          <span className="font-mono font-semibold text-violet-100">ABSTAIN_HUMAN_REVIEW</span>.
        </span>
        <Link
          href="/models"
          className="ml-auto font-medium text-violet-200 underline-offset-2 hover:underline"
        >
          Model governance
        </Link>
      </div>
    </div>
  );
}

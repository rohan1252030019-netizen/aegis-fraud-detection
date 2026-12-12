"use client";

import React from "react";
import { AlertTriangle, Info, Layers, ShieldQuestion, UserRoundCheck } from "lucide-react";
import { Card } from "@/components/ui/card";
import { RiskBadge } from "@/components/ui/RiskBadge";
import { evidenceState, isAbstain, layerLabel, riskMeta } from "@/lib/risk";

/**
 * Evidence-fusion surface for one investigation.
 *
 * Fail-closed rules enforced here:
 *  - ABSTAIN_HUMAN_REVIEW is a first-class, prominent state (never a score of 0).
 *  - Missing / unavailable layers are labelled "Signal missing", not "no risk".
 *  - The composite number is always labelled with its `score_type`; it is never
 *    presented as a calibrated probability.
 */
export function EvidenceFusionPanel({ data }: { data: any }) {
  const risk = data?.risk_profile ?? {};
  const v2 = data?.intelligence_v2 ?? null;

  const abstain =
    isAbstain(v2?.abstention_state) ||
    isAbstain(risk?.risk_level) ||
    isAbstain(risk?.classification) ||
    Boolean(v2?.human_review_recommended);

  const layerContributions: Record<string, any> =
    risk?.layer_contributions ??
    Object.fromEntries(
      Object.entries(risk?.layer_scores ?? {}).map(([k, v]: [string, any]) => [k, v?.contribution])
    );

  const evidenceStates: Record<string, string> = v2?.evidence_states ?? {};
  const missingLayers: string[] = Array.from(
    new Set<string>([...(risk?.missing_layers ?? []), ...(v2?.missing_layers ?? [])])
  );
  const excludedLayers = readExcludedLayers(v2?.excluded_layers);

  const hasLayers = Object.keys(layerContributions).length > 0;

  return (
    <div className="space-y-4">
      {/* Risk banner */}
      <Card className="flex flex-col gap-4 p-5 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-mono text-xs text-muted-foreground">Target account:</span>
            <span className="font-mono text-base font-semibold text-foreground">
              {data?.account_id ?? "not reported"}
            </span>
            <RiskBadge level={risk?.risk_level} />
            {abstain && (
              <span className="inline-flex items-center gap-1 rounded border border-warning/40 bg-warning/10 px-2 py-0.5 font-mono text-2xs font-semibold text-warning">
                <UserRoundCheck className="h-3 w-3" aria-hidden="true" />
                ABSTAIN_HUMAN_REVIEW
              </span>
            )}
          </div>
          <p className="mt-1 text-xs text-muted-foreground">
            {risk?.classification || "not classified"} · Confidence:{" "}
            {typeof risk?.confidence === "number"
              ? `${Math.round(risk.confidence * 100)}%`
              : "not reported"}
          </p>
          <p className="mt-1.5 font-mono text-[11px] text-warning">
            {risk?.score_type || v2?.score_type || "UNVALIDATED_RISK_INDEX"} · Calibration:{" "}
            {risk?.calibration_status || v2?.calibration_status || "not reported"}
          </p>
        </div>
        <div className="text-right sm:border-l sm:border-border/60 sm:pl-6">
          {abstain ? (
            <>
              <div className="font-mono text-2xl font-semibold text-warning">ABSTAIN</div>
              <span className="text-[11px] text-muted-foreground">No automated decision</span>
            </>
          ) : (
            <>
              <div className="text-3xl font-semibold text-foreground">
                {risk?.composite_score ?? "—"}
                <span className="text-sm font-normal text-muted-foreground">/100</span>
              </div>
              <span className="text-[11px] text-muted-foreground">Composite risk index</span>
            </>
          )}
        </div>
      </Card>

      {abstain && (
        <div className="flex items-start gap-2.5 rounded-md border border-warning/25 bg-warning/[0.06] p-4 text-xs text-foreground">
          <UserRoundCheck className="mt-0.5 h-4 w-4 shrink-0 text-warning" aria-hidden="true" />
          <div>
            <p className="font-semibold">
              The fusion layer abstained from an automated decision.
            </p>
            <p className="mt-1 text-muted-foreground">
              {v2?.human_review_reason ||
                risk?.abstention_reason ||
                "Evidence was insufficient, contradictory or out-of-distribution. A human investigator must review this account."}
            </p>
            {typeof v2?.uncertainty === "number" && (
              <p className="mt-1 font-mono text-2xs text-muted-foreground">
                uncertainty={v2.uncertainty} · disagreement_std={v2?.disagreement_std ?? "not reported"}
              </p>
            )}
          </div>
        </div>
      )}

      {/* Fusion detail */}
      <Card className="space-y-3 p-5">
        <div className="flex items-center justify-between">
          <h3 className="flex items-center gap-2 text-sm font-semibold text-foreground">
            Evidence fusion
          </h3>
          <span className="font-mono text-2xs text-muted-foreground">
            coverage{" "}
            {typeof risk?.layer_coverage === "number"
              ? `${Math.round(risk.layer_coverage * 100)}%`
              : "not reported"}
            {typeof risk?.engine_disagreement === "number" &&
              ` · disagreement ${risk.engine_disagreement}`}
          </span>
        </div>

        {hasLayers ? (
          <div className="space-y-1.5">
            {Object.entries(layerContributions).map(([layer, contribution]) => {
              const state = evidenceStates[layer];
              const stateMeta = evidenceState(state);
              const value = Number(contribution);
              return (
                <div
                  key={layer}
                  className="flex items-center justify-between gap-2 border-b border-border/40 py-1.5 text-xs"
                >
                  <span className="flex items-center gap-2 text-foreground">
                    <span>{layerLabel(layer)}</span>
                    <span
                      className={`rounded border px-1.5 py-0.5 text-2xs ${stateMeta.bg} ${stateMeta.text} ${stateMeta.border}`}
                      title={stateMeta.description}
                    >
                      {stateMeta.label}
                    </span>
                  </span>
                  <span className="tabular text-foreground">
                    {Number.isFinite(value) ? value.toFixed(2) : "not reported"}
                  </span>
                </div>
              );
            })}
          </div>
        ) : (
          <p className="rounded-md border border-dashed border-border/60 bg-muted/20 p-3 text-xs text-muted-foreground">
            The backend did not return per-layer contributions for this investigation.
          </p>
        )}

        <div className="grid gap-2 sm:grid-cols-2">
          <Field
            label="Raw weighted score"
            value={risk?.raw_weighted_score ?? "not reported"}
            mono
          />
          <Field
            label="Probability calibrated"
            value={
              typeof risk?.probability_calibrated === "boolean"
                ? risk.probability_calibrated
                  ? "yes"
                  : "no"
                : "not reported"
            }
          />
        </div>

        <LayerChips
          title="Missing layers (signal missing)"
          layers={missingLayers.map((layer) => ({ layer }))}
          missing
        />
        <LayerChips title="Excluded layers" layers={excludedLayers} />

        {v2 && (
          <div className="grid gap-2 border-t border-border/50 pt-3 text-[11px] sm:grid-cols-2">
            <Field label="Active primary model" value={v2.active_primary_model} mono />
            <Field label="Model version" value={v2.model_version} mono />
            <Field label="Composite v2" value={v2.composite_v2_score} mono />
            <Field label="Fusion strategy" value={v2.fusion_strategy} mono />
            <Field
              label="Contradictory evidence"
              value={
                typeof v2.contradictory_evidence === "boolean"
                  ? v2.contradictory_evidence
                    ? "YES"
                    : "NO"
                  : "not reported"
              }
              warn={v2.contradictory_evidence === true}
            />
            <Field
              label="Out-of-distribution"
              value={
                typeof v2.ood_detected === "boolean" ? (v2.ood_detected ? "YES" : "NO") : "not reported"
              }
              warn={v2.ood_detected === true}
            />
          </div>
        )}

        <p className="flex items-start gap-1.5 text-[11px] text-muted-foreground">
          <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          <span>
            {risk?.calibration_note ||
              "The composite score is an evidence-weighted risk index, not a calibrated probability of fraud."}
          </span>
        </p>
      </Card>
    </div>
  );
}

function Field({
  label,
  value,
  mono,
  warn,
}: {
  label: string;
  value: string | number | null | undefined;
  mono?: boolean;
  warn?: boolean;
}) {
  const isEmpty = value === null || value === undefined || value === "";
  return (
    <div className="flex items-center justify-between gap-2">
      <span className="text-muted-foreground">{label}</span>
      <span
        className={`text-right ${mono ? "font-mono " : ""}${
          warn ? "text-warning" : isEmpty ? "text-muted-foreground/70" : "text-foreground"
        }`}
      >
        {isEmpty ? "not reported" : value}
      </span>
    </div>
  );
}

type LayerChip = { layer: string; reason?: string };

function readExcludedLayers(value: unknown): LayerChip[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap((entry) => {
    if (typeof entry === "string" && entry) return [{ layer: entry }];
    if (typeof entry?.layer !== "string" || !entry.layer) return [];
    return [{ layer: entry.layer, reason: typeof entry.reason === "string" ? entry.reason : undefined }];
  });
}

function LayerChips({ title, layers, missing = false }: { title: string; layers: LayerChip[]; missing?: boolean }) {
  return (
    <div className="rounded-md border border-border/50 bg-muted/20 p-2.5">
      <p className="flex items-center gap-1.5 text-2xs text-muted-foreground">
        <ShieldQuestion className="h-3 w-3" aria-hidden="true" />
        {title}
      </p>
      <div className="mt-1 flex flex-wrap gap-1">
        {layers.length > 0 ? (
          layers.map(({ layer, reason }) => (
            <span
              key={layer}
              className="rounded border border-risk-unknown/30 bg-risk-unknown/10 px-1.5 py-0.5 font-mono text-2xs text-risk-unknown"
              title={missing ? evidenceState("MISSING").description : reason}
            >
              {layerLabel(layer)}{missing ? " · signal missing" : reason ? ` · ${reason}` : ""}
            </span>
          ))
        ) : (
          <span className="text-2xs text-muted-foreground">none reported</span>
        )}
      </div>
    </div>
  );
}

// Re-export the risk meta for callers that render the tier label alongside.
export { riskMeta };

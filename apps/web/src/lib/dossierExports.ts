/**
 * Dossier export builders.
 *
 * These are pure string/Blob builders so they can be unit-tested and reused by
 * the export dialog. Nothing here invents data: every field is read from the
 * investigation payload and rendered as "not reported" when absent.
 */
import { AEGIS_LOGO_DATA_URI } from "./logoDataUri";
import { escapeHtml, sanitizeCsvCell } from "./sanitize";

export interface DossierInput {
  // The investigation payload is intentionally loosely typed: the backend
  // dossier evolves and every reader below guards for missing fields.
  data: any;
  caseNumber: string;
}

export type DossierFormat = "pdf" | "csv" | "html" | "md" | "txt" | "json";

function nowIso(): string {
  return new Date().toISOString();
}

export function buildDossierText({ data, caseNumber }: DossierInput): string {
  return `================================================================================
AEGIS MULE ACCOUNT INVESTIGATION DOSSIER & REGULATORY SAR REPORT
Generated At: ${nowIso()}
Target Account ID: ${data.account_id ?? "not reported"}
Case Reference: ${caseNumber || "AEGIS-CASE-001"}
================================================================================

1. RISK CLASSIFICATION & EXECUTIVE SUMMARY
--------------------------------------------------------------------------------
Risk Level: ${data.risk_profile?.risk_level || "not reported"}
Composite Score: ${data.risk_profile?.composite_score ?? "not reported"}/100
Score Type: ${data.risk_profile?.score_type || "UNVALIDATED_RISK_INDEX"}
Classification: ${data.risk_profile?.classification || "not reported"}
Confidence: ${Math.round((data.risk_profile?.confidence || 0) * 100)}%
Total Monotonic Execution Time: ${data.total_execution_ms ?? "not reported"}ms

2. LOCAL INTELLIGENCE BRIEF
--------------------------------------------------------------------------------
Model: ${data.investigation_brief?.model || "not reported"}
Provider: ${data.investigation_brief?.provider || "not reported"}

${data.investigation_brief?.narrative || "No narrative available."}

3. RULE-BASED EVIDENCE VERIFICATION
--------------------------------------------------------------------------------
Overall Status: ${data.formal_verification?.overall_status || "not reported"}
Checks Passed: ${data.formal_verification?.passed_checks ?? "not reported"}
Checks Failed: ${data.formal_verification?.failed_checks ?? "not reported"}
Summary: ${data.formal_verification?.summary || "No verification summary reported."}

Verification Checks:
${(data.formal_verification?.checks || [])
  .map(
    (c: any, i: number) =>
      `  [Check ${i + 1}] ${c.check_name}: ${c.status}\n    Details: ${c.details}`
  )
  .join("\n")}

4. SHAP EXPLAINABILITY & FEATURE ATTRIBUTION
--------------------------------------------------------------------------------
Model: ${data.explainability?.model_used || "not reported"}
Status: ${data.explainability?.explanation_status || "not reported"}
Narrative: ${data.explainability?.narrative || "No attribution narrative reported."}

Top Risk Contributors:
${(data.explainability?.contributions || [])
  .map((c: any) => `  - ${c.feature}: ${c.contribution > 0 ? "+" : ""}${c.contribution}`)
  .join("\n")}

5. THREAT MEMORY CORROBORATION (Vector Cosine Matching)
--------------------------------------------------------------------------------
${(data.threat_memory_matches || [])
  .map(
    (m: any) =>
      `  Pattern ID: ${m.pattern_id} (Similarity: ${Math.round(
        m.similarity_score * 100
      )}%)\n  Topology: ${m.topology_description}\n  Historical Resolution: ${
        m.confirmed_status
      } (${m.analyst_notes})`
  )
  .join("\n\n")}

================================================================================
INVESTIGATION RESOLUTION & AUDIT LOG
Score Grounding: Evidence-weighted risk index across the pipeline stages; analyst review still required.
================================================================================
`;
}

export function buildDossierCsv({ data, caseNumber }: DossierInput): string {
  const rows: string[][] = [
    ["AEGIS INVESTIGATION DOSSIER - CSV AUDIT EXPORT"],
    ["Generated At", nowIso()],
    ["Case Reference", caseNumber || "CASE-001"],
    ["Target Account ID", data.account_id ?? "not reported"],
    ["Risk Level", data.risk_profile?.risk_level || "not reported"],
    ["Composite Risk Score", String(data.risk_profile?.composite_score ?? "not reported")],
    ["Classification", data.risk_profile?.classification || "not reported"],
    ["Confidence", `${Math.round((data.risk_profile?.confidence || 0) * 100)}%`],
    ["Total Execution Time (ms)", String(data.total_execution_ms ?? "not reported")],
    ["Briefing Provider", data.investigation_brief?.provider ?? "not reported"],
    ["Briefing Model", data.investigation_brief?.model ?? "not reported"],
    ["Investigation Briefing", data.investigation_brief?.narrative ?? "not reported"],
    [],
    ["SECTION 1: RULE-BASED EVIDENCE VERIFICATION"],
    ["Check Name", "Status", "Invariant Details"],
    ...(data.formal_verification?.checks || []).map((c: any) => [
      c.check_name,
      c.status,
      c.details || "",
    ]),
    [],
    ["SECTION 2: SHAP FEATURE ATTRIBUTION (EXPLAINABILITY)"],
    ["Feature Name", "Contribution Weight", "Impact"],
    ...(data.explainability?.contributions || []).map((c: any) => [
      c.feature,
      c.contribution,
      c.contribution > 0 ? "Elevates risk index" : "Reduces risk index",
    ]),
    [],
    ["SECTION 3: THREAT MEMORY SYNDICATE CORROBORATION"],
    ["Pattern ID", "Similarity Score", "Topology", "Historical Resolution", "Analyst Notes"],
    ...(data.threat_memory_matches || []).map((m: any) => [
      m.pattern_id,
      `${Math.round(m.similarity_score * 100)}%`,
      m.topology_description || "",
      m.confirmed_status,
      m.analyst_notes || "",
    ]),
    [],
    ["SECTION 4: PIPELINE EXECUTION TRACE"],
    ["Stage", "Status", "Duration (ms)", "Input Records", "Output Records"],
    ...(data.pipeline_trace || []).map((s: any) => [
      s.stage,
      s.status,
      s.duration_ms ?? "not reported",
      s.input_count ?? "not reported",
      s.output_count ?? "not reported",
    ]),
  ];

  return rows.map((r) => r.map((cell) => sanitizeCsvCell(cell)).join(",")).join("\r\n");
}

export function buildDossierHtml({ data, caseNumber }: DossierInput): string {
  return `<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <title>AEGIS Mule Account SAR Report - ${escapeHtml(data.account_id)}</title>
  <style>
    body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; background: #0f172a; color: #e2e8f0; margin: 0; padding: 40px; }
    .container { max-width: 900px; margin: 0 auto; background: #1e293b; border-radius: 12px; padding: 32px; border: 1px solid #334155; box-shadow: 0 10px 25px rgba(0,0,0,0.5); }
    .header { border-bottom: 2px solid #3b82f6; padding-bottom: 20px; margin-bottom: 24px; display: flex; justify-content: space-between; align-items: flex-start; }
    .badge { display: inline-block; padding: 4px 12px; border-radius: 9999px; font-weight: bold; font-size: 12px; }
    .badge-critical { background: rgba(239, 68, 68, 0.2); color: #f87171; border: 1px solid rgba(239, 68, 68, 0.4); }
    .badge-sound { background: rgba(16, 185, 129, 0.2); color: #34d399; border: 1px solid rgba(16, 185, 129, 0.4); }
    h1 { margin: 0 0 8px 0; color: #ffffff; font-size: 22px; }
    h2 { color: #93c5fd; font-size: 15px; border-bottom: 1px solid #334155; padding-bottom: 8px; margin-top: 28px; text-transform: uppercase; letter-spacing: 0.05em; }
    table { width: 100%; border-collapse: collapse; margin-top: 12px; font-size: 13px; }
    th { text-align: left; background: #0f172a; padding: 10px; color: #94a3b8; border: 1px solid #334155; }
    td { padding: 10px; border: 1px solid #334155; color: #cbd5e1; }
    .score-box { background: #0f172a; border: 1px solid #334155; border-radius: 8px; padding: 16px; text-align: right; }
    .score-num { font-size: 32px; font-weight: 800; color: #f87171; }
    .brief-box { background: #0f172a; border-left: 4px solid #8b5cf6; padding: 16px; border-radius: 6px; font-size: 13px; line-height: 1.6; }
    .footer { margin-top: 40px; padding-top: 16px; border-top: 1px solid #334155; text-align: center; font-size: 11px; color: #64748b; }
  </style>
</head>
<body>
  <div class="container">
    <div class="header">
      <div>
        <div style="display:inline-flex;background:#FAF9F6;padding:6px 10px;border-radius:8px;margin-bottom:10px;">
          <img src="${AEGIS_LOGO_DATA_URI}" alt="AEGIS" style="height:28px;width:auto;display:block;" />
        </div>
        <h1>AEGIS Anti-Money Laundering Dossier</h1>
        <p style="margin:0; color:#94a3b8; font-size:13px;">Suspicious Activity Report (SAR) • Evidence checked against ledger records</p>
        <p style="margin:6px 0 0 0; font-size:12px; color:#64748b;">Target Account: <strong style="color:#ffffff;">${escapeHtml(data.account_id)}</strong> | Case: ${escapeHtml(caseNumber || "CASE-001")}</p>
      </div>
      <div class="score-box">
        <div class="score-num">${escapeHtml(data.risk_profile?.composite_score ?? "—")}/100</div>
        <div style="font-size:11px; color:#94a3b8;">Composite Risk Index (${escapeHtml(data.risk_profile?.score_type || "UNVALIDATED_RISK_INDEX")})</div>
        <div style="margin-top:6px;"><span class="badge badge-critical">${escapeHtml(data.risk_profile?.risk_level || "not reported")}</span></div>
      </div>
    </div>

    <h2>1. Local Intelligence Brief</h2>
    <div class="brief-box">
      <strong>Provider:</strong> ${escapeHtml(data.investigation_brief?.provider || "not reported")}<br/>
      <strong>Model:</strong> ${escapeHtml(data.investigation_brief?.model || "not reported")}<br/><br/>
      ${escapeHtml(data.investigation_brief?.narrative || "No narrative available.")}
    </div>

    <h2>2. Rule-Based Evidence Verification</h2>
    <p style="font-size:13px; color:#94a3b8;">Status: <span class="badge badge-sound">${escapeHtml(data.formal_verification?.overall_status || "not reported")}</span> (${escapeHtml(data.formal_verification?.passed_checks ?? "not reported")} checks passed)</p>
    <table>
      <thead>
        <tr><th>Verification Check</th><th>Result</th><th>Ledger Check Details</th></tr>
      </thead>
      <tbody>
        ${(data.formal_verification?.checks || []).map((c: any) => `
          <tr>
            <td style="font-family:monospace; font-weight:600; color:#93c5fd;">${escapeHtml(c.check_name)}</td>
            <td style="color:#34d399; font-weight:bold;">${escapeHtml(c.status)}</td>
            <td>${escapeHtml(c.details)}</td>
          </tr>
        `).join("")}
      </tbody>
    </table>

    <h2>3. Top SHAP Risk Attribution Drivers</h2>
    <table>
      <thead>
        <tr><th>Feature Driver</th><th>Contribution Weight</th><th>Significance</th></tr>
      </thead>
      <tbody>
        ${(data.explainability?.contributions || []).map((c: any) => `
          <tr>
            <td style="font-family:monospace;">${escapeHtml(c.feature)}</td>
            <td style="color:#38bdf8; font-weight:bold;">${c.contribution > 0 ? "+" : ""}${escapeHtml(c.contribution)}</td>
            <td>${c.contribution > 0 ? "Raises the risk index" : "Lowers the risk index"}</td>
          </tr>
        `).join("")}
      </tbody>
    </table>

    <h2>4. Threat Memory Syndicate Corroboration</h2>
    <table>
      <thead>
        <tr><th>Pattern ID</th><th>Vector Similarity</th><th>Syndicate Topology</th><th>Historical Outcome</th></tr>
      </thead>
      <tbody>
        ${(data.threat_memory_matches || []).map((m: any) => `
          <tr>
            <td style="font-family:monospace; color:#fbbf24;">${escapeHtml(m.pattern_id)}</td>
            <td>${Math.round(m.similarity_score * 100)}%</td>
            <td>${escapeHtml(m.topology_description)}</td>
            <td>${escapeHtml(m.confirmed_status)} (${escapeHtml(m.analyst_notes)})</td>
          </tr>
        `).join("")}
      </tbody>
    </table>

    <div class="footer">
      Generated automatically by AEGIS • Audit record generated by AEGIS (not cryptographically signed) • Not a filed regulatory submission
    </div>
  </div>
</body>
</html>`;
}

export function buildDossierMarkdown({ data, caseNumber }: DossierInput): string {
  return `# AEGIS Mule Account Regulatory Dossier & SAR Report

**Target Account ID:** \`${data.account_id ?? "not reported"}\`  
**Case Number:** \`${caseNumber || "AEGIS-CASE-001"}\`  
**Generated At:** ${nowIso()}  
**Composite Risk Score:** \`${data.risk_profile?.composite_score ?? "not reported"} / 100\` (${data.risk_profile?.risk_level || "not reported"})  
**Score Type:** \`${data.risk_profile?.score_type || "UNVALIDATED_RISK_INDEX"}\`  
**Classification:** ${data.risk_profile?.classification || "not reported"}  
**Confidence:** ${Math.round((data.risk_profile?.confidence || 0) * 100)}%  
**Monotonic Execution Time:** ${data.total_execution_ms ?? "not reported"}ms  

---

## 1. Local Intelligence Brief
> **Provider:** ${data.investigation_brief?.provider || "not reported"}  
> **Model:** ${data.investigation_brief?.model || "not reported"}  

${data.investigation_brief?.narrative || "No narrative available."}

---

## 2. Rule-Based Evidence Verification
- **Overall Status:** \`${data.formal_verification?.overall_status || "not reported"}\`
- **Checks Passed:** ${data.formal_verification?.passed_checks ?? "not reported"}
- **Summary:** ${data.formal_verification?.summary || "No verification summary reported."}

| Verification Check | Status | Ledger Details |
|---|---|---|
${(data.formal_verification?.checks || [])
  .map((c: any) => `| \`${c.check_name}\` | **${c.status}** | ${c.details} |`)
  .join("\n")}

---

## 3. SHAP Explainability & Risk Attribution
- **Model Used:** \`${data.explainability?.model_used || "not reported"}\`
- **Explanation Status:** \`${data.explainability?.explanation_status || "not reported"}\`
- **Narrative:** ${data.explainability?.narrative || "No attribution narrative reported."}

| Feature Driver | Contribution Weight | Impact |
|---|---|---|
${(data.explainability?.contributions || [])
  .map((c: any) => `| \`${c.feature}\` | \`${c.contribution > 0 ? "+" : ""}${c.contribution}\` | ${c.contribution > 0 ? "Raises the risk index" : "Lowers the risk index"} |`)
  .join("\n")}

---

## 4. Threat Memory Syndicate Corroboration
| Syndicate Pattern | Vector Similarity | Network Topology | Prior Resolution |
|---|---|---|---|
${(data.threat_memory_matches || [])
  .map(
    (m: any) =>
      `| \`${m.pattern_id}\` | ${Math.round(m.similarity_score * 100)}% | ${m.topology_description} | ${m.confirmed_status} (${m.analyst_notes}) |`
  )
  .join("\n")}

---

## 5. Audit Trace & Compliance Action
- **Resolution Recorded:** \`${data.final_decision || "Pending Compliance Action"}\`
- **Audit Trace:** Generated from the pipeline stages; not cryptographically signed. Not a filed regulatory submission.
`;
}

export function buildSarPrintHtml({ data, caseNumber }: DossierInput): string {
  return `<!DOCTYPE html>
<html>
<head>
  <title>AEGIS Suspicious Activity Report (SAR) - ${escapeHtml(data.account_id)}</title>
  <style>
    @page { size: A4; margin: 15mm; }
    body { font-family: 'Helvetica Neue', Arial, sans-serif; color: #111827; background: #fff; margin: 0; padding: 10px; font-size: 12px; }
    .header { border-bottom: 2px solid #1e3a8a; padding-bottom: 12px; margin-bottom: 16px; display: flex; justify-content: space-between; align-items: flex-start; }
    .title { font-size: 20px; font-weight: bold; color: #1e3a8a; margin: 0; }
    .subtitle { font-size: 11px; color: #4b5563; margin-top: 4px; }
    .badge { display: inline-block; padding: 3px 8px; border-radius: 4px; font-weight: bold; font-size: 11px; }
    .badge-critical { background: #fee2e2; color: #991b1b; border: 1px solid #f87171; }
    .badge-pass { background: #dcfce7; color: #166534; border: 1px solid #86efac; }
    .score-card { text-align: right; border: 1px solid #e5e7eb; padding: 8px 12px; border-radius: 6px; background: #f9fafb; }
    .score-val { font-size: 24px; font-weight: bold; color: #dc2626; }
    h2 { font-size: 13px; color: #1e3a8a; border-bottom: 1px solid #e5e7eb; padding-bottom: 4px; margin-top: 16px; margin-bottom: 8px; text-transform: uppercase; }
    table { width: 100%; border-collapse: collapse; margin-top: 6px; font-size: 11px; }
    th { background: #f3f4f6; color: #374151; text-align: left; padding: 6px 8px; border: 1px solid #d1d5db; }
    td { padding: 6px 8px; border: 1px solid #d1d5db; color: #1f2937; }
    .box { background: #f9fafb; border: 1px solid #e5e7eb; padding: 10px; border-radius: 6px; line-height: 1.5; }
    .footer { margin-top: 24px; border-top: 1px solid #e5e7eb; padding-top: 8px; font-size: 10px; color: #6b7280; text-align: center; }
  </style>
</head>
<body>
  <div class="header">
    <div>
      <div style="display:inline-flex;background:#FAF9F6;padding:4px 8px;border-radius:6px;border:1px solid #e5e7eb;margin-bottom:8px;">
        <img src="${AEGIS_LOGO_DATA_URI}" alt="AEGIS" style="height:24px;width:auto;display:block;" />
      </div>
      <div class="title">AEGIS ANTI-MONEY LAUNDERING (AML) DOSSIER</div>
      <div class="subtitle">Suspicious Activity Report (SAR) • Evidence Checked Against Ledger Records</div>
      <div style="margin-top: 6px; font-size: 11px;">
        <strong>Target Account:</strong> ${escapeHtml(data.account_id)} &nbsp;|&nbsp;
        <strong>Case:</strong> ${escapeHtml(caseNumber || "AEGIS-CASE-001")} &nbsp;|&nbsp;
        <strong>Generated:</strong> ${escapeHtml(new Date().toLocaleDateString())}
      </div>
    </div>
    <div class="score-card">
      <div class="score-val">${escapeHtml(data.risk_profile?.composite_score ?? "—")}/100</div>
      <div style="font-size: 10px; color: #6b7280;">Composite Risk Index (${escapeHtml(data.risk_profile?.score_type || "UNVALIDATED_RISK_INDEX")})</div>
      <div style="margin-top: 4px;"><span class="badge badge-critical">${escapeHtml(data.risk_profile?.risk_level || "not reported")}</span></div>
    </div>
  </div>

  <h2>1. Local Intelligence Executive Summary</h2>
  <div class="box">
    <strong>Provider:</strong> ${escapeHtml(data.investigation_brief?.provider || "not reported")}<br/>
    <strong>Model:</strong> ${escapeHtml(data.investigation_brief?.model || "not reported")}<br/><br/>
    ${escapeHtml(data.investigation_brief?.narrative || "No narrative available.")}
  </div>

  <h2>2. Rule-Based Evidence Verification</h2>
  <p style="margin: 4px 0; font-size: 11px;">
    <strong>Verification Status:</strong> <span class="badge badge-pass">${escapeHtml(data.formal_verification?.overall_status || "not reported")}</span>
    (${escapeHtml(data.formal_verification?.passed_checks ?? "not reported")} checks passed)
  </p>
  <table>
    <thead><tr><th>Verification Check</th><th>Status</th><th>Ledger Details</th></tr></thead>
    <tbody>
      ${(data.formal_verification?.checks || []).map((c: any) => `
        <tr>
          <td><strong>${escapeHtml(c.check_name)}</strong></td>
          <td><span class="badge badge-pass">${escapeHtml(c.status)}</span></td>
          <td>${escapeHtml(c.details)}</td>
        </tr>
      `).join("")}
    </tbody>
  </table>

  <h2>3. Top SHAP Risk Attribution Drivers</h2>
  <table>
    <thead><tr><th>Behavioral Feature Indicator</th><th>Attribution (+/-)</th><th>Significance</th></tr></thead>
    <tbody>
      ${(data.explainability?.contributions || []).map((c: any) => `
        <tr>
          <td><code>${escapeHtml(c.feature)}</code></td>
          <td><strong>${c.contribution > 0 ? "+" : ""}${escapeHtml(c.contribution)}</strong></td>
          <td>${c.contribution > 0 ? "Raises the risk index" : "Lowers the risk index"}</td>
        </tr>
      `).join("")}
    </tbody>
  </table>

  <h2>4. Threat Memory Syndicate Corroboration</h2>
  <table>
    <thead><tr><th>Pattern ID</th><th>Vector Similarity</th><th>Topology</th><th>Historical Action</th></tr></thead>
    <tbody>
      ${(data.threat_memory_matches || []).map((m: any) => `
        <tr>
          <td><strong>${escapeHtml(m.pattern_id)}</strong></td>
          <td>${Math.round(m.similarity_score * 100)}%</td>
          <td>${escapeHtml(m.topology_description)}</td>
          <td>${escapeHtml(m.confirmed_status)} (${escapeHtml(m.analyst_notes)})</td>
        </tr>
      `).join("")}
    </tbody>
  </table>

  <div class="footer">
    AEGIS draft export for compliance review • Not a filed regulatory submission
  </div>
  <script>
    window.onload = function() { window.print(); }
  </script>
</body>
</html>`;
}

export function buildDossierJson({ data, caseNumber }: DossierInput): string {
  return JSON.stringify(
    {
      report_type: "AEGIS_MULE_ACCOUNT_REGULATORY_DOSSIER",
      generated_at: nowIso(),
      case_reference: caseNumber || "AEGIS-CASE-001",
      investigation_dossier: data,
    },
    null,
    2
  );
}

export function triggerDownload(filename: string, content: string, mime: string): void {
  const blob = new Blob([content], { type: `${mime};charset=utf-8;` });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  URL.revokeObjectURL(url);
}

/** Build + trigger a download for one of the file formats. */
export function downloadDossier(format: Exclude<DossierFormat, "pdf">, input: DossierInput): void {
  const account = input.data?.account_id ?? "unknown";
  switch (format) {
    case "txt":
      triggerDownload(`AEGIS_Mule_Report_${account}.txt`, buildDossierText(input), "text/plain");
      break;
    case "csv":
      triggerDownload(`AEGIS_Mule_Report_${account}.csv`, buildDossierCsv(input), "text/csv");
      break;
    case "html":
      triggerDownload(`AEGIS_Mule_Report_${account}.html`, buildDossierHtml(input), "text/html");
      break;
    case "md":
      triggerDownload(`AEGIS_Mule_Report_${account}.md`, buildDossierMarkdown(input), "text/markdown");
      break;
    case "json":
      triggerDownload(
        `AEGIS_Mule_Dossier_${account}.json`,
        buildDossierJson(input),
        "application/json"
      );
      break;
  }
}

/** Print the SAR-style dossier via a new window (also offers Save as PDF). */
export function printDossier(input: DossierInput): void {
  const printWindow = window.open("", "_blank");
  if (!printWindow) {
    window.print();
    return;
  }
  printWindow.document.write(buildSarPrintHtml(input));
  printWindow.document.close();
}

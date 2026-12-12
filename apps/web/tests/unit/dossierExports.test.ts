import { describe, expect, it } from "vitest";
import {
  buildDossierCsv,
  buildDossierHtml,
  buildDossierJson,
  buildDossierMarkdown,
  buildDossierText,
  buildSarPrintHtml,
} from "@/lib/dossierExports";

const fullInput = {
  caseNumber: "CAS-2026-001",
  data: {
    account_id: "ACC00048599",
    total_execution_ms: 1840,
    risk_profile: {
      risk_level: "CRITICAL",
      classification: "Mule aggregator",
      confidence: 0.94,
      composite_score: 92.4,
      score_type: "UNVALIDATED_RISK_INDEX",
    },
    formal_verification: { overall_status: "VERIFIED", passed_checks: 1, failed_checks: 0, checks: [] as any[] },
    explainability: { contributions: [] as any[] },
    threat_memory_matches: [] as any[],
    pipeline_trace: [] as any[],
    investigation_brief: { model: "demo", provider: "demo", narrative: "n" },
  },
};

const sparseInput = { caseNumber: "", data: { account_id: "ACC1" } };

describe("dossier export builders", () => {
  it("escapes raw evidence fields once, including commas and quotes", () => {
    const csv = buildDossierCsv({
      ...sparseInput,
      data: { ...sparseInput.data, formal_verification: { checks: [{
        check_name: "Ledger check", status: "VERIFIED", details: 'Amount, "confirmed"',
      }] } },
    });
    expect(csv).toContain('"Ledger check","VERIFIED","Amount, ""confirmed"""');
  });

  it("includes the briefing and its source in every export format", () => {
    const input = {
      ...fullInput,
      data: {
        ...fullInput.data,
        investigation_brief: { model: "llama3", provider: "Ollama (Llama 3 Local)", narrative: "Evidence briefing." },
      },
    };
    for (const build of [buildDossierCsv, buildDossierHtml, buildDossierJson, buildDossierMarkdown, buildDossierText, buildSarPrintHtml]) {
      const report = build(input);
      expect(report).toContain("Evidence briefing.");
      expect(report).toContain("Ollama (Llama 3 Local)");
      expect(report).toContain("llama3");
    }
  });

  it("labels the composite score as an unvalidated risk index", () => {
    expect(buildDossierText(fullInput)).toContain("UNVALIDATED_RISK_INDEX");
    expect(buildDossierMarkdown(fullInput)).toContain("Score Type");
    expect(buildDossierHtml(fullInput)).toContain("UNVALIDATED_RISK_INDEX");
  });

  it("never invents a score when the payload is sparse", () => {
    const text = buildDossierText(sparseInput);
    expect(text).toContain("Composite Score: not reported/100");
    expect(text).toContain("Case Reference: AEGIS-CASE-001");
    expect(buildDossierCsv(sparseInput)).toContain("not reported");
  });

  it("produces valid JSON with the case reference", () => {
    const parsed = JSON.parse(buildDossierJson(fullInput));
    expect(parsed.case_reference).toBe("CAS-2026-001");
    expect(parsed.investigation_dossier.account_id).toBe("ACC00048599");
  });

  it("does not claim a filed regulatory submission", () => {
    expect(buildDossierText(fullInput).toLowerCase()).not.toContain("filed regulatory submission");
    expect(buildDossierMarkdown(fullInput).toLowerCase()).toContain("not a filed regulatory submission");
  });
});

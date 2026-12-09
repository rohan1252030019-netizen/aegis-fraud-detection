"use client";

import React from "react";
import {
  ChevronRight,
  Cpu,
  Download,
  FileCode,
  FileSpreadsheet,
  FileText,
  Printer,
  Table,
  X,
} from "lucide-react";
import { Dialog } from "@/components/ui/dialog";
import { downloadDossier, printDossier, type DossierFormat } from "@/lib/dossierExports";

interface Props {
  open: boolean;
  onClose: () => void;
  /** Investigation payload; null renders nothing. */
  data: any;
  caseNumber: string;
  demo: boolean;
  /** Called when demo mode blocks an export. */
  onBlocked: () => void;
}

interface FormatOption {
  format: DossierFormat;
  icon: React.ComponentType<{ className?: string }>;
  ext: string;
  title: string;
  body: string;
  cta: string;
  tone: string;
}

const OPTIONS: FormatOption[] = [
  {
    format: "pdf",
    icon: Printer,
    ext: ".PDF",
    title: "Draft SAR-Style PDF",
    body: "Styled AML dossier with bank header, evidence checks, SHAP tables and a draft compliance section.",
    cta: "Print or Save as PDF",
    tone: "text-rose-400",
  },
  {
    format: "csv",
    icon: FileSpreadsheet,
    ext: ".CSV",
    title: "Audit Spreadsheet",
    body: "Structured CSV with evidence verification checks, SHAP values and the pipeline trace.",
    cta: "Download .CSV",
    tone: "text-emerald-400",
  },
  {
    format: "html",
    icon: FileCode,
    ext: ".HTML",
    title: "Standalone Offline Dossier",
    body: "Self-contained HTML dossier with embedded CSS. Opens in any browser without internet.",
    cta: "Download .HTML",
    tone: "text-cyan-400",
  },
  {
    format: "md",
    icon: FileText,
    ext: ".MD",
    title: "Markdown Documentation",
    body: "GitHub / Notion compatible document with tables, badges and the verification trace.",
    cta: "Download .MD",
    tone: "text-violet-400",
  },
  {
    format: "txt",
    icon: Table,
    ext: ".TXT",
    title: "Plain Text Briefing",
    body: "Lightweight ASCII dossier for quick copying into compliance emails, tickets or logs.",
    cta: "Download .TXT",
    tone: "text-slate-300",
  },
  {
    format: "json",
    icon: Cpu,
    ext: ".JSON",
    title: "Machine-Readable JSON",
    body: "Standardised payload for downstream case management or SIEM. No FIU/FinCEN API integration is implemented.",
    cta: "Download .JSON",
    tone: "text-amber-400",
  },
];

export function DossierExportDialog({ open, onClose, data, caseNumber, demo, onBlocked }: Props) {
  if (!data) return null;

  function run(format: DossierFormat) {
    if (demo) {
      onBlocked();
      return;
    }
    if (format === "pdf") {
      printDossier({ data, caseNumber });
    } else {
      downloadDossier(format, { data, caseNumber });
    }
    onClose();
  }

  return (
    <Dialog
      open={open}
      onClose={onClose}
      title="Export investigation dossier"
      description={`Target ${data.account_id ?? "not reported"} · select a format`}
      side="center"
      widthClassName="max-w-2xl"
      footer={
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="text-[11px] text-muted-foreground">
            Draft export for compliance review · not a filed regulatory submission · not cryptographically signed.
          </span>
          <button
            type="button"
            onClick={onClose}
            className="rounded-md border border-border/70 px-3 py-1.5 text-xs font-medium hover:bg-accent"
          >
            Close
          </button>
        </div>
      }
    >
      {demo && (
        <div className="mb-3 rounded-md border border-amber-500/30 bg-amber-500/10 p-2.5 text-[11px] text-amber-300">
          Demo mode is on. Dossier export is disabled because the data is synthetic.
        </div>
      )}
      <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
        {OPTIONS.map((option) => {
          const Icon = option.icon;
          return (
            <button
              key={option.format}
              type="button"
              onClick={() => run(option.format)}
              aria-label={`${option.title} (${option.ext})`}
              className="group flex flex-col justify-between gap-3 rounded-xl border border-border/70 bg-muted/20 p-4 text-left transition-colors hover:border-border hover:bg-accent/50 disabled:opacity-50"
            >
              <div className="flex items-start justify-between">
                <span className="flex h-9 w-9 items-center justify-center rounded-lg border border-border/60 bg-background/60">
                  <Icon className={`h-4 w-4 ${option.tone}`} />
                </span>
                <span className="rounded border border-border/50 bg-background/60 px-2 py-0.5 font-mono text-[10px] text-muted-foreground">
                  {option.ext}
                </span>
              </div>
              <div>
                <p className="text-sm font-semibold text-foreground">{option.title}</p>
                <p className="mt-1 text-xs text-muted-foreground">{option.body}</p>
              </div>
              <span className={`inline-flex items-center gap-1 text-xs font-medium ${option.tone}`}>
                {option.cta}
                <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
              </span>
            </button>
          );
        })}
      </div>
    </Dialog>
  );
}

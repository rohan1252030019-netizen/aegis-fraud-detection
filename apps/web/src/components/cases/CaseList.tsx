"use client";

import React from "react";
import { FolderKanban, Search } from "lucide-react";
import { Card } from "@/components/ui/card";

export interface CaseItem {
  id: string;
  case_number: string;
  title: string;
  description: string;
  status: string;
  priority: string;
  final_decision: string | null;
  created_at: string;
}

interface Props {
  cases: CaseItem[];
  selectedCaseId: string | null;
  disabled?: boolean;
  onSelect: (item: CaseItem) => void;
}

export function CaseList({ cases, selectedCaseId, disabled, onSelect }: Props) {
  return (
    <Card className="space-y-3 p-4">
      <div className="flex items-center justify-between px-1">
        <h2 className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
          Active AML Cases
        </h2>
        <span className="rounded-full border border-border/50 bg-muted/50 px-2 py-0.5 font-mono text-[10px] text-muted-foreground">
          {cases.length}
        </span>
      </div>

      {cases.length === 0 ? (
        <div className="rounded-lg border border-dashed border-border/60 p-8 text-center text-xs text-muted-foreground">
          <FolderKanban className="mx-auto mb-2 h-6 w-6" aria-hidden="true" />
          <p>No cases were returned for this organisation.</p>
          <p className="mt-1">That is not a clearance — ingestion may not have run yet.</p>
        </div>
      ) : (
        <ul className="space-y-2">
          {cases.map((item) => {
            const isSelected = selectedCaseId === item.id;
            return (
              <li key={item.id}>
                <button
                  type="button"
                  onClick={() => onSelect(item)}
                  disabled={disabled}
                  aria-current={isSelected ? "true" : undefined}
                  className={`w-full rounded-lg border p-3.5 text-left transition-colors disabled:cursor-not-allowed disabled:opacity-60 ${
                    isSelected
                      ? "border-primary/50 bg-primary/[0.06]"
                      : "border-border/60 bg-muted/20 hover:border-border hover:bg-accent/40"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono text-xs font-semibold text-primary">
                      {item.case_number}
                    </span>
                    <span className="rounded-full border border-border/50 bg-muted/60 px-2 py-0.5 text-[10px] font-medium text-muted-foreground">
                      {item.status || "not reported"}
                    </span>
                  </div>
                  <p className="mt-1.5 truncate text-sm font-medium text-foreground">
                    {item.title || "Untitled case"}
                  </p>
                  <div className="mt-2 flex items-center justify-between border-t border-border/50 pt-2 text-[11px] text-muted-foreground">
                    <span>Priority: {item.priority || "not reported"}</span>
                    <span>{item.final_decision || "Pending decision"}</span>
                  </div>
                </button>
              </li>
            );
          })}
        </ul>
      )}
    </Card>
  );
}

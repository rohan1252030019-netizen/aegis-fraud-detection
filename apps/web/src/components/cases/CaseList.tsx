"use client";

import React, { useMemo, useState } from "react";
import { FolderKanban, Search } from "lucide-react";
import { Card } from "@/components/ui/card";

import type { CaseItem } from "@/types/api";
export type { CaseItem };

interface Props {
  cases: CaseItem[];
  selectedCaseId: string | null;
  disabled?: boolean;
  onSelect: (item: CaseItem) => void;
}

export function CaseList({ cases, selectedCaseId, disabled, onSelect }: Props) {
  const [query, setQuery] = useState("");
  const visibleCases = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return cases;
    return cases.filter((item) =>
      `${item.case_number} ${item.title} ${item.status} ${item.priority}`.toLowerCase().includes(q)
    );
  }, [cases, query]);

  return (
    <Card className="space-y-3 p-4 lg:sticky lg:top-24 lg:max-h-[calc(100vh-8rem)] lg:overflow-y-auto">
      <div className="flex items-center justify-between px-1">
        <h2 className="text-sm font-semibold text-foreground">
          Cases
        </h2>
        <span className="rounded-full border border-border bg-muted px-2.5 py-0.5 text-xs font-medium text-muted-foreground">
          {cases.length}
        </span>
      </div>
      <div className="relative">
        <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
        <input
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder="Search cases..."
          aria-label="Search cases"
          className="h-9 w-full rounded-lg border border-input bg-card pl-9 pr-3 text-[13px] text-foreground shadow-xs placeholder:text-muted-foreground/80 focus-visible:border-ring focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/20"
        />
      </div>

      {visibleCases.length === 0 ? (
        <div className="rounded-lg border border-dashed border-border/60 p-8 text-center text-xs text-muted-foreground">
          <FolderKanban className="mx-auto mb-2 h-6 w-6" aria-hidden="true" />
          <p>No cases were returned for this organisation.</p>
          <p className="mt-1">That is not a clearance — ingestion may not have run yet.</p>
        </div>
      ) : (
        <ul className="space-y-2">
          {visibleCases.map((item) => {
            const isSelected = selectedCaseId === item.id;
            return (
              <li key={item.id}>
                <button
                  type="button"
                  onClick={() => onSelect(item)}
                  disabled={disabled}
                  aria-current={isSelected ? "true" : undefined}
                  className={`w-full rounded-lg border p-3 text-left transition-colors disabled:cursor-not-allowed disabled:opacity-60 ${
                    isSelected
                      ? "border-primary/40 bg-primary/[0.07]"
                      : "border-border bg-card hover:border-muted-foreground/30 hover:bg-hover/60"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono text-xs font-semibold text-primary">
                      {item.case_number}
                    </span>
                    <span className="rounded-full border border-border bg-muted px-2 py-0.5 text-xs font-medium text-muted-foreground">
                      {item.status || "not reported"}
                    </span>
                  </div>
                  <p className="mt-1.5 truncate text-[13px] font-medium text-foreground">
                    {item.title || "Untitled case"}
                  </p>
                  <div className="mt-2 flex items-center justify-between border-t border-border pt-2 text-xs text-muted-foreground">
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

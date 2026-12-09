"use client";

import React from "react";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { Button } from "@/components/ui/button";

interface PaginationFooterProps {
  rangeStart: number;
  rangeEnd: number;
  total: number;
  page: number;
  totalPages: number;
  canPrev: boolean;
  canNext: boolean;
  onPrev: () => void;
  onNext: () => void;
  /** Noun shown in the footer, e.g. "accounts". */
  noun: string;
}

export function PaginationFooter({
  rangeStart,
  rangeEnd,
  total,
  page,
  totalPages,
  canPrev,
  canNext,
  onPrev,
  onNext,
  noun,
}: PaginationFooterProps) {
  if (total === 0) return null;

  return (
    <div className="flex flex-col gap-2 border-t border-border/60 bg-muted/10 px-4 py-3 text-xs text-muted-foreground sm:flex-row sm:items-center sm:justify-between">
      <div>
        Showing <span className="font-medium text-foreground">{rangeStart}</span> to{" "}
        <span className="font-medium text-foreground">{rangeEnd}</span> of{" "}
        <span className="font-medium text-foreground">{total}</span> {noun}
      </div>
      <nav aria-label="Pagination" className="flex items-center gap-2">
        <Button
          variant="outline"
          size="sm"
          onClick={onPrev}
          disabled={!canPrev}
          className="h-7 w-7 p-0"
          aria-label={`Previous page of ${noun}`}
        >
          <ChevronLeft className="h-4 w-4" aria-hidden="true" />
        </Button>
        <span className="font-mono text-xs" aria-live="polite">
          {page} / {totalPages}
        </span>
        <Button
          variant="outline"
          size="sm"
          onClick={onNext}
          disabled={!canNext}
          className="h-7 w-7 p-0"
          aria-label={`Next page of ${noun}`}
        >
          <ChevronRight className="h-4 w-4" aria-hidden="true" />
        </Button>
      </nav>
    </div>
  );
}

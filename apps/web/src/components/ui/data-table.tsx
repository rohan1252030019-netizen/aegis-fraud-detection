"use client";

import React from "react";
import { cn } from "@/lib/utils";
import {
  Table,
  TableHeader,
  TableBody,
  TableHead,
  TableRow,
  TableCell,
} from "@/components/ui/table";
import { Skeleton } from "@/components/ui/skeleton";
import { EmptyState } from "@/components/ui/empty-state";
import type { LucideIcon } from "lucide-react";

export interface Column<T> {
  key: string;
  header: React.ReactNode;
  cell: (row: T) => React.ReactNode;
  className?: string;
  headerClassName?: string;
  /** Semantic scope is inferred from the first column; override if needed. */
  scope?: "col" | "row";
}

export interface DataTableProps<T> {
  columns: Column<T>[];
  rows: T[];
  rowKey: (row: T) => string;
  loading?: boolean;
  skeletonRows?: number;
  empty?: {
    icon?: LucideIcon;
    title: string;
    description: string;
    actionLabel?: string;
    onAction?: () => void;
  };
  onRowClick?: (row: T) => void;
  isRowSelected?: (row: T) => boolean;
  /** Extra attributes per row (e.g. aria-label). */
  rowProps?: (row: T) => React.HTMLAttributes<HTMLTableRowElement>;
  className?: string;
}

/**
 * Generic table with accessible headers and keyboard-activatable rows.
 * Replaces three hand-rolled table implementations.
 */
export function DataTable<T>({
  columns,
  rows,
  rowKey,
  loading = false,
  skeletonRows = 5,
  empty,
  onRowClick,
  isRowSelected,
  rowProps,
  className,
}: DataTableProps<T>) {
  return (
    <div className={cn("overflow-hidden rounded-lg border border-border bg-card shadow-xs", className)}>
      <Table>
        <TableHeader>
          <TableRow>
            {columns.map((col, index) => (
              <TableHead
                key={col.key}
                scope={col.scope ?? (index === 0 ? "col" : "col")}
                className={col.headerClassName}
              >
                {col.header}
              </TableHead>
            ))}
          </TableRow>
        </TableHeader>
        <TableBody>
          {loading ? (
            Array.from({ length: skeletonRows }).map((_, rowIndex) => (
              <TableRow key={`skeleton-${rowIndex}`}>
                {columns.map((col) => (
                  <TableCell key={col.key} className={col.className}>
                    <Skeleton className="h-5 w-full max-w-[160px]" />
                  </TableCell>
                ))}
              </TableRow>
            ))
          ) : rows.length === 0 ? (
            <TableRow>
              <TableCell colSpan={columns.length} className="p-0">
                {empty ? (
                  <EmptyState
                    icon={empty.icon}
                    title={empty.title}
                    description={empty.description}
                    actionLabel={empty.actionLabel}
                    onAction={empty.onAction}
                  />
                ) : (
                  <div className="p-8 text-center text-xs text-muted-foreground">
                    No rows returned.
                  </div>
                )}
              </TableCell>
            </TableRow>
          ) : (
            rows.map((row) => {
              const key = rowKey(row);
              const selected = isRowSelected?.(row) ?? false;
              const extra = rowProps?.(row) ?? {};
              const interactive = Boolean(onRowClick);

              return (
                <TableRow
                  key={key}
                  {...extra}
                  tabIndex={interactive ? 0 : undefined}
                  aria-selected={selected || undefined}
                  onClick={onRowClick ? () => onRowClick(row) : undefined}
                  onKeyDown={
                    interactive
                      ? (event) => {
                          if (event.key === "Enter" || event.key === " ") {
                            event.preventDefault();
                            onRowClick?.(row);
                          }
                          extra.onKeyDown?.(event);
                        }
                      : extra.onKeyDown
                  }
                  className={cn(
                    "transition-colors",
                    interactive && "cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
                    selected ? "bg-accent" : interactive && "hover:bg-muted/60",
                    extra.className
                  )}
                >
                  {columns.map((col) => (
                    <TableCell key={col.key} scope={col.scope} className={col.className}>
                      {col.cell(row)}
                    </TableCell>
                  ))}
                </TableRow>
              );
            })
          )}
        </TableBody>
      </Table>
    </div>
  );
}

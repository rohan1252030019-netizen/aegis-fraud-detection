"use client";

import { useCallback, useMemo, useState } from "react";

export interface UsePaginationOptions {
  total: number;
  pageSize?: number;
  initialPage?: number;
}

/**
 * Pagination state shared by every server-paginated table.
 * Clamps automatically when `total` shrinks (filters changed, rows deleted).
 */
export function usePagination({ total, pageSize = 20, initialPage = 1 }: UsePaginationOptions) {
  const [page, setPageState] = useState(initialPage);

  const totalPages = Math.max(1, Math.ceil(total / pageSize));

  const setPage = useCallback(
    (next: number | ((prev: number) => number)) => {
      setPageState((prev) => {
        const raw = typeof next === "function" ? next(prev) : next;
        return Math.min(Math.max(1, raw), totalPages);
      });
    },
    [totalPages]
  );

  const reset = useCallback(() => setPageState(1), []);

  const { rangeStart, rangeEnd } = useMemo(() => {
    if (total === 0) return { rangeStart: 0, rangeEnd: 0 };
    const start = (page - 1) * pageSize + 1;
    const end = Math.min(page * pageSize, total);
    return { rangeStart: start, rangeEnd: end };
  }, [page, pageSize, total]);

  return {
    page,
    pageSize,
    total,
    totalPages,
    setPage,
    reset,
    rangeStart,
    rangeEnd,
    canPrev: page > 1,
    canNext: page < totalPages,
    next: () => setPage((p) => p + 1),
    prev: () => setPage((p) => p - 1),
  };
}

"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { ArrowRight, CornerDownLeft, Search, ShieldAlert, X } from "lucide-react";
import { NAV_ITEMS, navItemsForRole, type NavItem } from "@/lib/nav";
import { useAuth } from "@/hooks/useAuth";
import { cn } from "@/lib/utils";

interface QuickFindDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

interface Result {
  id: string;
  title: string;
  description: string;
  href: string;
  icon: NavItem["icon"];
}

export function QuickFindDialog({ open, onOpenChange }: QuickFindDialogProps) {
  const router = useRouter();
  const auth = useAuth();
  const [query, setQuery] = useState("");
  const [selectedIndex, setSelectedIndex] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);

  const allowed = useMemo(
    () => navItemsForRole(auth.role ?? auth.user?.role ?? null),
    [auth.role, auth.user?.role]
  );

  const results: Result[] = useMemo(() => {
    const q = query.trim().toLowerCase();
    return allowed
      .filter((item) => {
        if (!q) return true;
        return (
          item.title.toLowerCase().includes(q) ||
          item.description.toLowerCase().includes(q) ||
          item.label.toLowerCase().includes(q)
        );
      })
      .map((item) => ({
        id: item.path,
        title: item.title,
        description: item.description,
        href: item.path,
        icon: item.icon,
      }));
  }, [allowed, query]);

  useEffect(() => {
    if (open) {
      setQuery("");
      setSelectedIndex(0);
      const timer = window.setTimeout(() => inputRef.current?.focus(), 20);
      return () => window.clearTimeout(timer);
    }
  }, [open]);

  useEffect(() => {
    setSelectedIndex(0);
  }, [query]);

  useEffect(() => {
    if (!open) return;
    const previouslyFocused = document.activeElement as HTMLElement | null;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";

    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        onOpenChange(false);
        return;
      }
      if (e.key === "ArrowDown") {
        e.preventDefault();
        setSelectedIndex((prev) => (prev + 1 < results.length ? prev + 1 : 0));
        return;
      }
      if (e.key === "ArrowUp") {
        e.preventDefault();
        setSelectedIndex((prev) => (prev - 1 >= 0 ? prev - 1 : Math.max(0, results.length - 1)));
        return;
      }
      if (e.key === "Enter") {
        e.preventDefault();
        const selected = results[selectedIndex];
        if (selected) {
          onOpenChange(false);
          router.push(selected.href);
        } else if (query.trim()) {
          onOpenChange(false);
          const value = query.trim().toUpperCase();
          if (value.startsWith("ACC_")) {
            router.push(`/graph?account=${encodeURIComponent(value)}`);
          } else {
            router.push(`/accounts?search=${encodeURIComponent(query.trim())}`);
          }
        }
        return;
      }
      if (e.key === "Tab") {
        const panel = panelRef.current;
        if (!panel) return;
        const nodes = Array.from(
          panel.querySelectorAll<HTMLElement>(
            'a[href], button:not([disabled]), input:not([disabled]), [tabindex]:not([tabindex="-1"])'
          )
        ).filter((node) => node.offsetParent !== null);
        if (nodes.length === 0) {
          e.preventDefault();
          panel.focus();
          return;
        }
        const first = nodes[0];
        const last = nodes[nodes.length - 1];
        if (e.shiftKey && document.activeElement === first) {
          e.preventDefault();
          last.focus();
        } else if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault();
          first.focus();
        }
      }
    };

    window.addEventListener("keydown", handleKeyDown);
    return () => {
      window.removeEventListener("keydown", handleKeyDown);
      document.body.style.overflow = previousOverflow;
      previouslyFocused?.focus?.();
    };
  }, [open, results, selectedIndex, query, onOpenChange, router]);

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center px-4 pt-16 sm:pt-24">
      <div
        className="fixed inset-0 animate-fade-in bg-[hsl(220_30%_8%/0.32)] dark:bg-black/60"
        onClick={() => onOpenChange(false)}
        aria-hidden="true"
      />

      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-label="Quick find"
        tabIndex={-1}
        className="relative z-50 w-full max-w-xl animate-zoom-in overflow-hidden rounded-lg border border-border bg-popover shadow-xl focus:outline-none"
      >
        <div className="flex items-center border-b border-border/80 px-4">
          <Search className="h-5 w-5 shrink-0 text-muted-foreground" aria-hidden="true" />
          <input
            ref={inputRef}
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search pages, views or an account ID…"
            aria-label="Search pages and views"
            className="w-full bg-transparent px-3 py-4 text-sm text-foreground placeholder:text-muted-foreground focus:outline-none"
          />
          {query ? (
            <button
              type="button"
              onClick={() => setQuery("")}
              aria-label="Clear search"
              className="rounded p-1 text-muted-foreground hover:text-foreground"
            >
              <X className="h-4 w-4" aria-hidden="true" />
            </button>
          ) : (
            <kbd className="hidden rounded border border-border bg-muted/60 px-1.5 py-0.5 font-mono text-2xs text-muted-foreground sm:inline-block">
              ESC
            </kbd>
          )}
        </div>

        <div className="max-h-80 space-y-1 overflow-y-auto p-2" role="listbox" aria-label="Results">
          {results.length === 0 ? (
            <div className="py-8 text-center text-sm text-muted-foreground">
              <ShieldAlert className="mx-auto mb-2 h-8 w-8 text-muted-foreground/60" aria-hidden="true" />
              <p>No views match &ldquo;{query}&rdquo;</p>
              <p className="mt-1 text-xs text-muted-foreground/80">
                Press <span className="font-semibold text-foreground">Enter</span> to search the
                accounts directory instead.
              </p>
            </div>
          ) : (
            results.map((item, index) => {
              const Icon = item.icon;
              const isSelected = index === selectedIndex;
              return (
                <button
                  key={item.id}
                  type="button"
                  role="option"
                  aria-selected={isSelected}
                  onMouseEnter={() => setSelectedIndex(index)}
                  onClick={() => {
                    onOpenChange(false);
                    router.push(item.href);
                  }}
                  className={cn(
                    "flex w-full items-center justify-between rounded-lg px-3 py-2.5 text-left transition-colors",
                    isSelected ? "bg-accent text-accent-foreground" : "text-foreground hover:bg-muted/50"
                  )}
                >
                  <div className="flex min-w-0 items-center gap-3">
                    <div
                      className={cn(
                        "rounded-md p-1.5",
                        isSelected
                          ? "bg-primary text-primary-foreground"
                          : "bg-muted text-muted-foreground"
                      )}
                    >
                      <Icon className="h-4 w-4" aria-hidden="true" />
                    </div>
                    <div className="min-w-0">
                      <p className="truncate text-sm font-medium">{item.title}</p>
                      <p className="truncate text-xs text-muted-foreground">{item.description}</p>
                    </div>
                  </div>
                  <ArrowRight
                    className="ml-2 h-3.5 w-3.5 shrink-0 text-muted-foreground opacity-60"
                    aria-hidden="true"
                  />
                </button>
              );
            })
          )}
        </div>

        <div className="flex items-center justify-between border-t border-border/60 bg-muted/20 px-4 py-2 text-[11px] text-muted-foreground">
          <div className="flex items-center gap-3">
            <span>
              <kbd className="rounded border border-border bg-background px-1 py-0.5 font-mono">↑</kbd>{" "}
              <kbd className="rounded border border-border bg-background px-1 py-0.5 font-mono">↓</kbd>{" "}
              navigate
            </span>
            <span className="flex items-center gap-1">
              <CornerDownLeft className="h-3 w-3" aria-hidden="true" /> select
            </span>
          </div>
          <span>
            {NAV_ITEMS.length} console views
          </span>
        </div>
      </div>
    </div>
  );
}

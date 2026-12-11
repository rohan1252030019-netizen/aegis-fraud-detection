"use client";

import React, { useEffect, useId, useRef } from "react";
import { createPortal } from "react-dom";
import { X } from "lucide-react";
import { cn } from "@/lib/utils";

export interface DialogProps {
  open: boolean;
  onClose: () => void;
  title: string;
  description?: string;
  children: React.ReactNode;
  footer?: React.ReactNode;
  /** "right" renders a slide-over sheet; "center" a standard modal. */
  side?: "center" | "right";
  /** Tailwind max-width class for the centered variant. */
  widthClassName?: string;
}

const FOCUSABLE_SELECTOR =
  'a[href], button:not([disabled]), textarea:not([disabled]), input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])';

/**
 * Accessible dialog / slide-over.
 *
 * - `role="dialog"` + `aria-modal` + labelled/described by ids
 * - focus moves in on open, is trapped while open, and is restored on close
 * - Escape closes; backdrop click closes
 */
export function Dialog({
  open,
  onClose,
  title,
  description,
  children,
  footer,
  side = "right",
  widthClassName = "max-w-md",
}: DialogProps) {
  const panelRef = useRef<HTMLDivElement>(null);
  const titleId = useId();
  const descriptionId = useId();

  useEffect(() => {
    if (!open) return;
    const previouslyFocused = document.activeElement as HTMLElement | null;
    const panel = panelRef.current;

    const focusFirst = () => {
      const nodes = panel?.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR);
      if (nodes && nodes.length > 0) {
        nodes[0].focus();
      } else {
        panel?.focus();
      }
    };
    // Wait for the portal paint.
    const timer = window.setTimeout(focusFirst, 20);

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.stopPropagation();
        onClose();
        return;
      }
      if (event.key !== "Tab" || !panel) return;

      const nodes = Array.from(panel.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)).filter(
        (node) => node.offsetParent !== null
      );
      if (nodes.length === 0) {
        event.preventDefault();
        panel.focus();
        return;
      }
      const first = nodes[0];
      const last = nodes[nodes.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };

    document.addEventListener("keydown", handleKeyDown, true);
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";

    return () => {
      window.clearTimeout(timer);
      document.removeEventListener("keydown", handleKeyDown, true);
      document.body.style.overflow = previousOverflow;
      previouslyFocused?.focus?.();
    };
  }, [open, onClose]);

  if (!open || typeof document === "undefined") return null;

  return createPortal(
    <div className="fixed inset-0 z-50 animate-fade-in">
      <div
        className="fixed inset-0 bg-[hsl(220_30%_8%/0.32)] dark:bg-black/60"
        onClick={onClose}
        aria-hidden="true"
      />
      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={description ? descriptionId : undefined}
        tabIndex={-1}
        className={cn(
          "fixed bg-popover text-popover-foreground border-border shadow-xl focus:outline-none animate-zoom-in",
          side === "right"
            ? "inset-y-0 right-0 w-full max-w-md border-l flex flex-col"
            : cn(
                "left-1/2 top-1/2 w-[calc(100%-2rem)] -translate-x-1/2 -translate-y-1/2 rounded-lg border",
                widthClassName
              )
        )}
      >
        <div
          className={cn(
            "flex items-start justify-between gap-3 border-b border-border px-5 py-4",
            side === "right" && "pt-5"
          )}
        >
          <div className="min-w-0">
            <h2 id={titleId} className="text-[15px] font-semibold leading-6 text-foreground">
              {title}
            </h2>
            {description && (
              <p id={descriptionId} className="mt-1 text-xs text-muted-foreground">
                {description}
              </p>
            )}
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close dialog"
            className="rounded-md p-1 text-muted-foreground hover:bg-muted hover:text-foreground"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>

        <div className={cn("flex-1 overflow-y-auto p-5", side === "center" && "max-h-[70vh]")}>
          {children}
        </div>

        {footer && (
          <div className="border-t border-border bg-muted/40 px-5 py-3">{footer}</div>
        )}
      </div>
    </div>,
    document.body
  );
}

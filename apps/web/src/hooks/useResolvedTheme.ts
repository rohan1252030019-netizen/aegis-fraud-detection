"use client";

import { useSyncExternalStore } from "react";

function subscribe(onChange: () => void): () => void {
  if (typeof document === "undefined") return () => undefined;
  const observer = new MutationObserver(onChange);
  observer.observe(document.documentElement, { attributes: true, attributeFilter: ["class"] });
  const media = window.matchMedia?.("(prefers-color-scheme: dark)");
  media?.addEventListener?.("change", onChange);
  return () => {
    observer.disconnect();
    media?.removeEventListener?.("change", onChange);
  };
}

function snapshot(): "light" | "dark" {
  if (typeof document === "undefined") return "light";
  return document.documentElement.classList.contains("dark") ? "dark" : "light";
}

export function useResolvedTheme(): "light" | "dark" {
  return useSyncExternalStore(subscribe, snapshot, () => "light");
}

/** Chart palette kept in JS so SVG presentation attributes work in both themes. */
export const CHART_COLORS = {
  light: {
    grid: "#E2E8F0",
    axis: "#64748B",
    text: "#0F172A",
    muted: "#64748B",
    tooltipBg: "#FFFFFF",
    tooltipBorder: "#E2E8F0",
    primary: "#2563EB",
    primarySoft: "#BFDBFE",
    success: "#15803D",
    warning: "#B45309",
    danger: "#B91C1C",
    risk: {
      CRITICAL: "#B91C1C",
      HIGH: "#C2410C",
      ELEVATED: "#A16207",
      MODERATE: "#4D7C0F",
      LOW: "#15803D",
      ABSTAIN_HUMAN_REVIEW: "#6D28D9",
      UNKNOWN: "#64748B",
    } as Record<string, string>,
    severity: {
      CRITICAL: "#B91C1C",
      HIGH: "#C2410C",
      MEDIUM: "#A16207",
      LOW: "#15803D",
      UNKNOWN: "#64748B",
    } as Record<string, string>,
  },
  dark: {
    grid: "#334155",
    axis: "#94A3B8",
    text: "#F1F5F9",
    muted: "#94A3B8",
    tooltipBg: "#1E293B",
    tooltipBorder: "#334155",
    primary: "#60A5FA",
    primarySoft: "#1D4ED8",
    success: "#4ADE80",
    warning: "#FBBF24",
    danger: "#F87171",
    risk: {
      CRITICAL: "#F87171",
      HIGH: "#FB923C",
      ELEVATED: "#FACC15",
      MODERATE: "#A3E635",
      LOW: "#4ADE80",
      ABSTAIN_HUMAN_REVIEW: "#C4B5FD",
      UNKNOWN: "#94A3B8",
    } as Record<string, string>,
    severity: {
      CRITICAL: "#F87171",
      HIGH: "#FB923C",
      MEDIUM: "#FBBF24",
      LOW: "#4ADE80",
      UNKNOWN: "#94A3B8",
    } as Record<string, string>,
  },
};

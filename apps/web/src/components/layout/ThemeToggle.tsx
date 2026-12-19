"use client";

import React from "react";
import { ThemeSwitcher } from "@/components/layout/ThemeSwitcher";
import { cn } from "@/lib/utils";

/** Backwards-compatible entry point; the console now exposes Light / Dark / System. */
export function ThemeToggle({ className }: { className?: string }) {
  return <ThemeSwitcher className={cn(className)} />;
}

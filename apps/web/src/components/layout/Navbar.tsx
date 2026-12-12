"use client";

import React, { useEffect, useState } from "react";
import axios from "axios";
import { usePathname } from "next/navigation";
import { Menu, Search } from "lucide-react";
import { ThemeToggle } from "@/components/layout/ThemeToggle";
import { QuickFindDialog } from "@/components/ui/QuickFindDialog";
import { BASE_URL, isDemoMode } from "@/lib/api";
import { navTitleForPath } from "@/lib/nav";
import { useAuth } from "@/hooks/useAuth";
import { roleLabel } from "@/lib/roles";
import { cn } from "@/lib/utils";

interface NavbarProps {
  onOpenMobileMenu: () => void;
}


type ApiState = "checking" | "ready" | "degraded" | "offline";

export function Navbar({ onOpenMobileMenu }: NavbarProps) {
  const pathname = usePathname();
  const auth = useAuth();
  const demo = isDemoMode();
  const [time, setTime] = useState<string>("");
  const [quickFindOpen, setQuickFindOpen] = useState(false);
  const [isMac, setIsMac] = useState(false);
  const [apiState, setApiState] = useState<ApiState>("checking");

  useEffect(() => {
    if (typeof window !== "undefined") {
      setIsMac(
        navigator.platform?.toUpperCase().indexOf("MAC") >= 0 ||
          navigator.userAgent?.toUpperCase().indexOf("MAC") >= 0
      );
    }
  }, []);

  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setQuickFindOpen((prev) => !prev);
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, []);

  // True UTC clock, not local browser time labelled as UTC.
  useEffect(() => {
    const update = () => setTime(new Date().toISOString().slice(11, 19));
    update();
    const interval = setInterval(update, 1000);
    return () => clearInterval(interval);
  }, []);

  // Live readiness probe. Demo mode does not probe the network.
  useEffect(() => {
    if (demo) {
      setApiState("checking");
      return;
    }
    let active = true;
    const probe = async () => {
      try {
        const res = await axios.get(`${BASE_URL}/health/ready`, {
          timeout: 5000,
          validateStatus: () => true,
        });
        if (!active) return;
        setApiState(res.status >= 200 && res.status < 300 ? "ready" : "degraded");
      } catch {
        if (active) setApiState("offline");
      }
    };
    probe();
    const timer = setInterval(probe, 30000);
    return () => {
      active = false;
      clearInterval(timer);
    };
  }, [demo]);

  const currentTitle = navTitleForPath(pathname);
  const orgId = auth.orgId;

  const statusConfig: Record<ApiState, { label: string; short: string; dot: string; text: string }> = {
    ready: { label: "API ready", short: "Ready", dot: "bg-success", text: "text-foreground" },
    degraded: { label: "API degraded", short: "Degraded", dot: "bg-warning", text: "text-warning" },
    offline: { label: "API unreachable", short: "Offline", dot: "bg-danger", text: "text-danger" },
    checking: { label: "Readiness unknown", short: "Unknown", dot: "bg-muted-foreground/60", text: "text-muted-foreground" },
  };
  const status = demo
    ? { label: "API not probed (demo)", short: "Demo", dot: "bg-muted-foreground/60", text: "text-muted-foreground" }
    : statusConfig[apiState];

  return (
    <>
      <header className="sticky top-0 z-30 flex h-14 w-full items-center justify-between gap-3 border-b border-border bg-background px-4 md:px-6">
        <div className="flex min-w-0 items-center gap-2">
          <button
            type="button"
            onClick={onOpenMobileMenu}
            aria-label="Open navigation"
            className="-ml-1 rounded-md p-1.5 text-muted-foreground hover:bg-accent hover:text-foreground md:hidden"
          >
            <Menu className="h-5 w-5" aria-hidden="true" />
          </button>

          <nav aria-label="Breadcrumb" className="flex min-w-0 items-center gap-1.5 text-[13px]">
            <span className="hidden text-muted-foreground sm:inline">AEGIS</span>
            <span className="hidden text-muted-foreground/50 sm:inline" aria-hidden="true">/</span>
            <span className="truncate font-medium text-foreground" aria-current="page">{currentTitle}</span>
          </nav>

          {/* Environment marker: explicit text, never implied by colour alone. */}
          <span
            className={cn(
              "ml-1 hidden h-5 items-center rounded border px-1.5 text-2xs font-medium leading-none sm:inline-flex",
              demo
                ? "border-warning/30 bg-warning/[0.07] text-warning"
                : "border-border bg-card text-muted-foreground"
            )}
            title={
              demo
                ? "Demo mode: all data is synthetic and exports are blocked."
                : "Live mode: data comes from the AEGIS API."
            }
          >
            {demo ? "Demo data" : "Live"}
          </span>
        </div>

        <div className="flex items-center gap-1.5 md:gap-2">
          <button
            type="button"
            onClick={() => setQuickFindOpen(true)}
            className="flex h-8 cursor-pointer items-center gap-2 rounded-md border border-input bg-card px-2.5 text-xs text-muted-foreground shadow-xs transition-colors hover:border-muted-foreground/40 hover:text-foreground md:w-56"
          >
            <Search className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span className="hidden flex-1 truncate text-left sm:inline">Search…</span>
            <span className="sm:hidden">Find</span>
            <kbd className="hidden rounded border border-border bg-muted px-1 font-mono text-2xs leading-4 text-muted-foreground sm:inline-block">
              {isMac ? "⌘K" : "Ctrl K"}
            </kbd>
          </button>

          <div className="mx-1 hidden h-5 w-px bg-border lg:block" aria-hidden="true" />

          <span
            className="hidden font-mono text-2xs tabular-nums text-muted-foreground lg:inline"
            title="Coordinated Universal Time"
          >
            {time ? `${time} UTC` : "--:--:-- UTC"}
          </span>

          <div
            className={cn("hidden items-center gap-1.5 px-1 text-xs sm:flex", status.text)}
            role="status"
            aria-live="polite"
            title={
              demo
                ? "Demo mode: readiness is not probed."
                : `Backend /health/ready probe: ${status.label}`
            }
          >
            <span className={cn("h-1.5 w-1.5 rounded-full", status.dot)} aria-hidden="true" />
            <span className="hidden xl:inline">{status.label}</span>
            <span className="xl:hidden">{status.short}</span>
          </div>

          <span
            className="hidden items-center gap-1 text-xs text-muted-foreground 2xl:flex"
            title={orgId ? `Tenant org_id: ${orgId}` : "The backend did not report an org_id."}
          >
            <span className="font-mono">org {orgId ? orgId.slice(0, 8) : "—"}</span>
            <span aria-hidden="true">·</span>
            <span>{roleLabel(auth.role ?? auth.user?.role ?? null)}</span>
          </span>

          <ThemeToggle />
        </div>
      </header>

      <QuickFindDialog open={quickFindOpen} onOpenChange={setQuickFindOpen} />
    </>
  );
}

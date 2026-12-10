"use client";

import React, { useEffect, useState } from "react";
import { usePathname } from "next/navigation";
import { Clock, Menu, Search, ShieldAlert, ShieldCheck } from "lucide-react";
import { AegisLogo } from "@/components/ui/AegisLogo";
import { QuickFindDialog } from "@/components/ui/QuickFindDialog";
import { isDemoMode } from "@/lib/api";
import { navTitleForPath } from "@/lib/nav";
import { useAuth } from "@/hooks/useAuth";
import { roleLabel } from "@/lib/roles";
import { cn } from "@/lib/utils";

interface NavbarProps {
  onOpenMobileMenu: () => void;
}

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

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
        const res = await fetch(`${API_BASE}/health/ready`, { cache: "no-store" });
        if (!active) return;
        setApiState(res.ok ? "ready" : "degraded");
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

  const statusConfig: Record<ApiState, { label: string; dot: string; badge: string }> = {
    ready: {
      label: "API ready",
      dot: "bg-emerald-400",
      badge: "bg-emerald-500/10 border-emerald-500/20 text-emerald-400",
    },
    degraded: {
      label: "API degraded",
      dot: "bg-amber-400",
      badge: "bg-amber-500/10 border-amber-500/20 text-amber-400",
    },
    offline: {
      label: "API unreachable",
      dot: "bg-rose-400",
      badge: "bg-rose-500/10 border-rose-500/20 text-rose-400",
    },
    checking: {
      label: "Readiness unknown",
      dot: "bg-muted-foreground",
      badge: "bg-muted/40 border-border/60 text-muted-foreground",
    },
  };
  const status = demo
    ? (statusConfig.checking as { label: string; dot: string; badge: string })
    : statusConfig[apiState];

  return (
    <>
      <header className="sticky top-0 z-30 flex h-14 w-full items-center justify-between gap-3 border-b border-border/60 bg-background/80 px-4 backdrop-blur-md md:px-6">
        <div className="flex min-w-0 items-center gap-3">
          <button
            type="button"
            onClick={onOpenMobileMenu}
            aria-label="Open navigation"
            className="rounded-md p-1.5 text-muted-foreground hover:bg-muted hover:text-foreground md:hidden"
          >
            <Menu className="h-5 w-5" aria-hidden="true" />
          </button>

          <div className="flex min-w-0 items-center gap-2 text-xs font-medium">
            <AegisLogo variant="mark" className="h-5 w-5 rounded" />
            <span className="hidden text-muted-foreground/80 sm:inline">AEGIS</span>
            <span className="hidden text-muted-foreground/40 sm:inline">/</span>
            <span className="truncate font-semibold text-foreground">{currentTitle}</span>
          </div>
        </div>

        <div className="flex items-center gap-2 md:gap-3">
          {/* Environment chip: explicit, never implied by colour alone. */}
          <span
            className={cn(
              "hidden items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-semibold sm:flex",
              demo
                ? "border-amber-500/30 bg-amber-500/10 text-amber-300"
                : "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
            )}
            title={
              demo
                ? "Demo mode: all data is synthetic and exports are blocked."
                : "Live mode: data comes from the AEGIS API."
            }
          >
            {demo ? (
              <ShieldAlert className="h-3 w-3" aria-hidden="true" />
            ) : (
              <ShieldCheck className="h-3 w-3" aria-hidden="true" />
            )}
            {demo ? "DEMO" : "LIVE"}
          </span>

          {/* Current org + role: proves tenant scoping and RBAC in the UI. */}
          <span
            className="hidden items-center gap-1 rounded-md border border-border/60 bg-muted/30 px-2 py-1 text-[11px] text-muted-foreground md:flex"
            title={orgId ? `Tenant org_id: ${orgId}` : "The backend did not report an org_id."}
          >
            <span className="font-mono">
              org {orgId ? orgId.slice(0, 8) : "—"}
            </span>
            <span className="text-muted-foreground/40">·</span>
            <span>{roleLabel(auth.role ?? auth.user?.role ?? null)}</span>
          </span>

          <button
            type="button"
            onClick={() => setQuickFindOpen(true)}
            className="flex cursor-pointer items-center gap-2 rounded-md border border-border/60 bg-muted/40 px-3 py-1.5 text-xs text-muted-foreground shadow-sm transition-colors hover:bg-muted/70 hover:text-foreground"
          >
            <Search className="h-3.5 w-3.5" aria-hidden="true" />
            <span className="hidden sm:inline">Quick Find…</span>
            <span className="sm:hidden">Find</span>
            <kbd className="ml-1 rounded border border-border/70 bg-background px-1.5 py-0.5 font-mono text-[10px] text-foreground">
              {isMac ? "⌘K" : "Ctrl+K"}
            </kbd>
          </button>

          <div className="hidden items-center gap-1.5 rounded-md border border-border/40 bg-muted/30 px-2.5 py-1 font-mono text-[11px] text-muted-foreground lg:flex">
            <Clock className="h-3 w-3 text-cyan-400" aria-hidden="true" />
            <span>{time ? `${time} UTC` : "--:--:-- UTC"}</span>
          </div>

          <div
            className={cn(
              "flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-[11px] font-medium",
              status.badge
            )}
            role="status"
            aria-live="polite"
            title={
              demo
                ? "Demo mode: readiness is not probed."
                : `Backend /health/ready probe: ${status.label}`
            }
          >
            <span className={cn("h-1.5 w-1.5 rounded-full", status.dot)} aria-hidden="true" />
            <span className="hidden sm:inline">{status.label}</span>
            <span className="sm:hidden">
              {demo ? "Demo" : apiState === "ready" ? "Ready" : "Check"}
            </span>
          </div>
        </div>
      </header>

      <QuickFindDialog open={quickFindOpen} onOpenChange={setQuickFindOpen} />
    </>
  );
}

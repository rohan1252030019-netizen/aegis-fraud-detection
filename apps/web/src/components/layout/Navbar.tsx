"use client";

import React, { useEffect, useState } from "react";
import { usePathname } from "next/navigation";
import { Menu, Search, Clock } from "lucide-react";
import { QuickFindDialog } from "@/components/ui/QuickFindDialog";
import { isDemoMode } from "@/lib/api";

interface NavbarProps {
  onOpenMobileMenu: () => void;
}

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export function Navbar({ onOpenMobileMenu }: NavbarProps) {
  const pathname = usePathname();
  const demo = isDemoMode();
  const [time, setTime] = useState<string>("");
  const [quickFindOpen, setQuickFindOpen] = useState(false);
  const [isMac, setIsMac] = useState(false);
  const [apiState, setApiState] = useState<"checking" | "ready" | "degraded" | "offline">("checking");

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

  // True UTC clock (not local browser time disguised as UTC)
  useEffect(() => {
    const update = () => {
      const now = new Date();
      setTime(`${now.toISOString().slice(11, 19)} UTC`);
    };
    update();
    const interval = setInterval(update, 1000);
    return () => clearInterval(interval);
  }, []);

  // Live readiness probe against backend /health/ready
  useEffect(() => {
    let active = true;
    const probe = async () => {
      try {
        const res = await fetch(`${API_BASE}/health/ready`, { cache: "no-store" });
        if (!active) return;
        if (res.ok) {
          setApiState("ready");
        } else {
          setApiState("degraded");
        }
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
  }, []);

  const routeTitles: Record<string, string> = {
    "/dashboard": "Security & Fraud Overview",
    "/alerts": "Security Alerts",
    "/accounts": "Monitored Accounts & Mules",
    "/transactions": "Transaction Ledger",
    "/graph": "Network Topology & Correlation",
    "/data-import": "Data Ingestion",
    "/cases": "Cases & Investigation Dossier",
    "/audit": "Cryptographic Audit Trail",
    "/models": "Model Intelligence & Lifecycle",
    "/health": "System Health & Worker Telemetry",
  };

  const currentTitle = routeTitles[pathname] || "Fraud Detection Console";

  const statusConfig =
    apiState === "ready"
      ? { label: "API Ready", dot: "bg-emerald-400", badge: "bg-emerald-500/10 border-emerald-500/20 text-emerald-400" }
      : apiState === "degraded"
      ? { label: "API Degraded", dot: "bg-amber-400", badge: "bg-amber-500/10 border-amber-500/20 text-amber-400" }
      : demo
      ? { label: "Demo Mode", dot: "bg-amber-400", badge: "bg-amber-500/10 border-amber-500/20 text-amber-400" }
      : { label: "API Unreachable", dot: "bg-rose-400", badge: "bg-rose-500/10 border-rose-500/20 text-rose-400" };

  return (
    <>
      <header className="sticky top-0 z-30 flex h-14 w-full items-center justify-between border-b border-border/60 bg-background/80 px-6 backdrop-blur-md">
        <div className="flex items-center gap-3">
          <button
            type="button"
            onClick={onOpenMobileMenu}
            className="md:hidden text-muted-foreground hover:text-foreground p-1.5 rounded-md hover:bg-muted"
          >
            <Menu className="w-5 h-5" />
          </button>

          <div className="flex items-center gap-2 text-xs font-medium">
            <span className="text-muted-foreground/80 hidden sm:inline">AEGIS Console</span>
            <span className="text-muted-foreground/40 hidden sm:inline">/</span>
            <span className="text-foreground font-semibold">{currentTitle}</span>
          </div>
        </div>

        <div className="flex items-center gap-3">
          <button
            type="button"
            onClick={() => setQuickFindOpen(true)}
            className="flex items-center gap-2 px-3 py-1.5 text-xs text-muted-foreground bg-muted/40 hover:bg-muted/70 hover:text-foreground border border-border/60 rounded-md transition-colors shadow-sm cursor-pointer"
          >
            <Search className="w-3.5 h-3.5" />
            <span className="hidden sm:inline">Quick Find...</span>
            <span className="sm:hidden">Find</span>
            <kbd className="ml-1 font-mono text-[10px] bg-background px-1.5 py-0.5 rounded border border-border/70 text-foreground">
              {isMac ? "⌘K" : "Ctrl+K"}
            </kbd>
          </button>

          <div className="hidden sm:flex items-center gap-1.5 px-2.5 py-1 rounded-md bg-muted/30 border border-border/40 text-[11px] font-mono text-muted-foreground">
            <Clock className="w-3 h-3 text-cyan-400" />
            <span>{time || "--:--:-- UTC"}</span>
          </div>

          <div className={`flex items-center gap-1.5 px-2 py-0.5 rounded-full border text-[11px] font-medium ${statusConfig.badge}`}>
            <span className={`w-1.5 h-1.5 rounded-full ${statusConfig.dot}`} />
            <span className="hidden sm:inline">{statusConfig.label}</span>
            <span className="sm:hidden">{apiState === "ready" ? "Ready" : "Check"}</span>
          </div>
        </div>
      </header>

      <QuickFindDialog open={quickFindOpen} onOpenChange={setQuickFindOpen} />
    </>
  );
}

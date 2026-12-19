"use client";

import React, { useEffect, useRef, useState } from "react";
import axios from "axios";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { ChevronRight, LogOut, Menu, Search, UserRound } from "lucide-react";
import { ThemeSwitcher } from "@/components/layout/ThemeSwitcher";
import { QuickFindDialog } from "@/components/ui/QuickFindDialog";
import { BASE_URL, isDemoMode, api } from "@/lib/api";
import { navLabelForPath } from "@/lib/nav";
import { AUTH_REFRESH_KEY, clearAuthSession, useAuth } from "@/hooks/useAuth";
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
  const [quickFindOpen, setQuickFindOpen] = useState(false);
  const [profileOpen, setProfileOpen] = useState(false);
  const [isMac, setIsMac] = useState(false);
  const [apiState, setApiState] = useState<ApiState>("checking");
  const profileRef = useRef<HTMLDivElement>(null);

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

  useEffect(() => {
    if (!profileOpen) return;
    const onPointerDown = (event: MouseEvent) => {
      if (profileRef.current && !profileRef.current.contains(event.target as Node)) setProfileOpen(false);
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setProfileOpen(false);
    };
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [profileOpen]);

  useEffect(() => {
    if (demo) {
      setApiState("ready");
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

  const currentLabel = navLabelForPath(pathname);
  const displayName = auth.user?.full_name || "Signed-in user";
  const displayEmail = auth.user?.email || "identity not reported";
  const role = roleLabel(auth.role ?? auth.user?.role ?? null);
  const initials =
    displayName
      .split(" ")
      .filter(Boolean)
      .slice(0, 2)
      .map((part) => part[0]?.toUpperCase())
      .join("") || "AU";

  const statusConfig: Record<ApiState, { label: string; dot: string; text: string }> = {
    ready: { label: demo ? "Demo" : "System ready", dot: "bg-success", text: "text-muted-foreground" },
    degraded: { label: "Degraded", dot: "bg-warning", text: "text-warning" },
    offline: { label: "Offline", dot: "bg-danger", text: "text-danger" },
    checking: { label: "Checking", dot: "bg-muted-foreground/50", text: "text-muted-foreground" },
  };
  const status = statusConfig[apiState];

  async function signOut() {
    try {
      await api.post("/auth/logout", {
        refresh_token: window.localStorage.getItem(AUTH_REFRESH_KEY) ?? undefined,
      });
    } catch {
      // Local sign-out still proceeds if the API is unreachable.
    }
    clearAuthSession();
    window.location.replace("/login");
  }

  return (
    <>
      <header className="sticky top-0 z-30 flex h-16 w-full items-center justify-between gap-3 border-b border-border bg-background/95 px-4 backdrop-blur-sm md:px-8">
        <div className="flex min-w-0 items-center gap-2.5">
          <button
            type="button"
            onClick={onOpenMobileMenu}
            aria-label="Open navigation"
            className="-ml-1 rounded-lg p-2 text-muted-foreground hover:bg-hover hover:text-foreground md:hidden"
          >
            <Menu className="h-5 w-5" aria-hidden="true" />
          </button>

          <nav aria-label="Breadcrumb" className="flex min-w-0 items-center gap-1.5 text-sm">
            <Link href="/dashboard" className="hidden text-muted-foreground hover:text-foreground sm:inline">
              AEGIS
            </Link>
            <ChevronRight className="hidden h-4 w-4 text-muted-foreground/60 sm:inline" aria-hidden="true" />
            <span className="truncate font-medium text-foreground" aria-current="page">
              {currentLabel}
            </span>
          </nav>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => setQuickFindOpen(true)}
            className="hidden h-9 w-48 cursor-pointer items-center gap-2 rounded-lg border border-border bg-card px-3 text-xs text-muted-foreground shadow-xs transition-colors hover:bg-hover hover:text-foreground lg:flex xl:w-64"
            aria-label="Open search"
          >
            <Search className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span className="flex-1 truncate text-left">Search accounts, cases...</span>
            <kbd className="rounded border border-border bg-muted px-1.5 py-0.5 font-mono text-2xs leading-4 text-muted-foreground">
              {isMac ? "⌘K" : "Ctrl K"}
            </kbd>
          </button>
          <button
            type="button"
            onClick={() => setQuickFindOpen(true)}
            aria-label="Search"
            className="inline-flex h-9 w-9 items-center justify-center rounded-lg border border-border bg-card text-muted-foreground shadow-xs hover:bg-hover hover:text-foreground lg:hidden"
          >
            <Search className="h-4 w-4" aria-hidden="true" />
          </button>

          <Link
            href="/health"
            className="hidden items-center gap-2 rounded-lg border border-border bg-card px-2.5 py-2 text-xs font-medium text-muted-foreground shadow-xs transition-colors hover:bg-hover sm:inline-flex"
            title="System health"
          >
            <span className={cn("h-2 w-2 rounded-full", status.dot)} aria-hidden="true" />
            <span className={status.text}>{status.label}</span>
          </Link>

          <ThemeSwitcher />

          <div className="relative" ref={profileRef}>
            <button
              type="button"
              onClick={() => setProfileOpen((value) => !value)}
              aria-haspopup="menu"
              aria-expanded={profileOpen}
              aria-label="Open profile menu"
              className="inline-flex h-9 items-center gap-2 rounded-lg border border-border bg-card px-1.5 text-sm shadow-xs transition-colors hover:bg-hover"
            >
              <span className="flex h-6 w-6 items-center justify-center rounded-full bg-primary/10 text-2xs font-semibold text-primary">
                {initials}
              </span>
              <span className="hidden max-w-[130px] truncate text-xs font-medium text-foreground xl:inline">
                {displayName}
              </span>
            </button>
            {profileOpen && (
              <div
                role="menu"
                aria-label="Profile menu"
                className="absolute right-0 top-11 z-50 w-64 overflow-hidden rounded-xl border border-border bg-popover p-1.5 text-popover-foreground shadow-lg animate-zoom-in"
              >
                <div className="border-b border-border px-3 py-2.5">
                  <p className="truncate text-sm font-semibold text-foreground">{displayName}</p>
                  <p className="truncate text-xs text-muted-foreground">{displayEmail}</p>
                  <p className="mt-1 inline-flex rounded-full bg-muted px-2 py-0.5 text-xs font-medium text-muted-foreground">
                    {role}
                  </p>
                </div>
                <Link
                  href="/health"
                  role="menuitem"
                  onClick={() => setProfileOpen(false)}
                  className="mt-1 flex items-center gap-2 rounded-lg px-3 py-2 text-sm text-muted-foreground hover:bg-hover hover:text-foreground"
                >
                  <UserRound className="h-4 w-4" aria-hidden="true" />
                  System health
                </Link>
                <button
                  type="button"
                  role="menuitem"
                  onClick={signOut}
                  className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-sm text-muted-foreground hover:bg-hover hover:text-foreground"
                >
                  <LogOut className="h-4 w-4" aria-hidden="true" />
                  Sign out
                </button>
              </div>
            )}
          </div>
        </div>
      </header>

      <QuickFindDialog open={quickFindOpen} onOpenChange={setQuickFindOpen} />
    </>
  );
}

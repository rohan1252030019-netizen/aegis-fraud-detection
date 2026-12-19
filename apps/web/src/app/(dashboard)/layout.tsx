"use client";

import React, { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { Sidebar } from "@/components/layout/Sidebar";
import { Navbar } from "@/components/layout/Navbar";
import { ApiModeBanner } from "@/components/layout/ApiModeBanner";
import { RiskIndexDisclosure } from "@/components/layout/RiskIndexDisclosure";
import { ToastProvider } from "@/components/ui/toast";
import { isDemoMode } from "@/lib/api";
import { AUTH_TOKEN_KEY, cacheAuthUser, clearAuthSession } from "@/hooks/useAuth";
import { useMe } from "@/hooks/api";
import { cn } from "@/lib/utils";

const SIDEBAR_KEY = "aegis-sidebar-collapsed";

export default function DashboardLayout({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [collapsed, setCollapsed] = useState(false);
  const [authorized, setAuthorized] = useState(false);

  useEffect(() => {
    if (isDemoMode() || localStorage.getItem(AUTH_TOKEN_KEY)) {
      setAuthorized(true);
    } else {
      clearAuthSession();
      router.replace("/login");
    }
    try {
      setCollapsed(localStorage.getItem(SIDEBAR_KEY) === "1");
    } catch {
      // storage unavailable
    }
  }, [router]);

  useEffect(() => {
    try {
      if (collapsed) localStorage.setItem(SIDEBAR_KEY, "1");
      else localStorage.removeItem(SIDEBAR_KEY);
    } catch {
      // storage unavailable
    }
  }, [collapsed]);

  // Refresh the identity from the backend so role shown in the shell is authoritative.
  const me = useMe(authorized);
  useEffect(() => {
    if (me.data) cacheAuthUser(me.data);
  }, [me.data]);

  if (!authorized) {
    return (
      <div className="min-h-screen bg-background" aria-busy="true" aria-live="polite">
        <span className="sr-only">Verifying session</span>
      </div>
    );
  }

  return (
    <ToastProvider>
      <div className="flex min-h-screen bg-background text-foreground">
        {/* Desktop Sidebar spacer + fixed sidebar */}
        <div
          className={cn(
            "hidden shrink-0 transition-[width] duration-200 md:block",
            collapsed ? "w-[76px]" : "w-[264px]"
          )}
          aria-hidden="true"
        />
        <div className="hidden md:block">
          <Sidebar collapsed={collapsed} onToggleCollapse={() => setCollapsed((value) => !value)} />
        </div>

        {/* Mobile drawer */}
        {mobileMenuOpen && (
          <div className="fixed inset-0 z-50 flex md:hidden">
            <div
              className="fixed inset-0 bg-slate-950/45"
              onClick={() => setMobileMenuOpen(false)}
              aria-hidden="true"
            />
            <div className="relative z-50 animate-slide-in">
              <Sidebar onCloseMobile={() => setMobileMenuOpen(false)} />
            </div>
          </div>
        )}

        {/* Main content */}
        <div className="flex min-w-0 flex-1 flex-col">
          <Navbar onOpenMobileMenu={() => setMobileMenuOpen(true)} />
          <ApiModeBanner />
          <RiskIndexDisclosure />
          <main className="mx-auto w-full max-w-[1600px] flex-1 px-4 py-6 sm:px-6 md:px-8 md:py-8">
            {children}
          </main>
        </div>
      </div>
    </ToastProvider>
  );
}

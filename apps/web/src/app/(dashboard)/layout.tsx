"use client";

import React, { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { Sidebar } from "@/components/layout/Sidebar";
import { Navbar } from "@/components/layout/Navbar";
import { ApiModeBanner } from "@/components/layout/ApiModeBanner";
import { RiskIndexDisclosure } from "@/components/layout/RiskIndexDisclosure";
import { isDemoMode } from "@/lib/api";
import { AUTH_TOKEN_KEY, cacheAuthUser } from "@/hooks/useAuth";
import { useMe } from "@/hooks/api";

export default function DashboardLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  const router = useRouter();
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [authorized, setAuthorized] = useState(false);

  useEffect(() => {
    if (isDemoMode() || localStorage.getItem(AUTH_TOKEN_KEY)) {
      setAuthorized(true);
      return;
    }
    // The proxy normally redirects first; this covers a cleared localStorage.
    router.replace("/login");
  }, [router]);

  // Refresh the identity from the backend. The role/org shown in the shell must
  // come from `GET /auth/me`, not from a stale localStorage guess.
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
    <div className="min-h-screen bg-background text-foreground flex">
      {/* Desktop Sidebar */}
      <div className="hidden w-60 shrink-0 md:block">
        <Sidebar />
      </div>

      {/* Mobile Drawer */}
      {mobileMenuOpen && (
        <div className="fixed inset-0 z-50 md:hidden flex">
          <div
            className="fixed inset-0 bg-[hsl(220_30%_8%/0.32)] dark:bg-black/60"
            onClick={() => setMobileMenuOpen(false)}
            aria-hidden="true"
          />
          <div className="relative z-50">
            <Sidebar onCloseMobile={() => setMobileMenuOpen(false)} />
          </div>
        </div>
      )}

      {/* Main Content Area */}
      <div className="flex-1 flex flex-col min-w-0">
        <Navbar onOpenMobileMenu={() => setMobileMenuOpen(true)} />
        <ApiModeBanner />
        <RiskIndexDisclosure />
        <main className="mx-auto w-full max-w-[1440px] flex-1 px-4 py-6 md:px-6 lg:px-8">
          {children}
        </main>
      </div>
    </div>
  );
}

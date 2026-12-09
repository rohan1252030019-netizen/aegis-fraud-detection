"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { Activity, LogOut, Shield, X } from "lucide-react";
import { api } from "@/lib/api";
import { cn } from "@/lib/utils";
import {
  NAV_GROUPS,
  navItemsForRole,
  type NavGroup,
} from "@/lib/nav";
import { useAuth, clearAuthSession } from "@/hooks/useAuth";
import { APP_VERSION } from "@/lib/version";
import { roleLabel } from "@/lib/roles";

interface SidebarProps {
  onCloseMobile?: () => void;
}

export function Sidebar({ onCloseMobile }: SidebarProps) {
  const pathname = usePathname();
  const router = useRouter();
  const auth = useAuth();
  const [health, setHealth] = useState<{ status?: string; degraded_services?: string[] } | null>(null);
  const [healthLoaded, setHealthLoaded] = useState(false);

  useEffect(() => {
    let active = true;
    api
      .get("/system/pipeline-health")
      .then((res) => {
        if (active) setHealth(res.data);
      })
      .catch(() => {
        if (active) setHealth(null);
      })
      .finally(() => {
        if (active) setHealthLoaded(true);
      });
    return () => {
      active = false;
    };
  }, []);

  const items = navItemsForRole(auth.role ?? auth.user?.role ?? null);
  const displayName = auth.user?.full_name || "Signed-in user";
  const displayEmail = auth.user?.email || "identity not reported";
  const initials =
    displayName
      .split(" ")
      .filter(Boolean)
      .slice(0, 2)
      .map((part) => part[0]?.toUpperCase())
      .join("") || "AU";

  const grouped = NAV_GROUPS.map((group: NavGroup) => ({
    group,
    items: items.filter((item) => item.group === group),
  })).filter((entry) => entry.items.length > 0);

  const healthStatus = healthLoaded ? health?.status ?? "NOT_REPORTED" : "CHECKING";
  const degradedCount = health?.degraded_services?.length ?? 0;

  return (
    <aside className="fixed left-0 top-0 z-40 flex h-screen w-64 flex-col border-r border-border/70 bg-card/90 backdrop-blur-md">
      {/* Brand header */}
      <div className="flex h-16 shrink-0 items-center justify-between border-b border-border/60 px-5">
        <Link
          href="/dashboard"
          onClick={onCloseMobile}
          className="group flex items-center gap-2.5"
        >
          <div className="flex h-8 w-8 items-center justify-center rounded-lg border border-primary/20 bg-primary/10 text-primary transition-colors group-hover:border-primary/40">
            <Shield className="h-4 w-4" aria-hidden="true" />
          </div>
          <div>
            <div className="flex items-center gap-1.5">
              <span className="text-sm font-semibold tracking-tight text-foreground">AEGIS</span>
              <span className="rounded border border-border/40 bg-muted/80 px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground">
                v{APP_VERSION}
              </span>
            </div>
            <p className="mt-0.5 text-[11px] leading-none text-muted-foreground">
              AML &amp; Mule Detection
            </p>
          </div>
        </Link>

        {onCloseMobile && (
          <button
            onClick={onCloseMobile}
            aria-label="Close navigation"
            className="rounded-md p-1 text-muted-foreground hover:bg-muted hover:text-foreground md:hidden"
          >
            <X className="h-5 w-5" aria-hidden="true" />
          </button>
        )}
      </div>

      {/* Navigation */}
      <nav className="flex-1 space-y-6 overflow-y-auto px-3 py-4" aria-label="Primary">
        {grouped.map((group) => (
          <div key={group.group} className="space-y-1">
            <div className="px-3 text-[11px] font-medium uppercase tracking-wider text-muted-foreground/70">
              {group.group}
            </div>
            <div className="mt-1 space-y-0.5">
              {group.items.map((item) => {
                const Icon = item.icon;
                const isActive =
                  pathname === item.path || pathname.startsWith(`${item.path}/`);

                return (
                  <Link
                    key={item.path}
                    href={item.path}
                    onClick={onCloseMobile}
                    aria-current={isActive ? "page" : undefined}
                    className={cn(
                      "group flex items-center justify-between rounded-md px-3 py-2 text-xs font-medium transition-all duration-150",
                      isActive
                        ? "bg-accent font-semibold text-accent-foreground"
                        : "text-muted-foreground hover:bg-muted/50 hover:text-foreground"
                    )}
                  >
                    <div className="flex min-w-0 items-center gap-2.5">
                      <Icon
                        className={cn(
                          "h-4 w-4 shrink-0 transition-colors",
                          isActive
                            ? "text-foreground"
                            : "text-muted-foreground group-hover:text-foreground"
                        )}
                        aria-hidden="true"
                      />
                      <span className="truncate">{item.label}</span>
                    </div>

                    {item.badge && (
                      <span className="rounded-full border border-primary/20 bg-primary/10 px-1.5 py-0.5 font-mono text-[10px] text-primary">
                        {item.badge}
                      </span>
                    )}
                  </Link>
                );
              })}
            </div>
          </div>
        ))}
      </nav>

      {/* Honest telemetry: never "Healthy" when unknown. */}
      <div className="mx-3 mb-2 rounded-lg border border-border/50 bg-muted/20 px-4 py-3">
        <div className="flex items-center justify-between text-[11px]">
          <div className="flex items-center gap-1.5 text-muted-foreground">
            <Activity
              className={cn(
                "h-3.5 w-3.5",
                healthStatus === "HEALTHY" ? "text-emerald-400" : "text-amber-400"
              )}
              aria-hidden="true"
            />
            <span>Pipeline</span>
          </div>
          <span
            className={cn(
              "flex items-center gap-1 font-mono text-[10px] font-medium",
              healthStatus === "HEALTHY"
                ? "text-emerald-400"
                : healthStatus === "CHECKING"
                  ? "text-muted-foreground"
                  : "text-amber-400"
            )}
          >
            <span
              className={cn(
                "h-1.5 w-1.5 rounded-full",
                healthStatus === "HEALTHY"
                  ? "bg-emerald-400"
                  : healthStatus === "CHECKING"
                    ? "bg-muted-foreground"
                    : "bg-amber-400"
              )}
              aria-hidden="true"
            />
            {healthStatus === "CHECKING" ? "CHECKING" : healthStatus}
          </span>
        </div>
        <div className="mt-1.5 flex items-center justify-between font-mono text-[10px] text-muted-foreground/80">
          <span>
            {!healthLoaded
              ? "status not reported yet"
              : degradedCount > 0
                ? `${degradedCount} degraded`
                : "no degraded services reported"}
          </span>
          <span>Rules v1</span>
        </div>
      </div>

      {/* Identity footer */}
      <div className="shrink-0 border-t border-border/60 p-3">
        <div className="flex items-center justify-between rounded-md p-2 transition-colors hover:bg-muted/40">
          <div className="flex min-w-0 items-center gap-2.5">
            <div className="flex h-7 w-7 items-center justify-center rounded-full border border-border bg-muted text-xs font-semibold text-foreground">
              {initials}
            </div>
            <div className="min-w-0">
              <p className="truncate text-xs font-medium leading-tight text-foreground">
                {displayName}
              </p>
              <p className="truncate font-mono text-[10px] text-muted-foreground">
                {displayEmail}
              </p>
              <p className="truncate text-[10px] text-muted-foreground/80">
                {roleLabel(auth.role ?? auth.user?.role ?? null)}
                {auth.orgId ? ` · org ${auth.orgId.slice(0, 8)}` : " · org not reported"}
              </p>
            </div>
          </div>
          <button
            type="button"
            title="Sign out"
            aria-label="Sign out"
            onClick={async () => {
              try {
                await api.post("/auth/logout", {});
              } catch {
                // Local sign-out still proceeds if the API is unreachable.
              }
              clearAuthSession();
              // Hard navigation so the React Query cache and any in-memory
              // state from the previous identity are discarded.
              router.replace("/login");
              router.refresh();
            }}
            className="cursor-pointer rounded p-1.5 text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
          >
            <LogOut className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>
      </div>
    </aside>
  );
}

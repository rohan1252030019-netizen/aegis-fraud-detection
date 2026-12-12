"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { Activity, LogOut, X } from "lucide-react";
import { AegisLogo } from "@/components/ui/AegisLogo";
import { api } from "@/lib/api";
import { cn } from "@/lib/utils";
import {
  NAV_GROUPS,
  navItemsForRole,
  type NavGroup,
} from "@/lib/nav";
import { AUTH_REFRESH_KEY, useAuth, clearAuthSession } from "@/hooks/useAuth";
import { APP_VERSION } from "@/lib/version";
import { roleLabel } from "@/lib/roles";

interface SidebarProps {
  onCloseMobile?: () => void;
}

export function Sidebar({ onCloseMobile }: SidebarProps) {
  const pathname = usePathname();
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

  const healthTone =
    healthStatus === "HEALTHY" ? "ok" : healthStatus === "CHECKING" ? "idle" : "warn";

  return (
    <aside className="fixed left-0 top-0 z-40 flex h-screen w-60 flex-col border-r border-sidebar-border bg-sidebar">
      {/* Brand */}
      <div className="flex h-14 shrink-0 items-center justify-between px-4">
        <Link
          href="/dashboard"
          onClick={onCloseMobile}
          className="flex items-center gap-2.5 rounded-md"
          aria-label="AEGIS overview"
        >
          <AegisLogo variant="mark" className="h-7 w-7" />
          <span className="flex flex-col leading-none">
            <span className="text-[13px] font-semibold tracking-[0.02em] text-foreground">AEGIS</span>
            <span className="mt-1 text-2xs text-muted-foreground">AML &amp; mule detection</span>
          </span>
        </Link>

        {onCloseMobile ? (
          <button
            onClick={onCloseMobile}
            aria-label="Close navigation"
            className="rounded-md p-1 text-muted-foreground hover:bg-accent hover:text-foreground md:hidden"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        ) : (
          <span className="font-mono text-2xs text-muted-foreground">v{APP_VERSION}</span>
        )}
      </div>

      {/* Navigation */}
      <nav className="flex-1 space-y-5 overflow-y-auto px-3 pb-4 pt-2" aria-label="Primary">
        {grouped.map((group) => (
          <div key={group.group}>
            <div className="px-2.5 pb-1.5 text-2xs font-medium text-muted-foreground/80">
              {group.group}
            </div>
            <div className="space-y-px">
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
                      "group flex h-8 items-center gap-2.5 rounded-md px-2.5 text-[13px] transition-colors duration-100",
                      isActive
                        ? "bg-card font-medium text-foreground shadow-xs ring-1 ring-border"
                        : "text-muted-foreground hover:bg-accent hover:text-foreground"
                    )}
                  >
                    <Icon
                      className={cn(
                        "h-4 w-4 shrink-0",
                        isActive ? "text-foreground" : "text-muted-foreground/80 group-hover:text-foreground"
                      )}
                      strokeWidth={1.75}
                      aria-hidden="true"
                    />
                    <span className="truncate">{item.label}</span>
                  </Link>
                );
              })}
            </div>
          </div>
        ))}
      </nav>

      {/* Honest telemetry: never "Healthy" when unknown. */}
      <Link
        href="/health"
        onClick={onCloseMobile}
        className="mx-3 mb-2 flex items-center justify-between gap-2 rounded-md px-2.5 py-2 text-xs transition-colors hover:bg-accent"
        title={
          !healthLoaded
            ? "Pipeline status not reported yet"
            : degradedCount > 0
              ? `${degradedCount} degraded service(s)`
              : "No degraded services reported"
        }
      >
        <span className="flex items-center gap-2 text-muted-foreground">
          <Activity className="h-3.5 w-3.5" aria-hidden="true" />
          Pipeline
        </span>
        <span
          className={cn(
            "flex items-center gap-1.5 text-2xs font-medium",
            healthTone === "ok" ? "text-success" : healthTone === "idle" ? "text-muted-foreground" : "text-warning"
          )}
        >
          <span
            className={cn(
              "h-1.5 w-1.5 rounded-full",
              healthTone === "ok" ? "bg-success" : healthTone === "idle" ? "bg-muted-foreground/60" : "bg-warning"
            )}
            aria-hidden="true"
          />
          {healthStatus === "NOT_REPORTED" ? "Not reported" : healthStatus === "CHECKING" ? "Checking" : healthStatus.charAt(0) + healthStatus.slice(1).toLowerCase()}
          {degradedCount > 0 ? ` · ${degradedCount}` : ""}
        </span>
      </Link>

      {/* Identity */}
      <div className="shrink-0 border-t border-sidebar-border p-3">
        <div className="flex items-center gap-2.5 rounded-md px-1.5 py-1">
          <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-primary text-2xs font-semibold text-primary-foreground">
            {initials}
          </div>
          <div className="min-w-0 flex-1">
            <p className="truncate text-[13px] font-medium leading-5 text-foreground">{displayName}</p>
            <p className="truncate text-2xs text-muted-foreground">
              {roleLabel(auth.role ?? auth.user?.role ?? null)}
              {auth.orgId ? ` · org ${auth.orgId.slice(0, 8)}` : " · org not reported"}
            </p>
            <p className="sr-only">{displayEmail}</p>
          </div>
          <button
            type="button"
            title="Sign out"
            aria-label="Sign out"
            onClick={async () => {
              try {
                await api.post("/auth/logout", {
                  refresh_token: window.localStorage.getItem(AUTH_REFRESH_KEY) ?? undefined,
                });
              } catch {
                // Local sign-out still proceeds if the API is unreachable.
              }
              clearAuthSession();
              // Hard navigation so the React Query cache and any in-memory
              // state from the previous identity are discarded.
              window.location.replace("/login");
            }}
            className="cursor-pointer rounded-md p-1.5 text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
          >
            <LogOut className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>
      </div>
    </aside>
  );
}

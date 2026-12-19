"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { Activity, LogOut, PanelLeftClose, PanelLeftOpen, X } from "lucide-react";
import { AegisLogo } from "@/components/ui/AegisLogo";
import { api } from "@/lib/api";
import { cn } from "@/lib/utils";
import { NAV_GROUPS, navItemsForRole, type NavGroup } from "@/lib/nav";
import { AUTH_REFRESH_KEY, useAuth, clearAuthSession } from "@/hooks/useAuth";
import { roleLabel } from "@/lib/roles";

interface SidebarProps {
  onCloseMobile?: () => void;
  collapsed?: boolean;
  onToggleCollapse?: () => void;
}

export function Sidebar({ onCloseMobile, collapsed = false, onToggleCollapse }: SidebarProps) {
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
  const role = roleLabel(auth.role ?? auth.user?.role ?? null);

  const grouped = NAV_GROUPS.map((group: NavGroup) => ({
    group,
    items: items.filter((item) => item.group === group),
  })).filter((entry) => entry.items.length > 0);

  const healthStatus = healthLoaded ? health?.status ?? "NOT_REPORTED" : "CHECKING";
  const degradedCount = health?.degraded_services?.length ?? 0;
  const healthOk = healthStatus === "HEALTHY";
  const healthLabel = !healthLoaded
    ? "Checking"
    : healthStatus === "HIGH" || healthStatus === "CHECKING"
      ? "Checking"
      : healthOk
        ? "All systems normal"
        : degradedCount > 0
          ? `${degradedCount} service${degradedCount === 1 ? "" : "s"} need attention`
          : "Needs attention";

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

  const compact = collapsed && !onCloseMobile;

  return (
    <aside
      className={cn(
        "fixed left-0 top-0 z-40 flex h-screen flex-col border-r border-sidebar-border bg-sidebar transition-[width] duration-200",
        compact ? "w-[76px]" : "w-[264px]"
      )}
      aria-label="Main navigation"
    >
      {/* Brand */}
      <div className={cn("flex h-16 shrink-0 items-center border-b border-sidebar-border", compact ? "justify-center px-3" : "justify-between px-4")}>
        <Link
          href="/dashboard"
          onClick={onCloseMobile}
          className="flex min-w-0 items-center gap-2.5 rounded-lg focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
          aria-label="AEGIS dashboard"
        >
          <AegisLogo variant="mark" className="h-8 w-8 shrink-0" />
          {!compact && (
            <span className="flex min-w-0 flex-col leading-none">
              <span className="text-[15px] font-semibold tracking-[0.01em] text-foreground">AEGIS</span>
              <span className="mt-1 truncate text-2xs text-muted-foreground">Financial Crime Intelligence</span>
            </span>
          )}
        </Link>

        {onCloseMobile ? (
          <button
            type="button"
            onClick={onCloseMobile}
            aria-label="Close navigation"
            className="rounded-lg p-1.5 text-muted-foreground hover:bg-hover hover:text-foreground md:hidden"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        ) : (
          !compact && onToggleCollapse && (
            <button
              type="button"
              onClick={onToggleCollapse}
              aria-label="Collapse sidebar"
              title="Collapse sidebar"
              className="hidden rounded-lg p-1.5 text-muted-foreground hover:bg-hover hover:text-foreground md:inline-flex"
            >
              <PanelLeftClose className="h-4 w-4" aria-hidden="true" />
            </button>
          )
        )}
      </div>

      {compact && onToggleCollapse && (
        <div className="flex justify-center border-b border-sidebar-border py-2">
          <button
            type="button"
            onClick={onToggleCollapse}
            aria-label="Expand sidebar"
            title="Expand sidebar"
            className="rounded-lg p-2 text-muted-foreground hover:bg-hover hover:text-foreground"
          >
            <PanelLeftOpen className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>
      )}

      {/* Navigation */}
      <nav className="flex-1 overflow-y-auto px-3 py-3" aria-label="Primary">
        <div className="space-y-4">
          {grouped.map((group) => (
            <div key={group.group}>
              {!compact && (
                <div className="px-3 pb-1.5 text-xs font-medium text-muted-foreground/90">
                  {group.group}
                </div>
              )}
              {compact && <div className="mx-auto mb-2 h-px w-6 bg-border" aria-hidden="true" />}
              <div className="space-y-0.5">
                {group.items.map((item) => {
                  const Icon = item.icon;
                  const isActive = pathname === item.path || pathname.startsWith(`${item.path}/`);
                  return (
                    <Link
                      key={item.path}
                      href={item.path}
                      onClick={onCloseMobile}
                      aria-current={isActive ? "page" : undefined}
                      title={compact ? item.label : undefined}
                      className={cn(
                        "group relative flex h-9 items-center rounded-lg text-[13px] transition-colors duration-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50",
                        compact ? "justify-center px-2" : "gap-3 px-3",
                        isActive
                          ? "bg-primary/10 font-semibold text-primary"
                          : "text-muted-foreground hover:bg-hover hover:text-foreground"
                      )}
                    >
                      {isActive && (
                        <span
                          className="absolute left-0 top-1/2 h-5 w-[3px] -translate-y-1/2 rounded-r-full bg-primary"
                          aria-hidden="true"
                        />
                      )}
                      <Icon
                        className={cn(
                          "h-[18px] w-[18px] shrink-0",
                          isActive ? "text-primary" : "text-muted-foreground group-hover:text-foreground"
                        )}
                        strokeWidth={1.9}
                        aria-hidden="true"
                      />
                      {!compact && <span className="truncate">{item.label}</span>}
                    </Link>
                  );
                })}
              </div>
            </div>
          ))}
        </div>
      </nav>

      {/* Compact system status — plain language */}
      <Link
        href="/health"
        onClick={onCloseMobile}
        title={healthLabel}
        className={cn(
          "mx-3 mb-2 flex items-center rounded-lg border border-sidebar-border bg-card/60 text-xs transition-colors hover:bg-hover",
          compact ? "justify-center px-2 py-2" : "justify-between gap-2 px-3 py-2"
        )}
      >
        <span className="flex items-center gap-2 text-muted-foreground">
          <span
            className={cn(
              "h-2 w-2 rounded-full",
              !healthLoaded
                ? "bg-muted-foreground/50"
                : healthOk
                  ? "bg-success"
                  : degradedCount > 0 || healthStatus === "DEGRADED"
                    ? "bg-warning"
                    : "bg-muted-foreground/50"
            )}
            aria-hidden="true"
          />
          {!compact && <span className="truncate text-[13px] text-foreground">{healthLabel}</span>}
        </span>
        {!compact && <Activity className="h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />}
      </Link>

      {/* Identity */}
      <div className="shrink-0 border-t border-sidebar-border p-2.5">
        <div className={cn("flex items-center rounded-lg", compact ? "justify-center" : "gap-3 px-1.5 py-1")}>
          <div
            className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-primary/10 text-xs font-semibold text-primary"
            title={compact ? `${displayName} — ${role}` : undefined}
          >
            {initials}
          </div>
          {!compact && (
            <div className="min-w-0 flex-1">
              <p className="truncate text-[13px] font-semibold leading-5 text-foreground">{displayName}</p>
              <p className="truncate text-xs text-muted-foreground">{role}</p>
              <p className="sr-only">{displayEmail}</p>
            </div>
          )}
          {!compact && (
            <button
              type="button"
              title="Sign out"
              aria-label="Sign out"
              onClick={signOut}
              className="rounded-lg p-1.5 text-muted-foreground transition-colors hover:bg-hover hover:text-foreground"
            >
              <LogOut className="h-4 w-4" aria-hidden="true" />
            </button>
          )}
        </div>
      </div>
    </aside>
  );
}

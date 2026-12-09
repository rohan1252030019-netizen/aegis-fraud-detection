"use client";

import React from "react";
import { Button, type ButtonProps } from "@/components/ui/button";
import { useAuth } from "@/hooks/useAuth";
import { canAdmin, canReadAudit, canWrite, normalizeRole } from "@/lib/nav";

/**
 * Client-side RBAC helpers.
 *
 * The UI only *reflects* permissions. The FastAPI routers enforce them
 * server-side (WriteAuth / AdminAuth / DossierAuth); hiding a control is a UX
 * courtesy, never the security boundary.
 */
export function usePermissions() {
  const { role, user, orgId, ready } = useAuth();
  const normalized = normalizeRole(role ?? user?.role ?? null);
  return {
    ready,
    role: normalized,
    orgId,
    isViewer: normalized === "VIEWER",
    canWrite: canWrite(normalized),
    canAdmin: canAdmin(normalized),
    canReadAudit: canReadAudit(normalized),
  };
}

interface PermissionButtonProps extends ButtonProps {
  /** Which permission the action requires. */
  permission: "write" | "admin" | "audit";
  /** Explanation shown when the action is denied. */
  deniedReason?: string;
}

const PERMISSION_COPY: Record<PermissionButtonProps["permission"], string> = {
  write: "Your role is read-only. Analysts, investigators and admins can perform this action.",
  admin: "Only administrators can perform this action.",
  audit: "Your role cannot read the audit chain.",
};

export function PermissionButton({
  permission,
  deniedReason,
  disabled,
  title,
  children,
  ...props
}: PermissionButtonProps) {
  const perms = usePermissions();
  const allowed =
    permission === "write"
      ? perms.canWrite
      : permission === "admin"
        ? perms.canAdmin
        : perms.canReadAudit;

  const reason = deniedReason ?? PERMISSION_COPY[permission];

  return (
    <Button
      {...props}
      disabled={disabled || !allowed}
      title={!allowed ? reason : title}
      aria-disabled={!allowed || disabled || undefined}
    >
      {children}
    </Button>
  );
}

/** Inline note explaining why an action is unavailable. */
export function PermissionHint({ permission }: { permission: "write" | "admin" | "audit" }) {
  const perms = usePermissions();
  const allowed =
    permission === "write"
      ? perms.canWrite
      : permission === "admin"
        ? perms.canAdmin
        : perms.canReadAudit;
  if (allowed || !perms.ready) return null;
  return (
    <p className="text-[11px] text-muted-foreground" role="note">
      {PERMISSION_COPY[permission]} Server-side RBAC remains authoritative.
    </p>
  );
}

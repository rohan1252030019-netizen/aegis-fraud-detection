import type { UserRole } from "@/lib/nav";

const ROLE_LABELS: Record<UserRole, string> = {
  SUPER_ADMIN: "Super admin",
  ADMIN: "Admin",
  INVESTIGATOR: "Investigator",
  ANALYST: "Analyst",
  VIEWER: "Viewer (read-only)",
};

export function roleLabel(value: string | null | undefined): string {
  if (!value) return "Role not reported";
  const norm = value.trim().toUpperCase() as UserRole;
  return ROLE_LABELS[norm] ?? value;
}

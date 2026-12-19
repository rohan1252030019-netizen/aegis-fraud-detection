/**
 * Single navigation configuration. Sidebar, Navbar breadcrumbs and Quick Find
 * all read from here so route labels never drift.
 */
import {
  Activity,
  AlertTriangle,
  ArrowLeftRight,
  Cpu,
  FolderKanban,
  HeartPulse,
  LayoutDashboard,
  Play,
  Shield,
  Share2,
  Upload,
  Users,
  type LucideIcon,
} from "lucide-react";

export type UserRole =
  | "SUPER_ADMIN"
  | "ADMIN"
  | "INVESTIGATOR"
  | "ANALYST"
  | "VIEWER";

export type NavGroup = "Overview" | "Investigation" | "Detection" | "Management";

export interface NavItem {
  path: string;
  title: string;
  /** Short, plain-language label for sidebar/breadcrumbs. */
  label: string;
  description: string;
  icon: LucideIcon;
  group: NavGroup;
  roles?: UserRole[];
  badge?: string;
}

export const NAV_ITEMS: NavItem[] = [
  // Overview
  {
    path: "/dashboard",
    title: "Security & Fraud Overview",
    label: "Dashboard",
    description: "Operational overview, risk distribution, priority queue and system health",
    icon: LayoutDashboard,
    group: "Overview",
  },
  {
    path: "/live-monitoring",
    title: "Live Monitoring",
    label: "Live Monitoring",
    description: "Readable live activity feed and account risk timeline",
    icon: Activity,
    group: "Overview",
  },

  // Investigation
  {
    path: "/accounts",
    title: "Monitored Accounts & Mules",
    label: "Accounts",
    description: "Account risk, classification and activity",
    icon: Users,
    group: "Investigation",
  },
  {
    path: "/transactions",
    title: "Transaction Ledger",
    label: "Transactions",
    description: "Bank and XRPL transaction records",
    icon: ArrowLeftRight,
    group: "Investigation",
  },
  {
    path: "/alerts",
    title: "Security Alerts",
    label: "Alerts",
    description: "Detection triage, evidence and related cases",
    icon: AlertTriangle,
    group: "Investigation",
  },
  {
    path: "/cases",
    title: "Cases & Investigation Dossier",
    label: "Cases",
    description: "Investigation workspace, evidence, timeline and reports",
    icon: FolderKanban,
    group: "Investigation",
  },
  {
    path: "/graph",
    title: "Network Topology & Correlation",
    label: "Graph",
    description: "Account relationship graph and fund flows",
    icon: Share2,
    group: "Investigation",
  },

  // Detection
  {
    path: "/live-scoring",
    title: "Live ML Scoring",
    label: "Live Scoring",
    description: "Score a single event with SHAP explanations",
    icon: Activity,
    group: "Detection",
  },
  {
    path: "/batch-scoring",
    title: "Batch CSV Scoring",
    label: "Batch Scoring",
    description: "Score a CSV batch and download results",
    icon: Upload,
    group: "Detection",
  },
  {
    path: "/simulator",
    title: "Streaming Simulator",
    label: "Simulator",
    description: "Run controlled synthetic transaction simulations",
    icon: Play,
    group: "Detection",
    roles: ["SUPER_ADMIN", "ADMIN", "INVESTIGATOR", "ANALYST"],
  },
  {
    path: "/models",
    title: "Model Intelligence & Lifecycle",
    label: "Models",
    description: "Model registry, validation status, drift and limitations",
    icon: Cpu,
    group: "Detection",
    roles: ["SUPER_ADMIN", "ADMIN", "INVESTIGATOR", "ANALYST"],
  },

  // Management
  {
    path: "/data-import",
    title: "Data Ingestion",
    label: "Data Import",
    description: "Upload, validate and process transaction files",
    icon: Upload,
    group: "Management",
    roles: ["SUPER_ADMIN", "ADMIN", "INVESTIGATOR", "ANALYST"],
  },
  {
    path: "/audit",
    title: "Cryptographic Audit Trail",
    label: "Audit",
    description: "Verifiable activity history, checkpoints and exports",
    icon: Shield,
    group: "Management",
  },
  {
    path: "/health",
    title: "System Health & Worker Telemetry",
    label: "System Health",
    description: "Service status, database connectivity and processing health",
    icon: HeartPulse,
    group: "Management",
  },
];

export const NAV_GROUPS: NavGroup[] = ["Overview", "Investigation", "Detection", "Management"];

export const WRITE_ROLES: UserRole[] = ["SUPER_ADMIN", "ADMIN", "INVESTIGATOR", "ANALYST"];
export const ADMIN_ROLES: UserRole[] = ["SUPER_ADMIN", "ADMIN"];
export const AUDIT_READ_ROLES: UserRole[] = ["SUPER_ADMIN", "ADMIN", "INVESTIGATOR", "ANALYST"];

export function normalizeRole(value: string | null | undefined): UserRole | null {
  if (!value) return null;
  const norm = value.trim().toUpperCase();
  const known: UserRole[] = ["SUPER_ADMIN", "ADMIN", "INVESTIGATOR", "ANALYST", "VIEWER"];
  return (known as string[]).includes(norm) ? (norm as UserRole) : null;
}

export function canWrite(role: string | null | undefined): boolean {
  const norm = normalizeRole(role);
  return norm !== null && WRITE_ROLES.includes(norm);
}

export function canAdmin(role: string | null | undefined): boolean {
  const norm = normalizeRole(role);
  return norm !== null && ADMIN_ROLES.includes(norm);
}

export function canReadAudit(role: string | null | undefined): boolean {
  const norm = normalizeRole(role);
  return norm !== null && AUDIT_READ_ROLES.includes(norm);
}

export function navItemsForRole(role: string | null | undefined): NavItem[] {
  const norm = normalizeRole(role);
  return NAV_ITEMS.filter((item) => {
    if (!item.roles) return true;
    if (!norm) return false;
    return item.roles.includes(norm);
  });
}

function findNavItem(pathname: string | null | undefined): NavItem | undefined {
  if (!pathname) return undefined;
  return (
    NAV_ITEMS.find((item) => item.path === pathname) ??
    NAV_ITEMS.find((item) => pathname.startsWith(`${item.path}/`))
  );
}

export function navTitleForPath(pathname: string | null | undefined): string {
  return findNavItem(pathname)?.title ?? "Fraud Detection Console";
}

export function navLabelForPath(pathname: string | null | undefined): string {
  return findNavItem(pathname)?.label ?? "Console";
}

export function navDescriptionForPath(pathname: string | null | undefined): string {
  return findNavItem(pathname)?.description ?? "";
}

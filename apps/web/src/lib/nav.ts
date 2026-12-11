/**
 * Single navigation configuration. Sidebar, Navbar titles and Quick Find all
 * read from here so a route can never exist in one place but not the others.
 */
import {
  Activity,
  AlertTriangle,
  ArrowLeftRight,
  Cpu,
  FolderKanban,
  HeartPulse,
  LayoutDashboard,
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

export type NavGroup =
  | "Overview"
  | "Intelligence & Investigation"
  | "Pipeline & Config"
  | "Operations";

export interface NavItem {
  path: string;
  title: string;
  /** Shorter label for the sidebar. */
  label: string;
  description: string;
  icon: LucideIcon;
  group: NavGroup;
  /** Roles allowed to see the entry. Omitted = every authenticated role. */
  roles?: UserRole[];
  badge?: string;
}

export const NAV_ITEMS: NavItem[] = [
  {
    path: "/dashboard",
    title: "Security & Fraud Overview",
    label: "Overview",
    description: "Live KPIs, risk distribution, pipeline health and recent alerts",
    icon: LayoutDashboard,
    group: "Overview",
  },
  {
    path: "/alerts",
    title: "Security Alerts",
    label: "Security Alerts",
    description: "Active detections, severity triage and incident inspector",
    icon: AlertTriangle,
    group: "Overview",
  },
  {
    path: "/live-scoring",
    title: "Live ML Scoring",
    label: "Live ML Scoring",
    description: "Score onboarding, card, wallet & transfer events with SHAP explanations",
    icon: Activity,
    group: "Overview",
    badge: "Live",
  },
  {
    path: "/batch-scoring",
    title: "Batch CSV Scoring",
    label: "Batch CSV Scoring",
    description: "Upload CSV batches with schema validation, drift check & scored CSV export",
    icon: Upload,
    group: "Overview",
    badge: "Batch",
  },
  {
    path: "/cases",
    title: "Cases & Investigation Dossier",
    label: "Cases & Investigation",
    description: "Investigation jobs, 12-stage trace and exportable dossier",
    icon: FolderKanban,
    group: "Intelligence & Investigation",
    badge: "Dossier",
  },
  {
    path: "/accounts",
    title: "Monitored Accounts & Mules",
    label: "Monitored Accounts",
    description: "Composite risk scores, mule classification and watchlist",
    icon: Users,
    group: "Intelligence & Investigation",
  },
  {
    path: "/transactions",
    title: "Transaction Ledger",
    label: "Transaction Ledger",
    description: "Multi-rail transaction records with currency-aware amounts",
    icon: ArrowLeftRight,
    group: "Intelligence & Investigation",
  },
  {
    path: "/graph",
    title: "Network Topology & Correlation",
    label: "Graph Network",
    description: "Org-scoped D3 force graph of fund flows and mule rings",
    icon: Share2,
    group: "Intelligence & Investigation",
  },
  {
    path: "/data-import",
    title: "Data Ingestion",
    label: "Data Ingestion",
    description: "Upload bank CSV/JSON logs and run the multi-layer pipeline",
    icon: Upload,
    group: "Pipeline & Config",
    roles: ["SUPER_ADMIN", "ADMIN", "INVESTIGATOR", "ANALYST"],
  },
  {
    path: "/audit",
    title: "Cryptographic Audit Trail",
    label: "Audit Trail",
    description: "Ed25519 signed hash chain, checkpoints and manifest export",
    icon: Shield,
    group: "Operations",
  },
  {
    path: "/models",
    title: "Model Intelligence & Lifecycle",
    label: "Model Intelligence",
    description: "SHA-256 verified registry, drift (PSI/KS) and lifecycle actions",
    icon: Cpu,
    group: "Operations",
    roles: ["SUPER_ADMIN", "ADMIN", "INVESTIGATOR", "ANALYST"],
  },
  {
    path: "/health",
    title: "System Health & Worker Telemetry",
    label: "System Health",
    description: "Per-service live health, GNN/JA3 flags and registry status",
    icon: HeartPulse,
    group: "Operations",
  },
];

export const NAV_GROUPS: NavGroup[] = [
  "Overview",
  "Intelligence & Investigation",
  "Pipeline & Config",
  "Operations",
];

export const WRITE_ROLES: UserRole[] = [
  "SUPER_ADMIN",
  "ADMIN",
  "INVESTIGATOR",
  "ANALYST",
];

export const ADMIN_ROLES: UserRole[] = ["SUPER_ADMIN", "ADMIN"];

/** Roles allowed to read the audit chain (backend DossierAuth). */
export const AUDIT_READ_ROLES: UserRole[] = [
  "SUPER_ADMIN",
  "ADMIN",
  "INVESTIGATOR",
  "ANALYST",
];

export function normalizeRole(value: string | null | undefined): UserRole | null {
  if (!value) return null;
  const norm = value.trim().toUpperCase();
  const known: UserRole[] = [
    "SUPER_ADMIN",
    "ADMIN",
    "INVESTIGATOR",
    "ANALYST",
    "VIEWER",
  ];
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
    // With no known role yet (e.g. identity still loading) show only entries
    // that need no elevated privilege.
    if (!norm) return false;
    return item.roles.includes(norm);
  });
}

export function navTitleForPath(pathname: string | null | undefined): string {
  if (!pathname) return "Fraud Detection Console";
  const exact = NAV_ITEMS.find((item) => item.path === pathname);
  if (exact) return exact.title;
  const prefix = NAV_ITEMS.find(
    (item) => pathname === item.path || pathname.startsWith(`${item.path}/`)
  );
  return prefix?.title ?? "Fraud Detection Console";
}

export function navDescriptionForPath(pathname: string | null | undefined): string {
  if (!pathname) return "";
  return NAV_ITEMS.find((item) => pathname.startsWith(item.path))?.description ?? "";
}

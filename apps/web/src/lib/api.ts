import axios, { AxiosResponse, InternalAxiosRequestConfig } from "axios";
import { clearAuthSession } from "@/hooks/useAuth";
import {
  MOCK_OVERVIEW_METRICS,
  MOCK_ALERTS,
  MOCK_ACCOUNTS,
  MOCK_TRANSACTIONS,
  MOCK_CASES,
  MOCK_GRAPH_SUBGRAPH,
  MOCK_INVESTIGATION_RESULT,
  MOCK_VALIDATION_RESULT,
  MOCK_UPLOAD_RESULT,
} from "./mockData";
import {
  DEMO_AUDIT_CHECKPOINTS,
  DEMO_AUDIT_EVENTS,
  DEMO_AUDIT_VERIFY,
  DEMO_AUTH_USER,
  DEMO_DRIFT,
  DEMO_INVESTIGATION_JOBS,
  DEMO_MODELS,
  DEMO_PIPELINE_HEALTH,
} from "./demoMocks";

export const BASE_URL =
  process.env.NEXT_PUBLIC_API_URL ||
  (typeof window !== "undefined"
    ? `http://${window.location.hostname}:8000`
    : "http://127.0.0.1:8000");

/**
 * Synthetic telemetry is only served when demo mode is explicitly enabled at
 * build time. Without it, API failures surface as errors with a retry path.
 */
export const DEMO_MODE = process.env.NEXT_PUBLIC_DEMO_MODE === "true";

export function isDemoMode(): boolean {
  return DEMO_MODE;
}

export const api = axios.create({
  baseURL: `${BASE_URL}/api/v1`,
  headers: { "Content-Type": "application/json" },
  timeout: 60000,
});

api.interceptors.request.use((config: InternalAxiosRequestConfig) => {
  if (typeof window !== "undefined") {
    const token = localStorage.getItem("aegis_token");
    if (token && config.headers) {
      config.headers.Authorization = `Bearer ${token}`;
    }
  }
  return config;
});

// Mock state machine for interactive demo simulations (e.g. running investigations)
let mockJobStartTime = 0;
let mockJobState: any = null;

function getMockResponse(url: string, method: string): any {
  const cleanUrl = url.toLowerCase();

  /* Identity — demo mode has no credentials, so it must not look anonymous. */
  if (cleanUrl.includes("/auth/me")) {
    return DEMO_AUTH_USER;
  }

  if (cleanUrl.includes("/auth/logout")) {
    return { status: "SUCCESS" };
  }

  /* System telemetry */
  if (cleanUrl.includes("/system/pipeline-health")) {
    return DEMO_PIPELINE_HEALTH;
  }

  /* Model registry — drift must be matched before the registry list. */
  if (cleanUrl.includes("/models/drift")) {
    return DEMO_DRIFT;
  }

  if (cleanUrl.includes("/models")) {
    return DEMO_MODELS;
  }

  /* Audit chain */
  if (cleanUrl.includes("/audit/verify")) {
    return DEMO_AUDIT_VERIFY;
  }

  if (cleanUrl.includes("/audit/checkpoints")) {
    return { items: DEMO_AUDIT_CHECKPOINTS, chain_id: "demo-chain" };
  }

  if (cleanUrl.includes("/audit/events")) {
    return {
      items: DEMO_AUDIT_EVENTS,
      total: DEMO_AUDIT_EVENTS.length,
      page: 1,
      page_size: DEMO_AUDIT_EVENTS.length,
      chain_id: "demo-chain",
      signing: { key_id: "demo-key", algorithm: "Ed25519 (demo)" },
    };
  }

  if (cleanUrl.includes("/analytics/overview")) {
    return MOCK_OVERVIEW_METRICS;
  }

  if (cleanUrl.includes("/alerts")) {
    return {
      items: MOCK_ALERTS,
      total: MOCK_ALERTS.length,
      page: 1,
      page_size: MOCK_ALERTS.length,
    };
  }

  if (cleanUrl.includes("/accounts")) {
    const match = cleanUrl.match(/\/accounts\/([a-z0-9_-]+)/);
    if (match && match[1] && !["search", "filter"].includes(match[1])) {
      const accId = match[1].toUpperCase();
      const found = MOCK_ACCOUNTS.find((a) => a.account_id.toUpperCase() === accId);
      return found || MOCK_ACCOUNTS[0];
    }
    return {
      items: MOCK_ACCOUNTS,
      total: MOCK_ACCOUNTS.length,
      page: 1,
      page_size: MOCK_ACCOUNTS.length,
    };
  }

  if (cleanUrl.includes("/transactions")) {
    return {
      items: MOCK_TRANSACTIONS,
      total: MOCK_TRANSACTIONS.length,
      page: 1,
      page_size: MOCK_TRANSACTIONS.length,
    };
  }

  if (cleanUrl.includes("/graph")) {
    return MOCK_GRAPH_SUBGRAPH;
  }

  if (cleanUrl.includes("/cases")) {
    /* Job history list (`/cases/investigations`) must not fall through to the
       case list branch, which returns cases rather than worker jobs. */
    if (
      cleanUrl.includes("/cases/investigations") &&
      !cleanUrl.includes("/cases/investigations/")
    ) {
      return DEMO_INVESTIGATION_JOBS;
    }

    if (method === "post" && cleanUrl.includes("/investigate/")) {
      const parts = url.split("/");
      const accountId = parts[parts.length - 1] || "ACC00048599";
      const caseId = parts[parts.indexOf("cases") + 1] || "CAS-2026-001";
      mockJobStartTime = Date.now();
      mockJobState = {
        job_id: `JOB-${Date.now()}`,
        case_id: caseId,
        account_id: accountId,
        status: "RUNNING",
        current_stage: "TRANSFORMER_INFERENCE",
        current_stage_label: "Transformer Sequence Inference",
        started_at: new Date().toISOString(),
        completed_at: null,
        elapsed_ms: 120,
        stages: MOCK_INVESTIGATION_RESULT.pipeline_trace.map((s, idx) => ({
          ...s,
          status: idx < 3 ? "COMPLETED" : idx === 3 ? "RUNNING" : "PENDING",
        })),
        error: null,
        failed_stage: null,
        result: null,
      };
      return mockJobState;
    }

    if (cleanUrl.includes("/cancel")) {
      if (mockJobState) {
        mockJobState.status = "CANCELLED";
      }
      return { status: "CANCELLED" };
    }

    if (cleanUrl.includes("/investigations/")) {
      const elapsed = Date.now() - mockJobStartTime;
      if (mockJobState) {
        if (elapsed > 1800) {
          mockJobState.status = "COMPLETED";
          mockJobState.completed_at = new Date().toISOString();
          mockJobState.stages = MOCK_INVESTIGATION_RESULT.pipeline_trace;
          mockJobState.result = MOCK_INVESTIGATION_RESULT;
        } else {
          const totalStages = MOCK_INVESTIGATION_RESULT.pipeline_trace.length;
          const stageIndex = Math.min(
            totalStages - 1,
            Math.floor((elapsed / 1800) * totalStages)
          );
          mockJobState.stages = MOCK_INVESTIGATION_RESULT.pipeline_trace.map((s, idx) => ({
            ...s,
            status: idx < stageIndex ? "COMPLETED" : idx === stageIndex ? "RUNNING" : "PENDING",
          }));
        }
        return mockJobState;
      }
      return {
        status: "COMPLETED",
        completed_at: new Date().toISOString(),
        stages: MOCK_INVESTIGATION_RESULT.pipeline_trace,
        result: MOCK_INVESTIGATION_RESULT,
      };
    }

    if (cleanUrl.includes("/feedback")) {
      return { status: "SUCCESS", message: "Compliance decision logged" };
    }

    return {
      items: MOCK_CASES,
      total: MOCK_CASES.length,
      page: 1,
      page_size: MOCK_CASES.length,
    };
  }

  if (cleanUrl.includes("/upload/validate")) {
    return MOCK_VALIDATION_RESULT;
  }

  if (cleanUrl.includes("/upload/sample")) {
    return (
      "transaction_id,sender_account_id,receiver_account_id,amount,currency,timestamp,transaction_type,beneficiary_id,merchant_id,device_id,ip_address,location,channel,account_balance\n" +
      "TX_SMP_1001,ACC_1025,ACC_1001,48500.00,INR,2026-09-14T09:15:22Z,TRANSFER,BEN_901,MERCH_01,DEV_ANDROID_991,192.168.1.45,Mumbai,MOBILE_BANKING,150000.00\n" +
      "TX_SMP_1002,ACC_1025,ACC_1002,49200.00,INR,2026-09-14T09:18:45Z,TRANSFER,BEN_902,MERCH_01,DEV_ANDROID_991,192.168.1.45,Mumbai,MOBILE_BANKING,101500.00\n" +
      "TX_SMP_1003,ACC_1025,ACC_1003,49800.00,INR,2026-09-14T09:22:10Z,TRANSFER,BEN_903,MERCH_01,DEV_ANDROID_991,192.168.1.45,Mumbai,MOBILE_BANKING,52300.00\n" +
      "TX_SMP_1004,ACC_1001,ACC_1035,48000.00,INR,2026-09-14T10:05:00Z,TRANSFER,BEN_904,MERCH_02,DEV_IOS_332,192.168.1.78,Pune,ONLINE_NETBANKING,48500.00\n"
    );
  }

  if (cleanUrl.includes("/upload")) {
    return MOCK_UPLOAD_RESULT;
  }

  return null;
}

let refreshPromise: Promise<string | null> | null = null;
let redirectingToLogin = false;

async function refreshAccessToken(): Promise<string | null> {
  if (typeof window === "undefined") return null;
  const refreshToken = localStorage.getItem("aegis_refresh_token");
  if (!refreshToken) return null;

  if (!refreshPromise) {
    refreshPromise = axios
      .post(`${BASE_URL}/api/v1/auth/refresh`, { refresh_token: refreshToken })
      .then((res) => {
        const nextAccess = res.data?.access_token as string | undefined;
        const nextRefresh = res.data?.refresh_token as string | undefined;
        if (nextAccess) {
          localStorage.setItem("aegis_token", nextAccess);
        }
        if (nextRefresh) {
          localStorage.setItem("aegis_refresh_token", nextRefresh);
        }
        return nextAccess || null;
      })
      .catch((): string | null => null)
      .finally(() => {
        refreshPromise = null;
      });
  }
  return refreshPromise;
}

function clearSessionAndRedirect(): void {
  if (typeof window === "undefined") return;
  clearAuthSession();
  if (!redirectingToLogin && window.location.pathname !== "/login") {
    redirectingToLogin = true;
    window.location.replace("/login?reason=session_expired");
  }
}

// Global response interceptor.
// Demo mode: serve synthetic telemetry (never presented as production data).
// Normal mode: refresh expired access tokens once (single-flight), redirect stale sessions to /login, or fail loudly.
api.interceptors.response.use(
  (response: AxiosResponse) => {
    redirectingToLogin = false;
    if (typeof window !== "undefined") {
      window.dispatchEvent(new CustomEvent("aegis:api-ok"));
    }
    return response;
  },
  async (error: any) => {
    if (axios.isCancel(error)) return Promise.reject(error);
    const originalConfig = error?.config;
    const url = originalConfig?.url || "";
    const status = error.response?.status;
    const isAuthRoute =
      url.includes("/auth/login") || url.includes("/auth/refresh");

    if (
      !DEMO_MODE &&
      status === 401 &&
      !isAuthRoute &&
      originalConfig &&
      !originalConfig._retry
    ) {
      originalConfig._retry = true;
      const newToken = await refreshAccessToken();
      if (newToken) {
        originalConfig.headers = originalConfig.headers || {};
        originalConfig.headers.Authorization = `Bearer ${newToken}`;
        if (url === "/auth/logout") {
          originalConfig.data = { refresh_token: localStorage.getItem("aegis_refresh_token") ?? undefined };
        }
        return api.request(originalConfig);
      }
      clearSessionAndRedirect();
      return Promise.reject(error);
    }

    const isNetworkError =
      !error.response ||
      error.message === "Network Error" ||
      error.code === "ERR_NETWORK" ||
      error.code === "ECONNABORTED" ||
      error.code === "ECONNREFUSED" ||
      status >= 500;

    if (DEMO_MODE && (isNetworkError || status === 404)) {
      const method = (originalConfig?.method || "get").toLowerCase();
      const mockData = getMockResponse(url, method);

      if (mockData !== null && mockData !== undefined) {
        console.warn(
          `[AEGIS Engine] DEMO MODE: backend unavailable at ${url}. Serving synthetic telemetry.`
        );
        return Promise.resolve({
          data: mockData,
          status: 200,
          statusText: "OK (Synthetic Demo Mode)",
          headers: {},
          config: originalConfig,
        });
      }
    }

    const message = status
      ? `AEGIS API returned ${status} for ${url || "this request"}. Check the backend logs and retry.`
      : error.code === "ECONNABORTED"
      ? `AEGIS API request timed out for ${url || "this request"}. Retry or inspect server logs.`
      : `Live AEGIS API is unreachable at ${url || BASE_URL}. Start the backend or set NEXT_PUBLIC_DEMO_MODE=true for synthetic demo data.`;

    if (error && typeof error === "object") {
      error.message = message;
    }
    if (
      typeof window !== "undefined" &&
      isNetworkError &&
      !originalConfig?.suppressGlobalError
    ) {
      window.dispatchEvent(
        new CustomEvent("aegis:api-error", { detail: { url, message, status } })
      );
    }

    return Promise.reject(error);
  }
);

/**
 * Normalise a FastAPI/ML `detail` payload into a single human-readable string.
 *
 * `detail` is a string for `HTTPException(detail="...")`, an array of
 * `{loc, msg, type}` items for request-validation (422) failures, and an object
 * for the ML batch schema rejection. Rendering the raw value as a React child
 * throws "Objects are not valid as a React child", so callers always get a
 * string here.
 */
export function formatApiDetail(detail: unknown): string | null {
  if (detail === null || detail === undefined) return null;
  if (typeof detail === "string") return detail.trim() || null;
  if (typeof detail === "number" || typeof detail === "boolean") return String(detail);

  if (Array.isArray(detail)) {
    const parts = detail
      .map((item) => formatValidationItem(item))
      .filter((part): part is string => Boolean(part));
    return parts.length > 0 ? parts.join("; ") : null;
  }

  if (typeof detail === "object") {
    const obj = detail as {
      message?: unknown;
      missing_columns?: unknown;
      unknown_columns?: unknown;
      expected_schema?: unknown;
    };
    const summary = typeof obj.message === "string" ? obj.message.trim() : "";
    if (summary) {
      const extras: string[] = [];
      const missing = asStringList(obj.missing_columns);
      const unknown = asStringList(obj.unknown_columns);
      if (missing.length > 0) extras.push(`missing: ${missing.join(", ")}`);
      if (unknown.length > 0) extras.push(`unknown: ${unknown.join(", ")}`);
      const expected = asStringList(
        (obj.expected_schema as { required_columns?: unknown } | undefined)?.required_columns
      );
      if (expected.length > 0) extras.push(`expected: ${expected.join(", ")}`);
      return extras.length > 0 ? `${summary} (${extras.join("; ")})` : summary;
    }
    try {
      const json = JSON.stringify(detail);
      return json && json !== "{}" ? json : null;
    } catch {
      return null;
    }
  }

  return null;
}

function asStringList(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return value.filter((item): item is string => typeof item === "string" && item.length > 0);
}

function formatValidationItem(item: unknown): string | null {
  if (typeof item === "string") return item.trim() || null;
  if (item && typeof item === "object") {
    const { msg, loc } = item as { msg?: unknown; loc?: unknown };
    const path = Array.isArray(loc)
      ? loc
          .filter((part) => !["body", "query", "path"].includes(String(part)))
          .map((part) => String(part))
          .join(".")
      : "";
    if (typeof msg === "string" && msg.trim()) {
      return path ? `${path}: ${msg.trim()}` : msg.trim();
    }
    return formatApiDetail(item);
  }
  return item === null || item === undefined ? null : String(item);
}

export function getErrorMessage(err: unknown): string {
  if (axios.isAxiosError(err)) {
    const detail = formatApiDetail(err.response?.data?.detail);
    if (detail) return detail;
    return err.message || "An unexpected error occurred";
  }
  if (err instanceof Error && err.message) return err.message;
  return String(err);
}

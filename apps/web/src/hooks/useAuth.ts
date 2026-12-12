"use client";

import { useCallback, useEffect, useState } from "react";
import type { AuthUser } from "@/types/api";
import { normalizeRole, type UserRole } from "@/lib/nav";

export const AUTH_TOKEN_KEY = "aegis_token";
export const AUTH_REFRESH_KEY = "aegis_refresh_token";
export const AUTH_USER_KEY = "aegis_user";
/** Non-HttpOnly UX marker used by `proxy.ts` to avoid a blank client flash. */
export const AUTH_MARKER_COOKIE = "aegis_session";

export interface StoredAuth {
  user: AuthUser | null;
  role: UserRole | null;
  orgId: string | null;
  hasToken: boolean;
}

const EMPTY_AUTH: StoredAuth = {
  user: null,
  role: null,
  orgId: null,
  hasToken: false,
};

/** Read the cached identity without React. Safe on the server (returns empty). */
export function getStoredAuth(): StoredAuth {
  if (typeof window === "undefined") return EMPTY_AUTH;
  const hasToken = Boolean(window.localStorage.getItem(AUTH_TOKEN_KEY));
  const raw = window.localStorage.getItem(AUTH_USER_KEY);
  if (!raw) return { ...EMPTY_AUTH, hasToken };
  try {
    const parsed = JSON.parse(raw) as Partial<AuthUser>;
    return {
      user: parsed.email || parsed.full_name ? (parsed as AuthUser) : null,
      role: normalizeRole(parsed.role ?? null),
      orgId: parsed.org_id ?? null,
      hasToken,
    };
  } catch {
    return { ...EMPTY_AUTH, hasToken };
  }
}

function writeMarkerCookie(present: boolean) {
  if (typeof document === "undefined") return;
  if (present) {
    const maxAge = 60 * 60 * 12;
    document.cookie = `${AUTH_MARKER_COOKIE}=1; path=/; max-age=${maxAge}; samesite=lax`;
  } else {
    document.cookie = `${AUTH_MARKER_COOKIE}=; path=/; max-age=0; samesite=lax`;
  }
}

/** Persist a successful login (tokens + identity cache + UX marker). */
export function writeAuthSession(session: {
  access_token: string;
  refresh_token?: string;
  user?: AuthUser | null;
  org_id?: string | null;
}) {
  if (typeof window === "undefined") return;
  window.localStorage.setItem(AUTH_TOKEN_KEY, session.access_token);
  if (session.refresh_token) {
    window.localStorage.setItem(AUTH_REFRESH_KEY, session.refresh_token);
  } else {
    window.localStorage.removeItem(AUTH_REFRESH_KEY);
  }

  const profile: AuthUser | null = session.user
    ? { ...session.user, org_id: session.org_id ?? session.user.org_id ?? null }
    : null;

  if (profile) {
    window.localStorage.setItem(AUTH_USER_KEY, JSON.stringify(profile));
  } else {
    window.localStorage.removeItem(AUTH_USER_KEY);
  }
  writeMarkerCookie(true);
  window.dispatchEvent(new CustomEvent("aegis:auth-changed"));
}

/** Cache an identity refreshed from `GET /auth/me`. */
export function cacheAuthUser(user: AuthUser) {
  if (typeof window === "undefined") return;
  window.localStorage.setItem(AUTH_USER_KEY, JSON.stringify(user));
  writeMarkerCookie(true);
  window.dispatchEvent(new CustomEvent("aegis:auth-changed"));
}

export function clearAuthSession() {
  if (typeof window === "undefined") return;
  window.localStorage.removeItem(AUTH_TOKEN_KEY);
  window.localStorage.removeItem(AUTH_REFRESH_KEY);
  window.localStorage.removeItem(AUTH_USER_KEY);
  writeMarkerCookie(false);
  window.dispatchEvent(new CustomEvent("aegis:auth-changed"));
}

/** React hook around the cached identity. */
export function useAuth() {
  const [auth, setAuth] = useState<StoredAuth>(EMPTY_AUTH);
  const [ready, setReady] = useState(false);

  const refresh = useCallback(() => {
    setAuth(getStoredAuth());
    setReady(true);
  }, []);

  useEffect(() => {
    refresh();
    const onChange = () => refresh();
    window.addEventListener("aegis:auth-changed", onChange);
    window.addEventListener("storage", onChange);
    return () => {
      window.removeEventListener("aegis:auth-changed", onChange);
      window.removeEventListener("storage", onChange);
    };
  }, [refresh]);

  return { ...auth, ready, refresh };
}

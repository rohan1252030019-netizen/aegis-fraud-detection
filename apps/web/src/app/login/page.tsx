"use client";

import React, { useEffect, useState } from "react";
import { AlertTriangle, Eye, EyeOff, LockKeyhole, ShieldCheck, Workflow } from "lucide-react";
import { AegisLogo } from "@/components/ui/AegisLogo";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import { ThemeSwitcher } from "@/components/layout/ThemeSwitcher";
import { writeAuthSession } from "@/hooks/useAuth";
import { BASE_URL } from "@/lib/api";

export default function LoginPage() {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [error, setError] = useState("");
  const [sessionNotice, setSessionNotice] = useState("");
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (typeof window === "undefined") return;
    const params = new URLSearchParams(window.location.search);
    if (params.get("reason") === "session_expired") {
      setSessionNotice(
        "Your session expired or the authentication token is invalid. Please sign in again."
      );
    }
  }, []);

  async function handleSubmit(event: React.FormEvent) {
    event.preventDefault();
    setError("");
    setLoading(true);
    try {
      const body = new URLSearchParams({ username: email, password });
      const res = await fetch(`${BASE_URL}/api/v1/auth/login`, {
        method: "POST",
        headers: { "Content-Type": "application/x-www-form-urlencoded" },
        body,
      });
      if (!res.ok) {
        throw new Error(
          res.status === 401
            ? "Invalid email or password."
            : `Sign-in failed (HTTP ${res.status}).`
        );
      }
      const data = await res.json();
      writeAuthSession({
        access_token: data.access_token,
        refresh_token: data.refresh_token,
        user: data.user ?? null,
        org_id: data.org_id ?? null,
      });
      window.location.replace("/dashboard");
    } catch (err: unknown) {
      const message = err instanceof Error ? err.message : "Sign-in failed.";
      setError(
        message === "Failed to fetch"
          ? `AEGIS API is unreachable at ${BASE_URL}. Start the backend and retry.`
          : message
      );
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="relative grid min-h-screen bg-background lg:grid-cols-[minmax(0,1fr)_minmax(0,1.05fr)]">
      <div className="absolute right-4 top-4 z-10 sm:right-6 sm:top-6">
        <ThemeSwitcher />
      </div>

      {/* Context panel */}
      <aside className="relative hidden flex-col justify-between overflow-hidden border-r border-sidebar-border bg-sidebar px-12 py-10 lg:flex">
        <div
          className="pointer-events-none absolute inset-x-0 bottom-0 h-72 bg-[radial-gradient(ellipse_at_bottom_left,hsl(var(--primary)/0.10),transparent_65%)]"
          aria-hidden="true"
        />
        <AegisLogo variant="lockup" className="relative self-start" imgClassName="h-9" />

        <div className="relative max-w-md">
          <p className="text-xs font-semibold uppercase tracking-[0.14em] text-primary">
            Financial Crime Intelligence
          </p>
          <h2 className="mt-3 text-[32px] font-semibold leading-[1.15] tracking-[-0.03em] text-foreground">
            Clear investigations.
            <br />
            Confident decisions.
          </h2>
          <p className="mt-4 text-[15px] leading-7 text-muted-foreground">
            AEGIS brings transactions, alerts, cases, risk indicators and model context into one calm,
            auditable workspace for fraud and AML teams.
          </p>

          <dl className="mt-9 space-y-4">
            {[
              {
                icon: ShieldCheck,
                term: "Evidence-first risk index",
                detail: "Scores help prioritize investigations and are never shown as calibrated fraud probabilities.",
              },
              {
                icon: Workflow,
                term: "Human review when evidence is incomplete",
                detail: "AEGIS abstains rather than guessing; analysts review and record the decision.",
              },
              {
                icon: LockKeyhole,
                term: "Auditable by design",
                detail: "Actions are recorded in a tamper-evident audit trail; access is scoped to your organization.",
              },
            ].map(({ icon: Icon, term, detail }) => (
              <div key={term} className="flex items-start gap-3.5">
                <span className="mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-border bg-card text-primary shadow-xs">
                  <Icon className="h-4 w-4" aria-hidden="true" />
                </span>
                <div>
                  <dt className="text-sm font-medium text-foreground">{term}</dt>
                  <dd className="mt-0.5 text-[13px] leading-5 text-muted-foreground">{detail}</dd>
                </div>
              </div>
            ))}
          </dl>
        </div>

        <p className="relative text-xs text-muted-foreground">
          Access is provisioned by your administrator. Self-registration is disabled.
        </p>
      </aside>

      {/* Form panel */}
      <main className="flex items-center justify-center px-5 py-14 sm:px-10">
        <div className="w-full max-w-[400px]">
          <AegisLogo variant="lockup" className="mb-10 lg:hidden" imgClassName="h-8" />

          <h1 className="text-[28px] font-semibold leading-9 tracking-[-0.025em] text-foreground">
            Sign in to AEGIS
          </h1>
          <p className="mt-1.5 text-sm leading-6 text-muted-foreground">
            Use your organization credentials to continue.
          </p>

          {sessionNotice && !error && (
            <div
              role="status"
              className="mt-6 flex items-start gap-2.5 rounded-xl border border-warning/25 bg-warning/10 px-3.5 py-3 text-[13px] leading-5 text-foreground"
            >
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-warning" aria-hidden="true" />
              <span>{sessionNotice}</span>
            </div>
          )}

          {error && (
            <div
              role="alert"
              className="mt-6 flex items-start gap-2.5 rounded-xl border border-danger/25 bg-danger/10 px-3.5 py-3 text-[13px] leading-5 text-foreground"
            >
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-danger" aria-hidden="true" />
              <span>{error}</span>
            </div>
          )}

          <form onSubmit={handleSubmit} className="mt-7 space-y-5" noValidate>
            <div className="space-y-1.5">
              <label htmlFor="email" className="block text-[13px] font-medium text-foreground">
                Email
              </label>
              <Input
                id="email"
                type="email"
                required
                autoComplete="username"
                placeholder="analyst@bank.example"
                value={email}
                onChange={(event) => setEmail(event.target.value)}
                aria-invalid={Boolean(error)}
              />
            </div>

            <div className="space-y-1.5">
              <div className="flex items-center justify-between gap-2">
                <label htmlFor="password" className="block text-[13px] font-medium text-foreground">
                  Password
                </label>
              </div>
              <div className="relative">
                <Input
                  id="password"
                  type={showPassword ? "text" : "password"}
                  required
                  autoComplete="current-password"
                  placeholder="Enter your password"
                  value={password}
                  onChange={(event) => setPassword(event.target.value)}
                  aria-invalid={Boolean(error)}
                  className="pr-11"
                />
                <button
                  type="button"
                  onClick={() => setShowPassword((value) => !value)}
                  aria-label={showPassword ? "Hide characters" : "Show characters"}
                  title={showPassword ? "Hide characters" : "Show characters"}
                  className="absolute right-2 top-1/2 inline-flex h-8 w-8 -translate-y-1/2 items-center justify-center rounded-lg text-muted-foreground hover:bg-hover hover:text-foreground"
                >
                  {showPassword ? (
                    <EyeOff className="h-4 w-4" aria-hidden="true" />
                  ) : (
                    <Eye className="h-4 w-4" aria-hidden="true" />
                  )}
                </button>
              </div>
            </div>

            <Button type="submit" loading={loading} className="w-full" size="lg">
              {loading ? "Signing in..." : "Sign in"}
            </Button>
          </form>

          <p className="mt-8 text-center text-xs leading-5 text-muted-foreground lg:text-left">
            Protected workspace. If you cannot sign in, contact your AEGIS administrator.
          </p>
        </div>
      </main>
    </div>
  );
}

"use client";

import React, { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { AlertTriangle } from "lucide-react";
import { AegisLogo } from "@/components/ui/AegisLogo";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import { ThemeToggle } from "@/components/layout/ThemeToggle";
import { writeAuthSession } from "@/hooks/useAuth";

const BASE_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export default function LoginPage() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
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
      // Identity is resolved server-side by the dashboard shell via /auth/me;
      // store the tokens and the UX marker now so the proxy gate lets us in.
      writeAuthSession({
        access_token: data.access_token,
        refresh_token: data.refresh_token,
      });
      router.replace("/dashboard");
    } catch (err: any) {
      setError(
        err?.message === "Failed to fetch"
          ? `AEGIS API is unreachable at ${BASE_URL}. Start the backend and retry.`
          : err?.message || "Sign-in failed."
      );
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="grid min-h-screen bg-background lg:grid-cols-[minmax(0,1fr)_minmax(0,1.1fr)]">
      {/* Context panel: what the console is, stated plainly. */}
      <aside className="hidden flex-col justify-between border-r border-sidebar-border bg-sidebar px-12 py-10 lg:flex">
        <AegisLogo variant="lockup" className="self-start" imgClassName="h-8" />

        <div className="max-w-md">
          <h2 className="text-2xl font-semibold leading-8 tracking-[-0.02em] text-foreground">
            Money-mule investigation console
          </h2>
          <p className="mt-3 text-sm leading-6 text-muted-foreground">
            Temporal rules, behavioural anomaly detection, a calibrated champion model and graph
            correlation are fused into one explained, auditable decision per account.
          </p>

          <dl className="mt-8 divide-y divide-border border-y border-border text-sm">
            {[
              ["Runs on premise", "Transactions and the narrative model never leave the bank network."],
              ["Abstains when unsure", "Missing or shifted evidence routes to ABSTAIN_HUMAN_REVIEW."],
              ["Signed audit trail", "Every action is hash-chained with Ed25519-signed checkpoints."],
            ].map(([term, detail]) => (
              <div key={term} className="grid grid-cols-[9.5rem_1fr] gap-4 py-3">
                <dt className="font-medium text-foreground">{term}</dt>
                <dd className="text-muted-foreground">{detail}</dd>
              </div>
            ))}
          </dl>
        </div>

        <p className="text-xs text-muted-foreground">
          Risk scores are an unvalidated risk index, not calibrated fraud probabilities.
        </p>
      </aside>

      <main className="relative flex items-center justify-center px-4 py-12 sm:px-8">
        <ThemeToggle className="absolute right-4 top-4" />

        <div className="w-full max-w-sm">
          <AegisLogo variant="lockup" className="mb-8 lg:hidden" imgClassName="h-7" />

          <h1 className="text-xl font-semibold leading-7 tracking-[-0.015em] text-foreground">
            Sign in to AEGIS
          </h1>
          <p className="mt-1 text-[13px] leading-5 text-muted-foreground">
            Access is provisioned by your administrator. Self-registration is disabled.
          </p>

          {sessionNotice && !error && (
            <div className="mt-6 flex items-start gap-2 rounded-md border border-warning/25 bg-warning/[0.06] px-3 py-2.5 text-xs leading-5 text-foreground">
              <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-warning" aria-hidden="true" />
              <span>{sessionNotice}</span>
            </div>
          )}

          {error && (
            <div
              role="alert"
              className="mt-6 flex items-start gap-2 rounded-md border border-danger/25 bg-danger/[0.06] px-3 py-2.5 text-xs leading-5 text-foreground"
            >
              <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-danger" aria-hidden="true" />
              <span>{error}</span>
            </div>
          )}

          <form onSubmit={handleSubmit} className="mt-6 space-y-4">
            <div className="space-y-1.5">
              <label className="block text-[13px] font-medium text-foreground" htmlFor="email">
                Work email
              </label>
              <Input
                id="email"
                type="email"
                required
                autoComplete="username"
                placeholder="analyst@bank.example"
                value={email}
                onChange={(event) => setEmail(event.target.value)}
                aria-invalid={Boolean(error) || undefined}
              />
            </div>
            <div className="space-y-1.5">
              <label className="block text-[13px] font-medium text-foreground" htmlFor="password">
                Password
              </label>
              <Input
                id="password"
                type="password"
                required
                autoComplete="current-password"
                value={password}
                onChange={(event) => setPassword(event.target.value)}
                aria-invalid={Boolean(error) || undefined}
              />
            </div>
            <Button type="submit" loading={loading} className="w-full">
              {loading ? "Signing in…" : "Sign in"}
            </Button>
          </form>

          <p className="mt-8 border-t border-border pt-4 text-xs leading-5 text-muted-foreground">
            Accounts are created locally with{" "}
            <code className="rounded bg-muted px-1 py-0.5 font-mono text-foreground">
              python scripts/create_user.py
            </code>
            .
          </p>
        </div>
      </main>
    </div>
  );
}

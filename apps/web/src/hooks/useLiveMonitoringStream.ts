"use client";

import { useEffect, useRef, useState } from "react";
import { AUTH_TOKEN_KEY } from "@/hooks/useAuth";
import { consumeLiveMonitoringStream } from "@/lib/liveStream";
import type { LiveMonitoringSnapshot } from "@/types/api";

export type LiveStreamState =
  | "idle"
  | "connecting"
  | "streaming"
  | "reconnecting";

/**
 * Maintains the bounded SSE stream while enabled. Snapshot polling remains
 * active as a fallback, so stream failures are surfaced explicitly and never
 * replaced with synthetic telemetry.
 */
export function useLiveMonitoringStream(
  enabled: boolean,
  onSnapshot: (snapshot: LiveMonitoringSnapshot) => void
) {
  const [state, setState] = useState<LiveStreamState>("idle");
  const [error, setError] = useState<string | null>(null);
  const callbackRef = useRef(onSnapshot);

  useEffect(() => {
    callbackRef.current = onSnapshot;
  }, [onSnapshot]);

  useEffect(() => {
    if (!enabled) {
      return;
    }

    let disposed = false;
    let controller: AbortController | null = null;
    let timer: ReturnType<typeof setTimeout> | null = null;

    const scheduleReconnect = () => {
      if (disposed) return;
      timer = setTimeout(() => {
        void connect();
      }, 3000);
    };

    const connect = async () => {
      if (disposed) return;
      controller = new AbortController();
      let explicitEnd = false;
      setState((previous) =>
        previous === "streaming" ? "reconnecting" : "connecting"
      );
      try {
        const token =
          typeof window !== "undefined"
            ? window.localStorage.getItem(AUTH_TOKEN_KEY)
            : null;
        await consumeLiveMonitoringStream({
          token,
          signal: controller.signal,
          onSnapshot: (snapshot) => {
            if (disposed) return;
            setState("streaming");
            setError(null);
            callbackRef.current(snapshot);
          },
          onEnd: () => {
            if (disposed) return;
            explicitEnd = true;
            setState("reconnecting");
            scheduleReconnect();
          },
        });
        // Stream ended without an explicit end event (e.g. proxy closed).
        if (!disposed && !explicitEnd) {
          setState("reconnecting");
          scheduleReconnect();
        }
      } catch (err) {
        if (disposed || (err instanceof DOMException && err.name === "AbortError")) {
          return;
        }
        setError(
          err instanceof Error && err.message
            ? err.message
            : "Live stream disconnected."
        );
        setState("reconnecting");
        scheduleReconnect();
      }
    };

    void connect();

    return () => {
      disposed = true;
      if (timer) clearTimeout(timer);
      controller?.abort();
    };
  }, [enabled]);

  return {
    state: enabled ? state : "idle",
    error: enabled ? error : null,
  };
}

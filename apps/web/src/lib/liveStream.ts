import { BASE_URL, formatApiDetail } from "@/lib/api";
import type { LiveMonitoringSnapshot } from "@/types/api";

export interface SseEvent {
  event: string;
  data: string;
}

/**
 * Parse complete Server-Sent Events blocks out of a rolling text buffer.
 * Returns the events plus the incomplete trailing fragment to prepend to the
 * next chunk. SSE comments (lines starting with ":") are ignored.
 */
export function parseSseBuffer(buffer: string): {
  events: SseEvent[];
  rest: string;
} {
  const normalized = buffer.replace(/\r\n/g, "\n");
  const blocks = normalized.split("\n\n");
  const rest = blocks.pop() ?? "";
  const events: SseEvent[] = [];
  for (const block of blocks) {
    if (!block.trim()) continue;
    let eventName = "message";
    const dataLines: string[] = [];
    for (const line of block.split("\n")) {
      if (!line || line.startsWith(":")) continue;
      if (line.startsWith("event:")) {
        eventName = line.slice("event:".length).trim() || "message";
      } else if (line.startsWith("data:")) {
        dataLines.push(line.slice("data:".length).trimStart());
      }
    }
    if (dataLines.length > 0) {
      events.push({ event: eventName, data: dataLines.join("\n") });
    }
  }
  return { events, rest };
}

export interface LiveStreamOptions {
  token: string | null;
  signal?: AbortSignal;
  onSnapshot: (snapshot: LiveMonitoringSnapshot) => void;
  onEnd?: () => void;
}

/**
 * Consume the bounded live monitoring SSE stream using fetch so the bearer
 * token stays in the Authorization header (never a query string).
 */
export async function consumeLiveMonitoringStream(
  options: LiveStreamOptions
): Promise<void> {
  const headers: Record<string, string> = {
    Accept: "text/event-stream",
  };
  if (options.token) {
    headers.Authorization = `Bearer ${options.token}`;
  }

  const response = await fetch(`${BASE_URL}/api/v1/live/stream`, {
    method: "GET",
    headers,
    signal: options.signal,
    cache: "no-store",
  });

  if (!response.ok) {
    let detail: unknown = null;
    try {
      const body = (await response.json()) as { detail?: unknown };
      detail = body?.detail ?? null;
    } catch {
      detail = null;
    }
    const message =
      formatApiDetail(detail) ||
      `Live stream unavailable (HTTP ${response.status}). Snapshot polling remains active.`;
    throw new Error(message);
  }
  if (!response.body) {
    throw new Error("Live stream response body is unavailable in this browser.");
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  const handleEvent = (event: SseEvent): boolean => {
    if (event.event === "snapshot") {
      try {
        const parsed = JSON.parse(event.data) as LiveMonitoringSnapshot;
        if (parsed && typeof parsed === "object" && typeof parsed.status === "string") {
          options.onSnapshot(parsed);
        }
      } catch {
        // Ignore a malformed frame; the next bounded snapshot replaces it.
      }
      return true;
    }
    if (event.event === "error") {
      let errorType = "unknown";
      try {
        const parsed = JSON.parse(event.data) as { error?: string };
        if (typeof parsed?.error === "string" && parsed.error) {
          errorType = parsed.error;
        }
      } catch {
        // fall through with the safe default label
      }
      throw new Error(`Live stream reported an error (${errorType}).`);
    }
    if (event.event === "end") {
      options.onEnd?.();
      return false;
    }
    return true;
  };

  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const { events, rest } = parseSseBuffer(buffer);
      buffer = rest;
      for (const event of events) {
        if (!handleEvent(event)) {
          return;
        }
      }
    }
  } finally {
    try {
      reader.releaseLock();
    } catch {
      // reader already released
    }
  }
}

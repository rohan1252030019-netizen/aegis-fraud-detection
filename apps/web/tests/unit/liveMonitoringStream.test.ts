import { afterEach, describe, expect, it, vi } from "vitest";
import {
  consumeLiveMonitoringStream,
  parseSseBuffer,
} from "@/lib/liveStream";
import type { LiveMonitoringSnapshot } from "@/types/api";

function streamOf(chunks: string[]): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder();
  return new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) {
        controller.enqueue(encoder.encode(chunk));
      }
      controller.close();
    },
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("parseSseBuffer", () => {
  it("parses complete events and keeps the trailing partial fragment", () => {
    const parsed = parseSseBuffer(
      'event: snapshot\ndata: {"status":"OPERATIONAL"}\n\nevent: end\ndata: {"reason":"x"}\n\nevent: snap'
    );
    expect(parsed.events).toEqual([
      { event: "snapshot", data: '{"status":"OPERATIONAL"}' },
      { event: "end", data: '{"reason":"x"}' },
    ]);
    expect(parsed.rest).toBe("event: snap");
  });

  it("handles CRLF framing, multiline data and comment lines", () => {
    const parsed = parseSseBuffer(
      ": keep-alive\r\nevent: snapshot\r\ndata: {\"a\":\r\ndata: 1}\r\n\r\n"
    );
    expect(parsed.events).toHaveLength(1);
    expect(parsed.events[0].event).toBe("snapshot");
    expect(parsed.events[0].data).toBe('{"a":\n1}');
    expect(parsed.rest).toBe("");
  });
});

describe("consumeLiveMonitoringStream", () => {
  it("sends the bearer token in a header and dispatches snapshot frames", async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true,
      status: 200,
      body: streamOf([
        'event: snapshot\ndata: {"status":"OPERATIONAL","enabled":true,"generated_at":"2026-12-18T00:00:00Z"}\n\n',
        'event: snapshot\ndata: {"status":"OPERATIONAL","enabled":true,"generated_at":"2026-12-18T00:00:01Z"}\n\n',
        'event: end\ndata: {"reason":"stream_duration_elapsed"}\n\n',
      ]),
    }));
    vi.stubGlobal("fetch", fetchMock);
    const snapshots: LiveMonitoringSnapshot[] = [];
    const onEnd = vi.fn();

    await consumeLiveMonitoringStream({
      token: "jwt-token",
      onSnapshot: (snapshot) => snapshots.push(snapshot),
      onEnd,
    });

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as unknown as [
      string,
      RequestInit,
    ];
    expect(url).toMatch(/\/api\/v1\/live\/stream$/);
    expect((init.headers as Record<string, string>).Authorization).toBe(
      "Bearer jwt-token"
    );
    expect((init.headers as Record<string, string>).Accept).toBe(
      "text/event-stream"
    );
    expect(url).not.toContain("token");
    expect(snapshots.map((item) => item.generated_at)).toEqual([
      "2026-12-18T00:00:00Z",
      "2026-12-18T00:00:01Z",
    ]);
    expect(onEnd).toHaveBeenCalledTimes(1);
  });

  it("rejects with formatted API detail when streaming is disabled", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => ({
        ok: false,
        status: 503,
        json: async () => ({
          detail: "Live monitoring is disabled (LIVE_MONITORING_ENABLED=false).",
        }),
      }))
    );

    await expect(
      consumeLiveMonitoringStream({
        token: "jwt-token",
        onSnapshot: () => undefined,
      })
    ).rejects.toThrow(
      "Live monitoring is disabled (LIVE_MONITORING_ENABLED=false)."
    );
  });

  it("surfaces a sanitized error event and stops the stream", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => ({
        ok: true,
        status: 200,
        body: streamOf([
          'event: error\ndata: {"error":"RuntimeError","generated_at":"2026-12-18T00:00:00Z"}\n\n',
        ]),
      }))
    );

    await expect(
      consumeLiveMonitoringStream({
        token: null,
        onSnapshot: () => undefined,
      })
    ).rejects.toThrow("Live stream reported an error (RuntimeError).");
  });
});

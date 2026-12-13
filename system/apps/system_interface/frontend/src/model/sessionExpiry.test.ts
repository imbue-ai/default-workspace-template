// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  PROBE_BASE_GAP_MS,
  PROBE_DEADLINE_MS,
  PROBE_MAX_GAP_MS,
  SOCKET_FAILURES_BEFORE_PROBE,
  isGatewayVisitPage,
  isSessionExpired,
  noteShellResponse,
  noteShellSocketClosed,
  noteShellSocketOpened,
  probeGatewaySession,
  resetSessionWatchForTesting,
} from "./sessionExpiry";
import type { GatewaySessionState } from "./sessionExpiry";
import { settle } from "../testing/fakeShell";
import { watchSession } from "../testing/sessionWatch";

const SHARE_LOCATION = { protocol: "https:", hostname: "calm-otter.example.com" };

function failSocket(times: number): void {
  for (let attempt = 0; attempt < times; attempt += 1) noteShellSocketClosed();
}

beforeEach(() => {
  resetSessionWatchForTesting();
  vi.spyOn(console, "warn").mockImplementation(() => undefined);
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("isGatewayVisitPage", () => {
  it("is a page of the browser's own on the share's domain", () => {
    expect(isGatewayVisitPage(SHARE_LOCATION, false, false)).toBe(true);
  });

  it("is never a page framed by the Imbue Studio chrome, nor a pulled-out window's", () => {
    expect(isGatewayVisitPage(SHARE_LOCATION, true, false)).toBe(false);
    expect(isGatewayVisitPage(SHARE_LOCATION, false, true)).toBe(false);
  });

  it.each([
    { protocol: "http:", hostname: "agent-0123abcd.localhost" },
    { protocol: "https:", hostname: "agent-0123abcd.localhost" },
    { protocol: "https:", hostname: "localhost" },
    { protocol: "https:", hostname: "127.0.0.1" },
    { protocol: "https:", hostname: "[::1]" },
    { protocol: "http:", hostname: "calm-otter.example.com" },
  ])("is never a page of the local forward ($protocol//$hostname)", (location) => {
    expect(isGatewayVisitPage(location, false, false)).toBe(false);
  });
});

describe("probeGatewaySession", () => {
  function stubHealth(answer: (path: string, init: RequestInit) => Promise<Response>): ReturnType<typeof vi.fn> {
    const fetchStub = vi.fn(answer);
    vi.stubGlobal("fetch", fetchStub);
    return fetchStub;
  }

  it("asks the gateway's health route at the page's own origin, never from the cache", async () => {
    const fetchStub = stubHealth(async () => new Response(null, { status: 204 }));
    await probeGatewaySession();
    expect(fetchStub).toHaveBeenCalledWith("/_health", {
      cache: "no-store",
      credentials: "same-origin",
      signal: expect.any(AbortSignal),
    });
  });

  it("gives up on a request the gateway has not answered by the deadline", async () => {
    const deadline = new AbortController();
    const timeout = vi.spyOn(AbortSignal, "timeout").mockReturnValue(deadline.signal);
    stubHealth(
      (_path, init) =>
        new Promise<Response>((_resolve, reject) => {
          init.signal?.addEventListener("abort", () => reject(init.signal?.reason as Error));
        }),
    );
    const answered = probeGatewaySession();
    expect(timeout).toHaveBeenCalledWith(PROBE_DEADLINE_MS);
    deadline.abort();
    expect(await answered).toBe("unknown");
  });

  it("reads the gateway's bare 204 as no session", async () => {
    stubHealth(async () => new Response(null, { status: 204 }));
    expect(await probeGatewaySession()).toBe("signed-out");
  });

  it("reads the gateway's detail as a session", async () => {
    stubHealth(async () => Response.json({ gateway: "ok", backend: "ok", owner: false, user_id: "user-1" }));
    expect(await probeGatewaySession()).toBe("signed-in");
  });

  it("says nothing of the session for a request that got no answer, and logs why", async () => {
    const failure = new TypeError("Failed to fetch");
    stubHealth(async () => Promise.reject(failure));
    expect(await probeGatewaySession()).toBe("unknown");
    expect(console.warn).toHaveBeenCalledWith("[si-session] could not ask the gateway", failure);
  });

  it.each([
    ["a tunnel with no workspace behind it", async (): Promise<Response> => new Response("", { status: 502 })],
    ["a workspace that is starting", async (): Promise<Response> => new Response("", { status: 503 })],
    ["a refusal", async (): Promise<Response> => new Response("authentication required", { status: 401 })],
    ["some other JSON", async (): Promise<Response> => Response.json({ status: "ok" })],
  ])("says nothing of the session for %s", async (_name, answer) => {
    stubHealth(answer);
    expect(await probeGatewaySession()).toBe("unknown");
  });

  it("says nothing of the session for the shell's own page, which the local forward answers this path with, and logs why", async () => {
    stubHealth(async () => new Response("<!doctype html>", { status: 200 }));
    expect(await probeGatewaySession()).toBe("unknown");
    expect(console.warn).toHaveBeenCalledWith("[si-session] the gateway's answer was not JSON", expect.any(Error));
  });
});

describe("the session watch", () => {
  it("says the session expired once the socket keeps failing and the gateway knows no session", async () => {
    const watch = watchSession("signed-out");
    failSocket(SOCKET_FAILURES_BEFORE_PROBE - 1);
    await settle();
    // One failure is an ordinary drop: nothing is asked.
    expect(watch.probe).not.toHaveBeenCalled();
    failSocket(1);
    await settle();
    expect(watch.probe).toHaveBeenCalledTimes(1);
    expect(isSessionExpired()).toBe(true);
    expect(watch.onChange).toHaveBeenCalledTimes(1);
  });

  it("says so on a 401 from one of the shell's own requests, the socket still open", async () => {
    const watch = watchSession("signed-out");
    noteShellSocketOpened();
    noteShellResponse(401);
    await settle();
    expect(watch.probe).toHaveBeenCalledTimes(1);
    expect(isSessionExpired()).toBe(true);
  });

  it.each(["signed-in", "unknown"] as const)("says nothing when the gateway answers %s", async (state) => {
    const watch = watchSession(state);
    failSocket(SOCKET_FAILURES_BEFORE_PROBE);
    noteShellResponse(401);
    await settle();
    expect(watch.probe).toHaveBeenCalledTimes(1);
    expect(isSessionExpired()).toBe(false);
    expect(watch.onChange).not.toHaveBeenCalled();
  });

  it("says nothing when the probe itself fails, and logs why", async () => {
    const watch = watchSession("unknown");
    const failure = new Error("no probe");
    watch.probe.mockRejectedValue(failure);
    failSocket(SOCKET_FAILURES_BEFORE_PROBE);
    await settle();
    expect(isSessionExpired()).toBe(false);
    expect(console.warn).toHaveBeenCalledWith("[si-session] the probe failed", failure);
    // And the next ask is not held up by the failed one.
    watch.advance(PROBE_BASE_GAP_MS);
    watch.probe.mockResolvedValue("signed-out");
    failSocket(1);
    await settle();
    expect(isSessionExpired()).toBe(true);
  });

  it("never says so on a page that is not watched", async () => {
    failSocket(SOCKET_FAILURES_BEFORE_PROBE * 3);
    noteShellResponse(401);
    await settle();
    expect(isSessionExpired()).toBe(false);
  });

  it("does not count another status as a refusal", async () => {
    const watch = watchSession("signed-out");
    for (const status of [403, 404, 500, 502, 503]) noteShellResponse(status);
    await settle();
    expect(watch.probe).not.toHaveBeenCalled();
  });

  it("asks no sooner than a gap that doubles up to its cap while the trouble goes on", async () => {
    const watch = watchSession("unknown");
    failSocket(SOCKET_FAILURES_BEFORE_PROBE);
    await settle();
    expect(watch.probe).toHaveBeenCalledTimes(1);
    // A burst of trouble inside the gap asks nothing.
    failSocket(5);
    noteShellResponse(401);
    watch.advance(PROBE_BASE_GAP_MS - 1);
    failSocket(1);
    await settle();
    expect(watch.probe).toHaveBeenCalledTimes(1);
    watch.advance(1);
    failSocket(1);
    await settle();
    expect(watch.probe).toHaveBeenCalledTimes(2);
    // The gap after the second ask is twice the first.
    watch.advance(PROBE_BASE_GAP_MS * 2 - 1);
    failSocket(1);
    await settle();
    expect(watch.probe).toHaveBeenCalledTimes(2);
    watch.advance(1);
    failSocket(1);
    await settle();
    expect(watch.probe).toHaveBeenCalledTimes(3);
    // However long the trouble lasts, the gap stops growing at the cap.
    for (let ask = 0; ask < 10; ask += 1) {
      watch.advance(PROBE_MAX_GAP_MS);
      failSocket(1);
      await settle();
    }
    expect(watch.probe).toHaveBeenCalledTimes(13);
    watch.advance(PROBE_MAX_GAP_MS - 1);
    failSocket(1);
    await settle();
    expect(watch.probe).toHaveBeenCalledTimes(13);
  });

  it("asks one probe at a time", async () => {
    const watch = watchSession("unknown");
    let answer: (state: GatewaySessionState) => void = () => undefined;
    watch.probe.mockReturnValue(
      new Promise<GatewaySessionState>((resolve) => {
        answer = resolve;
      }),
    );
    failSocket(SOCKET_FAILURES_BEFORE_PROBE);
    watch.advance(PROBE_MAX_GAP_MS);
    noteShellResponse(401);
    expect(watch.probe).toHaveBeenCalledTimes(1);
    answer("signed-out");
    await settle();
    expect(isSessionExpired()).toBe(true);
  });

  it("asks nothing more once it has said the session expired", async () => {
    const watch = watchSession("signed-out");
    noteShellResponse(401);
    await settle();
    watch.advance(PROBE_MAX_GAP_MS);
    failSocket(SOCKET_FAILURES_BEFORE_PROBE);
    noteShellResponse(401);
    await settle();
    expect(watch.probe).toHaveBeenCalledTimes(1);
    expect(watch.onChange).toHaveBeenCalledTimes(1);
  });

  it("takes it back when the socket opens again", async () => {
    const watch = watchSession("signed-out");
    failSocket(SOCKET_FAILURES_BEFORE_PROBE);
    await settle();
    expect(isSessionExpired()).toBe(true);
    noteShellSocketOpened();
    expect(isSessionExpired()).toBe(false);
    expect(watch.onChange).toHaveBeenCalledTimes(2);
  });

  it("takes it back when one of the shell's own requests is answered again", async () => {
    const watch = watchSession("signed-out");
    noteShellResponse(401);
    await settle();
    expect(isSessionExpired()).toBe(true);
    noteShellResponse(204);
    expect(isSessionExpired()).toBe(false);
    expect(watch.onChange).toHaveBeenCalledTimes(2);
  });

  it("starts over after the session worked: failures are counted afresh and the next ask is not held back", async () => {
    const watch = watchSession("unknown");
    failSocket(SOCKET_FAILURES_BEFORE_PROBE);
    await settle();
    expect(watch.probe).toHaveBeenCalledTimes(1);
    noteShellSocketOpened();
    failSocket(SOCKET_FAILURES_BEFORE_PROBE - 1);
    await settle();
    expect(watch.probe).toHaveBeenCalledTimes(1);
    failSocket(1);
    await settle();
    expect(watch.probe).toHaveBeenCalledTimes(2);
  });

  it("does not believe an answer the session overtook", async () => {
    const watch = watchSession("unknown");
    let answer: (state: GatewaySessionState) => void = () => undefined;
    watch.probe.mockReturnValue(
      new Promise<GatewaySessionState>((resolve) => {
        answer = resolve;
      }),
    );
    failSocket(SOCKET_FAILURES_BEFORE_PROBE);
    noteShellSocketOpened();
    answer("signed-out");
    await settle();
    expect(isSessionExpired()).toBe(false);
    expect(watch.onChange).not.toHaveBeenCalled();
  });
});

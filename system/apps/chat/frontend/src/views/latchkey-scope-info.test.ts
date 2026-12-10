import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// apiUrl reads the base path from a <meta> tag, which vitest's node environment
// has no document for; identity keeps the fetched URLs the bare /api paths.
vi.mock("@imbue/workspace-ui/src/base-path", () => ({ apiUrl: (path: string) => path }));

// m.redraw needs a real render loop; stub it so the cache logic runs without a DOM.
const { mockRedraw } = vi.hoisted(() => ({ mockRedraw: vi.fn() }));
vi.mock("mithril", () => ({
  default: { redraw: mockRedraw },
}));

import type { ScopeInfo } from "./latchkey-scope-info";
import { SCOPE_INFO_RETRY_DELAY_MS, getScopeInfo, resetScopeInfoCacheForTesting } from "./latchkey-scope-info";

const GMAIL_INFO: ScopeInfo = {
  scope: "google-gmail-api",
  display_name: "Gmail",
  description: null,
  permissions: [],
};

function okResponse(body: unknown): Response {
  return new Response(JSON.stringify(body), { status: 200 });
}

function errorResponse(status: number, body = '{"detail":"failed"}'): Response {
  return new Response(body, { status });
}

/** The backend's own answer when it has no latchkey gateway configured. */
function gatewayUnconfiguredResponse(): Response {
  return errorResponse(503, '{"detail":"latchkey gateway is not configured","is_gateway_unconfigured":true}');
}

// What Imbue Studio's forward proxy answers with when it cannot reach the
// workspace (mngr_forward's proxy_pages.py): a page of its own, so the request
// never got to the chat backend and says nothing about its gateway.
const PROXY_UNREACHABLE_PAGE = "<!doctype html><title>Workspace unreachable</title>";

/** Let the fire-and-forget fetch chain inside getScopeInfo settle. */
async function flushFetches(): Promise<void> {
  for (let hop = 0; hop < 6; hop += 1) {
    await Promise.resolve();
  }
}

beforeEach(() => {
  resetScopeInfoCacheForTesting();
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("getScopeInfo", () => {
  it("resolves a scope to its catalog info after the background fetch lands", async () => {
    const fetchMock = vi.fn().mockResolvedValue(okResponse(GMAIL_INFO));
    vi.stubGlobal("fetch", fetchMock);

    expect(getScopeInfo("google-gmail-api")).toBeNull();
    await flushFetches();

    expect(getScopeInfo("google-gmail-api")).toEqual(GMAIL_INFO);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("caches a 404 as a definitive null and never refetches", async () => {
    const fetchMock = vi.fn().mockResolvedValue(errorResponse(404));
    vi.stubGlobal("fetch", fetchMock);

    expect(getScopeInfo("not-a-scope")).toBeNull();
    await flushFetches();
    vi.advanceTimersByTime(SCOPE_INFO_RETRY_DELAY_MS * 2);

    expect(getScopeInfo("not-a-scope")).toBeNull();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("caches the backend's own 503 (no gateway configured) as a definitive null", async () => {
    const fetchMock = vi.fn().mockResolvedValue(gatewayUnconfiguredResponse());
    vi.stubGlobal("fetch", fetchMock);

    expect(getScopeInfo("google-gmail-api")).toBeNull();
    await flushFetches();
    vi.advanceTimersByTime(SCOPE_INFO_RETRY_DELAY_MS * 2);

    expect(getScopeInfo("google-gmail-api")).toBeNull();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("retries a 503 something in front of the backend answered with, and resolves once it gets through", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(errorResponse(503, PROXY_UNREACHABLE_PAGE))
      .mockResolvedValueOnce(errorResponse(503))
      .mockResolvedValue(okResponse(GMAIL_INFO));
    vi.stubGlobal("fetch", fetchMock);

    // A proxy's HTML page, then a JSON 503 without the backend's marker: both transient.
    for (let failure = 0; failure < 2; failure += 1) {
      expect(getScopeInfo("google-gmail-api")).toBeNull();
      await flushFetches();
      vi.advanceTimersByTime(SCOPE_INFO_RETRY_DELAY_MS);
    }

    expect(getScopeInfo("google-gmail-api")).toBeNull();
    await flushFetches();

    expect(getScopeInfo("google-gmail-api")).toEqual(GMAIL_INFO);
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });

  it("retries a transient gateway failure and resolves once the gateway is back", async () => {
    // First render hits the gateway-restart window (502); the card must not be
    // pinned to the raw scope forever.
    const fetchMock = vi.fn().mockResolvedValueOnce(errorResponse(502)).mockResolvedValue(okResponse(GMAIL_INFO));
    vi.stubGlobal("fetch", fetchMock);

    expect(getScopeInfo("google-gmail-api")).toBeNull();
    await flushFetches();

    // Before the retry delay passes, the failure is not retried on render.
    expect(getScopeInfo("google-gmail-api")).toBeNull();
    expect(fetchMock).toHaveBeenCalledTimes(1);

    vi.advanceTimersByTime(SCOPE_INFO_RETRY_DELAY_MS);
    expect(getScopeInfo("google-gmail-api")).toBeNull();
    await flushFetches();

    expect(getScopeInfo("google-gmail-api")).toEqual(GMAIL_INFO);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("treats a network error like a transient failure", async () => {
    const fetchMock = vi
      .fn()
      .mockRejectedValueOnce(new Error("connection refused"))
      .mockResolvedValue(okResponse(GMAIL_INFO));
    vi.stubGlobal("fetch", fetchMock);

    expect(getScopeInfo("google-gmail-api")).toBeNull();
    await flushFetches();
    vi.advanceTimersByTime(SCOPE_INFO_RETRY_DELAY_MS);

    expect(getScopeInfo("google-gmail-api")).toBeNull();
    await flushFetches();

    expect(getScopeInfo("google-gmail-api")).toEqual(GMAIL_INFO);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});

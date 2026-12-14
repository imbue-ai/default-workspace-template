import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// apiUrl reads the base path from a <meta> tag, which vitest's node environment
// has no document for; identity keeps the fetched URLs the bare /api paths.
vi.mock("@imbue/workspace-ui/src/base-path", () => ({ apiUrl: (path: string) => path }));

// m.redraw needs a real render loop; stub it so the cache logic runs without a DOM.
const { mockRedraw } = vi.hoisted(() => ({ mockRedraw: vi.fn() }));
vi.mock("mithril", () => ({
  default: { redraw: mockRedraw },
}));

import {
  declineCloudConnections,
  enableCloudConnections,
  getCloudConnectionsOffer,
  isCloudConnectionsOfferTaken,
  resetCloudConnectionsOffersForTesting,
} from "./cloud-connections-offer";

const OFFERED = {
  is_offered: true,
  provider_name: "Anthropic",
  connector_name: "Gmail",
  account_name: "Claude",
  connector_names: ["Gmail", "Slack"],
  is_restart_only: false,
};

function jsonResponse(status: number, body: unknown): { ok: boolean; status: number; json: () => Promise<unknown> } {
  return { ok: status >= 200 && status < 300, status, json: async () => body };
}

/** Let the fire-and-forget fetch chain inside getCloudConnectionsOffer settle. */
async function flushFetches(): Promise<void> {
  for (let hop = 0; hop < 6; hop += 1) {
    await Promise.resolve();
  }
}

beforeEach(() => {
  resetCloudConnectionsOffersForTesting();
  mockRedraw.mockClear();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("getCloudConnectionsOffer", () => {
  it("asks once per chat and scope, and redraws when the offer lands", async () => {
    const fetchMock = vi.fn(async () => jsonResponse(200, OFFERED));
    vi.stubGlobal("fetch", fetchMock);

    expect(getCloudConnectionsOffer("chat-1", { scope: "google-gmail-api" })).toBeNull();
    expect(getCloudConnectionsOffer("chat-1", { scope: "google-gmail-api" })).toBeNull();
    await flushFetches();

    expect(getCloudConnectionsOffer("chat-1", { scope: "google-gmail-api" })).toEqual(OFFERED);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock).toHaveBeenCalledWith("/api/chats/chat-1/cloud-connections?scope=google-gmail-api");
    expect(mockRedraw).toHaveBeenCalled();
    // Another chat's card for the same scope is its own question.
    expect(getCloudConnectionsOffer("chat-2", { scope: "google-gmail-api" })).toBeNull();
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("asks about a custom service by its domain, and by the endpoint of its MCP server", async () => {
    const fetchMock = vi.fn(async () => jsonResponse(200, { ...OFFERED, connector_name: "ClickUp" }));
    vi.stubGlobal("fetch", fetchMock);
    const byKey = { domain: "api.clickup.com", mcpEndpoint: null };
    const byServer = { domain: "mcp.clickup.com", mcpEndpoint: "https://mcp.clickup.com/mcp?v=1" };

    getCloudConnectionsOffer("chat-1", byKey);
    getCloudConnectionsOffer("chat-1", byServer);
    await flushFetches();

    expect(getCloudConnectionsOffer("chat-1", byKey)?.connector_name).toBe("ClickUp");
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(fetchMock).toHaveBeenCalledWith("/api/chats/chat-1/cloud-connections?domain=api.clickup.com");
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/chats/chat-1/cloud-connections?domain=mcp.clickup.com&mcp_endpoint=https%3A%2F%2Fmcp.clickup.com%2Fmcp%3Fv%3D1",
    );
  });

  it("makes no offer when the backend makes none, errors, or cannot be reached", async () => {
    const answers = [
      async () => jsonResponse(200, { is_offered: false, provider_name: null }),
      async () => jsonResponse(404, { detail: "Chat not found" }),
      async () => {
        throw new Error("offline");
      },
    ];
    const fetchMock = vi.fn(() => (answers.shift() as () => Promise<unknown>)());
    vi.stubGlobal("fetch", fetchMock);

    for (const scope of ["slack-api", "notion-mcp-api", "github-rest-api"]) {
      expect(getCloudConnectionsOffer("chat-1", { scope })).toBeNull();
      await flushFetches();
      expect(getCloudConnectionsOffer("chat-1", { scope })).toBeNull();
    }
    // A hint is not worth asking for twice.
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });
});

describe("enableCloudConnections", () => {
  it("posts the request id, marks the request taken, and drops the chat's other offers", async () => {
    const fetchMock = vi.fn(async (_path: string, init?: { method?: string }) =>
      init?.method === "POST"
        ? jsonResponse(200, { is_request_withdrawn: true, is_notice_delivered: true })
        : jsonResponse(200, OFFERED),
    );
    vi.stubGlobal("fetch", fetchMock);
    getCloudConnectionsOffer("chat-1", { scope: "slack-api" });
    getCloudConnectionsOffer("chat-2", { scope: "slack-api" });
    await flushFetches();

    const outcome = await enableCloudConnections("chat-1", "req-7");

    expect(outcome).toEqual({ ok: true, detail: "" });
    expect(fetchMock).toHaveBeenLastCalledWith("/api/chats/chat-1/cloud-connections/enable", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ request_id: "req-7" }),
    });
    expect(isCloudConnectionsOfferTaken("req-7")).toBe(true);
    expect(getCloudConnectionsOffer("chat-1", { scope: "slack-api" })).toBeNull();
    expect(getCloudConnectionsOffer("chat-2", { scope: "slack-api" })).toEqual(OFFERED);
  });

  it("reports the backend's own reason for a refusal and leaves the request untaken", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => jsonResponse(500, { detail: "Failed to restart agent 'chat-1': it would not start" })),
    );

    const outcome = await enableCloudConnections("chat-1", "req-7");

    expect(outcome).toEqual({ ok: false, detail: "Failed to restart agent 'chat-1': it would not start" });
    expect(isCloudConnectionsOfferTaken("req-7")).toBe(false);
  });

  it("says so when the chat app cannot be reached", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => {
        throw new Error("offline");
      }),
    );
    expect(await enableCloudConnections("chat-1", "req-7")).toEqual({
      ok: false,
      detail: "The chat app could not be reached.",
    });
  });
});

describe("declineCloudConnections", () => {
  it("tells the backend and stops offering on every chat of the page, whatever the backend answers", async () => {
    const fetchMock = vi.fn(async (_path: string, init?: { method?: string }) =>
      init?.method === "POST" ? jsonResponse(500, { detail: "nope" }) : jsonResponse(200, OFFERED),
    );
    vi.stubGlobal("fetch", fetchMock);
    vi.spyOn(console, "warn").mockImplementation(() => undefined);
    getCloudConnectionsOffer("chat-1", { scope: "slack-api" });
    getCloudConnectionsOffer("chat-2", { scope: "slack-api" });
    await flushFetches();
    expect(getCloudConnectionsOffer("chat-2", { scope: "slack-api" })).toEqual(OFFERED);

    await declineCloudConnections("chat-1");

    expect(fetchMock).toHaveBeenLastCalledWith("/api/chats/chat-1/cloud-connections/decline", { method: "POST" });
    expect(getCloudConnectionsOffer("chat-1", { scope: "slack-api" })).toBeNull();
    expect(getCloudConnectionsOffer("chat-2", { scope: "slack-api" })).toBeNull();
    vi.restoreAllMocks();
  });
});

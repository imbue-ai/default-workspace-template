import { afterEach, describe, expect, it, vi } from "vitest";

import { buildAgentTerminalUrl, createChat, isFirstRunChat, isLaunchInFlight, launchChat } from "./Chats";

describe("buildAgentTerminalUrl", () => {
  function stubPage(terminalLabel: string | null): void {
    // The terminal app's origin is derived from the page's own location (the library's origin.ts) and
    // the label the chat app read out of the registry into the page's meta tag.
    vi.stubGlobal("window", {
      location: { host: "chat-1a2b.host-0af1b2c3d4e5f60718293a4b5c6d7e8f.localhost:8421", protocol: "http:" },
    });
    vi.stubGlobal("document", {
      querySelector: (selector: string) =>
        selector.includes("system-interface-terminal-label") && terminalLabel !== null
          ? { getAttribute: () => terminalLabel }
          : null,
    });
  }

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  function dispatchArgumentsOf(url: string): string[] {
    return new URLSearchParams(url.split("?")[1]).getAll("arg");
  }

  it("attaches to the agent's tmux session on the terminal app's origin, with the args in dispatch order", () => {
    stubPage("terminal");
    const url = buildAgentTerminalUrl("sunny hollow", false);
    expect(url.startsWith("http://terminal.host-0af1b2c3d4e5f60718293a4b5c6d7e8f.localhost:8421/?")).toBe(true);
    expect(dispatchArgumentsOf(url)).toEqual(["_", "agent", "sunny hollow"]);
  });

  it("attaches as a viewer, after the name, while the chat's window is viewed on somebody else's desktop", () => {
    stubPage("terminal");
    expect(dispatchArgumentsOf(buildAgentTerminalUrl("sunny hollow", true))).toEqual([
      "_",
      "agent",
      "sunny hollow",
      "view",
    ]);
  });

  it("sends an empty name for the ambient session, so the viewer argument keeps its place", () => {
    stubPage("terminal");
    expect(dispatchArgumentsOf(buildAgentTerminalUrl(null, false))).toEqual(["_", "agent", ""]);
    expect(dispatchArgumentsOf(buildAgentTerminalUrl(null, true))).toEqual(["_", "agent", "", "view"]);
  });

  it("uses the label the page carries for the terminal app, and 'terminal' when it carries none", () => {
    stubPage("terminal-2");
    expect(
      buildAgentTerminalUrl("a", false).startsWith("http://terminal-2.host-0af1b2c3d4e5f60718293a4b5c6d7e8f."),
    ).toBe(true);
    stubPage(null);
    expect(
      buildAgentTerminalUrl("a", false).startsWith("http://terminal.host-0af1b2c3d4e5f60718293a4b5c6d7e8f."),
    ).toBe(true);
  });
});

describe("isFirstRunChat", () => {
  /** The page's document, saying ``firstRun`` of its chat in the tag the chat app writes; null for no such tag. */
  function stubDocument(firstRun: string | null): void {
    vi.stubGlobal("document", {
      querySelector: (selector: string) =>
        selector.includes("system-interface-chat-first-run") && firstRun !== null
          ? { getAttribute: () => firstRun }
          : null,
    });
  }

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("goes by the page's own document for a chat the page has not heard of, and takes no document or no tag as a no", () => {
    expect(isFirstRunChat("agent-1")).toBe(false);
    stubDocument(null);
    expect(isFirstRunChat("agent-1")).toBe(false);
    stubDocument("false");
    expect(isFirstRunChat("agent-1")).toBe(false);
    stubDocument("true");
    expect(isFirstRunChat("agent-1")).toBe(true);
  });
});

describe("createChat", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("names the client a person asked from when given one, and leaves the field out otherwise", async () => {
    vi.stubGlobal("document", { querySelector: () => null });
    const bodies: unknown[] = [];
    vi.stubGlobal("fetch", async (_url: string, init: { body: string }) => {
      bodies.push(JSON.parse(init.body));
      return new Response(JSON.stringify({ chat_id: "agent-new", name: "x", display_name: "x" }), { status: 201 });
    });

    await createChat("", "", "", null, "client-1");
    await createChat("", "acct-1", "Carry on here");

    expect(bodies).toEqual([
      { project_id: "", account_id: "", message: "", model: null, client_id: "client-1" },
      { project_id: "", account_id: "acct-1", message: "Carry on here", model: null },
    ]);
  });
});

describe("launchChat", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("marks the chat's launch in flight from the post until the backend reports the chat creating, and not after a refusal", async () => {
    // The create route's URL is resolved off the page's base-path meta tag; the page here has none.
    vi.stubGlobal("document", { querySelector: () => null });
    vi.stubGlobal("localStorage", { getItem: () => "client-4f1e", setItem: () => undefined });
    let settle: (response: Response) => void = () => undefined;
    const bodies: unknown[] = [];
    vi.stubGlobal("fetch", (_url: string, init: RequestInit) => {
      bodies.push(JSON.parse(String(init.body)));
      return new Promise<Response>((resolve) => (settle = resolve));
    });
    const launched = launchChat("agent-7a1b", "acct-1");
    expect(isLaunchInFlight("agent-7a1b")).toBe(true);
    // The launch names the client it came from, which is how the chat app tells a person's from a script's.
    expect(bodies).toEqual([{ chat_id: "agent-7a1b", account_id: "acct-1", kind: "agent", client_id: "client-4f1e" }]);
    settle(new Response(JSON.stringify({ chat_id: "agent-7a1b", name: "x", display_name: "x" }), { status: 201 }));
    await launched;
    // The backend's own word (its creating push) is what ends the in-flight mark, not the 201.
    expect(isLaunchInFlight("agent-7a1b")).toBe(true);

    vi.stubGlobal(
      "fetch",
      async () => new Response(JSON.stringify({ detail: "not waiting to be launched" }), { status: 400 }),
    );
    await expect(launchChat("agent-9c2d", "acct-1")).rejects.toThrow("not waiting to be launched");
    expect(isLaunchInFlight("agent-9c2d")).toBe(false);
  });
});

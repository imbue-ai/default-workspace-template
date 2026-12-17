import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { settleOwnClient } from "./ownClient";
import type { BrowserRoutes } from "./ownClient";
import type { ClientArrival } from "./records";

const BROWSER = "browser-1";

function arrivalOf(clientId: string): ClientArrival {
  return { client_id: clientId, desktop_id: "home", created_desktop: null, replaced_desktop_name: null };
}

/** The shell's two browser routes, answering from queues of outcomes: a string is a refusal's message. */
class FakeBrowserRoutes implements BrowserRoutes {
  readonly calls: string[] = [];
  readonly waits: number[] = [];
  unansweredCount = 0;

  constructor(
    private readonly arrivals: (ClientArrival | string)[],
    private readonly lookups: string[],
    private readonly lookupRefusals: number = 0,
  ) {}

  async arriveBrowser(browserId: string): Promise<ClientArrival> {
    this.calls.push(`arrive:${browserId}`);
    const outcome = this.arrivals.shift();
    if (outcome === undefined || typeof outcome === "string") throw new Error(outcome ?? "no arrival left");
    return outcome;
  }

  async fetchClientOfBrowser(browserId: string): Promise<string> {
    this.calls.push(`lookup:${browserId}`);
    if (this.calls.filter((call) => call.startsWith("lookup:")).length <= this.lookupRefusals) {
      throw new Error("the workspace is not responding");
    }
    const clientId = this.lookups.shift();
    if (clientId === undefined) throw new Error("no lookup left");
    return clientId;
  }

  readonly wait = async (delayMs: number): Promise<void> => {
    this.waits.push(delayMs);
  };

  readonly noteUnanswered = (): void => {
    this.unansweredCount += 1;
  };
}

describe("settleOwnClient", () => {
  beforeEach(() => {
    vi.spyOn(console, "warn").mockImplementation(() => undefined);
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("runs as the client its arrival names, and hands that arrival to whoever asks first", async () => {
    const routes = new FakeBrowserRoutes([arrivalOf("alices-client"), arrivalOf("alices-client")], []);

    const own = await settleOwnClient(BROWSER, routes, routes.wait, routes.noteUnanswered);

    expect(own.clientId).toBe("alices-client");
    expect(routes.unansweredCount).toBe(0);
    expect(await own.arrive()).toEqual(arrivalOf("alices-client"));
    // The page arrived once as it loaded; only a second ask posts again.
    expect(routes.calls).toEqual([`arrive:${BROWSER}`]);
    await own.arrive();
    expect(routes.calls).toEqual([`arrive:${BROWSER}`, `arrive:${BROWSER}`]);
  });

  it("asks the shell which client it is, until it answers, when the arrival fails", async () => {
    const routes = new FakeBrowserRoutes(["the clients file cannot be written"], ["alices-client"], 2);

    const own = await settleOwnClient(BROWSER, routes, routes.wait, routes.noteUnanswered);

    expect(own.clientId).toBe("alices-client");
    expect(routes.calls).toEqual([`arrive:${BROWSER}`, `lookup:${BROWSER}`, `lookup:${BROWSER}`, `lookup:${BROWSER}`]);
    expect(routes.waits).toHaveLength(2);
    expect(routes.unansweredCount).toBe(2);
    // The failed arrival is still the page's first: its reader is told it failed, and nothing is posted for it.
    await expect(own.arrive()).rejects.toThrow("the clients file cannot be written");
    expect(routes.calls.filter((call) => call.startsWith("arrive:"))).toHaveLength(1);
  });
});

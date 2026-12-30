// @vitest-environment jsdom
import "../testing/dom";

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  HEARTBEAT_INTERVAL_MS,
  applyPresence,
  getOwnIdentity,
  getOwnParticipant,
  getPresentUsers,
  notePageInput,
  noteReachedFocus,
  pendingInputReportsForTesting,
  resetPresenceForTesting,
  startPresenceHeartbeat,
} from "./Presence";
import { presentUserRecord } from "../testing/records";

interface RecordedRequest {
  url: string;
  method: string;
  body: string;
}

function jsonResponse(status: number, body?: unknown): Response {
  return new Response(body === undefined ? null : JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

/** Stub `fetch` to answer every heartbeat with `response`, recording what was posted. */
function stubFetch(response: () => Response): RecordedRequest[] {
  const requests: RecordedRequest[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      requests.push({ url, method: String(init?.method ?? "GET"), body: String(init?.body ?? "") });
      return response();
    }),
  );
  return requests;
}

function setVisibility(state: "visible" | "hidden"): void {
  Object.defineProperty(document, "visibilityState", { value: state, configurable: true });
  document.dispatchEvent(new Event("visibilitychange"));
}

beforeEach(() => {
  vi.useFakeTimers();
  Object.defineProperty(document, "visibilityState", { value: "visible", configurable: true });
});

afterEach(() => {
  resetPresenceForTesting();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("startPresenceHeartbeat", () => {
  it("posts a heartbeat at once, then every interval while visible, carrying how long ago it saw input", async () => {
    const requests = stubFetch(() =>
      jsonResponse(200, { identity: { owner: true, user_id: "u1", email: "a@b" }, participant: "user:u1" }),
    );

    startPresenceHeartbeat("client-1");
    await vi.advanceTimersByTimeAsync(0);
    expect(requests).toHaveLength(1);
    expect(requests[0].url).toContain("/api/presence/heartbeat");
    expect(requests[0].method).toBe("POST");
    expect(JSON.parse(requests[0].body)).toEqual({
      input_age_seconds: null,
      client_id: "client-1",
      input_windows: [],
    });

    vi.setSystemTime(new Date("2026-10-22T10:00:05Z"));
    window.dispatchEvent(new Event("keydown"));
    await vi.advanceTimersByTimeAsync(HEARTBEAT_INTERVAL_MS);
    expect(requests).toHaveLength(2);
    // The age, not the moment: the shell stamps the moment by its own clock, so this page's clock cannot skew it.
    expect(JSON.parse(requests[1].body)).toEqual({
      input_age_seconds: HEARTBEAT_INTERVAL_MS / 1000,
      client_id: "client-1",
      input_windows: [],
    });
    expect(getOwnIdentity()).toEqual({ owner: true, user_id: "u1", email: "a@b", participant: "user:u1" });
    expect(getOwnParticipant()).toBe("user:u1");
  });

  it("counts input a page reported (shell:input) like the window's own, since app frames never bubble here", async () => {
    const requests = stubFetch(() => jsonResponse(200, { identity: { owner: true }, participant: "owner" }));
    startPresenceHeartbeat("client-1");
    await vi.advanceTimersByTimeAsync(0);

    vi.setSystemTime(new Date("2026-10-22T11:00:00Z"));
    notePageInput("win-1", "docs", "input");
    await vi.advanceTimersByTimeAsync(HEARTBEAT_INTERVAL_MS);

    expect(JSON.parse(requests[1].body)).toEqual({
      input_age_seconds: HEARTBEAT_INTERVAL_MS / 1000,
      client_id: "client-1",
      input_windows: [
        { window_id: "win-1", app: "docs", kind: "input", input_age_seconds: HEARTBEAT_INTERVAL_MS / 1000 },
      ],
    });
  });

  it("dates each window's input by its newest, so the shell can tell input after a show from input before it", async () => {
    const requests = stubFetch(() => jsonResponse(200, { identity: { owner: true }, participant: "owner" }));
    startPresenceHeartbeat("client-1");
    await vi.advanceTimersByTimeAsync(0);

    notePageInput("win-1", "docs", "input");
    notePageInput("win-2", "notes", "input");
    await vi.advanceTimersByTimeAsync(10_000);
    notePageInput("win-1", "docs", "input");
    notePageInput("win-1", "docs", "focus");
    await vi.advanceTimersByTimeAsync(HEARTBEAT_INTERVAL_MS - 10_000);

    expect(JSON.parse(requests[1].body).input_windows).toEqual([
      { window_id: "win-1", app: "docs", kind: "input", input_age_seconds: 20 },
      { window_id: "win-2", app: "notes", kind: "input", input_age_seconds: 30 },
    ]);
  });

  it("reports each window once per heartbeat with input outranking focus, and focus alone says nobody is active", async () => {
    const requests = stubFetch(() => jsonResponse(200, { identity: { owner: true }, participant: "owner" }));
    startPresenceHeartbeat("client-1");
    await vi.advanceTimersByTimeAsync(0);

    notePageInput("win-1", "docs", "focus");
    notePageInput("win-1", "docs", "input");
    notePageInput("win-1", "docs", "focus");
    notePageInput("win-2", "notes", "focus");
    expect(pendingInputReportsForTesting()).toEqual([
      { window_id: "win-1", app: "docs", kind: "input", input_age_seconds: 0 },
      { window_id: "win-2", app: "notes", kind: "focus" },
    ]);
    await vi.advanceTimersByTimeAsync(HEARTBEAT_INTERVAL_MS);
    expect(JSON.parse(requests[1].body).input_windows).toEqual([
      { window_id: "win-1", app: "docs", kind: "input", input_age_seconds: HEARTBEAT_INTERVAL_MS / 1000 },
      { window_id: "win-2", app: "notes", kind: "focus" },
    ]);
    // Reported once: the next heartbeat carries only what was noted since.
    expect(pendingInputReportsForTesting()).toEqual([]);
    await vi.advanceTimersByTimeAsync(HEARTBEAT_INTERVAL_MS);
    expect(JSON.parse(requests[2].body).input_windows).toEqual([]);

    // Focus landing in a window the shell may have raised itself is not the person being active: the age still
    // counts from the input report three heartbeats ago.
    notePageInput("win-3", "notes", "focus");
    await vi.advanceTimersByTimeAsync(HEARTBEAT_INTERVAL_MS);
    expect(JSON.parse(requests[3].body).input_age_seconds).toBe((3 * HEARTBEAT_INTERVAL_MS) / 1000);
  });

  it("reports focus that reached a window as reached, dated by its newest, and lets input outrank it", async () => {
    const requests = stubFetch(() => jsonResponse(200, { identity: { owner: true }, participant: "owner" }));
    startPresenceHeartbeat("client-1");
    await vi.advanceTimersByTimeAsync(0);

    noteReachedFocus("win-1", "docs");
    notePageInput("win-1", "docs", "focus");
    notePageInput("win-2", "notes", "focus");
    await vi.advanceTimersByTimeAsync(10_000);
    noteReachedFocus("win-2", "notes");
    noteReachedFocus("win-3", "notes");
    notePageInput("win-3", "notes", "input");
    await vi.advanceTimersByTimeAsync(HEARTBEAT_INTERVAL_MS - 10_000);

    expect(JSON.parse(requests[1].body).input_windows).toEqual([
      { window_id: "win-1", app: "docs", kind: "focus", input_age_seconds: 30, is_reached: true },
      { window_id: "win-2", app: "notes", kind: "focus", input_age_seconds: 20, is_reached: true },
      { window_id: "win-3", app: "notes", kind: "input", input_age_seconds: 20 },
    ]);
    // Reaching a window is not the person being active: the heartbeat's own age counts only input.
    expect(JSON.parse(requests[1].body).input_age_seconds).toBe(20);
  });

  it("keeps the reports of a heartbeat that did not get through for the next one", async () => {
    let answer: "offline" | "refused" | "ok" = "offline";
    const requests = stubFetch(() => {
      if (answer === "offline") throw new Error("offline");
      if (answer === "refused") return jsonResponse(503);
      return jsonResponse(200, { identity: { owner: true }, participant: "owner" });
    });
    startPresenceHeartbeat("client-1");
    await vi.advanceTimersByTimeAsync(0);

    notePageInput("win-1", "docs", "input");
    await vi.advanceTimersByTimeAsync(HEARTBEAT_INTERVAL_MS);
    expect(JSON.parse(requests[1].body).input_windows).toHaveLength(1);
    expect(pendingInputReportsForTesting()).toEqual([
      { window_id: "win-1", app: "docs", kind: "input", input_age_seconds: 30 },
    ]);

    answer = "refused";
    notePageInput("win-1", "docs", "focus");
    notePageInput("win-2", "notes", "input");
    await vi.advanceTimersByTimeAsync(HEARTBEAT_INTERVAL_MS);
    // The kept report outranks the focus noted meanwhile, and the new window joins it.
    expect(pendingInputReportsForTesting()).toEqual([
      { window_id: "win-1", app: "docs", kind: "input", input_age_seconds: 60 },
      { window_id: "win-2", app: "notes", kind: "input", input_age_seconds: 30 },
    ]);

    answer = "ok";
    await vi.advanceTimersByTimeAsync(HEARTBEAT_INTERVAL_MS);
    expect(JSON.parse(requests[3].body).input_windows).toEqual([
      { window_id: "win-1", app: "docs", kind: "input", input_age_seconds: 90 },
      { window_id: "win-2", app: "notes", kind: "input", input_age_seconds: 60 },
    ]);
    expect(pendingInputReportsForTesting()).toEqual([]);
  });

  it("knows the owner of an unshared workspace by the owner key, with no account", async () => {
    stubFetch(() => jsonResponse(200, { identity: { owner: true }, participant: "owner" }));
    startPresenceHeartbeat("client-1");
    await vi.advanceTimersByTimeAsync(0);
    expect(getOwnIdentity()).toEqual({ owner: true, user_id: null, email: null, participant: "owner" });
  });

  it("stops while the tab is hidden and heartbeats again the moment it is visible", async () => {
    const requests = stubFetch(() => jsonResponse(204));
    startPresenceHeartbeat("client-1");
    await vi.advanceTimersByTimeAsync(0);
    expect(requests).toHaveLength(1);

    setVisibility("hidden");
    await vi.advanceTimersByTimeAsync(HEARTBEAT_INTERVAL_MS * 3);
    expect(requests).toHaveLength(1);

    setVisibility("visible");
    await vi.advanceTimersByTimeAsync(0);
    expect(requests).toHaveLength(2);
  });

  it("forgets its identity when the workspace answers with none", async () => {
    let status = 200;
    stubFetch(() =>
      status === 200
        ? jsonResponse(200, { identity: { owner: true, user_id: "u1", email: "a@b" }, participant: "user:u1" })
        : jsonResponse(204),
    );
    startPresenceHeartbeat("client-1");
    await vi.advanceTimersByTimeAsync(0);
    expect(getOwnIdentity()).not.toBeNull();

    status = 204;
    await vi.advanceTimersByTimeAsync(HEARTBEAT_INTERVAL_MS);
    expect(getOwnIdentity()).toBeNull();
  });

  it("sends nothing when the page goes away: a stopped heartbeat is the leave", async () => {
    const requests = stubFetch(() => jsonResponse(204));
    const beacons: string[] = [];
    vi.stubGlobal("navigator", {
      ...navigator,
      sendBeacon: (url: string) => {
        beacons.push(url);
        return true;
      },
    });
    startPresenceHeartbeat("client-1");
    await vi.advanceTimersByTimeAsync(0);

    window.dispatchEvent(new Event("pagehide"));
    await vi.advanceTimersByTimeAsync(0);

    expect(beacons).toEqual([]);
    expect(requests).toHaveLength(1);
  });

  it("survives a failed heartbeat and keeps going", async () => {
    let isFailing = true;
    const requests = stubFetch(() => {
      if (isFailing) throw new Error("offline");
      return jsonResponse(204);
    });
    startPresenceHeartbeat("client-1");
    await vi.advanceTimersByTimeAsync(0);
    isFailing = false;
    await vi.advanceTimersByTimeAsync(HEARTBEAT_INTERVAL_MS);
    expect(requests).toHaveLength(2);
  });
});

describe("applyPresence", () => {
  it("replaces the connected set wholesale", () => {
    applyPresence([presentUserRecord("user-bob-4471"), presentUserRecord("user-owner-9c21", { owner: true })]);
    expect(getPresentUsers().map((entry) => entry.user_id)).toEqual(["user-bob-4471", "user-owner-9c21"]);
    applyPresence([]);
    expect(getPresentUsers()).toEqual([]);
  });
});

// @vitest-environment jsdom
import { HttpError } from "@imbue/workspace-ui/src/models/http";
import { afterEach, describe, expect, it, vi } from "vitest";
import { shortcutRecord, windowRecord } from "../testing/records";
import {
  LaunchNotTakenError,
  closeWindow,
  launch,
  moveOwnShortcut,
  relayEmbedderMessage,
  removeOwnShortcut,
  reportOnboardingActivity,
  setOwnShortcut,
} from "./api";
import type { LaunchRequest } from "./api";

const REQUEST: LaunchRequest = {
  app: "chat",
  launch: "main",
  params: { message: "hello there" },
  clientId: "client-1",
  target: { kind: "new" },
  isMinimized: false,
};

function answerRequest(status: number, body: unknown): ReturnType<typeof vi.fn> {
  const fetchMock = vi.fn().mockImplementation(() => Promise.resolve(new Response(JSON.stringify(body), { status })));
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

/** The error a launch the shell answered with ``status`` and ``detail`` throws. */
async function launchFailure(status: number, detail: string | null): Promise<unknown> {
  answerRequest(status, detail === null ? "<html>Bad Gateway</html>" : { detail });
  return launch("home", REQUEST).catch((error: unknown) => error);
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("launch", () => {
  it("posts the launch to the desktop's route and answers the window showing its page", async () => {
    const window = windowRecord("win-9", "chat", "/?chat=agent-1");
    const fetchMock = answerRequest(201, { window, path: "/?chat=agent-1", is_new: true });
    expect(await launch("home", REQUEST)).toEqual({ window, path: "/?chat=agent-1", isNew: true, unsavedKind: null });
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/desktops/home/launch");
    expect(JSON.parse(init.body as string)).toEqual({
      app: "chat",
      launch: "main",
      params: { message: "hello there" },
      client_id: "client-1",
      target: { kind: "new" },
      minimized: false,
    });
  });

  it("says no app took a launch that got no answer at all", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    const failure = await launch("home", REQUEST).catch((error: unknown) => error);
    expect(failure).toBeInstanceOf(LaunchNotTakenError);
    expect((failure as LaunchNotTakenError).failure.cause).toBe("not_answered");
    expect((failure as LaunchNotTakenError).failure.details).toBe("Failed to fetch");
  });

  it.each([502, 503, 504])("says no app took a launch a gateway answered %i for, with no detail", async (status) => {
    expect(await launchFailure(status, null)).toBeInstanceOf(LaunchNotTakenError);
  });

  // The details as shell/launches.py and shell/state.py write them.
  it.each([
    "chat could not be reached for the launch: [Errno 111] Connection refused",
    "chat was started for the launch but did not answer in time",
    "chat answered the launch with 503: agent list not read",
    "chat answered the launch with 503 and no reason",
  ])("says no app took a launch the shell answered 502 '%s'", async (detail) => {
    const failure = await launchFailure(502, detail);
    expect(failure).toBeInstanceOf(LaunchNotTakenError);
    expect((failure as Error).message).toBe(detail);
  });

  it.each([
    "chat could not be reached for the launch: timed out",
    "chat could not be reached for the launch: [Errno 104] Connection reset by peer",
    "chat answered the launch with 500: boom",
    "chat answered the launch with 500 and no reason",
    "chat answered the launch with no page path",
    "chat answered the launch with 404 and no reason",
    "chat is stopped and could not be started for the launch",
  ])("leaves in doubt a launch the shell answered 502 '%s', which its app may have acted on", async (detail) => {
    const failure = await launchFailure(502, detail);
    expect(failure).toBeInstanceOf(HttpError);
    expect((failure as Error).message).toBe(detail);
  });

  it("passes on a refusal and an error of the shell's own as they are", async () => {
    expect(await launchFailure(400, "chat refused the launch: no such chat")).toBeInstanceOf(HttpError);
    expect(await launchFailure(404, "Desktop 'home' not found")).toBeInstanceOf(HttpError);
    expect(await launchFailure(500, null)).toBeInstanceOf(HttpError);
  });
});

describe("the requester's own shortcuts", () => {
  const docs = shortcutRecord("docs", { column: 1, row: 0 });
  // As the shell answers it: with what its app and launch path are called, which a request never carries.
  const named = { ...docs, app_display_name: "Docs", launch_label: "New doc" };
  const ANSWER = { person: "user:user-bob-4471", shortcuts: [named] };

  /** The route and the body of the one request made. */
  function requestOf(fetchMock: ReturnType<typeof vi.fn>): { url: string; body: unknown } {
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    return { url, body: JSON.parse(init.body as string) };
  }

  it("sets a shortcut in the requester's own list and answers whose list the shell edited", async () => {
    const fetchMock = answerRequest(200, ANSWER);
    expect(await setOwnShortcut(named)).toEqual(ANSWER);
    expect(requestOf(fetchMock)).toEqual({ url: "/api/shortcuts/me", body: docs });
  });

  it("moves one of the requester's own shortcuts by its app and launch path", async () => {
    const fetchMock = answerRequest(200, ANSWER);
    expect(await moveOwnShortcut("docs", "new", { column: 1, row: 0 })).toEqual(ANSWER);
    expect(requestOf(fetchMock)).toEqual({
      url: "/api/shortcuts/me/move",
      body: { app: "docs", launch: "new", cell: { column: 1, row: 0 } },
    });
  });

  it("removes one of the requester's own shortcuts, and passes a refusal on with the shell's detail", async () => {
    const fetchMock = answerRequest(200, { person: "owner", shortcuts: [] });
    expect(await removeOwnShortcut("docs", "new")).toEqual({ person: "owner", shortcuts: [] });
    expect(requestOf(fetchMock)).toEqual({ url: "/api/shortcuts/me/remove", body: { app: "docs", launch: "new" } });

    answerRequest(404, { detail: "No shortcut for docs new" });
    const failure = await removeOwnShortcut("docs", "new").catch((error: unknown) => error);
    expect(failure).toBeInstanceOf(HttpError);
    expect((failure as Error).message).toBe("No shortcut for docs new");
  });
});

/** Answer every request with no content, as the routes that only record something do. */
function answerNoContent(): ReturnType<typeof vi.fn> {
  const fetchMock = vi.fn().mockImplementation(() => Promise.resolve(new Response(null, { status: 204 })));
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

describe("the client-activity log's reports", () => {
  it("closes a window naming the client that asked", async () => {
    const fetchMock = answerNoContent();
    await closeWindow("home", "win-9", "client-1");
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/desktops/home/windows/win-9/close");
    expect(JSON.parse(init.body as string)).toEqual({ client_id: "client-1" });
  });

  it("posts an onboarding report to its route under the reporting client", async () => {
    const fetchMock = answerNoContent();
    await reportOnboardingActivity("client-1", { kind: "tour_started", trigger: "launcher", cardId: "agent" });
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/onboarding-activity");
    expect(JSON.parse(init.body as string)).toEqual({
      kind: "tour_started",
      client_id: "client-1",
      trigger: "launcher",
      card_id: "agent",
    });
  });
});

describe("relayEmbedderMessage", () => {
  it("posts the message with whether a stopped app is started before its page is shown", async () => {
    const delivery = { app: "items", window_id: "win-5", has_no_desktop_window: false };
    const fetchMock = answerRequest(200, { type: "onboarding:show-checklist", deliveries: [delivery], detail: null });

    const relay = await relayEmbedderMessage("onboarding:show-checklist", "client-1", {}, "system_interface", true);

    expect(relay).toEqual({ deliveries: [delivery] });
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/embedder-messages");
    expect(JSON.parse(init.body as string)).toEqual({
      type: "onboarding:show-checklist",
      client_id: "client-1",
      payload: {},
      sender: "system_interface",
      is_app_started_first: true,
    });
  });
});

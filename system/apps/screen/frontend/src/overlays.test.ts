/** The overlays: a failure is the shared in-page failure state (our sentence, the service's text behind See details,
 *  Start or Try again, and the agent through the shell); the agent overlay names a page held for the human and offers to open or drop it (spec section
 *  4.2). */
import "@imbue/workspace-ui/src/testing/dom";
import m from "mithril";
import { describe, expect, it } from "vitest";

import { readFailure } from "@imbue/workspace-ui/src/models/failure";
import { drawnIcon } from "@imbue/workspace-ui/src/testing/icons";
import { Overlays, mayCancelPendingUrl } from "./overlays";
import type { FailureHost } from "./overlays";
import { fakeHost, shown } from "./testing/overlays";
import type { ControlDocument, NekoSessionAnswer, ScreenStateDocument } from "./state";

const OWNER: NekoSessionAnswer = { session_id: "s1", token: "tok-1", name: "Josh", is_owner: true };
const VISITOR: NekoSessionAnswer = { session_id: "s2", token: "tok-2", name: "Mia", is_owner: false };

function state(overrides: Partial<ScreenStateDocument>): ScreenStateDocument {
  return {
    lifecycle: "running",
    install_reason: null,
    install_failure: null,
    stop_reason: null,
    stop_cause: null,
    title: "Screen",
    video_id: "watch",
    control: {
      controller: "agent",
      human_pinned: false,
      human_session_id: null,
      human_name: null,
      agent_id: "chat-a",
      agent_name: "Alice",
      waiting: [],
      idle_seconds: 3,
      idle_release_seconds: 57,
    },
    screen_size: { width: 1280, height: 720, rate: 60 },
    chromium: { state: "running", name: "browser-1", pending_url: null },
    ...overrides,
  };
}

describe("Overlays", () => {
  it("dims the stage while an agent drives and hides the held-page line when none is held", () => {
    const overlays = new Overlays(
      () => undefined,
      () => undefined,
      () => undefined,
      () => undefined,
    );
    overlays.update(state({}), "connected", OWNER, null);
    const dim = overlays.dimElement;
    expect(dim.hidden).toBe(false);
    expect(dim.querySelector<HTMLElement>("[data-screen-pending-url]")?.hidden).toBe(true);
    expect(dim.querySelector<HTMLElement>("[data-screen-cancel-pending-url]")?.hidden).toBe(true);
    expect(dim.textContent).toContain("Alice has control");
    expect(dim.textContent).toContain("Take control");
    expect(dim.textContent).not.toContain("open it");
  });

  it("names the held page, relabels Take control, and Cancel asks the service to drop it", () => {
    let cancelled = 0;
    const overlays = new Overlays(
      () => undefined,
      () => undefined,
      () => {
        cancelled += 1;
      },
      () => undefined,
    );
    overlays.update(
      state({ chromium: { state: "running", name: "browser-1", pending_url: "http://localhost:3000/app" } }),
      "connected",
      OWNER,
      null,
    );
    const dim = overlays.dimElement;
    const pending = dim.querySelector<HTMLElement>("[data-screen-pending-url]");
    expect(pending?.hidden).toBe(false);
    expect(pending?.textContent).toContain("http://localhost:3000/app");
    expect(dim.textContent).toContain("Take control and open it");
    const cancel = dim.querySelector<HTMLButtonElement>("[data-screen-cancel-pending-url]");
    expect(cancel?.hidden).toBe(false);
    cancel?.click();
    expect(cancelled).toBe(1);
  });

  it("names the held page to a visitor who does not control and offers to open it, but not to drop it", () => {
    const overlays = new Overlays(
      () => undefined,
      () => undefined,
      () => undefined,
      () => undefined,
    );
    overlays.update(
      state({ chromium: { state: "running", name: "browser-1", pending_url: "http://localhost:3000/app" } }),
      "connected",
      VISITOR,
      null,
    );
    const dim = overlays.dimElement;
    expect(dim.querySelector<HTMLElement>("[data-screen-pending-url]")?.hidden).toBe(false);
    expect(dim.textContent).toContain("Take control and open it");
    expect(dim.querySelector<HTMLButtonElement>("[data-screen-cancel-pending-url]")?.hidden).toBe(true);
  });

  it("offers Cancel to the sessions the service lets drop a held page", () => {
    const agentDrives: ControlDocument = state({}).control;
    expect(mayCancelPendingUrl(agentDrives, OWNER)).toBe(true);
    expect(mayCancelPendingUrl(agentDrives, VISITOR)).toBe(false);
    expect(mayCancelPendingUrl(agentDrives, null)).toBe(false);
    const visitorControls: ControlDocument = {
      ...agentDrives,
      controller: "human",
      human_session_id: VISITOR.session_id,
      human_name: VISITOR.name,
      agent_id: null,
      agent_name: null,
    };
    expect(mayCancelPendingUrl(visitorControls, VISITOR)).toBe(true);
    expect(mayCancelPendingUrl(visitorControls, { ...VISITOR, session_id: "s3" })).toBe(false);
  });

  it("draws Connecting while no picture has shown, and nothing over a picture that dropped and is coming back", () => {
    const overlays = new Overlays(
      () => undefined,
      () => undefined,
      () => undefined,
      () => undefined,
    );
    overlays.update(state({}), "connecting", OWNER, null);
    expect(overlays.element.hidden).toBe(false);
    expect(overlays.element.textContent).toContain("Connecting to the Screen");
    overlays.update(state({}), "reconnecting", OWNER, null);
    expect(overlays.element.hidden).toBe(true);
    overlays.update(state({}), "connected", OWNER, null);
    expect(overlays.element.hidden).toBe(true);
  });

  it("lifts the dim once a human holds control, whatever is held", () => {
    const overlays = new Overlays(
      () => undefined,
      () => undefined,
      () => undefined,
      () => undefined,
    );
    const human = state({ chromium: { state: "running", name: "browser-1", pending_url: "http://localhost:1/" } });
    human.control = { ...human.control, controller: "human", human_session_id: "s1", human_name: "Josh" };
    overlays.update(human, "connected", OWNER, null);
    expect(overlays.dimElement.hidden).toBe(true);
  });
});

/** The buttons the shared failure state draws, by its markers: its lead action, the ask, and Report a bug. */
function failureButton(overlays: Overlays, marker: string): HTMLButtonElement | null {
  return overlays.element.querySelector<HTMLButtonElement>(`.failure-state button.${marker}`);
}

function overlaysWith(
  host: FailureHost | null,
  onStart: () => void = () => undefined,
  onReload: () => void = () => undefined,
): Overlays {
  const overlays = new Overlays(
    onStart,
    () => undefined,
    () => undefined,
    onReload,
  );
  if (host !== null) overlays.setHost(host);
  return overlays;
}

const STOPPED = { lifecycle: "stopped", screen_size: null } as const;
const CRASHED = state({ ...STOPPED, stop_reason: "screen-neko exited unexpectedly", stop_cause: "crashed" });

describe("Overlays for the stack's state", () => {
  it("says the Screen is still being set up, with what is missing behind See details and nothing to press", () => {
    const overlays = overlaysWith(fakeHost());
    overlays.update(
      state({ lifecycle: "installing", install_reason: "waiting for env-converge to install neko" }),
      "idle",
      null,
      null,
    );
    expect(shown(overlays)).toEqual({
      title: "The Screen is still being set up in this workspace.",
      body: "It starts on its own once it's ready; the first time can take a few minutes.",
      failure: null,
      details: "waiting for env-converge to install neko",
      buttons: [],
    });
  });

  it("offers only Start for a stop somebody asked for", () => {
    let starts = 0;
    const overlays = overlaysWith(fakeHost(), () => (starts += 1));
    overlays.update(
      state({ ...STOPPED, stop_reason: "Quit from the window menu", stop_cause: "requested" }),
      "idle",
      null,
      null,
    );
    expect(shown(overlays)).toEqual({
      title: "The Screen was stopped.",
      body: null,
      failure: null,
      details: "Quit from the window menu",
      buttons: ["Start"],
    });
    overlays.element.querySelector<HTMLButtonElement>("[data-screen-start]")?.click();
    expect(starts).toBe(1);
  });

  it("keeps a refused sign-in's reason behind See details while it retries", () => {
    const overlays = overlaysWith(fakeHost());
    overlays.update(
      state({ control: { ...state({}).control, controller: "nobody" } }),
      "idle",
      null,
      "HTTP 502\nneko refused the login: bad password",
    );
    expect(shown(overlays)).toEqual({
      title: "Couldn't connect to the Screen. Retrying…",
      body: null,
      failure: null,
      details: "HTTP 502\nneko refused the login: bad password",
      buttons: [],
    });
  });

  it("shows no agent dim before any state says an agent drives", () => {
    const overlays = overlaysWith(fakeHost());
    expect(overlays.dimElement.hidden).toBe(true);
  });
});

describe("Overlays for a failure, drawn as the shared failure state", () => {
  it("says a failed install could not be set up, the unit's output behind See details, and asks an agent", () => {
    const host = fakeHost();
    const overlays = overlaysWith(host);
    overlays.update(
      state({
        lifecycle: "installing",
        install_reason: "waiting for env-converge to install neko",
        install_failure:
          "env-converge ran system/scripts/env.d/2000-screen.sh in this boot and it failed (exit code 1)",
      }),
      "idle",
      null,
      null,
    );
    expect(shown(overlays)).toEqual({
      title: null,
      body: null,
      failure: "The Screen couldn't be set up in this workspace. Setup runs again the next time the workspace starts.",
      details:
        "waiting for env-converge to install neko\n" +
        "env-converge ran system/scripts/env.d/2000-screen.sh in this boot and it failed (exit code 1)",
      buttons: ["Ask an agent to fix this"],
    });
    failureButton(overlays, "ask-agent-to-fix")?.click();
    expect(host.started).toHaveLength(1);
    expect(host.started[0]).toMatch(
      /^Imbue Studio showed the user this failure: The Screen couldn't be set up in this workspace\.\n\n/,
    );
    expect(host.started[0]).toContain("2000-screen.sh in this boot and it failed (exit code 1)");
  });

  it("says a crash was unexpected and offers Start and an agent, the reason behind See details", () => {
    let starts = 0;
    const host = fakeHost();
    const overlays = overlaysWith(host, () => (starts += 1));
    overlays.update(CRASHED, "idle", null, null);
    expect(shown(overlays)).toEqual({
      title: null,
      body: null,
      failure: "The Screen stopped unexpectedly.",
      details: "screen-neko exited unexpectedly",
      buttons: ["Start", "Ask an agent to fix this"],
    });
    failureButton(overlays, "failure-state-action")?.click();
    expect(starts).toBe(1);
    failureButton(overlays, "ask-agent-to-fix")?.click();
    expect(host.started[0]).toContain("The Screen stopped unexpectedly.");
    expect(host.started[0]).toContain("screen-neko exited unexpectedly");
  });

  it("names low memory for a member the memory guard shed, and offers Start and an agent", () => {
    const overlays = overlaysWith(fakeHost());
    overlays.update({ ...CRASHED, stop_cause: "out_of_memory" }, "idle", null, null);
    expect(shown(overlays)).toMatchObject({
      failure: "The workspace ran low on memory, so the Screen was stopped to keep everything else running.",
      details: "screen-neko exited unexpectedly",
      buttons: ["Start", "Ask an agent to fix this"],
    });
  });

  it("says a start that failed with Try again, which starts the stack, and an agent", () => {
    let starts = 0;
    const host = fakeHost();
    const overlays = overlaysWith(host, () => (starts += 1));
    overlays.update(
      state({ ...STOPPED, stop_reason: "the stack did not start: neko never answered", stop_cause: "start_failed" }),
      "idle",
      null,
      null,
    );
    expect(shown(overlays)).toEqual({
      title: null,
      body: null,
      failure: "The Screen couldn't start. Try again.",
      details: "the stack did not start: neko never answered",
      buttons: ["Try again", "Ask an agent to fix this"],
    });
    failureButton(overlays, "failure-state-action")?.click();
    expect(starts).toBe(1);
    failureButton(overlays, "ask-agent-to-fix")?.click();
    expect(host.started[0]).toMatch(/^Imbue Studio showed the user this failure: The Screen couldn't start\.\n\n/);
    expect(host.started[0]).toContain("neko never answered");
  });

  it("names the Screen when its state got no answer, and Try again loads it again", () => {
    let reloads = 0;
    const overlays = overlaysWith(
      fakeHost(),
      () => undefined,
      () => (reloads += 1),
    );
    expect(shown(overlays).title).toBe("Loading the Screen");
    overlays.showLoadFailure(readFailure({ status: 0, body: null, rawText: "Failed to fetch", requestKind: "read" }));
    expect(shown(overlays)).toEqual({
      title: null,
      body: null,
      failure: "The Screen couldn't load. The workspace didn't answer. Try again in a moment.",
      details: "Failed to fetch",
      buttons: ["Try again"],
    });
    failureButton(overlays, "failure-state-action")?.click();
    expect(reloads).toBe(1);
  });

  it("offers Try again and an agent when the service failed to answer its state for no reason it gave", () => {
    const host = fakeHost();
    const overlays = overlaysWith(host);
    overlays.showLoadFailure(
      readFailure({ status: 500, body: null, rawText: "Internal Server Error", requestKind: "read" }),
    );
    expect(shown(overlays)).toMatchObject({
      failure: "The Screen couldn't load. Try again.",
      details: "HTTP 500\nInternal Server Error",
      buttons: ["Try again", "Ask an agent to fix this"],
    });
    failureButton(overlays, "ask-agent-to-fix")?.click();
    expect(host.started[0]).toMatch(/^Imbue Studio showed the user this failure: The Screen couldn't load\.\n\n/);
    expect(host.started[0]).toContain("HTTP 500\nInternal Server Error");
  });

  it("reads Asking an agent… until the shell answers, and draws nothing of a refused ask", async () => {
    const host = fakeHost();
    const overlays = overlaysWith(host);
    overlays.update(CRASHED, "idle", null, null);
    failureButton(overlays, "ask-agent-to-fix")?.click();
    m.redraw.sync();
    expect(shown(overlays).buttons).toEqual(["Start", "Asking an agent…"]);
    // A state that arrives while the shell is opening the chat leaves the press pending.
    overlays.update(CRASHED, "idle", null, null);
    expect(shown(overlays).buttons).toEqual(["Start", "Asking an agent…"]);

    host.answers[0]({
      isOpened: false,
      failure: { message: "Chat couldn't open that. Try again.", details: "HTTP 500\nboom", isHelpOwed: true },
    });
    await new Promise((resolve) => setTimeout(resolve, 0));
    m.redraw.sync();
    // The shell toasts a refused ask; the overlay goes back to what it offered.
    expect(shown(overlays)).toEqual({
      title: null,
      body: null,
      failure: "The Screen stopped unexpectedly.",
      details: "screen-neko exited unexpectedly",
      buttons: ["Start", "Ask an agent to fix this"],
    });
    expect(overlays.element.textContent).not.toContain("Chat couldn't open that.");
  });

  it("offers Report a bug, with its icon, in the agent's place only where no agent can be asked", () => {
    const host = fakeHost({ hasShell: false });
    const noAgent = overlaysWith(host);
    noAgent.update(CRASHED, "idle", null, null);
    expect(shown(noAgent).buttons).toEqual(["Start", "Report a bug"]);
    const report = failureButton(noAgent, "report-bug");
    expect(drawnIcon(report)).toBe("bug");
    report?.click();
    expect(host.reports).toEqual([
      { message: "The Screen stopped unexpectedly.", details: "screen-neko exited unexpectedly" },
    ]);
    const neither = overlaysWith(fakeHost({ hasShell: false, canReportBug: false }));
    neither.update(CRASHED, "idle", null, null);
    expect(shown(neither).buttons).toEqual(["Start"]);
    const unframed = overlaysWith(null);
    unframed.update(CRASHED, "idle", null, null);
    expect(shown(unframed).buttons).toEqual(["Start"]);
  });

  it("offers the agent once a handshake that came after the failure was drawn says a shell frames the page", () => {
    const isFramed = { value: false };
    const host = { ...fakeHost(), hasShell: () => isFramed.value, canReportBug: () => isFramed.value };
    const overlays = overlaysWith(host);
    overlays.showLoadFailure(
      readFailure({ status: 500, body: null, rawText: "Internal Server Error", requestKind: "read" }),
    );
    expect(shown(overlays).buttons).toEqual(["Try again"]);
    isFramed.value = true;
    m.redraw.sync();
    expect(shown(overlays).buttons).toEqual(["Try again", "Ask an agent to fix this"]);
  });
});

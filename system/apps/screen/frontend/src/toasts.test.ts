/** A failed Start is an action that failed: a lasting toast with See details and the agent, and the overlay that
 *  offered Start stays as it was. */
import "@imbue/workspace-ui/src/testing/dom";
import m from "mithril";
import { afterEach, describe, expect, it, vi } from "vitest";

import { Overlays } from "./overlays";
import type { ScreenStateDocument } from "./state";
import { fakeHost, shown } from "./testing/overlays";
import { ScreenToasts, pressStart } from "./toasts";

const QUIT: ScreenStateDocument = {
  lifecycle: "stopped",
  install_reason: null,
  install_failure: null,
  stop_reason: "Quit from the window menu",
  stop_cause: "requested",
  title: "Screen",
  video_id: "watch",
  control: {
    controller: "nobody",
    human_pinned: false,
    human_session_id: null,
    human_name: null,
    agent_id: null,
    agent_name: null,
    waiting: [],
    idle_seconds: null,
    idle_release_seconds: null,
  },
  screen_size: null,
  chromium: { state: "absent", name: null, pending_url: null },
};

/** The service answering ``/api/start`` with ``status`` and ``body``. */
function startAnswers(status: number, body: unknown): void {
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string) =>
      Promise.resolve(
        url === "/api/start"
          ? new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } })
          : new Response("", { status: 404 }),
      ),
    ),
  );
}

/** A stopped overlay whose Start presses the way the viewer does, and the toasts it raises. */
function stoppedScreen(host: ReturnType<typeof fakeHost>): { overlays: Overlays; toasts: ScreenToasts } {
  const toasts = new ScreenToasts();
  toasts.setHost(host);
  const overlays = new Overlays(
    () => void pressStart(toasts, QUIT.stop_reason),
    () => undefined,
    () => undefined,
    () => undefined,
  );
  overlays.setHost(host);
  overlays.update(QUIT, "idle", null, null);
  return { overlays, toasts };
}

async function raisedToast(toasts: ScreenToasts): Promise<HTMLElement> {
  return vi.waitFor(() => {
    m.redraw.sync();
    const toast = toasts.element.querySelector<HTMLElement>("[data-toast]");
    if (toast === null) throw new Error("no toast yet");
    return toast;
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("A Start the service fails", () => {
  it("raises a lasting toast with See details and the agent, and leaves the stopped overlay as it was", async () => {
    startAnswers(500, { detail: "supervisord refused the start" });
    const host = fakeHost();
    const { overlays, toasts } = stoppedScreen(host);
    const before = shown(overlays);

    overlays.element.querySelector<HTMLButtonElement>("[data-screen-start]")?.click();
    const toast = await raisedToast(toasts);

    expect(toast.classList.contains("toast--lasting")).toBe(true);
    expect(toast.querySelector(".toast-message")?.textContent).toBe("The Screen couldn't start. Try again.");
    expect(toast.querySelector(".see-details pre")?.textContent).toBe("HTTP 500\nsupervisord refused the start");
    expect(Array.from(toast.querySelectorAll(".toast-action"), (button) => button.textContent)).toEqual([
      "Ask an agent to fix this",
    ]);
    expect(shown(overlays)).toEqual(before);

    toast.querySelector<HTMLButtonElement>(".toast-action.ask-agent-to-fix")?.click();
    expect(host.started).toHaveLength(1);
    expect(host.started[0]).toMatch(/^Imbue Studio showed the user this failure: The Screen couldn't start\.\n\n/);
    expect(host.started[0]).toContain("HTTP 500\nsupervisord refused the start\nQuit from the window menu");
  });

  it("offers no agent for a Start refused by a rule the service gave a reason for", async () => {
    startAnswers(409, { detail: "the stack is stopping" });
    const { overlays, toasts } = stoppedScreen(fakeHost());

    overlays.element.querySelector<HTMLButtonElement>("[data-screen-start]")?.click();
    const toast = await raisedToast(toasts);

    expect(toast.querySelector(".toast-message")?.textContent).toBe("The Screen couldn't start.");
    expect(toast.querySelector(".see-details pre")?.textContent).toBe("HTTP 409\nthe stack is stopping");
    expect(toast.querySelector(".toast-action")).toBeNull();
  });
});

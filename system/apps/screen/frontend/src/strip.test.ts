/** The strip's media-path row (spec section 5.4): the loud alert with Retry while the picture is the screencast, the
 *  quiet status line otherwise, and the Details toggle. */
import { afterEach, describe, expect, it, vi } from "vitest";

import type { ControlDocument } from "./state";
import { Strip } from "./strip";

const NOBODY: ControlDocument = {
  controller: "nobody",
  human_pinned: false,
  human_session_id: null,
  human_name: null,
  agent_id: null,
  agent_name: null,
  waiting: [],
  idle_seconds: null,
  idle_release_seconds: null,
};

function build() {
  const onRetry = vi.fn();
  const onToggleDetails = vi.fn();
  const strip = new Strip({
    onTakeControl: () => undefined,
    onReturnControl: () => undefined,
    pointerLockButton: document.createElement("button"),
    onToggleAudio: () => undefined,
    onRetry,
    onToggleDetails,
  });
  document.body.append(strip.element);
  const alert = strip.element.querySelector<HTMLElement>("[data-screen-alert]");
  const status = strip.element.querySelector<HTMLElement>(".screen-strip__status");
  const retry = strip.element.querySelector<HTMLButtonElement>("[data-screen-retry]");
  const details = strip.element.querySelector<HTMLButtonElement>("[data-screen-details]");
  if (!alert || !status || !retry || !details) throw new Error("the strip is missing a media-path control");
  return { strip, alert, status, retry, details, onRetry, onToggleDetails };
}

afterEach(() => {
  document.body.replaceChildren();
});

describe("Strip", () => {
  it("shows the loud alert in place of the quiet line while the picture is the screencast", () => {
    const { strip, alert, status } = build();
    strip.update(NOBODY, "s1", false, "connecting", null);
    expect(alert.hidden).toBe(true);
    expect(status.textContent).toBe("Connecting");

    strip.update(NOBODY, "s1", false, "screencast", null);
    expect(alert.hidden).toBe(false);
    expect(alert.textContent).toContain("Low-quality picture");
    expect(alert.textContent).toContain("Retry now");
    expect(status.textContent).toBe("");

    strip.update(NOBODY, "s1", false, "connected", null);
    expect(alert.hidden).toBe(true);
    expect(status.textContent).toBe("");
  });

  it("keeps a refused verb's reason on the quiet line beside the alert", () => {
    const { strip, alert, status } = build();
    strip.update(NOBODY, "s1", false, "screencast", "the human has control");
    expect(alert.hidden).toBe(false);
    expect(status.textContent).toBe("the human has control");
    // The reason is a warning chip for its moment, and the quiet line goes back to plain text after it.
    expect(status.classList.contains("badge")).toBe(true);
    expect(status.classList.contains("bg-warning-subtle-surface")).toBe(true);
    strip.update(NOBODY, "s1", false, "connecting", null);
    expect(status.classList.contains("badge")).toBe(false);
    expect(status.classList.contains("screen-strip__status")).toBe(true);
  });

  it("Retry now asks for another try", () => {
    const { strip, retry, onRetry } = build();
    strip.update(NOBODY, "s1", false, "screencast", null);
    retry.click();
    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  it("Details toggles open and closed, saying so on the button", () => {
    const { details, onToggleDetails } = build();
    expect(details.getAttribute("aria-pressed")).toBe("false");
    details.click();
    expect(details.getAttribute("aria-pressed")).toBe("true");
    expect(details.classList.contains("bg-fill-selected")).toBe(true);
    details.click();
    expect(details.getAttribute("aria-pressed")).toBe("false");
    expect(details.classList.contains("bg-fill-selected")).toBe(false);
    expect(onToggleDetails.mock.calls).toEqual([[true], [false]]);
  });
});

describe("Strip after a handoff", () => {
  const handedOff: ControlDocument = { ...NOBODY, controller: "human", human_pinned: true, waiting: ["Alice"] };

  it("names the handoff and offers Take control and, to the owner, Give control back", () => {
    const { strip } = build();
    strip.update(handedOff, "s1", true, "connected", null);
    expect(strip.element.textContent).toContain("Control: Handed to you");
    expect(strip.element.querySelector<HTMLElement>("[data-screen-take-control]")?.hidden).toBe(false);
    expect(strip.element.querySelector<HTMLElement>("[data-screen-return-control]")?.hidden).toBe(false);
  });

  it("keeps Give control back from a visitor who has not claimed the handoff", () => {
    const { strip } = build();
    strip.update(handedOff, "s1", false, "connected", null);
    expect(strip.element.querySelector<HTMLElement>("[data-screen-return-control]")?.hidden).toBe(true);
  });
});

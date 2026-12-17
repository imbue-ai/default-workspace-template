/** The strip's media-path row (spec section 5.4): the loud alert with Retry while the picture is the screencast, the
 *  quiet status line otherwise, and the Details toggle; and the strip as the banner over the stage (``strip=off``). */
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
    isBanner: false,
  });
  document.body.append(strip.element);
  const alert = strip.element.querySelector<HTMLElement>("[data-screen-alert]");
  const status = strip.element.querySelector<HTMLElement>(".screen-strip__status");
  const retry = strip.element.querySelector<HTMLButtonElement>("[data-screen-retry]");
  const details = strip.element.querySelector<HTMLButtonElement>("[data-screen-details]");
  if (!alert || !status || !retry || !details) throw new Error("the strip is missing a media-path control");
  return { strip, alert, status, retry, details, onRetry, onToggleDetails };
}

/** The strip as the banner over the stage (``strip=off``), inside a stand-in for the stage that records what
 *  reaches it. */
function buildBanner() {
  const onRetry = vi.fn();
  const onToggleAudio = vi.fn();
  const strip = new Strip({
    onTakeControl: () => undefined,
    onReturnControl: () => undefined,
    pointerLockButton: document.createElement("button"),
    onToggleAudio,
    onRetry,
    onToggleDetails: () => undefined,
    isBanner: true,
  });
  const stage = document.createElement("div");
  const reachedStage: string[] = [];
  for (const type of ["pointerdown", "pointerup", "mousedown", "mouseup", "wheel"]) {
    stage.addEventListener(type, (event) => reachedStage.push(event.type));
  }
  stage.append(strip.element);
  document.body.append(stage);
  const alert = strip.element.querySelector<HTMLElement>("[data-screen-alert]");
  const status = strip.element.querySelector<HTMLElement>(".screen-strip__status");
  const retry = strip.element.querySelector<HTMLButtonElement>("[data-screen-retry]");
  const mute = strip.element.querySelector<HTMLButtonElement>("[data-screen-mute]");
  if (!alert || !status || !retry || !mute) throw new Error("the banner is missing a control");
  return { strip, alert, status, retry, mute, onRetry, onToggleAudio, reachedStage };
}

const QUIET_BANNER_CLASS = "screen-strip--banner-quiet";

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

  it("says on the quiet line that a dropped picture is coming back", () => {
    const { strip, alert, status } = build();
    strip.update(NOBODY, "s1", false, "reconnecting", null);
    expect(alert.hidden).toBe(true);
    expect(status.textContent).toBe("Reconnecting to the screen");
    expect(status.dataset.screenStreamStatus).toBe("reconnecting");
  });

  it("keeps a refused verb's reason on the quiet line beside the alert", () => {
    const { strip, alert, status } = build();
    strip.update(NOBODY, "s1", false, "screencast", "the human has control");
    expect(alert.hidden).toBe(false);
    expect(status.textContent).toBe("the human has control");
    // The reason is a warning chip for its moment, and the quiet line goes back to plain text after it.
    expect(status.classList.contains("badge")).toBe(true);
    expect(status.classList.contains("bg-surface-warning")).toBe(true);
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
    expect(details.classList.contains("bg-surface-selected")).toBe(true);
    details.click();
    expect(details.getAttribute("aria-pressed")).toBe("false");
    expect(details.classList.contains("bg-surface-selected")).toBe(false);
    expect(onToggleDetails.mock.calls).toEqual([[true], [false]]);
  });
});

describe("Strip before any state", () => {
  it("offers neither Take control nor Give control back", () => {
    const { strip } = build();
    expect(strip.element.querySelector<HTMLElement>("[data-screen-take-control]")?.hidden).toBe(true);
    expect(strip.element.querySelector<HTMLElement>("[data-screen-return-control]")?.hidden).toBe(true);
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

describe("Strip as the banner (strip=off)", () => {
  it("carries the mute control, the alert and the notices, and none of the control row", () => {
    const { strip } = buildBanner();
    expect(strip.element.classList.contains("screen-strip--banner")).toBe(true);
    expect(strip.element.querySelector("[data-screen-controller]")).toBeNull();
    expect(strip.element.querySelector("[data-screen-take-control]")).toBeNull();
    expect(strip.element.querySelector("[data-screen-return-control]")).toBeNull();
    expect(strip.element.querySelector("[data-screen-details]")).toBeNull();
  });

  it("always offers the mute control, which says whether the sound is on", () => {
    const { strip, mute, onToggleAudio } = buildBanner();
    expect(strip.element.hidden).toBe(false);
    expect(mute.hidden).toBe(false);
    expect(mute.textContent).toBe("Unmute");
    expect(mute.getAttribute("aria-pressed")).toBe("false");

    mute.click();
    expect(onToggleAudio).toHaveBeenCalledTimes(1);
    strip.setAudioEnabled(true);
    expect(mute.textContent).toBe("Mute");
    expect(mute.getAttribute("aria-pressed")).toBe("true");

    strip.update(NOBODY, "s1", false, "connected", null);
    expect(strip.element.hidden).toBe(false);
    expect(mute.hidden).toBe(false);
  });

  it("shows its alert and its line only while the screencast alert, a notice or a transient line applies", () => {
    const { strip, alert, status, retry, onRetry } = buildBanner();
    expect(alert.hidden).toBe(true);
    expect(status.hidden).toBe(true);
    expect(strip.element.classList.contains(QUIET_BANNER_CLASS)).toBe(true);

    strip.update(NOBODY, "s1", false, "connecting", null);
    expect(status.hidden).toBe(true);
    expect(strip.element.classList.contains(QUIET_BANNER_CLASS)).toBe(true);

    strip.update(NOBODY, "s1", false, "screencast", null);
    expect(alert.hidden).toBe(false);
    expect(alert.textContent).toContain("Low-quality picture");
    expect(status.hidden).toBe(true);
    expect(strip.element.classList.contains(QUIET_BANNER_CLASS)).toBe(false);
    retry.click();
    expect(onRetry).toHaveBeenCalledTimes(1);

    strip.update(NOBODY, "s1", false, "connected", "the human has control");
    expect(alert.hidden).toBe(true);
    expect(status.hidden).toBe(false);
    expect(status.textContent).toBe("the human has control");
    expect(strip.element.classList.contains(QUIET_BANNER_CLASS)).toBe(false);

    strip.update(NOBODY, "s1", false, "connected", null);
    expect(status.hidden).toBe(true);
    expect(strip.element.classList.contains(QUIET_BANNER_CLASS)).toBe(true);

    strip.showStatus("Saved to the Screen's desktop");
    expect(status.hidden).toBe(false);
    expect(strip.element.classList.contains(QUIET_BANNER_CLASS)).toBe(false);
    strip.showStatus("");
    expect(status.hidden).toBe(true);
    expect(strip.element.classList.contains(QUIET_BANNER_CLASS)).toBe(true);
  });

  it("shows that a dropped picture is coming back, the one quiet status it does not leave to the overlays", () => {
    const { strip, alert, status } = buildBanner();
    strip.update(NOBODY, "s1", false, "reconnecting", null);
    expect(alert.hidden).toBe(true);
    expect(status.hidden).toBe(false);
    expect(status.textContent).toBe("Reconnecting to the screen");
    expect(strip.element.classList.contains(QUIET_BANNER_CLASS)).toBe(false);
    strip.update(NOBODY, "s1", false, "connected", null);
    expect(status.hidden).toBe(true);
    expect(strip.element.classList.contains(QUIET_BANNER_CLASS)).toBe(true);
  });

  it("keeps a press on it from reaching the stage as input, while its buttons still answer", () => {
    const { strip, mute, retry, onRetry, onToggleAudio, reachedStage } = buildBanner();
    strip.update(NOBODY, "s1", false, "screencast", null);
    for (const type of ["pointerdown", "pointerup"]) {
      mute.dispatchEvent(new PointerEvent(type, { pointerType: "touch", bubbles: true, cancelable: true }));
    }
    for (const type of ["mousedown", "mouseup"]) {
      retry.dispatchEvent(new MouseEvent(type, { bubbles: true, cancelable: true }));
    }
    mute.dispatchEvent(new WheelEvent("wheel", { deltaY: 40, bubbles: true, cancelable: true }));
    expect(reachedStage).toEqual([]);

    mute.click();
    retry.click();
    expect(onToggleAudio).toHaveBeenCalledTimes(1);
    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  it("keeps back the release of a press that began on it, wherever the pointer is let go", () => {
    const { strip, mute, reachedStage } = buildBanner();
    const stage = strip.element.parentElement;
    if (!stage) throw new Error("the banner is not in a stage");
    mute.dispatchEvent(new MouseEvent("mousedown", { bubbles: true }));
    stage.dispatchEvent(new MouseEvent("mouseup", { bubbles: true }));
    expect(reachedStage).toEqual([]);
    // The next press is the stage's own, from its press to its release.
    stage.dispatchEvent(new MouseEvent("mousedown", { bubbles: true }));
    stage.dispatchEvent(new MouseEvent("mouseup", { bubbles: true }));
    expect(reachedStage).toEqual(["mousedown", "mouseup"]);
  });

  it("lets through the release of a press that began on the stage, so no button stays down on the Screen", () => {
    const { strip, mute, reachedStage } = buildBanner();
    const stage = strip.element.parentElement;
    if (!stage) throw new Error("the banner is not in a stage");
    stage.dispatchEvent(new MouseEvent("mousedown", { bubbles: true }));
    mute.dispatchEvent(new MouseEvent("mouseup", { bubbles: true }));
    expect(reachedStage).toEqual(["mousedown", "mouseup"]);
  });

  it("lets a press on the control row above the stage bubble as any other", () => {
    const { strip } = build();
    const seen: string[] = [];
    document.body.addEventListener("mousedown", (event) => seen.push(event.type), { once: true });
    strip.element.dispatchEvent(new MouseEvent("mousedown", { bubbles: true }));
    expect(seen).toEqual(["mousedown"]);
  });
});

describe("the banner's mute control in a sign-in frame", () => {
  it("is hidden when told, and shown again when the browser refused to play with sound", () => {
    const { strip, mute } = buildBanner();
    strip.setMuteControlShown(false);
    expect(mute.hidden).toBe(true);
    strip.setMuteControlShown(true);
    strip.setAudioEnabled(false);
    expect(mute.hidden).toBe(false);
    expect(mute.textContent).toBe("Unmute");
  });
});

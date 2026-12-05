/** The strip above the stage (spec sections 4.2, 4.3 and 5.4): who has control, Take control, Give control back, the
 *  queue, the media path's status (loud when the picture is the screencast, with Retry), a Details toggle for the
 *  path's particulars, the mute control (audio is off per session until unmuted), and the pointer-lock control where
 *  it applies (spec section 12). As a banner (the viewer's ``strip=off``, section 4.2) it sits over the stage and
 *  carries the alert with Retry and the notices while they apply, and the mute control once the viewer shows it (a
 *  sign-in frame starts with audio on and hides it until the browser refused to play with sound, section 8.3). */

import type { ControlDocument } from "./state";
import { describeController, isOwnSessionController, isUnclaimedHandoff } from "./state";
import type { StreamStatus } from "./webrtc";

/** What the strip says about the media path (spec sections 4.2 and 5.4). */
export function describeStreamStatus(status: StreamStatus): string {
  switch (status) {
    case "connected":
    case "idle":
      return "";
    case "connecting":
      return "Connecting";
    case "reconnecting":
      return "Reconnecting to the screen";
    case "screencast":
      return "Low-quality picture: no direct or relay path connected. Retrying.";
    case "failed":
      return "The stream could not connect";
  }
}

export interface StripActions {
  onTakeControl: () => void;
  onReturnControl: () => void;
  /** The pointer-lock control's button, offered while this human holds control. */
  pointerLockButton: HTMLButtonElement;
  onToggleAudio: () => void;
  /** Another WebRTC try from the screencast, now. */
  onRetry: () => void;
  /** The Details panel opened (true) or closed. */
  onToggleDetails: (isOpen: boolean) => void;
  /** Whether the strip is the banner over the stage rather than the control row above it. */
  isBanner: boolean;
}

/** What the stage the banner sits over would send to the Screen as input, were it to see them on the banner. A
 *  press's release is held back with it, wherever it lands; a release whose press began on the stage is not, or the
 *  Screen's button would stay down. A key is not among them: the stage hears keys before the banner does, so one
 *  pressed with a banner button focused is the Screen's. */
const STAGE_MOTION_EVENTS = ["pointermove", "mousemove", "wheel", "contextmenu"] as const;
const STAGE_PRESS_EVENTS = [
  { press: "pointerdown", releases: ["pointerup", "pointercancel"] },
  { press: "mousedown", releases: ["mouseup"] },
] as const;

/** Keep what is done on ``banner`` from reaching the stage as input, a finger's press above all: the stage
 *  captures one, and the banner's button would then never see its click. */
function keepInputFromStage(banner: HTMLElement): void {
  const stop = (event: Event) => event.stopPropagation();
  for (const type of STAGE_MOTION_EVENTS) banner.addEventListener(type, stop);
  for (const { press, releases } of STAGE_PRESS_EVENTS) {
    let isReleaseAwaited = false;
    const onRelease = (event: Event) => {
      event.stopPropagation();
      isReleaseAwaited = false;
      for (const type of releases) window.removeEventListener(type, onRelease, true);
    };
    banner.addEventListener(press, (event) => {
      event.stopPropagation();
      if (isReleaseAwaited) return;
      isReleaseAwaited = true;
      for (const type of releases) window.addEventListener(type, onRelease, true);
    });
  }
}

export class Strip {
  readonly element = document.createElement("div");
  private readonly who = document.createElement("span");
  private readonly waiting = document.createElement("span");
  private readonly status = document.createElement("span");
  private readonly alert = document.createElement("span");
  private readonly alertText = document.createElement("span");
  private readonly retryButton = document.createElement("button");
  private readonly detailsButton = document.createElement("button");
  private readonly takeButton = document.createElement("button");
  private readonly returnButton = document.createElement("button");
  private readonly muteButton = document.createElement("button");
  private readonly isBanner: boolean;
  private transientStatus = "";
  private streamStatusText = "";
  private isDetailsOpen = false;

  constructor(actions: StripActions) {
    this.isBanner = actions.isBanner;
    this.element.className = this.isBanner ? "screen-strip screen-strip--banner" : "screen-strip";
    this.element.dataset.screenStrip = "true";
    this.who.className = "screen-strip__who";
    this.who.dataset.screenController = "true";
    this.waiting.className = "screen-strip__waiting";
    this.status.className = "screen-strip__status";
    this.alert.className = "screen-strip__alert";
    this.alert.dataset.screenAlert = "true";
    this.alert.hidden = true;
    this.alertText.className = "screen-strip__alert-text";
    this.retryButton.className = "screen-button screen-button--alert";
    this.retryButton.textContent = "Retry now";
    this.retryButton.dataset.screenRetry = "true";
    this.retryButton.addEventListener("click", () => actions.onRetry());
    this.alert.append(this.alertText, this.retryButton);
    this.detailsButton.className = "screen-button screen-button--quiet";
    this.detailsButton.textContent = "Details";
    this.detailsButton.title = "How this window is connected to the Screen";
    this.detailsButton.dataset.screenDetails = "true";
    this.detailsButton.setAttribute("aria-pressed", "false");
    this.detailsButton.addEventListener("click", () => {
      this.isDetailsOpen = !this.isDetailsOpen;
      this.detailsButton.setAttribute("aria-pressed", String(this.isDetailsOpen));
      actions.onToggleDetails(this.isDetailsOpen);
    });
    this.takeButton.className = "screen-button screen-button--primary";
    this.takeButton.textContent = "Take control";
    this.takeButton.dataset.screenTakeControl = "true";
    this.takeButton.addEventListener("click", () => actions.onTakeControl());
    this.returnButton.className = "screen-button";
    this.returnButton.textContent = "Give control back";
    this.returnButton.dataset.screenReturnControl = "true";
    this.returnButton.addEventListener("click", () => actions.onReturnControl());
    this.muteButton.className = "screen-button screen-button--mute";
    this.muteButton.dataset.screenMute = "true";
    this.muteButton.addEventListener("click", () => actions.onToggleAudio());
    this.setAudioEnabled(false);
    if (this.isBanner) {
      this.element.append(this.alert, this.status, this.muteButton);
      keepInputFromStage(this.element);
      this.syncBanner();
      return;
    }
    this.element.append(
      this.who,
      this.waiting,
      this.alert,
      this.status,
      this.detailsButton,
      actions.pointerLockButton,
      this.takeButton,
      this.returnButton,
      this.muteButton,
    );
  }

  /** Whether the mute control is offered at all. A sign-in frame starts with audio on and hides it, until the
   *  browser refuses to play with sound and the person needs a way to turn it on. */
  setMuteControlShown(isShown: boolean): void {
    this.muteButton.hidden = !isShown;
  }

  setAudioEnabled(isEnabled: boolean): void {
    this.muteButton.textContent = isEnabled ? "Mute" : "Unmute";
    this.muteButton.setAttribute("aria-pressed", String(isEnabled));
    this.muteButton.title = isEnabled
      ? "Mute the Screen's audio for this window"
      : "Play the Screen's audio in this window";
  }

  /** A transient line (a clipboard or drop result) shown in place of the stream status; "" clears it. */
  showStatus(message: string): void {
    this.transientStatus = message;
    this.status.textContent = message || this.streamStatusText;
    this.syncBanner();
  }

  /** The banner's line shows while it has something to say (a notice or transient line), as its alert does; with
   *  neither, the banner is the mute control alone and draws itself fainter. */
  private syncBanner(): void {
    if (!this.isBanner) return;
    this.status.hidden = !this.status.textContent;
    this.element.classList.toggle("screen-strip--banner-quiet", this.alert.hidden && this.status.hidden);
  }

  update(
    control: ControlDocument,
    ownSessionId: string | null,
    isOwner: boolean,
    streamStatus: StreamStatus,
    notice: string | null,
  ): void {
    const isOwn = isOwnSessionController(control, ownSessionId);
    this.who.textContent = `Control: ${describeController(control, ownSessionId)}`;
    this.waiting.textContent = control.waiting.length > 0 ? `Waiting: ${control.waiting.join(", ")}` : "";
    // The screencast's status is the alert, in the same row, loud and with Retry; the other statuses are the quiet
    // line. A refused verb's reason takes the quiet line's place for a moment, so a click that did nothing says
    // why; otherwise a transient line (a clipboard or drop result) stands in for the stream status.
    const isScreencast = streamStatus === "screencast";
    this.alert.hidden = !isScreencast;
    this.alertText.textContent = isScreencast ? describeStreamStatus(streamStatus) : "";
    // The banner leaves the quiet statuses to the overlays, which say the same over the stage, except the one the
    // overlays do not draw: a dropped picture keeps its last frame, and this line over it says it is coming back.
    const isQuietLineShown = !this.isBanner || streamStatus === "reconnecting";
    this.streamStatusText = isScreencast || !isQuietLineShown ? "" : describeStreamStatus(streamStatus);
    this.status.textContent = notice ?? (this.transientStatus || this.streamStatusText);
    this.status.classList.toggle("screen-strip__status--notice", notice !== null);
    this.status.dataset.screenStreamStatus = streamStatus;
    this.takeButton.hidden = isOwn || ownSessionId === null;
    // Giving control back is offered when this human holds it and an agent waits to resume, and to the owner
    // for a handoff nobody has claimed, so the agent can be resumed without first taking the Screen.
    const mayGiveBack = isOwn || (isUnclaimedHandoff(control) && isOwner && ownSessionId !== null);
    this.returnButton.hidden = !(mayGiveBack && control.waiting.length > 0);
    this.syncBanner();
  }
}

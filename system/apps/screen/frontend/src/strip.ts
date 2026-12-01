/** The strip above the stage (spec sections 4.2, 4.3 and 5.4): who has control, Take control, Give control back, the
 *  queue, the media path's status (loud when the picture is the screencast, with Retry), a Details toggle for the
 *  path's particulars, the mute control (audio is off per session until unmuted), and the pointer-lock control where
 *  it applies (spec section 12). */

import { buttonClass, type ButtonVariant } from "@imbue/workspace-ui/src/components/Button";
import { badgeClass } from "@imbue/workspace-ui/src/components/Badge";
import { setHoverTooltip } from "@imbue/workspace-ui/src/components/hoverTooltip";
import { TOOLBAR_CLASS } from "@imbue/workspace-ui/src/components/page";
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
    case "screencast":
      return "Low-quality picture: no direct or relay path connected. Retrying.";
    case "failed":
      return "The stream could not connect";
  }
}

// The strip is a page toolbar. Its height is fixed: the stage under it is what sizes the Screen (spec section 7.2),
// so a control or the alert coming and going must never move it. `screen-strip*` classes are bare markers.
const STRIP_CLASS = `screen-strip ${TOOLBAR_CLASS} h-10 border-b border-subtle`;
const STATUS_CLASS = "screen-strip__status type-caption whitespace-nowrap text-content-secondary";
// A refused verb's reason: a warning chip in the status's place, for a moment.
const NOTICE_CLASS = badgeClass("warning", { extra: "screen-strip__status screen-strip__status--notice" });
// The screencast alert: a danger banner, compact enough to sit in the toolbar's row with its Retry. The shared
// banner's padding would make the fixed-height row overflow, so it is composed here from the
// banner's own tokens.
const ALERT_CLASS =
  "screen-strip__alert inline-flex h-8 items-center gap-2 rounded-lg bg-danger-subtle-surface py-0.5 pr-0.5 pl-3 " +
  "type-body whitespace-nowrap text-danger-subtle-content";

/** A strip button's classes: small, `selected` for a toggle that is on. */
export function stripButtonClass(variant: ButtonVariant, isSelected = false, extra = ""): string {
  return buttonClass(variant, { sm: true, selected: isSelected, extra });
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
  private transientStatus = "";
  private streamStatusText = "";
  private isDetailsOpen = false;

  constructor(actions: StripActions) {
    this.element.className = STRIP_CLASS;
    this.element.dataset.screenStrip = "true";
    this.who.className = "screen-strip__who min-w-0 flex-1 truncate pr-2 type-body text-content";
    this.who.dataset.screenController = "true";
    this.waiting.className = "screen-strip__waiting pr-2 type-body whitespace-nowrap text-content-secondary";
    this.status.className = STATUS_CLASS;
    this.alert.className = ALERT_CLASS;
    this.alert.dataset.screenAlert = "true";
    this.alert.hidden = true;
    this.alertText.className = "screen-strip__alert-text";
    this.retryButton.className = stripButtonClass("destructive");
    this.retryButton.textContent = "Retry now";
    this.retryButton.dataset.screenRetry = "true";
    this.retryButton.addEventListener("click", () => actions.onRetry());
    this.alert.append(this.alertText, this.retryButton);
    this.detailsButton.className = stripButtonClass("ghost");
    this.detailsButton.textContent = "Details";
    setHoverTooltip(this.detailsButton, "How this window is connected to the Screen");
    this.detailsButton.dataset.screenDetails = "true";
    this.detailsButton.setAttribute("aria-pressed", "false");
    this.detailsButton.addEventListener("click", () => {
      this.isDetailsOpen = !this.isDetailsOpen;
      this.detailsButton.setAttribute("aria-pressed", String(this.isDetailsOpen));
      this.detailsButton.className = stripButtonClass("ghost", this.isDetailsOpen);
      actions.onToggleDetails(this.isDetailsOpen);
    });
    this.takeButton.className = stripButtonClass("primary");
    this.takeButton.textContent = "Take control";
    this.takeButton.dataset.screenTakeControl = "true";
    this.takeButton.addEventListener("click", () => actions.onTakeControl());
    this.returnButton.className = stripButtonClass("secondary");
    this.returnButton.textContent = "Give control back";
    this.returnButton.dataset.screenReturnControl = "true";
    this.returnButton.addEventListener("click", () => actions.onReturnControl());
    this.muteButton.dataset.screenMute = "true";
    this.muteButton.addEventListener("click", () => actions.onToggleAudio());
    this.setAudioEnabled(false);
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

  setAudioEnabled(isEnabled: boolean): void {
    this.muteButton.textContent = isEnabled ? "Mute" : "Unmute";
    this.muteButton.setAttribute("aria-pressed", String(isEnabled));
    // A width of its own, so the toolbar does not shift as the label flips between Mute and Unmute.
    this.muteButton.className = stripButtonClass("ghost", isEnabled, "min-w-22");
    setHoverTooltip(
      this.muteButton,
      isEnabled ? "Mute the Screen's audio for this window" : "Play the Screen's audio in this window",
    );
  }

  /** A transient line (a clipboard or drop result) shown in place of the stream status; "" clears it. */
  showStatus(message: string): void {
    this.transientStatus = message;
    this.status.textContent = message || this.streamStatusText;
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
    this.streamStatusText = isScreencast ? "" : describeStreamStatus(streamStatus);
    this.status.textContent = notice ?? (this.transientStatus || this.streamStatusText);
    this.status.className = notice !== null ? NOTICE_CLASS : STATUS_CLASS;
    this.status.dataset.screenStreamStatus = streamStatus;
    this.takeButton.hidden = isOwn || ownSessionId === null;
    // Giving control back is offered when this human holds it and an agent waits to resume, and to the owner
    // for a handoff nobody has claimed, so the agent can be resumed without first taking the Screen.
    const mayGiveBack = isOwn || (isUnclaimedHandoff(control) && isOwner && ownSessionId !== null);
    this.returnButton.hidden = !(mayGiveBack && control.waiting.length > 0);
  }
}

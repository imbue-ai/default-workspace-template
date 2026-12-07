/** The overlays over the stage: installing, starting, connecting, stopped (with Start), and the agent dim, which
 *  also names a page the human asked to open while the agent drives (spec section 4.2): Take control opens it,
 *  Cancel drops it, offered to the sessions the service lets drop it. A picture that was shown and then dropped
 *  (the stream's ``reconnecting``) keeps its last frame in view with no overlay: the strip says what is happening. */

import { buttonClass } from "@imbue/workspace-ui/src/components/Button";
import type { ControlDocument, NekoSessionAnswer, ScreenStateDocument } from "./state";
import { isOwnSessionController } from "./state";
import type { StreamStatus } from "./webrtc";

/** Whether the service lets this session drop a held page: the session in control, or the owner's. */
export function mayCancelPendingUrl(control: ControlDocument, session: NekoSessionAnswer | null): boolean {
  if (session === null) return false;
  return session.is_owner || isOwnSessionController(control, session.session_id);
}

// Both overlays sit on the dark stage, so they read in the inverse family. The cover hides a stage with no picture
// yet; the dim lies over the live picture, so its words carry the legibility shadow, and only its buttons take
// pointer input (the rest passes through to nothing: the agent has control). Their main action is the light
// solid button, the one that stands out on a dark surface; the dim's Cancel is the dark solid one, which still
// holds over a bright picture. `screen-overlay*` classes are bare markers.
const COVER_CLASS =
  "screen-overlay absolute inset-0 flex flex-col items-center justify-center gap-4 bg-inverse-surface p-8 " +
  "text-center text-inverse-content";
const DIM_CLASS =
  "screen-overlay screen-overlay--dim pointer-events-none absolute inset-0 flex flex-col items-center justify-end " +
  "gap-4 bg-scrim p-8 pb-10 text-center text-inverse-content";
const TITLE_CLASS = "screen-overlay__title type-heading";
const DETAIL_CLASS = "screen-overlay__detail max-w-[576px] type-body text-inverse-content-secondary";
const DIM_TITLE_CLASS = `${TITLE_CLASS} drop-shadow-legible`;
const DIM_DETAIL_CLASS = "screen-overlay__detail max-w-[576px] type-body text-inverse-content drop-shadow-legible";
const MAIN_ACTION_CLASS = buttonClass("secondary", { extra: "pointer-events-auto" });
const SIDE_ACTION_CLASS = buttonClass("inverse", { extra: "pointer-events-auto" });

export class Overlays {
  readonly element = document.createElement("div");
  private readonly title = document.createElement("div");
  private readonly detail = document.createElement("div");
  private readonly startButton = document.createElement("button");
  private readonly dim = document.createElement("div");
  private readonly dimTitle = document.createElement("div");
  private readonly dimPending = document.createElement("div");
  private readonly dimTake = document.createElement("button");
  private readonly dimCancel = document.createElement("button");

  constructor(onStart: () => void, onTakeControl: () => void, onCancelPendingUrl: () => void) {
    this.element.className = COVER_CLASS;
    this.element.dataset.screenOverlay = "true";
    this.title.className = TITLE_CLASS;
    this.detail.className = DETAIL_CLASS;
    this.startButton.className = MAIN_ACTION_CLASS;
    this.startButton.textContent = "Start";
    this.startButton.dataset.screenStart = "true";
    this.startButton.addEventListener("click", () => onStart());
    this.element.append(this.title, this.detail, this.startButton);
    this.dim.className = DIM_CLASS;
    this.dim.dataset.screenAgentOverlay = "true";
    this.dimTitle.className = DIM_TITLE_CLASS;
    this.dimPending.className = DIM_DETAIL_CLASS;
    this.dimPending.dataset.screenPendingUrl = "true";
    this.dimTake.className = MAIN_ACTION_CLASS;
    this.dimTake.textContent = "Take control";
    this.dimTake.addEventListener("click", () => onTakeControl());
    this.dimCancel.className = SIDE_ACTION_CLASS;
    this.dimCancel.textContent = "Cancel";
    this.dimCancel.dataset.screenCancelPendingUrl = "true";
    this.dimCancel.addEventListener("click", () => onCancelPendingUrl());
    this.dim.append(this.dimTitle, this.dimPending, this.dimTake, this.dimCancel);
  }

  get dimElement(): HTMLElement {
    return this.dim;
  }

  update(
    state: ScreenStateDocument,
    streamStatus: StreamStatus,
    session: NekoSessionAnswer | null,
    signInError: string | null,
  ): void {
    const control: ControlDocument = state.control;
    const hasSession = session !== null;
    switch (state.lifecycle) {
      case "installing":
        this.show("Installing the screen", state.install_reason ?? "", false);
        break;
      case "starting":
        this.show("Starting the screen", "", false);
        break;
      case "stopped":
        this.show("The screen was stopped", state.stop_reason ?? "", true);
        break;
      case "running":
        if (streamStatus === "connected" || streamStatus === "reconnecting" || streamStatus === "screencast")
          this.element.hidden = true;
        else if (streamStatus === "failed") this.show("The stream could not connect", "", false);
        else if (hasSession) this.show("Connecting to the screen", "", false);
        else if (signInError !== null)
          this.show("Could not sign in to the screen", `${signInError} (retrying)`, false);
        else this.show("Signing in to the screen", "", false);
        break;
    }
    const isAgent = control.controller === "agent" && state.lifecycle === "running";
    this.dim.hidden = !isAgent;
    if (isAgent) this.dimTitle.textContent = `${control.agent_name ?? control.agent_id ?? "An agent"} has control`;
    const pendingUrl = state.chromium.pending_url;
    const hasPending = isAgent && pendingUrl !== null;
    this.dimPending.hidden = !hasPending;
    this.dimCancel.hidden = !(hasPending && mayCancelPendingUrl(control, session));
    if (hasPending) {
      this.dimPending.textContent = `Waiting to open ${pendingUrl} in the browser: take control to open it now`;
      this.dimTake.textContent = "Take control and open it";
    } else {
      this.dimTake.textContent = "Take control";
    }
  }

  private show(title: string, detail: string, isStartOffered: boolean): void {
    this.element.hidden = false;
    this.title.textContent = title;
    this.detail.textContent = detail;
    this.startButton.hidden = !isStartOffered;
  }
}

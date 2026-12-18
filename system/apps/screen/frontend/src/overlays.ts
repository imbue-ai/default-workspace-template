/** The overlays over the stage: setting up, starting, connecting, stopped (with Start), what failed, and the agent
 *  dim, which also names a page the human asked to open while the agent drives (spec section 4.2): Take control opens
 *  it, Cancel drops it, offered to the sessions the service lets drop it. A picture that was shown and then dropped
 *  (the stream's ``reconnecting``) keeps its last frame in view with no overlay: the strip says what is happening.
 *
 *  A failure (the Screen could not load, be set up or start, or stopped unexpectedly) is workspace_ui's in-page
 *  failure state: a sentence of ours, the service's own text behind "See details", the overlay's way out (Start or
 *  Try again), and "Ask an agent to fix this" through the shell that frames the page. */

import m from "mithril";

import type { AgentFixRequest, ShellConnection, ShownFailure } from "@imbue/workspace-ui/src/app_contract";
import { buttonClass } from "@imbue/workspace-ui/src/components/Button";
import { FailureState } from "@imbue/workspace-ui/src/components/FailureButtons";
import { SeeDetails } from "@imbue/workspace-ui/src/components/SeeDetails";
import { fallbackSentence, failureSentence } from "@imbue/workspace-ui/src/models/failure";
import type { Failure } from "@imbue/workspace-ui/src/models/failure";
import type { ControlDocument, NekoSessionAnswer, ScreenStateDocument } from "./state";
import { isOwnSessionController } from "./state";
import type { StreamStatus } from "./webrtc";

/** What the overlay needs of the shell connection for its failure buttons. */
export type FailureHost = Pick<ShellConnection, "hasShell" | "askAgent" | "canReportBug" | "reportBug">;

/** The overlay's way out of a failure, under its label: Start the stack, or load the Screen's state again. */
interface LeadAction {
  readonly label: string;
  readonly does: "start" | "reload";
}

/** What the main overlay shows: a state with a title (the line under it, what goes behind "See details", and whether
 *  Start is offered), or a failure, drawn as the in-page failure state. */
type OverlayView = StateView | FailureView;

interface StateView {
  readonly kind: "state";
  readonly title: string;
  readonly body: string;
  readonly details: string | null;
  readonly isStartOffered: boolean;
}

interface FailureView {
  readonly kind: "failure";
  readonly failure: ShownFailure;
  /** Null where nothing here can help: set-up runs again at the next boot. */
  readonly lead: LeadAction | null;
  /** What the agent is asked, where that is more than the failure's sentence and details. */
  readonly request?: AgentFixRequest;
}

const INSTALL_FAILED_STEM = "The Screen couldn't be set up in this workspace";
/** What failed when the stack would not start, or a Start was refused or not answered. */
export const START_FAILED_STEM = "The Screen couldn't start";
const STOPPED_UNEXPECTEDLY = "The Screen stopped unexpectedly.";
const LOAD_FAILED_STEM = "The Screen couldn't load";
const START: LeadAction = { label: "Start", does: "start" };

function joinDetails(parts: readonly (string | null)[]): string | null {
  const kept = parts.filter((part): part is string => part !== null && part.trim() !== "");
  return kept.length === 0 ? null : kept.join("\n");
}

function stateView(
  title: string,
  fields: { body?: string; details?: string | null; isStartOffered?: boolean } = {},
): StateView {
  return {
    kind: "state",
    title,
    body: fields.body ?? "",
    details: fields.details ?? null,
    isStartOffered: fields.isStartOffered ?? false,
  };
}

/** What the main overlay shows when the page could not load the Screen's state at all: its Try again is the retry. */
function describeLoadFailure(failure: Failure): OverlayView {
  const told = failureSentence(failure, LOAD_FAILED_STEM, { retry: "button" });
  // These sentences do not name the Screen, so they follow a stem that does.
  const isUnnamed = failure.cause === "not_answered" || failure.cause === "user_facing";
  return {
    kind: "failure",
    failure: { ...told, message: isUnnamed ? `${LOAD_FAILED_STEM}. ${told.message}` : told.message },
    lead: { label: "Try again", does: "reload" },
    request: { whatFailed: LOAD_FAILED_STEM, details: told.details },
  };
}

function stoppedView(state: ScreenStateDocument): OverlayView {
  const details = state.stop_reason;
  switch (state.stop_cause) {
    case "start_failed":
      return {
        kind: "failure",
        failure: { message: fallbackSentence(START_FAILED_STEM, { retry: "button" }), details, isHelpOwed: true },
        lead: { label: "Try again", does: "start" },
        request: { whatFailed: START_FAILED_STEM, details },
      };
    case "crashed":
      return {
        kind: "failure",
        failure: { message: STOPPED_UNEXPECTEDLY, details, isHelpOwed: true },
        lead: START,
      };
    case "out_of_memory":
      return {
        kind: "failure",
        failure: {
          message: "The workspace ran low on memory, so the Screen was stopped to keep everything else running.",
          details,
          isHelpOwed: true,
        },
        lead: START,
      };
    case "requested":
    case null:
      return stateView("The Screen was stopped.", { details, isStartOffered: true });
  }
}

/** What the main overlay shows for the stack's state and this viewer's connection to it; null hides it. */
function describeOverlay(
  state: ScreenStateDocument,
  streamStatus: StreamStatus,
  session: NekoSessionAnswer | null,
  signInFailureDetails: string | null,
): OverlayView | null {
  switch (state.lifecycle) {
    case "installing":
      if (state.install_failure !== null) {
        const details = joinDetails([state.install_reason, state.install_failure]);
        return {
          kind: "failure",
          failure: {
            message: `${INSTALL_FAILED_STEM}. Setup runs again the next time the workspace starts.`,
            details,
            isHelpOwed: true,
          },
          lead: null,
          request: { whatFailed: INSTALL_FAILED_STEM, details },
        };
      }
      return stateView("The Screen is still being set up in this workspace.", {
        body: "It starts on its own once it's ready; the first time can take a few minutes.",
        details: state.install_reason,
      });
    case "starting":
      return stateView("Starting the Screen");
    case "stopped":
      return stoppedView(state);
    case "running":
      if (streamStatus === "connected" || streamStatus === "reconnecting" || streamStatus === "screencast") {
        return null;
      }
      if (streamStatus === "failed") return stateView("The stream could not connect");
      if (session !== null) return stateView("Connecting to the Screen");
      if (signInFailureDetails !== null) {
        return stateView("Couldn't connect to the Screen. Retrying…", { details: signInFailureDetails });
      }
      return stateView("Signing in to the Screen");
  }
}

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
  "screen-overlay absolute inset-0 flex flex-col items-center justify-center gap-4 bg-surface-inverse p-8 " +
  "text-center text-content-inverse";
const DIM_CLASS =
  "screen-overlay screen-overlay--dim pointer-events-none absolute inset-0 flex flex-col items-center justify-end " +
  "gap-4 bg-scrim p-8 pb-10 text-center text-content-inverse";
const TITLE_CLASS = "screen-overlay__title type-heading";
const DETAIL_CLASS = "screen-overlay__detail max-w-[576px] type-body text-content-inverse-subtle";
const DIM_TITLE_CLASS = `${TITLE_CLASS} drop-shadow-legible`;
const DIM_DETAIL_CLASS = "screen-overlay__detail max-w-[576px] type-body text-content-inverse drop-shadow-legible";
const MAIN_ACTION_CLASS = buttonClass("secondary", { extra: "pointer-events-auto" });
const SIDE_ACTION_CLASS = buttonClass("inverse", { extra: "pointer-events-auto" });

export class Overlays {
  readonly element = document.createElement("div");
  private readonly title = document.createElement("div");
  private readonly body = document.createElement("div");
  /** Where the overlay's Mithril part draws: a state's "See details", or the failure state. */
  private readonly content = document.createElement("div");
  private readonly startButton = document.createElement("button");
  private readonly dim = document.createElement("div");
  private readonly dimTitle = document.createElement("div");
  private readonly dimPending = document.createElement("div");
  private readonly dimTake = document.createElement("button");
  private readonly dimCancel = document.createElement("button");
  private host: FailureHost | null = null;
  private shown: OverlayView | null = null;

  constructor(
    private readonly onStart: () => void,
    onTakeControl: () => void,
    onCancelPendingUrl: () => void,
    private readonly onReload: () => void,
  ) {
    this.element.className = COVER_CLASS;
    this.element.dataset.screenOverlay = "true";
    this.title.className = TITLE_CLASS;
    this.title.dataset.screenOverlayTitle = "true";
    this.body.className = DETAIL_CLASS;
    this.body.dataset.screenOverlayBody = "true";
    this.content.className = "screen-overlay__content contents";
    this.startButton.className = MAIN_ACTION_CLASS;
    this.startButton.textContent = "Start";
    this.startButton.dataset.screenStart = "true";
    this.startButton.addEventListener("click", () => onStart());
    this.element.append(this.title, this.body, this.content, this.startButton);
    // A mounted root, not a one-off render: the ask button redraws itself once the shell answers.
    m.mount(this.content, { view: () => this.contentView() });
    // Until the first state arrives, the page is loading: nothing to start, nothing failed.
    this.showLoading();
    this.dim.className = DIM_CLASS;
    this.dim.hidden = true;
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

  /** The shell connection the failure buttons go through; its handshake decides which of them show. */
  setHost(host: FailureHost): void {
    this.host = host;
  }

  update(
    state: ScreenStateDocument,
    streamStatus: StreamStatus,
    session: NekoSessionAnswer | null,
    signInFailureDetails: string | null,
  ): void {
    this.render(describeOverlay(state, streamStatus, session, signInFailureDetails));
    const control: ControlDocument = state.control;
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

  /** The page could not load the state at all; the service's events bring it once the service answers. */
  showLoadFailure(failure: Failure): void {
    this.render(describeLoadFailure(failure));
  }

  /** Try again was pressed on a load failure: the page is loading again. */
  showLoading(): void {
    this.render(stateView("Loading the Screen"));
  }

  private contentView(): m.Children {
    const shown = this.shown;
    if (shown === null) return null;
    if (shown.kind === "state") return m(SeeDetails, { details: shown.details, onInverse: true });
    const { lead } = shown;
    return m(FailureState, {
      connection: this.host,
      failure: shown.failure,
      request: shown.request,
      action:
        lead === null ? null : { label: lead.label, onclick: lead.does === "start" ? this.onStart : this.onReload },
      // The cover is the dark inverse surface.
      onInverse: true,
      extra: "screen-overlay__failure",
    });
  }

  private render(shown: OverlayView | null): void {
    this.shown = shown;
    this.element.hidden = shown === null;
    const state = shown?.kind === "state" ? shown : null;
    this.title.hidden = state === null;
    this.title.textContent = state?.title ?? "";
    this.body.hidden = state === null || state.body === "";
    this.body.textContent = state?.body ?? "";
    this.startButton.hidden = state === null || !state.isStartOffered;
    m.redraw.sync();
  }
}

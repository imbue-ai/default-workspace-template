/**
 * The Screen's viewer (docs/system/specs/screen/spec.md section 11): the live desktop in a video element, the
 * strip naming who has control, the overlays for a stack that is installing, starting or stopped, and input sent
 * to neko while this viewer's session is the controller and the viewer is visible. It connects to the shell that
 * frames it, reporting ``/`` with the title the service tracks, and owns the close chord (Ctrl+W goes to the
 * remote). The controller's stage size drives the Screen's size (section 7.2), the service's profile drives the
 * video every viewer selects (section 8.1), a hidden viewer releases its media (section 8.2), and audio is off
 * until unmuted (section 8.3); the web client's sign-in frame (``?strip=off``, section 4.2) keeps its media while
 * hidden, asks for a fresh peer when its page is shown again, starts with audio on and takes control as soon as its
 * session exists. The clipboard crosses both ways while this viewer controls (section 13), a dropped file lands in
 * the Screen's desktop folder (section 4.3), and the phone layout pans, zooms and types through its own controls,
 * with a tap a touch through neko's input driver (section 14). The media path is rewritten to the endpoints
 * ``connect-info`` names and escalates to a relay, then to the JPEG screencast, when no pair connects (section 5),
 * tried again from the screencast on a timer and on the strip's Retry; the strip's Details panel says which path is
 * in use. The controller's pointer takes the remote cursor's shape from the image neko sends over the peer's data
 * channel (section 12). The state, a session and ``connect-info`` are asked for at once as the page loads;
 * ``?strip=off`` turns the strip into a banner over the stage (the mute control on it only once the browser refused
 * to play with sound) and a press on the stage into Take control.
 */

import "./style.css";
import { connectToShell } from "@imbue/workspace-ui/src/app_contract";
import type { ShellHandshake } from "@imbue/workspace-ui/src/app_contract";
import { failureSentence, type FailureMessage } from "@imbue/workspace-ui/src/models/failure";
import { createContextMenuOpener } from "@imbue/workspace-ui/src/components/contextMenuOpener";
import { installElementContextMenu } from "@imbue/workspace-ui/src/context_menu";
import { ClipboardBridge, navigatorClipboard, nekoRouteWithToken, serviceClipboardTransport } from "./clipboard";
import { describeDropOutcome, uploadDroppedFiles } from "./files";
import { FrozenFrame } from "./frozen_frame";
import { InputRelay, XK_V } from "./input";
import { RESUME_CONNECT_DEADLINE_MS, SIGN_IN_SCREENCAST_RETRY_DELAYS_MS } from "./ice_policy";
import { InputReadiness, SEND_WAIT_MS } from "./input_readiness";
import { keyboardMapForLanguage } from "./keyboard_map";
import { MobileControls, isPhoneViewer } from "./mobile";
import { NekoSocket } from "./neko_socket";
import { Overlays, START_FAILED_STEM, type FailureHost } from "./overlays";
import { PointerLockControl } from "./pointer_lock";
import { RemoteCursor, listenForCursor } from "./remote_cursor";
import { ResizeReporter } from "./resize_reporter";
import { windowScheduler } from "./scheduler";
import { ScreencastPoller } from "./screencast";
import { SCREENCAST_FPS } from "./screencast";
import {
  ServiceEvents,
  failureOf,
  fetchState,
  postCancelPendingUrl,
  postInputSeen,
  postReturnControl,
  postScreenSize,
  postSession,
  postStart,
  postTakeControl,
  type VerbOutcome,
} from "./service_client";
import type { NekoSessionAnswer, ScreenStateDocument, ServiceEvent } from "./state";
import { EMPTY_CONNECT_INFO, isOpenToFirstInput, isOwnSessionController } from "./state";
import { DetailsPanel, describePath, entriesOf, summarizeStats } from "./stream_details";
import { Strip } from "./strip";
import { fittedVideoRect } from "./view_transform";
import type { Size, VerticalAnchor } from "./view_transform";
import { startStartupFetches } from "./startup";
import type { StartupFetches } from "./startup";
import { isHeldByAnotherSession, parseViewerOptions } from "./viewer_options";
import type { ViewerOptions } from "./viewer_options";
import { HIDE_DELAY_MS, REEVALUATE_INTERVAL_MS, ViewerVisibility } from "./visibility";
import { NekoStream, type PrefetchedConnectInfo, type StreamStatus } from "./webrtc";

export const PAGE_PATH = "/";

// How long a refused sign-in waits before trying again, and how long a refused verb's reason stays in the strip.
const SIGN_IN_RETRY_MS = 3000;
const NOTICE_MS = 4000;
/** How often at most the input relay tells the service this session is active (its window is ten seconds). */
const INPUT_SEEN_THROTTLE_MS = 2000;
const CLIPBOARD_STATUS_MS = 2200;
const TAKE_CONTROL_TO_PASTE_NOTICE = "Take control to paste on the Screen";
const TAKE_CONTROL_TO_TYPE_NOTICE = "Take control to type on the Screen";
const SEND_NOT_READY_NOTICE = "The screen is still reconnecting: try Send again";

// The stage is the dark ground the picture is letterboxed on; the video and the screencast fill it. The
// `screen-*` classes are bare markers (`screen-stage--dropping` is the one style.css draws).
// The stage clips a pinch-zoomed picture, so it never spills over the phone bar below it.
const STAGE_CLASS = "screen-stage relative min-h-0 flex-1 overflow-hidden bg-surface-inverse outline-none";
const PICTURE_CLASS = "absolute inset-0 size-full bg-surface-inverse object-contain";

class Viewer {
  private readonly root = document.createElement("div");
  private readonly stage = document.createElement("div");
  /** The video and the copy of its last frame, zoomed and panned together on a phone. */
  private readonly picture = document.createElement("div");
  private readonly video = document.createElement("video");
  private readonly frozen: FrozenFrame;
  private readonly cast = document.createElement("img");
  private screencast: ScreencastPoller | null = null;
  private readonly strip: Strip;
  private readonly details: DetailsPanel;
  private readonly overlays: Overlays;
  private readonly pointerLock: PointerLockControl;
  private readonly visibility: ViewerVisibility;
  private readonly resizeReporter: ResizeReporter;
  private readonly remoteCursor: RemoteCursor;
  private readonly clipboard: ClipboardBridge;
  private readonly mobile: MobileControls | null;
  private readonly isPhone: boolean;
  private clipboardStatusTimer = 0;
  private state: ScreenStateDocument | null = null;
  private session: NekoSessionAnswer | null = null;
  private socket: NekoSocket | null = null;
  private stream: NekoStream | null = null;
  private input: InputRelay | null = null;
  private streamStatus: StreamStatus = "idle";
  private stageSize: Size = { width: 0, height: 0 };
  private screenSize: Size = { width: 0, height: 0 };
  private isSigningIn = false;
  private signInFailureDetails: string | null = null;
  private startFailure: FailureMessage | null = null;
  private signInRetryTimer = 0;
  private notice: string | null = null;
  private noticeTimer = 0;
  private isAudioEnabled: boolean;
  /** The browser refused to play with sound: the next press or key on the stage, a gesture of the person's own,
   *  tries again, once. */
  private isUnmuteOnNextInput = false;
  /** Whether this session has taken control of the sandbox's Screen at its start (a sign-in frame only). */
  private isControlTakenAtStart = false;
  /** Whether keys sent now reach the Screen, for the phone bar's Send to wait on. */
  private readonly readiness = new InputReadiness(windowScheduler, SEND_WAIT_MS);
  /** Where the fitted video sits in the stage: the top in a sign-in frame, under the frame's header. */
  private readonly anchor: VerticalAnchor;
  private readonly options: ViewerOptions;
  private isNekoOpen = false;
  private lastInputSeenAt = 0;
  private isTakingControl = false;
  private reportLocation: ((title: string) => void) | null = null;
  /** The answers asked for at page load, each taken once (``startup.ts``). */
  private prefetchedSession: Promise<NekoSessionAnswer> | null;
  private prefetchedConnectInfo: PrefetchedConnectInfo | null;

  constructor(mount: HTMLElement, options: ViewerOptions, startup: StartupFetches) {
    this.options = options;
    this.prefetchedSession = startup.session;
    this.prefetchedConnectInfo = startup.connectInfo;
    // A sign-in frame starts with audio on, for a captcha that is heard; a workspace's Screen stays off until
    // unmuted (spec section 8.3).
    this.isAudioEnabled = options.isSignInFrame;
    this.anchor = options.isSignInFrame ? "top" : "center";
    this.root.className = "screen-root fixed inset-0 flex flex-col";
    // The deltas have no neko event to go to yet (pointer_lock.ts): the control stays hidden and they are dropped.
    this.pointerLock = new PointerLockControl({ stage: this.stage, onRelativeMove: () => undefined });
    this.strip = new Strip({
      onTakeControl: () => this.takeControl(),
      onReturnControl: () => this.returnControl(),
      pointerLockButton: this.pointerLock.button,
      onToggleAudio: () => this.toggleAudio(options),
      onRetry: () => this.stream?.retryNow(),
      onToggleDetails: (isOpen) => this.details.setOpen(isOpen),
      isBanner: !options.isStripShown,
    });
    this.details = new DetailsPanel({
      getStats: () => this.stream?.getStats() ?? null,
      context: () => ({
        isScreencast: this.streamStatus === "screencast",
        videoId: this.state?.video_id ?? "",
        screenSize: this.screenSize.width > 0 ? this.screenSize : null,
        connectInfo: this.stream?.lastConnectInfo ?? EMPTY_CONNECT_INFO,
        isRelayAttempt: this.stream?.isRelay ?? false,
        screencastFps: SCREENCAST_FPS,
      }),
    });
    this.overlays = new Overlays(
      () => void this.start(),
      () => this.takeControl(),
      () => this.cancelPendingUrl(),
      () => void this.loadState(),
    );
    this.stage.className = `${STAGE_CLASS} screen-stage--not-controlling cursor-default`;
    if (this.anchor === "top") this.stage.classList.add("screen-stage--anchored-top");
    this.stage.tabIndex = 0;
    this.stage.dataset.screenStage = "true";
    this.video.className = PICTURE_CLASS;
    this.video.autoplay = true;
    this.video.playsInline = true;
    this.video.muted = !this.isAudioEnabled;
    this.strip.setAudioEnabled(this.isAudioEnabled);
    this.strip.setMuteControlShown(!options.isSignInFrame);
    this.cast.className = `screen-cast ${PICTURE_CLASS}`;
    this.cast.alt = "";
    this.cast.hidden = true;
    this.cast.dataset.screenScreencast = "true";
    this.frozen = new FrozenFrame(this.video);
    // The video and the copy of its last frame move as one under a pinch zoom.
    this.picture.className = "screen-picture absolute inset-0";
    this.picture.append(this.video, this.frozen.element);
    this.stage.append(this.picture, this.cast, this.overlays.dimElement, this.overlays.element, this.details.element);
    if (options.isStripShown) {
      this.root.append(this.strip.element, this.stage);
    } else {
      this.stage.append(this.strip.element);
      this.root.append(this.stage);
      this.wireTakeControlOnInput();
      this.wireUnmuteOnInput();
    }
    mount.append(this.root);
    // A phone never resizes the Screen (spec D7); the shell gives pages no phone signal, so the shared queries
    // the shell itself switches on decide.
    this.isPhone = isPhoneViewer((query) => window.matchMedia(query).matches);
    this.visibility = new ViewerVisibility(
      { onRelease: () => this.releaseMedia(), onRequest: () => this.requestMedia() },
      windowScheduler,
      HIDE_DELAY_MS,
      !options.isSignInFrame,
    );
    this.resizeReporter = new ResizeReporter((size) => this.sendScreenSize(size.width, size.height), windowScheduler);
    this.remoteCursor = new RemoteCursor(this.stage);
    this.clipboard = new ClipboardBridge(
      serviceClipboardTransport(
        () => this.session?.token ?? null,
        () => this.session?.session_id ?? null,
      ),
      navigatorClipboard,
      (message) => this.showClipboardStatus(message),
    );
    this.mobile = this.isPhone ? this.buildMobileControls() : null;
    this.observeVisibility();
    this.observeStageSize();
    this.wireClipboard();
    this.wireFileDrop();
    window.addEventListener("pagehide", (event) => {
      // A page put into the browser's cache (``persisted``) comes back as it was; only one being unloaded logs out.
      if (!event.persisted) this.logout();
    });
  }

  private buildMobileControls(): MobileControls {
    this.root.classList.add("screen-root--phone");
    const keys = {
      keyDown: (keysym: number) => this.input?.keyDown(keysym),
      keyUp: (keysym: number) => this.input?.keyUp(keysym),
    };
    const controls = new MobileControls(
      this.stage,
      this.picture,
      {
        tapAt: (clientX, clientY, pressure) => this.input?.tapAt(clientX, clientY, pressure),
        clickAt: (clientX, clientY, button) => this.input?.clickAt(clientX, clientY, button),
        scroll: (steps) => this.input?.scroll(steps),
        touchBegin: (clientX, clientY, pressure) => this.input?.beginTouchDrag(clientX, clientY, pressure) ?? false,
        touchMove: (clientX, clientY, pressure) => this.input?.moveTouchDrag(clientX, clientY, pressure),
        touchEnd: (clientX, clientY, pressure) => this.input?.endTouchDrag(clientX, clientY, pressure),
        isInputReady: () => this.readiness.isInputReady,
        prepareToSend: () => this.prepareToSend(),
        showStatus: (message) => this.showClipboardStatus(message),
      },
      keys,
      windowScheduler,
    );
    this.root.append(controls.bar);
    return controls;
  }

  private wireClipboard(): void {
    window.addEventListener("focus", () => this.clipboard.onFocus());
    document.addEventListener("paste", (event) => {
      if (!event.clipboardData) return;
      // A paste into the phone bar's text field stays in the field, which sends it when it is submitted.
      if (this.mobile?.ownsTextEntry(event.target)) return;
      if (!this.mayPaste()) return;
      event.preventDefault();
      void this.clipboard.onPaste(event.clipboardData).then((isSent) => this.pasteOnScreen(isSent));
    });
  }

  /** Whether a paste can cross now. One that cannot would be dropped on the floor: say why, so a lease that moved
   *  to another session (or to nobody after a reconnect) does not read as a broken clipboard. A paste event's data
   *  is readable only now, so nothing can take control first. */
  private mayPaste(): boolean {
    if (this.clipboard.isActive) return true;
    if (this.state?.lifecycle === "running") this.showClipboardStatus(TAKE_CONTROL_TO_PASTE_NOTICE);
    return false;
  }

  /** Whether input may flow from this session: it controls, or nobody does (or a handoff waits to be claimed) and
   *  the first input is neko's control/request, which it grants with no host, and the service records this human
   *  (spec section 6.2). */
  private mayControlNow(): boolean {
    if (this.state === null || this.state.lifecycle !== "running") return false;
    const ownSessionId = this.session?.session_id ?? null;
    return isOwnSessionController(this.state.control, ownSessionId) || isOpenToFirstInput(this.state.control);
  }

  /** The clipboard is on the Screen: paste it there with the chord the user pressed (Ctrl+V, or synthesized for a
   *  Cmd+V), unless nothing crossed. */
  private pasteOnScreen(isSent: boolean): void {
    if (isSent) this.input?.tapWithControl(XK_V);
  }

  /** The phone bar is about to type: make keys reach the Screen, and say whether they do. A lease that is not this
   *  session's holds the keys back whatever the connection does: in a sign-in frame one another of the owner's
   *  sessions holds (this frame's own previous session, after a reload) is taken, as a press on the stage would take
   *  it, without the focus a press gives the stage; elsewhere the person takes control, and is told so at once. A
   *  socket the browser let die while the page was away is reopened now. The keys then wait for the state that lets
   *  them flow, for a bounded time, since a take's answer and the state it changed travel on two connections, in
   *  either order. A false answer has been explained in the strip. */
  private async prepareToSend(): Promise<boolean> {
    if (this.readiness.isInputReady) return true;
    if (this.state?.lifecycle === "running" && !this.mayControlNow()) {
      const isTakenHere =
        this.options.isSignInFrame &&
        this.session !== null &&
        isHeldByAnotherSession(this.state.control, this.session.session_id);
      if (!isTakenHere) {
        this.showClipboardStatus(TAKE_CONTROL_TO_TYPE_NOTICE);
        return false;
      }
      void this.requestControl();
    }
    if (!this.isNekoOpen) this.socket?.reconnectNow();
    const isReady = await this.readiness.untilReady();
    if (!isReady) this.showClipboardStatus(SEND_NOT_READY_NOTICE);
    return isReady;
  }

  /** A sign-in frame's session takes control as soon as it can: in gate mode every session is the owner's, and
   *  the clipboard needs the lease before the first tap on the page. Once per session; a lease that moves to
   *  another of the owner's sessions (a second tab) is taken back only by a press, as elsewhere. No
   *  press is behind this take, so it leaves the focus where it is: the web client loads the frame out of sight
   *  under the dialog the sign-in is asked from, and focusing the stage there would pull the keyboard out of that
   *  dialog into a hidden frame. */
  private takeControlAtStart(): void {
    if (!this.options.isSignInFrame || this.isControlTakenAtStart) return;
    if (this.session === null || this.state === null || this.state.lifecycle !== "running") return;
    if (isOwnSessionController(this.state.control, this.session.session_id)) return;
    this.isControlTakenAtStart = true;
    void this.requestControl();
  }

  /** The browser refused to play with sound: the next press or key on the stage is the person's own gesture, on
   *  which the audio is tried again, once. The press is caught as it ends: a touch's pointerdown carries no user
   *  activation, and a video unmuted without one is paused by the browser instead. */
  private wireUnmuteOnInput(): void {
    const onInput = (event: Event) => {
      if (!this.isUnmuteOnNextInput) return;
      if (event.target instanceof Element && event.target.closest("button") !== null) return;
      this.setAudioEnabled(true);
    };
    this.stage.addEventListener("pointerup", onInput, { capture: true });
    this.stage.addEventListener("keydown", onInput, { capture: true });
  }

  /** The video element would not play with sound (a browser that wants a gesture first): play it muted, offer
   *  the mute control, and try once more on the next press. The session's audio request stays as it was, so the
   *  unmute is the one element property and no new negotiation (spec section 8.3). */
  private onPlayRefused(): void {
    if (!this.isAudioEnabled) return;
    this.isAudioEnabled = false;
    this.video.muted = true;
    this.strip.setAudioEnabled(false);
    this.strip.setMuteControlShown(true);
    this.isUnmuteOnNextInput = true;
    void this.video.play().catch(() => undefined);
  }

  /** Without the strip there is no Take control button: the user's first press or key on the stage takes control
   *  from another session (gate mode, where every session is the owner's). The press itself is not sent: input
   *  flows once the lease is this session's. */
  private wireTakeControlOnInput(): void {
    const onInput = (event: Event) => {
      if (event.target instanceof Element && event.target.closest("button") !== null) return;
      if (this.state?.lifecycle !== "running") return;
      if (!isHeldByAnotherSession(this.state.control, this.session?.session_id ?? null)) return;
      void this.takeControl();
    };
    this.stage.addEventListener("pointerdown", onInput, { capture: true });
    this.stage.addEventListener("keydown", onInput, { capture: true });
  }

  private wireFileDrop(): void {
    this.stage.addEventListener("dragover", (event) => {
      if (!this.canUpload()) return;
      event.preventDefault();
      if (event.dataTransfer) event.dataTransfer.dropEffect = "copy";
      this.stage.classList.add("screen-stage--dropping");
    });
    this.stage.addEventListener("dragleave", () => this.stage.classList.remove("screen-stage--dropping"));
    this.stage.addEventListener("drop", (event) => {
      this.stage.classList.remove("screen-stage--dropping");
      if (!this.canUpload() || !event.dataTransfer || this.session === null) return;
      event.preventDefault();
      const files = Array.from(event.dataTransfer.files);
      if (files.length === 0) return;
      this.showClipboardStatus(
        files.length === 1 ? "Saving the file to the Screen's desktop" : "Saving the files to the Screen's desktop",
      );
      uploadDroppedFiles(files, this.session.session_id)
        .then((outcome) => this.showClipboardStatus(describeDropOutcome(outcome)))
        .catch(() => this.showClipboardStatus("The drop failed: the Screen could not be reached"));
    });
  }

  private canUpload(): boolean {
    return (
      this.state !== null &&
      this.session !== null &&
      isOwnSessionController(this.state.control, this.session.session_id)
    );
  }

  private showClipboardStatus(message: string): void {
    this.strip.showStatus(message);
    window.clearTimeout(this.clipboardStatusTimer);
    this.clipboardStatusTimer = window.setTimeout(() => this.strip.showStatus(""), CLIPBOARD_STATUS_MS);
  }

  attachShell(reportLocation: (title: string) => void): void {
    this.reportLocation = reportLocation;
    if (this.state) reportLocation(this.state.title);
    // A handshake decides which failure buttons the overlay offers, a state or not.
    this.overlays.syncShellButtons();
    this.render();
  }

  /** The shell connection the overlay's "Ask an agent to fix this" and "Report a bug" go through. */
  setFailureHost(host: FailureHost): void {
    this.overlays.setHost(host);
  }

  /** Reads the Screen's state (``pending``, the one the page asked for as it loaded, else a fresh read); a failure
   *  stays on the overlay until a state arrives, from here or the service's events once the service answers. */
  async loadState(pending?: Promise<ScreenStateDocument>): Promise<void> {
    if (this.state === null) this.overlays.showLoading();
    let state: ScreenStateDocument;
    try {
      state = await (pending ?? fetchState());
    } catch (error: unknown) {
      console.error("[screen] state failed", error);
      if (this.state === null) this.overlays.showLoadFailure(failureOf(error, "read"));
      return;
    }
    this.handleEvent({ type: "state", ...state });
  }

  /** The overlay's Start (or Try again): a refusal, or no answer, is said under its title until the stack moves. */
  private async start(): Promise<void> {
    this.startFailure = null;
    this.render();
    const failure = await postStart();
    if (failure === null) return;
    this.startFailure = failureSentence(failure, START_FAILED_STEM);
    this.render();
  }

  shellShown(isShown: boolean): void {
    this.visibility.setShellShown(isShown);
    if (isShown) this.resizeReporter.forget();
    this.render();
  }

  sendCloseChord(): void {
    this.input?.sendCloseChord();
  }

  handleEvent(event: ServiceEvent): void {
    if (event.type === "state") {
      const { type: _type, ...document } = event;
      this.applyState(document);
    } else if (event.type === "stopped") {
      this.teardownStream();
    } else if (event.type === "profile") {
      this.stream?.selectVideo(event.video_id);
    } else if (event.type === "clipboard") {
      if (event.kind === "image") void this.clipboard.onRemoteImageUpdated();
    } else if (event.type === "handoff_request") {
      // The strip already shows the queue; the overlay's dim lifts as the lease moved to nobody.
    }
  }

  private applyState(state: ScreenStateDocument): void {
    const previousTitle = this.state?.title;
    const previousVideoId = this.state?.video_id;
    this.state = state;
    if (state.lifecycle !== "stopped") this.startFailure = null;
    if (state.title !== previousTitle) this.reportLocation?.(state.title);
    // A session asked for at page load is only good for the stack that ran then.
    if (state.lifecycle !== "running") this.prefetchedSession = null;
    if (state.lifecycle === "running") {
      if (this.session === null) void this.signIn();
      else if (this.stream && state.video_id !== previousVideoId) this.stream.selectVideo(state.video_id);
    } else if (this.session !== null) {
      this.teardownStream();
    }
    if (state.screen_size) this.setScreenSize(state.screen_size);
    this.render();
  }

  /** The Screen's mode: where input lands, and how small the stage draws it (the cursor shrinks with it). */
  private setScreenSize(size: Size): void {
    this.screenSize = { width: size.width, height: size.height };
    if (this.input) this.input.screen = this.screenSize;
    this.syncCursorScale();
  }

  private syncCursorScale(): void {
    const fitted = fittedVideoRect(this.stageSize, this.screenSize, this.anchor);
    if (fitted !== null) void this.remoteCursor.setScale(fitted.width / this.screenSize.width);
  }

  private render(): void {
    if (!this.state) return;
    this.takeControlAtStart();
    const ownSessionId = this.session?.session_id ?? null;
    const isController = isOwnSessionController(this.state.control, ownSessionId);
    const mayControl = this.mayControlNow();
    // A hidden viewer keeps its lease but sends nothing (spec section 8.2).
    const canSend = mayControl && this.visibility.isVisible;
    this.strip.update(
      this.state.control,
      ownSessionId,
      this.session?.is_owner ?? false,
      this.streamStatus,
      this.notice,
    );
    this.pointerLock.setAvailable(isController);
    this.overlays.update(this.state, this.streamStatus, this.session, this.signInFailureDetails, this.startFailure);
    this.input?.setEnabled(canSend);
    this.mobile?.setEnabled(canSend);
    this.remoteCursor.setControlling(mayControl);
    this.clipboard.isActive = isController && this.state.lifecycle === "running";
    // Keys reach the Screen while input may flow and neko's socket is open to carry them.
    this.readiness.set(canSend && this.isNekoOpen);
    this.resizeReporter.setEnabled(isController && this.state.lifecycle === "running" && !this.isPhone);
    this.stage.classList.toggle("screen-stage--not-controlling", !mayControl);
    this.stage.classList.toggle("cursor-default", !mayControl);
    this.stage.dataset.screenController = isController ? "you" : this.state.control.controller;
    this.stage.dataset.screenVisible = String(this.visibility.isVisible);
  }

  private async signIn(): Promise<void> {
    if (this.isSigningIn) return;
    this.isSigningIn = true;
    window.clearTimeout(this.signInRetryTimer);
    try {
      let session: NekoSessionAnswer;
      const prefetched = this.prefetchedSession;
      this.prefetchedSession = null;
      try {
        // A prefetched session that was refused (asked for before the stack ran) is asked for again.
        session = prefetched !== null ? await prefetched.catch(() => postSession()) : await postSession();
      } catch (error) {
        this.noteSignInFailure(error);
        return;
      }
      this.signInFailureDetails = null;
      this.session = session;
      this.isControlTakenAtStart = false;
      // A stopped socket's close lands after the fact, possibly once its replacement is open: only the viewer's
      // own socket speaks for isNekoOpen.
      const socket = new NekoSocket(
        session.token,
        () => {
          if (this.socket === socket) this.onNekoOpen();
        },
        () => {
          if (this.socket !== socket) return;
          this.isNekoOpen = false;
          this.render();
        },
      );
      this.socket = socket;
      this.stream = new NekoStream(
        socket,
        this.video,
        (status) => {
          const wasConnected = this.streamStatus === "connected";
          this.streamStatus = status;
          // Without a peer there is no cursor image: the pointer is the browser's own meanwhile.
          if (status === "idle" || status === "failed" || status === "screencast") this.remoteCursor.clear();
          if (status === "connected" && !wasConnected) void this.logMediaPath();
          this.syncFrozenFrame(status);
          this.syncScreencast();
          this.render();
        },
        (channel) =>
          listenForCursor(channel, (message) => {
            if (message.kind === "image") void this.remoteCursor.setImage(message.image);
          }),
        {
          onPlayRefused: () => this.onPlayRefused(),
          onPictureDropping: () => this.frozen.capture(),
          screencastRetryDelaysMs: this.options.isSignInFrame ? SIGN_IN_SCREENCAST_RETRY_DELAYS_MS : undefined,
        },
      );
      this.stream.setAudioEnabled(this.isAudioEnabled);
      if (this.prefetchedConnectInfo !== null) {
        this.stream.primeConnectInfo(this.prefetchedConnectInfo);
        this.prefetchedConnectInfo = null;
      }
      this.input = new InputRelay(socket, this.stage, () => this.noteInput());
      this.input.anchor = this.anchor;
      if (this.mobile) this.input.viewTransform = () => this.mobile?.viewTransform ?? { zoom: 1, pan: { x: 0, y: 0 } };
      this.input.screen = this.screenSize;
      socket.on("clipboard/updated", () => void this.clipboard.onRemoteTextUpdated());
      socket.on("screen/updated", (payload) => {
        this.setScreenSize({ width: Number(payload.width), height: Number(payload.height) });
      });
      socket.on("system/init", (payload) => {
        const size = payload.screen_size as { width?: number; height?: number } | undefined;
        if (size?.width && size?.height) this.setScreenSize({ width: size.width, height: size.height });
        if (this.input) this.input.isTouchSupported = payload.touch_events === true;
      });
      socket.start();
      this.render();
    } finally {
      this.isSigningIn = false;
    }
  }

  /** A refused sign-in is shown on the overlay, its reason behind "See details", and tried again while the stack
   *  still reads running. */
  private noteSignInFailure(error: unknown): void {
    const failure = failureOf(error, "change");
    this.signInFailureDetails = failure.details ?? failureSentence(failure).message;
    console.warn("[screen] sign-in failed:", this.signInFailureDetails);
    this.render();
    this.signInRetryTimer = window.setTimeout(() => {
      if (this.session === null && this.state?.lifecycle === "running") void this.signIn();
    }, SIGN_IN_RETRY_MS);
  }

  /** What a refused verb said, in the strip for a moment. */
  private showNotice(outcome: VerbOutcome): void {
    if (outcome.ok) return;
    this.notice = outcome.detail ?? "refused";
    window.clearTimeout(this.noticeTimer);
    this.noticeTimer = window.setTimeout(() => {
      this.notice = null;
      this.render();
    }, NOTICE_MS);
    this.render();
  }

  private onNekoOpen(): void {
    this.isNekoOpen = true;
    // neko maps keysyms with the layout it is told, once per session (spec section 13); only the host may set it,
    // so it is sent again when this session takes control.
    this.sendKeyboardMap();
    // A reopened socket is a new neko connection with no peer: ask again if this viewer is visible.
    this.visibility.reset();
    this.visibility.evaluate();
    this.render();
  }

  /** The visibility machine says this viewer should hold media (spec section 8.2). Before the socket is open there
   *  is no stream to ask; its open resets the machine, which asks again. */
  private requestMedia(): void {
    if (!this.stream || !this.state || !this.isNekoOpen) return;
    this.stream.request(this.state.video_id);
  }

  /** Hidden for the delay: the media goes, the socket, the session and the lease stay. */
  private releaseMedia(): void {
    this.stream?.release();
  }

  private observeVisibility(): void {
    document.addEventListener("visibilitychange", () => {
      this.visibility.setDocumentHidden(document.hidden);
      // A phone may drop the picture while the page is away: its last frame is copied before that can happen.
      if (document.hidden) this.frozen.capture();
      else this.resumeStream();
      this.render();
    });
    this.visibility.setDocumentHidden(document.hidden);
    if (typeof IntersectionObserver !== "undefined") {
      new IntersectionObserver(
        (entries) => {
          const last = entries[entries.length - 1];
          if (last) {
            this.visibility.setIntersecting(last.isIntersecting);
            this.render();
          }
        },
        { threshold: [0, 0.01] },
      ).observe(this.stage);
    }
    // The belt: a display:none flip or a frame the observer missed is caught within the interval.
    window.setInterval(() => {
      const rect = this.stage.getBoundingClientRect();
      this.visibility.setLaidOut(rect.width > 4 && rect.height > 4);
      this.visibility.setDocumentHidden(document.hidden);
      this.visibility.evaluate();
      this.render();
    }, REEVALUATE_INTERVAL_MS);
  }

  /** A sign-in frame shown again: its phone suspends the transport in the background, so a picture that is not
   *  connected is asked for afresh at once, with a longer deadline, and a drop the browser reports in the next
   *  moments is answered the same way rather than escalated through the relay to the screencast (spec section 5.4).
   *  A socket the browser let die meanwhile is reopened now; its open asks for the peer. */
  private resumeStream(): void {
    if (!this.options.isSignInFrame || this.stream === null) return;
    if (!this.isNekoOpen) this.socket?.reconnectNow();
    this.stream.resume(RESUME_CONNECT_DEADLINE_MS);
  }

  private observeStageSize(): void {
    if (typeof ResizeObserver === "undefined") return;
    new ResizeObserver((entries) => {
      const rect = entries[entries.length - 1]?.contentRect;
      if (!rect) return;
      this.resizeReporter.observe(rect.width, rect.height);
      this.stageSize = { width: rect.width, height: rect.height };
      this.syncCursorScale();
    }).observe(this.stage);
  }

  private sendKeyboardMap(): void {
    const choice = keyboardMapForLanguage(navigator.language ?? "");
    this.socket?.send("keyboard/map", { layout: choice.layout, variant: choice.variant });
  }

  private sendScreenSize(width: number, height: number): void {
    if (this.session === null) return;
    postScreenSize(width, height, this.session.session_id).catch((error) =>
      console.error("[screen] screen-size failed", error),
    );
  }

  private noteInput(): void {
    if (this.session === null) return;
    const now = performance.now();
    if (now - this.lastInputSeenAt < INPUT_SEEN_THROTTLE_MS) return;
    this.lastInputSeenAt = now;
    postInputSeen(this.session.session_id).catch(() => undefined);
  }

  private toggleAudio(options: ViewerOptions): void {
    this.setAudioEnabled(!this.isAudioEnabled);
    // The banner's button is inside the stage and took the focus from it: the next key belongs to the Screen again.
    if (!options.isStripShown) this.stage.focus();
  }

  private setAudioEnabled(isEnabled: boolean): void {
    this.isAudioEnabled = isEnabled;
    // A choice of the person's own (the mute control, or the press after a refused play) settles the refusal: a
    // Mute pressed on purpose is not undone by the next tap on the page.
    this.isUnmuteOnNextInput = false;
    this.strip.setAudioEnabled(isEnabled);
    this.stream?.setAudioEnabled(isEnabled);
    if (!this.stream) this.video.muted = !isEnabled;
  }

  /** One console line per connection naming the path (direct or relayed, udp or tcp, the address), so a report of a
   *  slow Screen can say how it was connected. */
  private async logMediaPath(): Promise<void> {
    const stats = this.stream?.getStats() ?? null;
    if (stats === null) return;
    try {
      console.info("[screen] media path:", describePath(summarizeStats(entriesOf(await stats), null)));
    } catch (error) {
      console.warn("[screen] stats failed", error);
    }
  }

  /** The copy of the last frame stands in for a picture that is being set up again, until the fresh stream renders
   *  one of its own; any other status has something else to show (the live picture, the screencast, an overlay). */
  private syncFrozenFrame(status: StreamStatus): void {
    if (status === "reconnecting") this.frozen.show();
    else if (status === "connected") this.frozen.hideOnNextFrame();
    else this.frozen.hide();
  }

  /** The screencast runs exactly while the stream says no media path connected (spec section 5.4). */
  private syncScreencast(): void {
    const wanted = this.streamStatus === "screencast" && this.session !== null;
    if (wanted && this.screencast === null && this.session !== null) {
      this.screencast = new ScreencastPoller(this.cast, this.session.token);
      this.screencast.start();
    } else if (!wanted && this.screencast !== null) {
      this.screencast.stop();
      this.screencast = null;
    }
  }

  private teardownStream(): void {
    window.clearTimeout(this.signInRetryTimer);
    this.signInFailureDetails = null;
    this.screencast?.stop();
    this.screencast = null;
    this.stream?.close();
    this.socket?.stop();
    this.input?.dispose();
    this.stream = null;
    this.socket = null;
    this.input = null;
    this.session = null;
    this.isNekoOpen = false;
    this.streamStatus = "idle";
    this.remoteCursor.clear();
    this.visibility.reset();
    this.render();
  }

  /** The page is being unloaded: its session is logged out, so sessions do not pile up across page loads (spec
   *  section 6.3), and what was built on it is taken down, so a page that lives on after all signs in afresh rather
   *  than beside a dead socket. */
  private logout(): void {
    if (this.session === null) return;
    const token = this.session.token;
    this.teardownStream();
    // The page is going away: a keepalive request outlives it.
    void fetch(nekoRouteWithToken("/neko/api/logout", token), { method: "POST", keepalive: true });
  }

  /** A take that follows a press on this page (the Take control button, a press on the stage): the request, then
   *  the stage takes the keyboard, so the next key is the Screen's. */
  private async takeControl(): Promise<void> {
    if (!(await this.requestControl())) return;
    this.stage.focus();
  }

  /** Ask the service for control and show its answer; answers whether a request went out (none while one is in
   *  flight, or without a session). */
  private async requestControl(): Promise<boolean> {
    if (this.session === null || this.isTakingControl) return false;
    this.isTakingControl = true;
    try {
      // Nobody follows these takes from a console (the sign-in frame's at session start, a Send waiting on its
      // take): a request that could not reach the Screen is a notice, like a refusal.
      const outcome = await postTakeControl(this.session.session_id).catch((error: unknown): VerbOutcome => {
        console.warn("[screen] take-control failed", error);
        return { ok: false, detail: "Take control failed: the Screen could not be reached" };
      });
      this.showNotice(outcome);
    } finally {
      this.isTakingControl = false;
    }
    // The new controller's layout decides the keyboard map (its stage the Screen's size, through the reporter).
    this.sendKeyboardMap();
    return true;
  }

  private async returnControl(): Promise<void> {
    if (this.session === null) return;
    this.showNotice(await postReturnControl(this.session.session_id));
  }

  private cancelPendingUrl(): void {
    const name = this.state?.chromium.name;
    if (!name || this.session === null) return;
    void postCancelPendingUrl(name, this.session.session_id);
  }
}

// Asked for as the module runs, ahead of the page's load event, and all at once.
const startup = startStartupFetches(() => performance.now());

function bootstrap(): void {
  const mount = document.getElementById("app");
  if (mount === null) return;
  const viewer = new Viewer(mount, parseViewerOptions(window.location.search), startup);
  let handshake: ShellHandshake | null = null;
  const connection = connectToShell({
    capabilities: { navigation: false, closeChord: true },
    onHandshake: (received) => {
      handshake = received;
      viewer.attachShell((title) => connection.location(PAGE_PATH, title));
    },
    onShown: () => viewer.shellShown(true),
    onHidden: () => viewer.shellShown(false),
    onCloseRequest: () => viewer.sendCloseChord(),
  });
  viewer.setFailureHost(connection);
  window.addEventListener("focus", () => connection.focused());
  installElementContextMenu({ connection, handshake: () => handshake, open: createContextMenuOpener().open });
  const events = new ServiceEvents((event) => viewer.handleEvent(event));
  void viewer.loadState(startup.state).finally(() => events.start());
}

window.addEventListener("load", bootstrap);

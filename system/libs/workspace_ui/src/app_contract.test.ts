// @vitest-environment jsdom
//
// The app side of the contract is about what a real browser event carries -- a source
// window and a payload -- so these tests dispatch real MessageEvents at a real (jsdom)
// window whose parent is stood in for.

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  SHELL_CAPABILITIES,
  SHELL_CLOSE_REQUEST,
  SHELL_DRAFT_TEXT,
  SHELL_FOCUSED,
  SHELL_HANDSHAKE,
  SHELL_HIDDEN,
  SHELL_INPUT,
  SHELL_LOCATION,
  SHELL_MESSAGE,
  SHELL_ATTACH_FILES,
  SHELL_FILES_ATTACHED,
  SHELL_NAVIGATE,
  SHELL_OPEN,
  SHELL_OPEN_LINK,
  SHELL_REPORT_BUG,
  SHELL_SHOWN,
  SHELL_SHOW_COACH_CARD,
  SHELL_AGENT_WORKING,
  SHELL_AVATAR_FLIGHT,
  SHELL_AVATAR_FLIGHT_TAKEN,
  SHELL_AVATAR_HOLD,
  SHELL_FIRST_CONVERSATION_STEP,
  SHELL_ONBOARDING_ACTIVITY,
  SHELL_START_TOUR,
  SHELL_LOCATE_TOUR_TARGET,
  SHELL_TOUR_TARGET,
  SHELL_CONTENT_HEIGHT,
  SHELL_KEYBINDINGS_CHANGED,
  SHELL_ASK_AGENT,
  SHELL_ASK_AGENT_RESULT,
  assistRequest,
  SHELL_START_WITH_TEXT,
  SHELL_START_WITH_TEXT_RESULT,
  CHANGE_NOT_ANSWERED_SENTENCE,
  SHELL_THEME,
  FRAME_FOCUS_REQUEST,
  ShellContractError,
  TOUR_TARGET_ATTRIBUTE,
  askAgentToFix,
  boxInFramingViewport,
  bugReportText,
  coachCardPlaceOf,
  connectToShell,
  followShellTheme,
  isAvatarFlightFresh,
  pageBoxOf,
  reportedFailureOf,
  AVATAR_FLIGHT_ANSWER_WAIT_MS,
  AVATAR_FLIGHT_FRESH_MS,
} from "./app_contract";
import type { ShellConnection } from "./app_contract";

const HANDSHAKE = {
  type: SHELL_HANDSHAKE,
  clientId: "client-1",
  windowId: "win-1",
  desktopId: "home",
  app: "chat",
  path: "/?chat=agent-1",
  shellId: "shell-1",
};

let connection: ShellConnection | null = null;
let parentSpy: { postMessage: ReturnType<typeof vi.fn> } | null = null;

/** Frame this window under a spy parent for the duration of the test. */
function framed(): { postMessage: ReturnType<typeof vi.fn> } {
  const parent = { postMessage: vi.fn() };
  Object.defineProperty(window, "parent", { value: parent, configurable: true });
  parentSpy = parent;
  return parent;
}

function deliver(data: unknown, source: unknown): void {
  window.dispatchEvent(new MessageEvent("message", { data, source: source as Window }));
}

/** Connect this window under a spy parent that has handed it a shell's handshake. */
function shellFramed(): { postMessage: ReturnType<typeof vi.fn> } {
  const parent = framed();
  connection = connectToShell({});
  deliver(HANDSHAKE, parent);
  return parent;
}

/** The messages a spy parent received after the capabilities announcement every connect sends first. */
function sentAfterConnect(parent: { postMessage: ReturnType<typeof vi.fn> }): unknown[][] {
  return parent.postMessage.mock.calls.slice(1);
}

afterEach(() => {
  vi.useRealTimers();
  connection?.disconnect();
  connection = null;
  Object.defineProperty(window, "parent", { value: window, configurable: true });
  parentSpy = null;
});

describe("connectToShell", () => {
  it("delivers the handshake, shown, hidden, and close-request from the parent only", () => {
    const parent = framed();
    const handlers = { onHandshake: vi.fn(), onShown: vi.fn(), onHidden: vi.fn(), onCloseRequest: vi.fn() };
    connection = connectToShell(handlers);

    deliver(HANDSHAKE, parent);
    deliver({ type: SHELL_SHOWN }, parent);
    deliver({ type: SHELL_HIDDEN }, parent);
    deliver({ type: SHELL_CLOSE_REQUEST }, parent);
    // A nested frame can post here but is not the parent.
    deliver({ type: SHELL_SHOWN }, {});
    deliver({ type: "shell:unknown" }, parent);
    deliver("not an object", parent);

    expect(handlers.onHandshake).toHaveBeenCalledTimes(1);
    expect(handlers.onHandshake).toHaveBeenCalledWith({
      clientId: "client-1",
      windowId: "win-1",
      desktopId: "home",
      app: "chat",
      path: "/?chat=agent-1",
      canReportBug: false,
      opensLocalFiles: false,
      opensWorkspaceSettings: false,
      showsCoachMarks: false,
      declinesProviderRelay: false,
      grantsMicrophoneOnRequest: false,
      isViewing: false,
      shellId: "shell-1",
    });
    expect(handlers.onShown).toHaveBeenCalledTimes(1);
    expect(handlers.onHidden).toHaveBeenCalledTimes(1);
    expect(handlers.onCloseRequest).toHaveBeenCalledTimes(1);
  });

  it("delivers the shell's focus request from the parent only", () => {
    const parent = framed();
    const onFocusRequest = vi.fn();
    connection = connectToShell({ onFocusRequest });

    deliver({ type: FRAME_FOCUS_REQUEST }, parent);
    deliver({ type: FRAME_FOCUS_REQUEST }, {});

    expect(onFocusRequest).toHaveBeenCalledTimes(1);
  });

  it("drops a handshake without a client id", () => {
    const parent = framed();
    const onHandshake = vi.fn();
    connection = connectToShell({ onHandshake });
    deliver({ ...HANDSHAKE, clientId: undefined }, parent);
    deliver({ ...HANDSHAKE, clientId: "" }, parent);
    expect(onHandshake).not.toHaveBeenCalled();
  });

  it("reads a field the shell does not send as empty, and ignores fields it does not know", () => {
    const parent = framed();
    const onHandshake = vi.fn();
    connection = connectToShell({ onHandshake });
    deliver({ type: SHELL_HANDSHAKE, clientId: "client-1", desktopId: "home", viewId: "home" }, parent);
    expect(onHandshake).toHaveBeenCalledWith({
      clientId: "client-1",
      windowId: "",
      desktopId: "home",
      app: "",
      path: "",
      canReportBug: false,
      opensLocalFiles: false,
      opensWorkspaceSettings: false,
      showsCoachMarks: false,
      declinesProviderRelay: false,
      grantsMicrophoneOnRequest: false,
      isViewing: false,
      shellId: "",
    });
  });

  it("reads whether the embedder opens its shared-files settings, and anything but true as no", () => {
    const parent = framed();
    const onHandshake = vi.fn();
    connection = connectToShell({ onHandshake });
    deliver({ ...HANDSHAKE, opensLocalFiles: true }, parent);
    deliver({ ...HANDSHAKE, opensLocalFiles: "yes" }, parent);
    expect(onHandshake.mock.calls.map((call) => call[0].opensLocalFiles)).toEqual([true, false]);
  });

  it("reads whether the embedder opens its workspace settings, and anything but true as no", () => {
    const parent = framed();
    const onHandshake = vi.fn();
    connection = connectToShell({ onHandshake });
    deliver({ ...HANDSHAKE, opensWorkspaceSettings: true }, parent);
    deliver({ ...HANDSHAKE, opensWorkspaceSettings: 1 }, parent);
    expect(onHandshake.mock.calls.map((call) => call[0].opensWorkspaceSettings)).toEqual([true, false]);
  });

  it("reads whether the embedder draws coach marks on its own controls, and anything but true as no", () => {
    const parent = framed();
    const onHandshake = vi.fn();
    connection = connectToShell({ onHandshake });
    deliver({ ...HANDSHAKE, showsCoachMarks: true }, parent);
    deliver({ ...HANDSHAKE, showsCoachMarks: "true" }, parent);
    deliver(HANDSHAKE, parent);
    expect(onHandshake.mock.calls.map((call) => call[0].showsCoachMarks)).toEqual([true, false, false]);
  });

  it("reads whether the embedder said it relays no provider sign-in, and anything but true as no", () => {
    const parent = framed();
    const onHandshake = vi.fn();
    connection = connectToShell({ onHandshake });
    deliver({ ...HANDSHAKE, declinesProviderRelay: true }, parent);
    deliver({ ...HANDSHAKE, declinesProviderRelay: "true" }, parent);
    deliver(HANDSHAKE, parent);
    expect(onHandshake.mock.calls.map((call) => call[0].declinesProviderRelay)).toEqual([true, false, false]);
  });

  it("reads whether the embedder said it grants the microphone on request, and anything but true as no", () => {
    const parent = framed();
    const onHandshake = vi.fn();
    connection = connectToShell({ onHandshake });
    deliver({ ...HANDSHAKE, grantsMicrophoneOnRequest: true }, parent);
    deliver({ ...HANDSHAKE, grantsMicrophoneOnRequest: "true" }, parent);
    deliver(HANDSHAKE, parent);
    expect(onHandshake.mock.calls.map((call) => call[0].grantsMicrophoneOnRequest)).toEqual([true, false, false]);
  });

  it("reads whether the window is being viewed on somebody else's desktop, and anything but true as no", () => {
    const parent = framed();
    const onHandshake = vi.fn();
    connection = connectToShell({ onHandshake });
    deliver({ ...HANDSHAKE, isViewing: true }, parent);
    deliver(HANDSHAKE, parent);
    expect(onHandshake.mock.calls.map((call) => call[0].isViewing)).toEqual([true, false]);
  });

  it("announces its capabilities to the parent once, before anything else", () => {
    const parent = framed();
    connection = connectToShell({});
    expect(parent.postMessage.mock.calls).toEqual([
      [{ type: SHELL_CAPABILITIES, navigation: false, closeChord: false }, "*"],
    ]);

    connection.disconnect();
    const navigating = connectToShell({
      onNavigate: vi.fn(),
      capabilities: { navigation: true, closeChord: false },
    });
    expect(parent.postMessage.mock.calls[1]).toEqual([
      { type: SHELL_CAPABILITIES, navigation: true, closeChord: false },
      "*",
    ]);
    navigating.disconnect();

    const closing = connectToShell({
      onCloseRequest: vi.fn(),
      capabilities: { navigation: false, closeChord: true },
    });
    expect(parent.postMessage.mock.calls[2]).toEqual([
      { type: SHELL_CAPABILITIES, navigation: false, closeChord: true },
      "*",
    ]);
    closing.disconnect();
  });

  it("refuses a navigate handler without the capability, and the capability without a handler", () => {
    framed();
    expect(() => connectToShell({ onNavigate: vi.fn() })).toThrow(ShellContractError);
    expect(() => connectToShell({ capabilities: { navigation: true, closeChord: false } })).toThrow(
      ShellContractError,
    );
  });

  it("refuses the close-chord capability without a close handler", () => {
    framed();
    expect(() => connectToShell({ capabilities: { navigation: false, closeChord: true } })).toThrow(
      ShellContractError,
    );
  });

  it("delivers a navigate with a string path from the parent only", () => {
    const parent = framed();
    const onNavigate = vi.fn();
    connection = connectToShell({ onNavigate, capabilities: { navigation: true, closeChord: false } });

    deliver({ type: SHELL_NAVIGATE, path: "/?chat=agent-2" }, parent);
    deliver({ type: SHELL_NAVIGATE, path: 7 }, parent);
    deliver({ type: SHELL_NAVIGATE, path: "/elsewhere" }, {});

    expect(onNavigate.mock.calls).toEqual([["/?chat=agent-2"]]);
  });

  it("takes a hand-over of files from the parent once, and answers when the page took it", () => {
    const parent = framed();
    const picture = new File(["png"], "harbour.png", { type: "image/png" });
    const onAttachFiles = vi
      .fn<(files: readonly File[]) => boolean>()
      .mockReturnValueOnce(false)
      .mockReturnValue(true);
    connection = connectToShell({ onAttachFiles });

    // Not taken yet (the page is not ready): no answer, so the shell sends it again.
    deliver({ type: SHELL_ATTACH_FILES, id: "hand-1", files: [picture] }, parent);
    expect(sentAfterConnect(parent)).toEqual([]);
    // Taken; the same hand-over sent again is answered without being taken twice.
    deliver({ type: SHELL_ATTACH_FILES, id: "hand-1", files: [picture, "not a file"] }, parent);
    deliver({ type: SHELL_ATTACH_FILES, id: "hand-1", files: [picture] }, parent);
    // Not the parent's, or carrying no file: dropped.
    deliver({ type: SHELL_ATTACH_FILES, id: "hand-2", files: [picture] }, {});
    deliver({ type: SHELL_ATTACH_FILES, id: "hand-3", files: ["not a file"] }, parent);
    deliver({ type: SHELL_ATTACH_FILES, id: 4, files: [picture] }, parent);

    expect(onAttachFiles.mock.calls).toEqual([[[picture]], [[picture]]]);
    expect(sentAfterConnect(parent)).toEqual([
      [{ type: SHELL_FILES_ATTACHED, id: "hand-1" }, "*"],
      [{ type: SHELL_FILES_ATTACHED, id: "hand-1" }, "*"],
    ]);
  });

  it("posts focused, location, openPath, the text start, the ask, draftText, showCoachCard, agentWorking, avatarHold, avatarFlight, firstConversationStep, startTour, reportOnboardingActivity, sendMessage, and openLink with the contract shapes", () => {
    vi.useFakeTimers({ now: 1_700_000_000_000 });
    const parent = shellFramed();
    const live = connection as ShellConnection;

    live.focused();
    live.location("/docs", "Docs");
    live.openPath("/?chat=agent-3", "focus");
    live.openPath("/new", "new");
    live.startWithText("Free up space.");
    live.askAgent("Fix this.");
    live.draftText("Explain this element:");
    live.showCoachCard("Your connections live here.", { chromeAnchor: "permissions" });
    live.showCoachCard("Tell the agent what to build.", { target: "avatar" });
    live.agentWorking(true);
    live.agentWorking(false);
    live.avatarHold(true);
    live.avatarFlight({ left: 12.5, top: 40, width: 19.2, height: 19.2 });
    live.firstConversationStep(true, false);
    live.firstConversationStep(false, true);
    live.startTour();
    live.reportOnboardingActivity({ kind: "checklist_item_clicked", itemId: "new_chat", isDone: true });
    live.reportOnboardingActivity({
      kind: "getting_started_action",
      actionKind: "template_adopted",
      actionKey: "orchard",
    });
    live.sendMessage("open:file", { path: "/home/user/plan.md", type: "ignored" });
    live.openLink("http://files-ab12cd34.host-0123.localhost:8421/");

    expect(sentAfterConnect(parent)).toEqual([
      [{ type: SHELL_FOCUSED }, "*"],
      [{ type: SHELL_LOCATION, path: "/docs", title: "Docs" }, "*"],
      [{ type: SHELL_OPEN, path: "/?chat=agent-3", ifPresent: "focus" }, "*"],
      [{ type: SHELL_OPEN, path: "/new", ifPresent: "new" }, "*"],
      [{ type: SHELL_START_WITH_TEXT, text: "Free up space.", requestId: expect.any(String) }, "*"],
      [{ type: SHELL_ASK_AGENT, text: "Fix this.", requestId: expect.any(String) }, "*"],
      [{ type: SHELL_DRAFT_TEXT, text: "Explain this element:" }, "*"],
      [{ type: SHELL_SHOW_COACH_CARD, text: "Your connections live here.", chromeAnchor: "permissions" }, "*"],
      [{ type: SHELL_SHOW_COACH_CARD, text: "Tell the agent what to build.", target: "avatar" }, "*"],
      [{ type: SHELL_AGENT_WORKING, isWorking: true }, "*"],
      [{ type: SHELL_AGENT_WORKING, isWorking: false }, "*"],
      [{ type: SHELL_AVATAR_HOLD, isHeld: true }, "*"],
      [
        {
          type: SHELL_AVATAR_FLIGHT,
          box: { left: 12.5, top: 40, width: 19.2, height: 19.2 },
          sentAt: 1_700_000_000_000,
        },
        "*",
      ],
      [{ type: SHELL_FIRST_CONVERSATION_STEP, isPending: true, isTourAsked: false }, "*"],
      [{ type: SHELL_FIRST_CONVERSATION_STEP, isPending: false, isTourAsked: true }, "*"],
      [{ type: SHELL_START_TOUR }, "*"],
      [{ type: SHELL_ONBOARDING_ACTIVITY, kind: "checklist_item_clicked", itemId: "new_chat", isDone: true }, "*"],
      [
        {
          type: SHELL_ONBOARDING_ACTIVITY,
          kind: "getting_started_action",
          actionKind: "template_adopted",
          actionKey: "orchard",
        },
        "*",
      ],
      [{ type: SHELL_MESSAGE, message: { type: "open:file", path: "/home/user/plan.md" } }, "*"],
      [{ type: SHELL_OPEN_LINK, url: "http://files-ab12cd34.host-0123.localhost:8421/" }, "*"],
    ]);
  });

  it("has a shell once a handshake with a client id arrives from the parent, and none on a top-level page", () => {
    const parent = framed();
    const live = connectToShell({});
    expect(live.hasShell()).toBe(false);
    deliver({ ...HANDSHAKE, clientId: "" }, parent);
    deliver(HANDSHAKE, {});
    expect(live.hasShell()).toBe(false);
    deliver(HANDSHAKE, parent);
    expect(live.hasShell()).toBe(true);
    live.disconnect();
    Object.defineProperty(window, "parent", { value: window, configurable: true });
    connection = connectToShell({});
    deliver(HANDSHAKE, window);
    expect(connection.hasShell()).toBe(false);
  });

  it("can report a bug while the shell's latest handshake says so, and asks the shell to open the report", () => {
    const parent = framed();
    connection = connectToShell({});
    expect(connection.canReportBug()).toBe(false);
    deliver(HANDSHAKE, parent);
    expect(connection.canReportBug()).toBe(false);
    // The shell hands every page a fresh handshake once Imbue Studio says it opens its bug report.
    deliver({ ...HANDSHAKE, canReportBug: true }, parent);
    expect(connection.canReportBug()).toBe(true);
    deliver({ ...HANDSHAKE, canReportBug: false }, {});
    expect(connection.canReportBug()).toBe(true);
    connection.reportBug({ message: "Docs couldn't save.", details: "HTTP 500\nboom" });
    expect(parent.postMessage).toHaveBeenLastCalledWith(
      { type: SHELL_REPORT_BUG, message: "Docs couldn't save.", details: "HTTP 500\nboom" },
      "*",
    );
    deliver({ ...HANDSHAKE, canReportBug: "yes" }, parent);
    expect(connection.canReportBug()).toBe(false);
  });

  it("is inert on a top-level page", () => {
    const onShown = vi.fn();
    connection = connectToShell({ onShown });
    expect(connection.isFramed).toBe(false);
    connection.focused();
    deliver({ type: SHELL_SHOWN }, window);
    expect(onShown).not.toHaveBeenCalled();
    expect(parentSpy).toBeNull();
  });

  it("delivers the shell's answer to an avatar flight from the parent only, and only when it is a boolean", () => {
    const parent = framed();
    const onAvatarFlightTaken = vi.fn();
    connection = connectToShell({ onAvatarFlightTaken });

    deliver({ type: SHELL_AVATAR_FLIGHT_TAKEN, isTaken: true }, parent);
    deliver({ type: SHELL_AVATAR_FLIGHT_TAKEN, isTaken: true }, {});
    deliver({ type: SHELL_AVATAR_FLIGHT_TAKEN, isTaken: "yes" }, parent);
    deliver({ type: SHELL_AVATAR_FLIGHT_TAKEN }, parent);
    deliver({ type: SHELL_AVATAR_FLIGHT_TAKEN, isTaken: false }, parent);

    expect(onAvatarFlightTaken.mock.calls).toEqual([[true], [false]]);
  });

  it("re-fetch request on a keybindings change reaches the handler", () => {
    const parent = framed();
    const onKeybindingsChanged = vi.fn();
    connection = connectToShell({ onKeybindingsChanged });
    deliver({ type: SHELL_KEYBINDINGS_CHANGED }, parent);
    expect(onKeybindingsChanged).toHaveBeenCalledTimes(1);
  });

  it("stops listening once disconnected", () => {
    const parent = framed();
    const onShown = vi.fn();
    const live = connectToShell({ onShown });
    live.disconnect();
    deliver({ type: SHELL_SHOWN }, parent);
    expect(onShown).not.toHaveBeenCalled();
  });
});

/** A constructable ResizeObserver stand-in (jsdom has none) whose callback a test runs the way the browser does
 *  after a layout. */
class StubResizeObserver {
  static instances: StubResizeObserver[] = [];
  readonly observed: [Element, ResizeObserverOptions | undefined][] = [];
  readonly disconnect = vi.fn();
  constructor(readonly callback: ResizeObserverCallback) {
    StubResizeObserver.instances.push(this);
  }
  observe(target: Element, options?: ResizeObserverOptions): void {
    this.observed.push([target, options]);
  }
  fire(): void {
    this.callback([], this as unknown as ResizeObserver);
  }
}

describe("a framed page's controls for the tour", () => {
  /** A control of the page's marked as tour ``target``, laid out at ``box`` (one with no size is not laid out). */
  function markedControl(target: string, box: { left: number; top: number; width: number; height: number }): void {
    const element = document.createElement("button");
    element.setAttribute(TOUR_TARGET_ATTRIBUTE, target);
    element.getBoundingClientRect = () => box as DOMRect;
    document.body.append(element);
  }

  afterEach(() => {
    document.body.replaceChildren();
  });

  it("answers where the first laid-out control marked as the target is, or with no box when none is", () => {
    const parent = framed();
    connection = connectToShell({});
    markedControl("model-picker", { left: 0, top: 0, width: 0, height: 0 });
    markedControl("model-picker", { left: 40, top: 500, width: 120, height: 24 });
    deliver({ type: SHELL_LOCATE_TOUR_TARGET, target: "model-picker" }, parent);
    deliver({ type: SHELL_LOCATE_TOUR_TARGET, target: "composer-plus" }, parent);
    // A control the contract does not name goes unanswered, as does a question from anyone but the shell.
    deliver({ type: SHELL_LOCATE_TOUR_TARGET, target: "send-button" }, parent);
    deliver({ type: SHELL_LOCATE_TOUR_TARGET, target: "model-picker" }, window);
    expect(sentAfterConnect(parent)).toEqual([
      [{ type: SHELL_TOUR_TARGET, target: "model-picker", box: { left: 40, top: 500, width: 120, height: 24 } }, "*"],
      [{ type: SHELL_TOUR_TARGET, target: "composer-plus", box: null }, "*"],
    ]);
  });

  it("finds a control in a frame of the page's own origin, on the page's viewport, but none in a hidden frame", () => {
    const parent = framed();
    connection = connectToShell({});
    // A frame held hidden, which marks the control too, and the frame shown, at (100, 50).
    for (const isShown of [false, true]) {
      const frame = document.createElement("iframe");
      document.body.append(frame);
      const frameBox = isShown
        ? { left: 100, top: 50, width: 800, height: 600 }
        : { left: 0, top: 0, width: 0, height: 0 };
      frame.getBoundingClientRect = () => frameBox as DOMRect;
      const inner = frame.contentDocument;
      if (inner === null) throw new Error("the frame has no document");
      const control = inner.createElement("button");
      control.setAttribute(TOUR_TARGET_ATTRIBUTE, "composer-plus");
      control.getBoundingClientRect = () => ({ left: 20, top: 500, width: 28, height: 28 }) as DOMRect;
      inner.body.append(control);
    }
    deliver({ type: SHELL_LOCATE_TOUR_TARGET, target: "composer-plus" }, parent);
    expect(sentAfterConnect(parent)).toEqual([
      [{ type: SHELL_TOUR_TARGET, target: "composer-plus", box: { left: 120, top: 550, width: 28, height: 28 } }, "*"],
    ]);
  });

  it("reads a box from an answer only when it is one, with a size", () => {
    expect(pageBoxOf({ left: 1, top: 2, width: 3, height: 4 })).toEqual({ left: 1, top: 2, width: 3, height: 4 });
    expect(pageBoxOf(null)).toBeNull();
    expect(pageBoxOf("a box")).toBeNull();
    expect(pageBoxOf({ left: 1, top: 2, width: 3 })).toBeNull();
    expect(pageBoxOf({ left: 1, top: 2, width: 3, height: Number.NaN })).toBeNull();
    expect(pageBoxOf({ left: 1, top: 2, width: 0, height: 4 })).toBeNull();
  });
});

describe("a framed page's content height", () => {
  beforeEach(() => {
    StubResizeObserver.instances = [];
    vi.stubGlobal("ResizeObserver", StubResizeObserver);
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  function sizedElement(
    width: number,
    height: number,
  ): { element: HTMLElement; size: (w: number, h: number) => void } {
    const element = document.createElement("main");
    const size = (w: number, h: number): void => {
      vi.spyOn(element, "getBoundingClientRect").mockReturnValue(DOMRect.fromRect({ width: w, height: h }));
    };
    size(width, height);
    return { element, size };
  }

  function contentHeights(parent: { postMessage: ReturnType<typeof vi.fn> }): unknown[] {
    return sentAfterConnect(parent)
      .map(([message]) => message)
      .filter((message) => (message as { type?: string }).type === SHELL_CONTENT_HEIGHT);
  }

  it("reports the content's size once a shell greets the page, each new size after, and the last again on a greeting", () => {
    const parent = framed();
    connection = connectToShell({});
    const content = sizedElement(280, 164.5);
    connection.reportContentHeight(content.element);
    const [observer] = StubResizeObserver.instances;
    expect(observer.observed).toEqual([[content.element, { box: "border-box" }]]);

    observer.fire();
    expect(contentHeights(parent)).toEqual([]);
    deliver(HANDSHAKE, parent);
    content.size(280, 200);
    observer.fire();
    deliver(HANDSHAKE, parent);

    expect(contentHeights(parent)).toEqual([
      { type: SHELL_CONTENT_HEIGHT, height: 164.5, width: 280 },
      { type: SHELL_CONTENT_HEIGHT, height: 200, width: 280 },
      { type: SHELL_CONTENT_HEIGHT, height: 200, width: 280 },
    ]);
  });

  it("skips an empty box, watches only the element named last, and stops once disconnected", () => {
    const parent = shellFramed();
    const first = sizedElement(280, 164);
    const second = sizedElement(300, 120);
    connection?.reportContentHeight(first.element);
    first.size(0, 0);
    StubResizeObserver.instances[0].fire();
    connection?.reportContentHeight(second.element);
    expect(StubResizeObserver.instances[0].disconnect).toHaveBeenCalled();
    StubResizeObserver.instances[1].fire();
    connection?.disconnect();

    expect(contentHeights(parent)).toEqual([{ type: SHELL_CONTENT_HEIGHT, height: 120, width: 300 }]);
    expect(StubResizeObserver.instances[1].disconnect).toHaveBeenCalled();
  });

  it("answers a greeting with nothing while the element named last has no box, never with an earlier element's size", () => {
    const parent = shellFramed();
    connection?.reportContentHeight(sizedElement(280, 164).element);
    StubResizeObserver.instances[0].fire();
    connection?.reportContentHeight(sizedElement(0, 0).element);
    StubResizeObserver.instances[1].fire();

    deliver(HANDSHAKE, parent);

    expect(contentHeights(parent)).toEqual([{ type: SHELL_CONTENT_HEIGHT, height: 164, width: 280 }]);
  });

  it("watches nothing on a top-level page", () => {
    connection = connectToShell({});
    connection.reportContentHeight(sizedElement(280, 164).element);
    expect(StubResizeObserver.instances).toEqual([]);
  });
});

describe("a framed page's input reports", () => {
  it("posts shell:input on a pointer press or a key, at most once per interval", () => {
    vi.useFakeTimers();
    try {
      const parent = shellFramed();
      const inputs = (): unknown[][] =>
        sentAfterConnect(parent).filter(([message]) => (message as { type?: string }).type === SHELL_INPUT);

      window.dispatchEvent(new Event("pointerdown"));
      window.dispatchEvent(new Event("keydown"));
      expect(inputs()).toEqual([[{ type: SHELL_INPUT }, "*"]]);

      // Past the throttle the next touch reports again; activity is measured in minutes, so this loses nothing.
      vi.setSystemTime(Date.now() + 21_000);
      window.dispatchEvent(new Event("keydown"));
      expect(inputs()).toHaveLength(2);
    } finally {
      vi.useRealTimers();
    }
  });

  it("reports no input from an unframed page, which the shell's own window already hears", () => {
    connection = connectToShell({});
    const posted = vi.spyOn(window, "postMessage");
    window.dispatchEvent(new Event("pointerdown"));
    expect(posted).not.toHaveBeenCalled();
    posted.mockRestore();
  });
});

describe("followShellTheme", () => {
  it("follows the parent's theme messages alone, without posting anything", () => {
    const parent = framed();
    const onTheme = vi.fn();
    const stop = followShellTheme(onTheme);

    deliver({ type: SHELL_THEME, theme: "windows-2000", revision: "r1", workspaceColor: "" }, parent);
    deliver({ type: SHELL_THEME, theme: "mac-classic" }, parent);
    deliver({ type: SHELL_THEME, theme: 7 }, parent);
    deliver({ type: SHELL_THEME, theme: "mac-classic", revision: "r2" }, {});
    deliver({ type: SHELL_SHOWN }, parent);
    stop();
    deliver({ type: SHELL_THEME, theme: "standard", revision: "r3" }, parent);

    expect(onTheme.mock.calls).toEqual([
      ["windows-2000", "r1", false, ""],
      ["mac-classic", "", false, null],
    ]);
    expect(parent.postMessage).not.toHaveBeenCalled();
  });
});

describe("connectToShell's theme", () => {
  it("delivers the parent's theme with its revision, an empty revision when it names none, a preview flag, and the workspace colour", () => {
    const parent = framed();
    const onTheme = vi.fn();
    connection = connectToShell({ onTheme });

    deliver({ type: SHELL_THEME, theme: "windows-2000", revision: "r1" }, parent);
    deliver({ type: SHELL_THEME, theme: "mac-classic" }, parent);
    deliver(
      { type: SHELL_THEME, theme: "paper", revision: "r2", isPreview: true, workspaceColor: "1-0b292b" },
      parent,
    );
    deliver({ type: SHELL_THEME, theme: 7, revision: "r3" }, parent);
    deliver({ type: SHELL_THEME, theme: "ink", revision: "r4" }, {});

    expect(onTheme.mock.calls).toEqual([
      ["windows-2000", "r1", false, null],
      ["mac-classic", "", false, null],
      ["paper", "r2", true, "1-0b292b"],
    ]);
  });
});

describe("a framed page's link clicks", () => {
  /** Whether each click was cancelled, as the last listener of its bubbling sees it; the click is then cancelled, so
   *  the test document never navigates. */
  let cancelled: boolean[] = [];
  const observeClick = (event: Event): void => {
    cancelled.push(event.defaultPrevented);
    event.preventDefault();
  };
  let opened: ReturnType<typeof vi.spyOn>;

  function connect(): { postMessage: ReturnType<typeof vi.fn> } {
    const parent = shellFramed();
    window.addEventListener("click", observeClick);
    window.addEventListener("auxclick", observeClick);
    return parent;
  }

  function click(html: string, init: MouseEventInit = {}, type: "click" | "auxclick" = "click"): void {
    document.body.innerHTML = html;
    const target = document.querySelector("[data-click]") ?? document.querySelector("a, area");
    target?.dispatchEvent(new MouseEvent(type, { bubbles: true, cancelable: true, composed: true, ...init }));
  }

  beforeEach(() => {
    cancelled = [];
    opened = vi.spyOn(window, "open").mockImplementation(() => null);
  });

  afterEach(() => {
    window.removeEventListener("click", observeClick);
    window.removeEventListener("auxclick", observeClick);
    opened.mockRestore();
    document.body.innerHTML = "";
  });

  it.each([
    ["a local URL", "http://localhost:5173/preview?x=1"],
    ["a file URL", "file:///home/user/workspace/plan.md"],
    ["another app's address", "http://files-ab12cd34.host-0123.localhost:8421/home/user/?view"],
    ["another app's share address", "https://files-ab12cd34.0123456789abcdef0123456789abcdef.us1.example.com/"],
    ["a web link", "https://example.com/docs"],
    ["mailto", "mailto:someone@example.com"],
    ["tel", "tel:+15551234567"],
    ["a custom-scheme link", "slack://channel?id=C1"],
  ])("hands %s to the shell and keeps the page where it is, whatever its target", (_what, href) => {
    const parent = connect();
    click(`<a href="${href}"><span data-click>open</span></a>`);
    click(`<a href="${href}" target="_blank">open</a>`);
    expect(sentAfterConnect(parent)).toEqual([
      [{ type: SHELL_OPEN_LINK, url: new URL(href).href }, "*"],
      [{ type: SHELL_OPEN_LINK, url: new URL(href).href }, "*"],
    ]);
    expect(cancelled).toEqual([true, true]);
    expect(opened).not.toHaveBeenCalled();
  });

  it("hands a modified click on another origin's link to the shell like a plain one", () => {
    const parent = connect();
    click('<a href="https://example.com/docs">out</a>', { metaKey: true });
    expect(sentAfterConnect(parent)).toEqual([[{ type: SHELL_OPEN_LINK, url: "https://example.com/docs" }, "*"]]);
    expect(cancelled).toEqual([true]);
    expect(opened).not.toHaveBeenCalled();
  });

  it("leaves a plain click on a link to the page's own origin to the page", () => {
    const parent = connect();
    click('<a href="/docs/intro?tab=2">intro</a>');
    expect(sentAfterConnect(parent)).toEqual([]);
    expect(cancelled).toEqual([false]);
  });

  it.each<[string, string, MouseEventInit, "click" | "auxclick"]>([
    ["a link naming a new browsing context", ' target="_blank"', {}, "click"],
    ["a link naming the top browsing context", ' target="_top"', {}, "click"],
    ["a link naming a browsing context that is no frame of the page", ' target="docs"', {}, "click"],
    ["a command-click", "", { metaKey: true }, "click"],
    ["a control-click", "", { ctrlKey: true }, "click"],
    ["a shift-click", "", { shiftKey: true }, "click"],
    ["a middle click", "", { button: 1 }, "auxclick"],
  ])("opens a page of its own app beside it for %s", (_what, attributes, init, type) => {
    const parent = connect();
    click(`<a href="/docs/intro?tab=2#part"${attributes}>intro</a>`, init, type);
    expect(sentAfterConnect(parent)).toEqual([
      [{ type: SHELL_OPEN, path: "/docs/intro?tab=2", ifPresent: "focus" }, "*"],
    ]);
    expect(cancelled).toEqual([true]);
  });

  it("leaves a click the page handled, a download, another scheme, and a right-button click to the page", () => {
    const parent = connect();
    document.body.innerHTML = '<a id="handled" href="http://localhost:5173/">handled</a>';
    document.getElementById("handled")?.addEventListener("click", (event) => event.preventDefault());
    document.getElementById("handled")?.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
    click('<a href="http://localhost:5173/report.csv" download>report</a>');
    click('<a href="javascript:void(0)">run</a>');
    click('<a href="http://localhost:5173/">menu</a>', { button: 2 }, "auxclick");
    expect(sentAfterConnect(parent)).toEqual([]);
    expect(opened).not.toHaveBeenCalled();
    expect(cancelled).toEqual([true, false, false, false]);
  });

  it("leaves a plain click on a link into a frame of the page to the page, and opens a window for a modified one", () => {
    const parent = connect();
    const frameAndLink = (href: string): string =>
      `<iframe name="preview"></iframe><a href="${href}" target="preview">x</a>`;
    click(frameAndLink("http://localhost:5173/"));
    click(frameAndLink("/docs/intro"));
    click(frameAndLink("/docs/intro"), { metaKey: true });
    expect(sentAfterConnect(parent)).toEqual([[{ type: SHELL_OPEN, path: "/docs/intro", ifPresent: "focus" }, "*"]]);
    expect(cancelled).toEqual([false, false, true]);
  });

  it("leaves every link click to the browser until a shell's handshake arrives", () => {
    const parent = framed();
    connection = connectToShell({});
    window.addEventListener("click", observeClick);
    click('<a href="http://localhost:5173/">local</a>');
    click('<a href="https://example.com/" target="_blank">out</a>');
    click('<a href="/docs/intro" target="_blank">intro</a>');
    expect(sentAfterConnect(parent)).toEqual([]);
    expect(cancelled).toEqual([false, false, false]);
    deliver(HANDSHAKE, parent);
    click('<a href="https://example.com/" target="_blank">out</a>');
    expect(sentAfterConnect(parent)).toEqual([[{ type: SHELL_OPEN_LINK, url: "https://example.com/" }, "*"]]);
    expect(cancelled).toEqual([false, false, false, true]);
  });

  it("leaves every link click alone on a top-level page, and once disconnected", () => {
    connection = connectToShell({});
    window.addEventListener("click", observeClick);
    click('<a href="http://localhost:5173/">local</a>');
    click('<a href="https://example.com/">out</a>');
    const parent = framed();
    const live = connectToShell({});
    live.disconnect();
    click('<a href="http://localhost:5173/">local</a>');
    expect(parent.postMessage.mock.calls).toEqual([
      [{ type: SHELL_CAPABILITIES, navigation: false, closeChord: false }, "*"],
    ]);
    expect(opened).not.toHaveBeenCalled();
    expect(cancelled).toEqual([false, false, false]);
  });
});

describe("a framed page's scripted popups", () => {
  let nativeOpen: ReturnType<typeof vi.fn>;
  let savedOpen: typeof window.open;

  beforeEach(() => {
    savedOpen = window.open;
    nativeOpen = vi.fn(() => ({ closed: false }) as unknown as Window);
    window.open = nativeOpen as unknown as typeof window.open;
  });

  afterEach(() => {
    connection?.disconnect();
    connection = null;
    window.open = savedOpen;
  });

  it.each([
    ["a local URL", "http://localhost:5173/preview?x=1"],
    ["another app's address", "http://files-ab12cd34.host-0123.localhost:8421/home/user/?view"],
    ["a file URL", "file:///home/user/workspace/plan.md"],
  ])("hands %s to the shell, opens no window, and answers null", (_what, url) => {
    const parent = shellFramed();
    expect(window.open(url, "_blank", "noopener")).toBeNull();
    expect(sentAfterConnect(parent)).toEqual([[{ type: SHELL_OPEN_LINK, url: new URL(url).href }, "*"]]);
    expect(nativeOpen).not.toHaveBeenCalled();
  });

  it("opens a page of its own app as a window of the app, its path and query kept", () => {
    const parent = shellFramed();
    expect(window.open("/docs/intro?tab=2#part")).toBeNull();
    expect(sentAfterConnect(parent)).toEqual([
      [{ type: SHELL_OPEN, path: "/docs/intro?tab=2", ifPresent: "focus" }, "*"],
    ]);
    expect(nativeOpen).not.toHaveBeenCalled();
  });

  it("leaves another site, a blank window, a call with no URL, and other schemes to the browser's own window.open", () => {
    const parent = shellFramed();
    const calls: unknown[][] = [
      ["https://example.com/sign-in", "signin", "popup"],
      ["mailto:someone@example.com"],
      ["slack://channel?id=C1"],
      ["about:blank"],
      [],
      [""],
      ["javascript:void(0)"],
    ];
    for (const args of calls) {
      expect((window.open as (...a: unknown[]) => Window | null)(...args)).toEqual({ closed: false });
    }
    expect(nativeOpen.mock.calls).toEqual(calls);
    expect(sentAfterConnect(parent)).toEqual([]);
  });

  it("follows a call naming _self as a plain click, and leaves one naming a frame of the page to the browser", () => {
    const parent = shellFramed();
    document.body.innerHTML = '<iframe name="preview"></iframe>';
    const open = window.open as (...a: unknown[]) => Window | null;
    expect(open("/docs/intro", "_self")).toEqual({ closed: false });
    expect(open("http://localhost:5173/preview", "_SELF")).toBeNull();
    expect(open("https://example.com/docs", "_self")).toBeNull();
    expect(open("slack://channel?id=C1", "_self")).toBeNull();
    expect(open("http://localhost:5173/preview", "preview")).toEqual({ closed: false });
    expect(open("/docs/intro", "preview")).toEqual({ closed: false });
    expect(nativeOpen.mock.calls).toEqual([
      ["/docs/intro", "_self"],
      ["http://localhost:5173/preview", "preview"],
      ["/docs/intro", "preview"],
    ]);
    expect(sentAfterConnect(parent)).toEqual([
      [{ type: SHELL_OPEN_LINK, url: "http://localhost:5173/preview" }, "*"],
      [{ type: SHELL_OPEN_LINK, url: "https://example.com/docs" }, "*"],
      [{ type: SHELL_OPEN_LINK, url: "slack://channel?id=C1" }, "*"],
    ]);
    document.body.innerHTML = "";
  });

  it("leaves every popup to the browser's own window.open until a shell's handshake arrives", () => {
    const parent = framed();
    connection = connectToShell({});
    expect(window.open("http://localhost:5173/preview")).toEqual({ closed: false });
    expect(window.open("/docs/intro")).toEqual({ closed: false });
    expect(nativeOpen.mock.calls).toEqual([["http://localhost:5173/preview"], ["/docs/intro"]]);
    expect(sentAfterConnect(parent)).toEqual([]);
  });

  it("leaves window.open alone on a top-level page, and puts it back once disconnected", () => {
    connection = connectToShell({});
    expect(window.open).toBe(nativeOpen);
    connection.disconnect();
    framed();
    connection = connectToShell({});
    expect(window.open).not.toBe(nativeOpen);
    connection.disconnect();
    connection = null;
    expect(window.open).toBe(nativeOpen);
  });
});

describe("askAgentToFix", () => {
  /** The task the shell was asked to give an agent. */
  function askedText(parent: { postMessage: ReturnType<typeof vi.fn> }): string {
    const [message] = parent.postMessage.mock.lastCall as [Record<string, unknown>, string];
    expect(message.type).toBe(SHELL_ASK_AGENT);
    return message.text as string;
  }

  it("asks the shell with a task that says what failed and carries the details as they are", () => {
    const parent = shellFramed();
    const details = "HTTP 502\ndocs answered the launch with 500: boom\n  at render (``` in a template)";
    askAgentToFix(connection as ShellConnection, { whatFailed: "Docs couldn't open that", details });

    const text = askedText(parent);
    expect(text.startsWith("Imbue Studio showed the user this failure: Docs couldn't open that.\n\n")).toBe(true);
    // Imbue Studio wrote it, so it never speaks as the user.
    expect(text).toMatch(/tell the user what was wrong/);
    expect(text).not.toMatch(/\b(me|my|I)\b/);
    // The details sit whole inside a fence the backticks among them cannot close.
    const fenced = text.match(/^(`{4,})\n([\s\S]*?)\n\1$/m);
    expect(fenced?.[2]).toBe(details);
  });

  it("gives a failure without details as its sentence and the task alone", () => {
    const parent = shellFramed();
    askAgentToFix(connection as ShellConnection, { whatFailed: "This window couldn't be closed.", details: "  " });
    const text = askedText(parent);
    expect(text.startsWith("Imbue Studio showed the user this failure: This window couldn't be closed.\n\n")).toBe(
      true,
    );
    expect(text).not.toContain("`");
    expect(text).not.toContain("closed..");
  });

  it("ends the task with the instruction the ask names in place of the default, and says where the ask goes", () => {
    const parent = shellFramed();
    const instruction = "Start it again, then tell the user what was wrong.";
    askAgentToFix(
      connection as ShellConnection,
      { whatFailed: "Terminal isn't running.", details: null, instruction },
      "main-chat",
    );
    const [message] = parent.postMessage.mock.lastCall as [Record<string, unknown>, string];
    expect(message.text).toBe(`Imbue Studio showed the user this failure: Terminal isn't running.\n\n${instruction}`);
    expect(message.delivery).toBe("main-chat");

    // An ask about a notice that reports no failure leads with that.
    askAgentToFix(connection as ShellConnection, {
      whatFailed: "The previous version is restored.",
      details: null,
      instruction,
      shown: "notice",
    });
    const [notice] = parent.postMessage.mock.lastCall as [Record<string, unknown>, string];
    expect(notice.text).toBe(
      `Imbue Studio showed the user this notice: The previous version is restored.\n\n${instruction}`,
    );

    // The default delivery is left off the wire.
    askAgentToFix(connection as ShellConnection, { whatFailed: "Terminal isn't running.", details: null });
    const [plain] = parent.postMessage.mock.lastCall as [Record<string, unknown>, string];
    expect("delivery" in plain).toBe(false);
  });
});

describe("assistRequest", () => {
  it("puts the assist command first, then the app and the window an ask was pressed in", () => {
    expect(assistRequest("Fix this.")).toBe("/assist Fix this.");
    expect(assistRequest("Fix this.", { appName: "files", appDisplayName: "Files", windowId: "win-3" })).toBe(
      "/assist This is about the Files app (`files`, window `win-3`).\n\nFix this.",
    );
    expect(assistRequest("Fix this.", { appName: "files", appDisplayName: "Files", windowId: null })).toBe(
      "/assist This is about the Files app (`files`).\n\nFix this.",
    );
  });
});

describe("askAgent's answer", () => {
  /** The request id of the last ``shell:ask-agent`` the page sent. */
  function lastRequestId(parent: { postMessage: ReturnType<typeof vi.fn> }): string {
    const [message] = parent.postMessage.mock.lastCall as [Record<string, unknown>, string];
    expect(message.type).toBe(SHELL_ASK_AGENT);
    return message.requestId as string;
  }

  /** Whether ``promise`` has settled by the time the microtasks queued now have run. */
  async function settledValue<T>(promise: Promise<T>): Promise<T | "pending"> {
    return Promise.race([promise, new Promise<"pending">((resolve) => setTimeout(() => resolve("pending"), 0))]);
  }

  it("settles on the shell's answer to its own request, and on no other", async () => {
    const parent = shellFramed();
    const live = connection as ShellConnection;
    const first = live.askAgent("Fix this.");
    const firstId = lastRequestId(parent);
    const second = live.askAgent("Fix that.");
    const secondId = lastRequestId(parent);
    expect(secondId).not.toBe(firstId);

    deliver({ type: SHELL_ASK_AGENT_RESULT, requestId: firstId, isOpened: true }, {});
    deliver({ type: SHELL_ASK_AGENT_RESULT, requestId: "someone-else", isOpened: true }, parent);
    expect(await settledValue(first)).toBe("pending");

    const failure = { message: "Chat couldn't open that.", details: "HTTP 400\nno account", isHelpOwed: false };
    deliver({ type: SHELL_ASK_AGENT_RESULT, requestId: secondId, isOpened: false, failure }, parent);
    deliver({ type: SHELL_ASK_AGENT_RESULT, requestId: firstId, isOpened: true }, parent);
    expect(await first).toEqual({ isOpened: true });
    expect(await second).toEqual({ isOpened: false, failure });
  });

  it("keeps a request pending through the same shell's handshakes, and settles it on the answer", async () => {
    const parent = shellFramed();
    const pending = (connection as ShellConnection).askAgent("Fix this.");
    const requestId = lastRequestId(parent);
    // The shell greets a page again when the embedder says it opens a bug report, a window moves, viewing changes.
    deliver({ ...HANDSHAKE, canReportBug: true }, parent);
    deliver({ ...HANDSHAKE, desktopId: "work", isViewing: true }, parent);
    expect(await settledValue(pending)).toBe("pending");
    deliver({ type: SHELL_ASK_AGENT_RESULT, requestId, isOpened: true }, parent);
    expect(await pending).toEqual({ isOpened: true });
  });

  it("answers startWithText the same way, through shell:start-with-text-result", async () => {
    const parent = shellFramed();
    const live = connection as ShellConnection;
    const asked = live.startWithText("Free up space.");
    const [message] = parent.postMessage.mock.lastCall as [Record<string, unknown>, string];
    expect(message).toMatchObject({ type: SHELL_START_WITH_TEXT, text: "Free up space." });
    deliver({ ...HANDSHAKE, canReportBug: true }, parent);
    expect(await settledValue(asked)).toBe("pending");
    const failure = { message: "Chat couldn't open that.", details: "HTTP 400", isHelpOwed: false };
    deliver({ type: SHELL_START_WITH_TEXT_RESULT, requestId: message.requestId, isOpened: false, failure }, parent);
    expect(await asked).toEqual({ isOpened: false, failure });

    const second = live.startWithText("Free up space.");
    const [again] = parent.postMessage.mock.lastCall as [Record<string, unknown>, string];
    deliver({ type: SHELL_START_WITH_TEXT_RESULT, requestId: again.requestId, isOpened: true }, parent);
    expect(await second).toEqual({ isOpened: true });
  });

  it("settles a request as not answered once a shell that started again greets the page", async () => {
    const parent = shellFramed();
    const pending = (connection as ShellConnection).askAgent("Fix this.");
    expect(await settledValue(pending)).toBe("pending");
    deliver({ ...HANDSHAKE, shellId: "shell-2" }, parent);
    expect(await pending).toEqual({
      isOpened: false,
      failure: { message: CHANGE_NOT_ANSWERED_SENTENCE, details: null, isHelpOwed: false },
    });
  });

  it("settles a pending request as not answered once the page disconnects", async () => {
    shellFramed();
    const live = connection as ShellConnection;
    const pending = live.askAgent("Fix this.");
    expect(await settledValue(pending)).toBe("pending");
    live.disconnect();
    expect(await pending).toEqual({
      isOpened: false,
      failure: { message: CHANGE_NOT_ANSWERED_SENTENCE, details: null, isHelpOwed: false },
    });
  });

  it("settles at once as not answered, asking nothing of the shell, once the page has disconnected", async () => {
    const parent = shellFramed();
    const live = connection as ShellConnection;
    live.disconnect();
    const sentBefore = parent.postMessage.mock.calls.length;
    expect(await settledValue(live.askAgent("Fix this."))).toEqual({
      isOpened: false,
      failure: { message: CHANGE_NOT_ANSWERED_SENTENCE, details: null, isHelpOwed: false },
    });
    expect(parent.postMessage.mock.calls.length).toBe(sentBefore);
  });

  it("settles at once as not answered on a page no shell frames", async () => {
    connection = connectToShell({});
    expect(await connection.askAgent("Fix this.")).toEqual({
      isOpened: false,
      failure: { message: CHANGE_NOT_ANSWERED_SENTENCE, details: null, isHelpOwed: false },
    });
  });

  it("is what askAgentToFix answers", async () => {
    const parent = shellFramed();
    const asked = askAgentToFix(connection as ShellConnection, {
      whatFailed: "Docs couldn't open that",
      details: null,
    });
    deliver({ type: SHELL_ASK_AGENT_RESULT, requestId: lastRequestId(parent), isOpened: true }, parent);
    expect(await asked).toEqual({ isOpened: true });
  });
});

describe("the failure a bug report carries", () => {
  it("reads a shell:report-bug payload's failure, and none from a payload not in that shape", () => {
    expect(reportedFailureOf({ message: "Docs couldn't save.", details: "HTTP 500" })).toEqual({
      message: "Docs couldn't save.",
      details: "HTTP 500",
    });
    expect(reportedFailureOf({ message: "Docs couldn't save." })).toEqual({
      message: "Docs couldn't save.",
      details: null,
    });
    expect(reportedFailureOf({})).toBeNull();
    expect(reportedFailureOf({ message: " ", details: "HTTP 500" })).toBeNull();
    expect(reportedFailureOf({ message: "Docs couldn't save.", details: { status: 500 } })).toBeNull();
  });

  it("is the sentence the user saw, then everything under it", () => {
    expect(bugReportText({ message: "Docs couldn't save.", details: "HTTP 500\nboom" })).toBe(
      "Docs couldn't save.\n\nHTTP 500\nboom",
    );
    expect(bugReportText({ message: "Docs couldn't save.", details: null })).toBe("Docs couldn't save.");
  });
});

describe("the place a coach card names", () => {
  it("is the chrome control or the shell's own target it names, one of them and no more", () => {
    expect(coachCardPlaceOf({ text: "x", chromeAnchor: "permissions" })).toEqual({ chromeAnchor: "permissions" });
    expect(coachCardPlaceOf({ text: "x", target: "avatar" })).toEqual({ target: "avatar" });
  });

  it("is none for a payload naming no place, both, or one this build does not know", () => {
    expect(coachCardPlaceOf({ text: "x" })).toBeNull();
    expect(coachCardPlaceOf({ text: "x", chromeAnchor: "permissions", target: "avatar" })).toBeNull();
    expect(coachCardPlaceOf({ text: "x", chromeAnchor: "nowhere" })).toBeNull();
    expect(coachCardPlaceOf({ text: "x", target: "launcher" })).toBeNull();
    expect(coachCardPlaceOf({ text: "x", target: 7 })).toBeNull();
    expect(coachCardPlaceOf({ text: "x", chromeAnchor: null, target: "avatar" })).toBeNull();
  });
});

describe("a box put in the framing document's viewport", () => {
  /** A frame laid out ``layout`` wide and tall, drawn at ``drawn`` in the document's viewport, with ``border``. */
  function frameAt(
    drawn: { left: number; top: number; width: number; height: number },
    layout: { width: number; height: number },
    border = 0,
  ): HTMLIFrameElement {
    const frame = document.createElement("iframe");
    frame.getBoundingClientRect = () =>
      DOMRect.fromRect({ x: drawn.left, y: drawn.top, width: drawn.width, height: drawn.height });
    Object.defineProperty(frame, "offsetWidth", { value: layout.width });
    Object.defineProperty(frame, "offsetHeight", { value: layout.height });
    Object.defineProperty(frame, "clientLeft", { value: border });
    Object.defineProperty(frame, "clientTop", { value: border });
    return frame;
  }

  it("is offset by where the frame is drawn, past its border", () => {
    const frame = frameAt({ left: 300, top: 120, width: 600, height: 400 }, { width: 600, height: 400 }, 2);

    expect(boxInFramingViewport({ left: 10, top: 20, width: 19.2, height: 19.2 }, frame)).toEqual({
      left: 312,
      top: 142,
      width: 19.2,
      height: 19.2,
    });
  });

  it("is scaled as the frame is drawn, as an overview tile draws a page at half its size", () => {
    const frame = frameAt({ left: 100, top: 50, width: 300, height: 200 }, { width: 600, height: 400 });

    expect(boxInFramingViewport({ left: 40, top: 60, width: 20, height: 20 }, frame)).toEqual({
      left: 120,
      top: 80,
      width: 10,
      height: 10,
    });
  });

  it("is only offset for a frame that is not laid out", () => {
    const frame = frameAt({ left: 0, top: 0, width: 0, height: 0 }, { width: 0, height: 0 });

    expect(boxInFramingViewport({ left: 40, top: 60, width: 20, height: 20 }, frame)).toEqual({
      left: 40,
      top: 60,
      width: 20,
      height: 20,
    });
  });
});

describe("how long a flight's ask stays fresh", () => {
  const ASKED = 1_700_000_000_000;

  it("is fresh up to half the page's wait for the answer, and stale after", () => {
    expect(AVATAR_FLIGHT_FRESH_MS).toBe(AVATAR_FLIGHT_ANSWER_WAIT_MS / 2);
    expect(isAvatarFlightFresh(ASKED, ASKED)).toBe(true);
    expect(isAvatarFlightFresh(ASKED, ASKED + AVATAR_FLIGHT_FRESH_MS)).toBe(true);
    expect(isAvatarFlightFresh(ASKED, ASKED + AVATAR_FLIGHT_FRESH_MS + 1)).toBe(false);
  });

  it("is stale with no time to go by", () => {
    for (const sentAt of [undefined, null, "1700000000000", Number.NaN, Number.POSITIVE_INFINITY]) {
      expect(isAvatarFlightFresh(sentAt, ASKED)).toBe(false);
    }
  });
});

describe("a framed page's microphone", () => {
  const REFUSAL = Object.assign(new Error("Permission denied"), { name: "NotAllowedError" });
  const REQUEST_MICROPHONE = { type: "minds:request-microphone" };
  let getUserMedia: ReturnType<typeof vi.fn>;
  let isMicrophoneAllowedByFrame: boolean;

  beforeEach(() => {
    getUserMedia = vi.fn(() => Promise.reject(REFUSAL));
    isMicrophoneAllowedByFrame = false;
    Object.defineProperty(window.navigator, "mediaDevices", { value: { getUserMedia }, configurable: true });
    Object.defineProperty(document, "featurePolicy", {
      value: { allowsFeature: (feature: string) => feature !== "microphone" || isMicrophoneAllowedByFrame },
      configurable: true,
    });
  });

  afterEach(() => {
    connection?.disconnect();
    connection = null;
    Object.defineProperty(window.navigator, "mediaDevices", { value: undefined, configurable: true });
    Object.defineProperty(document, "featurePolicy", { value: undefined, configurable: true });
  });

  /** A page the shell greeted, under a chrome that held the microphone back and asks for it. */
  function greetedUnderAskingChrome(): { postMessage: ReturnType<typeof vi.fn> } {
    const parent = shellFramed();
    deliver({ ...HANDSHAKE, grantsMicrophoneOnRequest: true }, parent);
    return parent;
  }

  it("asks the chrome for a microphone the window around the page held back, and fails as the browser did", async () => {
    const parent = greetedUnderAskingChrome();

    await expect(navigator.mediaDevices.getUserMedia({ audio: true })).rejects.toBe(REFUSAL);

    expect(getUserMedia).toHaveBeenCalledWith({ audio: true });
    expect(sentAfterConnect(parent)).toEqual([[REQUEST_MICROPHONE, "*"]]);
  });

  it("asks nothing where the shell's word for this page is no, whatever the chrome says to every frame", async () => {
    const parent = shellFramed();
    // The chrome's own word reaches every frame of the shell, which hands the microphone to some apps' frames only.
    deliver({ type: "minds:embedder-capabilities", grantsMicrophoneOnRequest: true }, parent);

    await expect(navigator.mediaDevices.getUserMedia({ audio: true })).rejects.toBe(REFUSAL);

    expect(sentAfterConnect(parent)).toEqual([]);
  });

  it("asks the chrome framing the page itself, with no shell between them, for the microphone it held back", async () => {
    const parent = framed();
    connection = connectToShell({});

    await expect(navigator.mediaDevices.getUserMedia({ audio: true })).rejects.toBe(REFUSAL);

    expect(sentAfterConnect(parent)).toEqual([[REQUEST_MICROPHONE, "*"]]);
  });

  it("asks where the browser cannot say what the frame allows, as the chrome held the microphone back", async () => {
    Object.defineProperty(document, "featurePolicy", { value: undefined, configurable: true });
    const parent = greetedUnderAskingChrome();

    await expect(navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true } })).rejects.toBe(REFUSAL);

    expect(sentAfterConnect(parent)).toEqual([[REQUEST_MICROPHONE, "*"]]);
  });

  it("asks nothing for a camera alone, a frame given the microphone, or a failure that is no refusal", async () => {
    const parent = greetedUnderAskingChrome();
    await expect(navigator.mediaDevices.getUserMedia({ video: true })).rejects.toBe(REFUSAL);

    const missing = Object.assign(new Error("Requested device not found"), { name: "NotFoundError" });
    getUserMedia.mockImplementationOnce(() => Promise.reject(missing));
    await expect(navigator.mediaDevices.getUserMedia({ audio: true })).rejects.toBe(missing);

    isMicrophoneAllowedByFrame = true;
    await expect(navigator.mediaDevices.getUserMedia({ audio: true })).rejects.toBe(REFUSAL);

    expect(sentAfterConnect(parent)).toEqual([]);
  });

  it("opens the microphone as the browser does when the frame has it", async () => {
    const stream = { id: "stream-1" };
    getUserMedia.mockImplementationOnce(() => Promise.resolve(stream));
    const parent = greetedUnderAskingChrome();

    await expect(navigator.mediaDevices.getUserMedia({ audio: true })).resolves.toBe(stream);

    expect(sentAfterConnect(parent)).toEqual([]);
  });

  it("gives the browser's own request back on disconnect, and leaves a page no window frames with it", () => {
    framed();
    connection = connectToShell({});
    expect(navigator.mediaDevices.getUserMedia).not.toBe(getUserMedia);

    connection.disconnect();
    connection = null;
    expect(navigator.mediaDevices.getUserMedia).toBe(getUserMedia);

    Object.defineProperty(window, "parent", { value: window, configurable: true });
    connection = connectToShell({});
    expect(navigator.mediaDevices.getUserMedia).toBe(getUserMedia);
  });
});

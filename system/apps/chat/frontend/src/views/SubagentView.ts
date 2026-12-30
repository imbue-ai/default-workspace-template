import m from "mithril";
import { apiUrl } from "@imbue/workspace-ui/src/base-path";
import type { TranscriptEvent, SubagentMetadata } from "../models/Response";
import { describeRequestFailure } from "@imbue/workspace-ui/src/models/request-error";
import { FailureState } from "@imbue/workspace-ui/src/components/FailureButtons";
import { openChatPage } from "../shell";
import { getShellConnection } from "../shellConnection";
import { plainFailureLinesOf, shownFailureOfLines } from "./failure-lines";
import type { FailureLines } from "./failure-lines";
import { parseJsonMessage } from "@imbue/workspace-ui/src/models/ws-json";
import { ReconnectBackoff } from "@imbue/workspace-ui/src/models/backoff";
import { LiveStream } from "../models/LiveStream";
import {
  buildConversationRows,
  isSubagentRunning,
  MESSAGE_LIST_CLASS,
  renderTranscriptSegments,
  type RowDescriptor,
} from "./conversation-rows";
import { createTranscriptScrollEngine } from "./transcript-scroll-engine";
import { TranscriptScrollbar } from "./TranscriptScrollbar";
import { badgeClass } from "@imbue/workspace-ui/src/components/Badge";
import { BADGE_PART } from "@imbue/workspace-ui/src/themes/parts";

interface SubagentViewAttrs {
  chatId: string;
  // The agent of the chat whose harness session the subagent is a session of.
  agentId: string;
  subagentSessionId: string;
}

interface SubagentEventsResponse {
  events: TranscriptEvent[];
  metadata: SubagentMetadata | null;
}

/** The chat app's route for one subagent session: the chat, the agent it ran under, the session. */
function subagentRoute(chatId: string, agentId: string, sessionId: string, leaf: "events" | "stream"): string {
  const parts = [chatId, "agents", agentId, "subagents", sessionId, leaf];
  return `/api/chats/${parts.map(encodeURIComponent).join("/")}`;
}

function requestSubagentEvents(
  chatId: string,
  agentId: string,
  subagentSessionId: string,
): Promise<SubagentEventsResponse> {
  return m.request<SubagentEventsResponse>({
    method: "GET",
    url: apiUrl(subagentRoute(chatId, agentId, subagentSessionId, "events")),
  });
}

export function SubagentView(): m.Component<SubagentViewAttrs> {
  let events: TranscriptEvent[] = [];
  // Persistent dedup set so each live SSE delta is O(1), not an O(n) rebuild.
  const eventIds = new Set<string>();
  let metadata: SubagentMetadata | null = null;
  let loading = true;
  let loadingError: FailureLines | null = null;
  // The chat or its agent is gone, so there is nothing to load again.
  let isGone = false;
  let stream: LiveStream | null = null;
  const reconnectBackoff = new ReconnectBackoff();
  let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  let resumeWhenVisible: (() => void) | null = null;
  let isRemoved = false;

  // Memoized rows. buildConversationRows walks the whole subagent transcript, so
  // it is recomputed only when the event set or idleness changes -- not on every
  // scroll redraw. The transcript is append-only here (no in-place upgrades, no
  // eviction), so the event count plus the idle flag is a sufficient cache key.
  let rowsCacheKey = "";
  let cachedRows: RowDescriptor[] = [];
  // Monotonic version for the engine's geometry cache, bumped with the rows.
  let rowsVersion = 0;

  // The same scroll engine as the main chat, with an empty virtual layer: the
  // whole subagent transcript is loaded, so the custom scrollbar is 100%
  // physical (pixel-space) and the fill planner has nothing to fetch. No
  // persistence key: a subagent view always opens at the live tail.
  const engine = createTranscriptScrollEngine({
    isVisible: () => true,
    dataSource: {
      getRows: () => cachedRows,
      getWindowEventIds: () => events.map((event) => event.event_id),
      getFirstOffset: () => 0,
      getTotalEvents: () => (loading ? null : events.length),
      getRenderVersion: () => rowsVersion,
      executeFill: () => Promise.resolve(),
    },
  });

  function addEvents(incoming: TranscriptEvent[]): boolean {
    let added = false;
    for (const event of incoming) {
      if (!eventIds.has(event.event_id)) {
        eventIds.add(event.event_id);
        events.push(event);
        added = true;
      }
    }
    return added;
  }

  async function fetchSubagentEvents(chatId: string, agentId: string, subagentSessionId: string): Promise<void> {
    loading = true;
    loadingError = null;
    isGone = false;

    try {
      const result = await requestSubagentEvents(chatId, agentId, subagentSessionId);
      events = [];
      eventIds.clear();
      addEvents(result.events);
      metadata = result.metadata ?? null;
      loading = false;
    } catch (error) {
      loading = false;
      const failure = describeRequestFailure(error, "read");
      isGone = failure.kind === "side_conversation_gone" || failure.kind === "chat_gone";
      loadingError = plainFailureLinesOf(failure, "This conversation couldn't be loaded", {
        requestKind: "read",
        retry: "button",
      });
    }
  }

  function connectToStream(attrs: SubagentViewAttrs, isReconnect: boolean): void {
    if (stream !== null) {
      return;
    }

    const url = apiUrl(subagentRoute(attrs.chatId, attrs.agentId, attrs.subagentSessionId, "stream"));
    stream = new LiveStream(url, {
      onOpen: () => {
        if (isReconnect) void catchUp(attrs);
      },
      onMessage: (data) => {
        const event = parseJsonMessage<TranscriptEvent>(data);
        if (event === null) {
          return;
        }
        if (addEvents([event])) {
          m.redraw();
        }
      },
      onLost: () => {
        stream = null;
        scheduleReconnect(attrs);
      },
    });
  }

  /** Read what the stream missed while it was down, placed before anything it has delivered since. */
  async function catchUp(attrs: SubagentViewAttrs): Promise<void> {
    const caughtUpStream = stream;
    try {
      const { chatId, agentId, subagentSessionId } = attrs;
      const result = await requestSubagentEvents(chatId, agentId, subagentSessionId);
      const readIds = new Set(result.events.map((event) => event.event_id));
      const deliveredSince = events.filter((event) => !readIds.has(event.event_id));
      events = [];
      eventIds.clear();
      addEvents([...result.events, ...deliveredSince]);
      reconnectBackoff.reset();
      m.redraw();
    } catch (error) {
      console.warn(`[si-sse] catch-up read failed for side conversation ${attrs.subagentSessionId}`, error);
      // The stream was lost meanwhile, or the view closed.
      if (stream === null || stream !== caughtUpStream) return;
      stream.close();
      stream = null;
      scheduleReconnect(attrs);
    }
  }

  function scheduleReconnect(attrs: SubagentViewAttrs): void {
    if (reconnectTimer !== null) return;
    reconnectTimer = setTimeout(() => reconnectNow(attrs), reconnectBackoff.nextDelay());
  }

  function reconnectNow(attrs: SubagentViewAttrs): void {
    cancelReconnect();
    connectToStream(attrs, true);
  }

  function cancelReconnect(): void {
    if (reconnectTimer !== null) clearTimeout(reconnectTimer);
    reconnectTimer = null;
  }

  function disconnectFromStream(): void {
    cancelReconnect();
    stream?.close();
    stream = null;
  }

  function renderWindowedList(chatId: string): m.Vnode {
    // A subagent has no server-derived activity_state, so derive idleness from
    // the transcript tail; idle settles the frontier spinner. It is part of the
    // cache key alongside the event count.
    const agentIsIdle = !isSubagentRunning(events);
    const renderKey = `${chatId}|${events.length}|${agentIsIdle ? 1 : 0}`;
    if (renderKey !== rowsCacheKey) {
      // Same transcript -> sections -> rows pipeline as the main chat, so the
      // subagent's conversation renders an identical progress timeline; only the
      // idle source differs (derived here rather than from activity_state).
      cachedRows = buildConversationRows(chatId, events, agentIsIdle);
      rowsVersion += 1;
      rowsCacheKey = renderKey;
    }
    const rows = cachedRows;

    const plan = engine.computeRenderPlan();
    return m("div", { class: "message-list-wrapper" }, [
      m(
        "div",
        // Nothing stands under this transcript, so it keeps room of its own at its end.
        { class: `${MESSAGE_LIST_CLASS} pb-6` },
        renderTranscriptSegments(rows, [
          { kind: "spacer", height: plan.topPadPx },
          { kind: "rows", startIndex: plan.startIndex, endIndex: plan.endIndex },
          { kind: "spacer", height: plan.bottomPadPx },
        ]),
      ),
    ]);
  }

  function load(attrs: SubagentViewAttrs): void {
    const { chatId, agentId, subagentSessionId } = attrs;
    void fetchSubagentEvents(chatId, agentId, subagentSessionId).then(() => {
      if (loadingError === null && !isRemoved) connectToStream(attrs, false);
      m.redraw();
    });
  }

  /** A side conversation that could not be loaded: the shared in-page failure state, whose way out is going back
   *  to the chat for one that is gone, else trying again. */
  function renderLoadingFailure(attrs: SubagentViewAttrs, failure: FailureLines): m.Vnode {
    return m(
      "div",
      { class: "message-list-error flex flex-col items-center justify-center h-full p-8" },
      m(FailureState, {
        connection: getShellConnection(),
        failure: isGone
          ? { message: "This side conversation is no longer available.", details: null, isHelpOwed: false }
          : shownFailureOfLines(failure),
        action: isGone
          ? { label: "Back to the chat", onclick: () => openChatPage(attrs.chatId) }
          : { label: "Try again", onclick: () => load(attrs) },
      }),
    );
  }

  return {
    oninit(vnode) {
      engine.setChat(null);
      load(vnode.attrs);
      // A phone closes a page's connections while it is away.
      resumeWhenVisible = () => {
        if (document.visibilityState !== "visible") return;
        reconnectBackoff.resume();
        stream?.checkSilence();
        if (reconnectTimer !== null) reconnectNow(vnode.attrs);
      };
      document.addEventListener("visibilitychange", resumeWhenVisible);
    },

    onremove() {
      isRemoved = true;
      if (resumeWhenVisible !== null) document.removeEventListener("visibilitychange", resumeWhenVisible);
      disconnectFromStream();
      engine.detach();
    },

    view(vnode) {
      const { chatId } = vnode.attrs;
      const title = metadata?.description || "Sub-agent conversation";
      const agentType = metadata?.agent_type || "";

      const header = m(
        "header",
        { class: "app-header flex shrink-0 items-baseline gap-3 border-b border-border bg-surface px-8 py-3.5" },
        [
          m("h1", { class: "app-header-title type-heading text-content" }, title),
          agentType ? m("span", { class: badgeClass("neutral", { mono: true }), ...BADGE_PART }, agentType) : null,
        ],
      );

      let content: m.Vnode;

      if (loading) {
        content = m(
          "div",
          { class: "message-list-loading flex items-center justify-center h-full" },
          m("p", { class: "text-content-subtle" }, "Loading events..."),
        );
      } else if (loadingError !== null) {
        content = renderLoadingFailure(vnode.attrs, loadingError);
      } else if (events.length === 0) {
        content = m(
          "div",
          { class: "message-list-empty flex items-center justify-center h-full" },
          m("p", { class: "text-content-subtle" }, "No events yet."),
        );
      } else {
        content = renderWindowedList(chatId);
      }

      return m("div", { class: "app-content-wrapper flex-1 flex flex-col min-h-0" }, [
        header,
        m("div", { class: "subagent-transcript-area relative flex-1 min-h-0 flex flex-col" }, [
          m(
            "main",
            {
              class: "app-content transcript-scroll flex-1 overflow-y-auto bg-surface px-6 py-6",
              tabindex: 0,
              oncreate: (mainVnode: m.VnodeDOM) => {
                engine.afterRender(mainVnode.dom as HTMLElement);
              },
              onupdate: (mainVnode: m.VnodeDOM) => {
                engine.afterRender(mainVnode.dom as HTMLElement);
              },
            },
            content,
          ),
          m(TranscriptScrollbar, { engine }),
        ]),
        // No footer/message input -- read-only
      ]);
    },
  };
}

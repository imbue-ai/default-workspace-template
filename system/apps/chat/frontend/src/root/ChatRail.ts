/**
 * The chat list down the left of the chat root: every chat the app lists, with its status,
 * the one the root shows marked, and starting a new one at the head. Picking a row shows
 * that chat in the root's inner frame.
 *
 * The rows are ordered and grouped by ``rows.ts``. The main chat leads in a medium weight, its group set
 * off from the rest by a rule, since it is where a text with no chat of its own goes. A row is renameable in place (double-click,
 * or the pencil under the pointer), and a right-click opens a menu: rename, stop or restart,
 * delete (which asks first). The right-click is the root's element menu's, which reads a row's verbs from here and
 * has this list draw them (``railContextMenuRoutes``). A stopped chat stays in the list faded with a pause mark; one
 * being deleted leaves the list at once and comes back if the delete is refused (``pendingDeletes``).
 *
 * The list's right edge drags to resize it (``railWidth``); a double-click there puts back the
 * default width.
 *
 * In the phone layout the same list is the drawer's (``ChatDrawer``). Under a mouse the drawer
 * holds the list just as the rail draws it, at the rail's width. On a touchscreen it takes the
 * finger's form: "New chat" is a plus in its header, and each row carries a kebab offering the
 * right-click menu's verbs, since nothing on a phone right-clicks. The phone header's kebab
 * offers the whole right-click menu, verbs and reference rows, for the chat on screen
 * (``rowMenuRows``, ``referenceRowsFor``, ``renameField``).
 */

import m from "mithril";
import { activityDotClass, statusDotClass } from "@imbue/workspace-ui/src/components/activityDot";
import { buttonClass } from "@imbue/workspace-ui/src/components/Button";
import { icon } from "@imbue/workspace-ui/src/components/icons";
import { menuRowsOfContextMenu } from "@imbue/workspace-ui/src/components/contextMenuOpener";
import { inputClass } from "@imbue/workspace-ui/src/components/Input";
import { listRowClass } from "@imbue/workspace-ui/src/components/page";
import { ResizeHandle } from "@imbue/workspace-ui/src/components/ResizeHandle";
import { createMenu } from "@imbue/workspace-ui/src/components/menu";
import type { ContextMenuOpen, ContextMenuOptions } from "@imbue/workspace-ui/src/context_menu";
import { elementReferenceRows, type ContextMenuRow } from "@imbue/workspace-ui/src/context_menu_rows";
import { describeElement, type ReferenceClick, type ReferenceScope } from "@imbue/workspace-ui/src/element_reference";
import { hoverTooltipAttrs } from "@imbue/workspace-ui/src/components/hoverTooltip";
import { isHandledByInputMethod } from "@imbue/workspace-ui/src/keybindings";
import { anchorForPoint } from "@imbue/workspace-ui/src/menu-position";
import { kebabGlyph, peopleGlyph, plusGlyph } from "../glyphs";
import { isUnread } from "./chatUnread";
import { dropPendingDelete, showPendingDelete } from "./pendingDeletes";
import { acceptPendingRename, dropPendingRename, showPendingRename } from "./pendingRenames";
import { askRootConfirm } from "./rootConfirm";
import { toastChatFailure, tryAgainToastAction } from "../chatToasts";
import {
  describeDeleteFailure,
  describeMakeMainFailure,
  describeRenameFailure,
  describeRunVerbFailure,
  isListVerbUnanswered,
} from "./rootFailures";
import type { RunVerb } from "./rootFailures";
import { NameTakenError, destroyChat, makeMainChat, renameChat, restartChat, startChat, stopChat } from "./verbs";
import { describeRequestFailure } from "@imbue/workspace-ui/src/models/request-error";
import { addChatsUpdatedListener, removeChatsUpdatedListener } from "../models/Chats";
import { foldOwnerKey, getParticipant, participantName } from "../models/Participants";
import { participantPicture } from "../views/participant-picture";
import { isAgentStarted, isRoom, startsWithMainChat } from "./rows";
import {
  DEFAULT_RAIL_WIDTH_PX,
  MAX_RAIL_WIDTH_PX,
  MIN_RAIL_WIDTH_PX,
  railWidth,
  saveRailWidth,
  setRailWidth,
} from "./railWidth";
import type { ChatRow } from "./rows";
import { LIST_ROW_PART } from "@imbue/workspace-ui/src/themes/parts";
import { Age, shortAge } from "../views/relativeTime";

export interface ChatRailAttrs {
  /** The rows in display order. */
  rows: readonly ChatRow[];
  selectedChatId: string | null;
  /** Whether the root draws its phone layout, where this list is the drawer's. */
  isInDrawer: boolean;
  /** Whether the list takes the finger's form: the drawer on a touchscreen. */
  isTouch: boolean;
  /** Show a chat, or with null none: the last chat was deleted. */
  onPick: (chatId: string | null) => void;
  /** A delete came back refused, so the chat is listed again. */
  onDeleteRefused: () => void;
  onNew: () => void;
  /** The scope a reference to a row carries (the root's handshake). */
  referenceScope: ReferenceScope;
  /** Where a row's "Explain..." drafts (element-reference-menu plan section 4.4). */
  onDraftReference: (text: string) => void;
  /** Whether such a draft has somewhere to go; the rows grey otherwise. */
  isReferenceDraftAvailable: boolean;
}

/** The status each dot stands for: working is the pulsing dot; background (no turn, but a pending task will start
 *  one) is a dashed ring that turns slowly; done (a finished turn the user has not looked at, see ``chatUnread``)
 *  is a green check; attention is amber; error and interrupted (the agent stopped mid-turn) are red. Idle and
 *  stopped leave the slot empty. */
const DOT_CLASS_BY_STATUS: Readonly<Record<string, string>> = {
  working: activityDotClass("chat-rail-dot--pulse size-2"),
  background: statusDotClass("primary", { dashed: true, extra: "chat-rail-dot--dashed" }),
  attention: statusDotClass("warning"),
  error: statusDotClass("danger"),
  interrupted: statusDotClass("danger"),
};

function displayStatus(row: ChatRow): string {
  return row.status === "idle" && isUnread(row.chatId) ? "done" : row.status;
}

// Renames, deletes, and the row menu

interface RenameState {
  chatId: string;
  draft: string;
  /** Why the name typed cannot be used, shown under the field until the name is edited; null otherwise. */
  error: string | null;
}

let rename: RenameState | null = null;
// The root's state as the list or header last drew it: the names a typed name is checked against, and what a field
// reopened or a delete tried again after the chat app answers works from, since by then the rows and the chat on
// screen may differ from when the rename or delete was chosen.
let latestMenuContext: RowMenuContext | null = null;

/** Note the root's state as it is drawn now; the list and the phone header call it on every draw. */
export function noteRowMenuContext(context: RowMenuContext): void {
  latestMenuContext = context;
}

// The row whose menu is up, or null. Which row it belongs to is this file's; opening, placing,
// dismissing and closing are the component's, and its `onClose` keeps the two in step.
let menuChatId: string | null = null;
// The rows after the verbs: the element menu's for the element right-clicked; none for a menu opened from a row's
// kebab.
let menuTrailingRows: readonly ContextMenuRow[] = [];

const railMenu = createMenu({
  placement: "below",
  role: "menu",
  // What the old hand-built card set as `min-w-36`.
  minWidth: 144,
  extraClass: "chat-rail-menu",
  onClose: () => {
    menuChatId = null;
    menuTrailingRows = [];
  },
});

function beginRename(row: ChatRow, draft: string = row.title, error: string | null = null): void {
  rename = { chatId: row.chatId, draft, error };
}

function endRename(): void {
  rename = null;
}

/** A chat list arrived: a chat that left it takes its name field with it. */
export function endRenameOfUnlisted(listed: ReadonlySet<string>): void {
  if (rename !== null && !listed.has(rename.chatId)) endRename();
}

/** Whether ``chatId`` is being renamed. */
export function isRenaming(chatId: string): boolean {
  return rename !== null && rename.chatId === chatId;
}

/** The sentence for a name another chat in the list already has, or null. Compared without case, a subset of the
 *  chat app's own rule, which also catches names that differ only in punctuation and answers ``NameTakenError``. */
function takenNameError(row: ChatRow, title: string): string | null {
  const key = title.toLowerCase();
  const rows = latestMenuContext?.rows ?? [];
  const isTaken = rows.some((other) => other.chatId !== row.chatId && other.title.trim().toLowerCase() === key);
  return isTaken ? takenNameSentence(title) : null;
}

function takenNameSentence(title: string): string {
  return `A chat named "${title}" already exists. Pick another name.`;
}

/** Keep the typed name: the field closes at once on the new name, and a refusal brings back the old name. A name
 *  another chat has keeps the field open with a line saying so (Enter) or puts the old name back (leaving the field);
 *  any other refusal says why in a toast. */
function commitRename(row: ChatRow, isLeaving: boolean): void {
  if (rename === null || rename.chatId !== row.chatId) return;
  const title = rename.draft.trim();
  const takenError = title === "" || title === row.title ? null : takenNameError(row, title);
  if (takenError !== null && !isLeaving) {
    rename = { ...rename, error: takenError };
    return;
  }
  endRename();
  m.redraw();
  if (title === "" || title === row.title || takenError !== null) return;
  showPendingRename(row.chatId, title);
  renameChat(row.chatId, title).then(
    () => acceptPendingRename(row.chatId, title),
    (error: unknown) => refuseRename(row, title, error),
  );
}

/** Reopen the field on ``title`` with ``error`` under it, for a chat still listed while no other name is being typed;
 *  false when that cannot be done. On a phone only the header draws a field once the drawer is closed, and only for
 *  the chat on screen, so the chat is shown first, but only when ``mayShowChat``: the user asked for the field. */
function reopenRename(row: ChatRow, title: string, error: string | null, mayShowChat: boolean): boolean {
  const context = latestMenuContext;
  if (rename !== null || context === null || !context.rows.some((listed) => listed.chatId === row.chatId))
    return false;
  const mustShowChat = context.isInDrawer && context.selectedChatId !== row.chatId;
  if (mustShowChat && !mayShowChat) return false;
  if (mustShowChat) context.onPick(row.chatId);
  beginRename(row, title, error);
  return true;
}

function refuseRename(row: ChatRow, title: string, error: unknown): void {
  dropPendingRename(row.chatId, title);
  console.warn(`[chat-root] could not rename chat ${row.chatId}`, error);
  if (error instanceof NameTakenError && reopenRename(row, title, takenNameSentence(title), false)) {
    m.redraw();
    return;
  }
  // Try again opens the name field again on the name typed, which may be what was refused.
  toastChatFailure(describeRenameFailure(error, row.title, title), {
    actions: [tryAgainToastAction(() => void reopenRename(row, title, null, true))],
  });
}

function setRunningFromMenu(row: ChatRow, isRunning: boolean): void {
  const verb = isRunning ? startChat : stopChat;
  verb(row.chatId).catch((error: unknown) =>
    toastRunVerbFailure(error, row, isRunning ? "start" : "stop", () => setRunningFromMenu(row, isRunning)),
  );
}

/** A refused or unanswered run verb. A stop or a start is safe to repeat, so Try again is offered even when nothing
 *  answered, but not for a chat that is gone. */
function toastRunVerbFailure(error: unknown, row: ChatRow, verb: RunVerb, again: () => void): void {
  toastChatFailure(describeRunVerbFailure(error, row.title, verb), {
    actions: describeRequestFailure(error).kind === "chat_gone" ? [] : [tryAgainToastAction(again)],
  });
}

/** Restart a running chat's agent, asking first when that would cut short what it is doing. */
function restartFromMenu(row: ChatRow): void {
  const restart = (): void => {
    restartChat(row.chatId).catch((error: unknown) => toastRunVerbFailure(error, row, "restart", restart));
  };
  if (row.status !== "working") {
    restart();
    return;
  }
  askRootConfirm({
    title: "Restart the chat",
    question: [m("strong", row.title), " is in the middle of something. Restarting it stops what it is doing."],
    confirmLabel: "Restart",
    onConfirm: restart,
  });
}

function makeMainFromMenu(row: ChatRow): void {
  const makeMain = (): void => {
    makeMainChat(row.chatId).catch((error: unknown) =>
      toastChatFailure(describeMakeMainFailure(error, row.title), { actions: [tryAgainToastAction(makeMain)] }),
    );
  };
  makeMain();
}

/** What a row's menu needs of the root: the rows, the one shown, how to show another, word of a refused delete, and
 *  whether the root draws its phone layout. */
export type RowMenuContext = Pick<
  ChatRailAttrs,
  "rows" | "selectedChatId" | "onPick" | "onDeleteRefused" | "isInDrawer"
>;

/** What a reference to an element of the list needs of the root, as its right-click menu does. */
export type RowReferenceContext = Pick<
  ChatRailAttrs,
  "referenceScope" | "onDraftReference" | "isReferenceDraftAvailable"
>;

/** The reference rows of a menu about ``element``, opened at ``click``: what a right-click on it offers. */
export function referenceRowsFor(
  attrs: RowReferenceContext,
  element: Element,
  click: ReferenceClick,
): ContextMenuRow[] {
  const reference = describeElement(element, click, attrs.referenceScope);
  return elementReferenceRows(reference, attrs.onDraftReference, attrs.isReferenceDraftAvailable);
}

/** Delete from the menu, after asking: the chat leaves the list at once, and when it is the chat the root shows, the
 *  root moves to the next one in the list (to none, for the last chat). A refusal brings the chat back and says why in
 *  a toast, which can try again. */
function deleteFromMenu(attrs: RowMenuContext, row: ChatRow): void {
  askRootConfirm({
    title: isRoom(row) ? "Delete room" : "Delete chat",
    question: ["Delete ", m("strong", row.title), "?"],
    details: isRoom(row)
      ? "This removes the room and its messages. It cannot be undone."
      : "This ends its agent and removes its conversation. It cannot be undone.",
    confirmLabel: "Delete",
    onConfirm: () => deleteChat(attrs, row),
  });
}

function deleteChat(attrs: RowMenuContext, row: ChatRow): void {
  const next = attrs.rows.find((candidate) => candidate.chatId !== row.chatId);
  // Off the list before the selection moves: picking none fills the empty slot from the list, which would otherwise
  // pick this chat again.
  showPendingDelete(row.chatId);
  if (row.chatId === attrs.selectedChatId) attrs.onPick(next?.chatId ?? null);
  m.redraw();
  destroyChat(row.chatId).catch((error: unknown) => {
    const isUnanswered = isListVerbUnanswered(error);
    if (isUnanswered) {
      // The delete may have run: the chat stays off the list until the next list says whether it is still there.
      dropPendingDeleteOnNextUpdate(row.chatId);
    } else {
      dropPendingDelete(row.chatId);
      attrs.onDeleteRefused();
    }
    m.redraw();
    console.warn(`[chat-root] could not delete chat ${row.chatId}`, error);
    // Nothing answered, so the delete may have run, or the chat app's own sentence says how it was left: Try again
    // could only meet that again.
    const isRepeatable = !isUnanswered && describeRequestFailure(error).cause !== "user_facing";
    toastChatFailure(describeDeleteFailure(error, row.title), {
      actions: isRepeatable
        ? [
            tryAgainToastAction(() => {
              // A chat gone from the list was deleted after all or is being deleted again, so there is nothing to retry.
              const context = latestMenuContext ?? attrs;
              const listed = context.rows.find((candidate) => candidate.chatId === row.chatId);
              if (listed !== undefined) deleteChat(context, listed);
            }),
          ]
        : [],
    });
  });
}

function dropPendingDeleteOnNextUpdate(chatId: string): void {
  const listener = (): void => {
    removeChatsUpdatedListener(listener);
    dropPendingDelete(chatId);
    m.redraw();
  };
  addChatsUpdatedListener(listener);
}

/** The rows a chat's menu offers, ending with ``trailingRows``: the element menu's rows for the element
 *  right-clicked, the reference rows for the phone header's kebab, and none for a row's kebab. */
export function rowMenuRows(
  attrs: RowMenuContext,
  row: ChatRow,
  trailingRows: readonly ContextMenuRow[] = [],
): ContextMenuRow[] {
  // An interrupted chat stays interrupted after its agent is started again, so its verb follows the process.
  const isStopped = row.status === "stopped" || (row.status === "interrupted" && row.isAgentProcessDead);
  return [
    { kind: "action", key: "rename", label: "Rename", onSelect: () => beginRename(row) },
    // A helper another agent started cannot be the main chat, a room never is, and the main chat needs no offer to
    // become it.
    ...(row.isMain || isAgentStarted(row) || isRoom(row)
      ? []
      : [
          {
            kind: "action",
            key: "make-main",
            label: "Make main chat",
            onSelect: () => makeMainFromMenu(row),
          } satisfies ContextMenuRow,
        ]),
    // A chat whose agent is running can be restarted in place, the main chat included: that is how a chat picks
    // up what agents read only as they start. A chat that is not an agent yet has nothing to restart, a stopped
    // one is restarted by the row below, and a room has a reader, not an agent of its own.
    ...(isStopped || row.kind !== "agent"
      ? []
      : [
          {
            kind: "action",
            key: "restart",
            label: "Restart chat",
            onSelect: () => restartFromMenu(row),
          } satisfies ContextMenuRow,
        ]),
    // The main chat is kept running (the chat app wakes it whenever it is found stopped), and a chat that is not an
    // agent yet has nothing to stop, so neither offers these. A room's reader is stopped and restarted like any
    // chat's agent (the multiplayer spec, section 11).
    ...(row.isMain || row.kind === "provisional"
      ? []
      : [
          {
            kind: "action",
            key: isStopped ? "start" : "stop",
            label: `${isStopped ? "Restart" : "Stop"} ${isRoom(row) ? "room" : "chat"}`,
            onSelect: () => setRunningFromMenu(row, isStopped),
          } satisfies ContextMenuRow,
        ]),
    { kind: "divider" },
    {
      kind: "action",
      key: "delete",
      label: isRoom(row) ? "Delete room" : "Delete chat",
      tone: "danger",
      onSelect: () => deleteFromMenu(attrs, row),
    },
    ...(trailingRows.length === 0 ? [] : [{ kind: "divider" } satisfies ContextMenuRow, ...trailingRows]),
  ];
}

/** The row ``element`` is in, or null off the rows and on one being renamed, which offers no verbs: a right-click in
 *  the rename field is the field's, for its edit rows. */
function railRowOf(context: RowMenuContext, element: Element): ChatRow | null {
  const chatId = element.closest(".chat-rail-row[data-chat-id]")?.getAttribute("data-chat-id") ?? null;
  if (chatId === null || isRenaming(chatId)) return null;
  return context.rows.find((row) => row.chatId === chatId) ?? null;
}

/** The root's element menu over the rail (``installElementContextMenu``'s ``extraRows`` and ``open``): a row's
 *  verbs lead its menu. The menu is the rail's own, which reads the verbs afresh as it draws, and a right-click off
 *  the rows goes to ``openElsewhere``. */
export function railContextMenuRoutes(
  context: () => RowMenuContext,
  openElsewhere: ContextMenuOpen,
): Required<Pick<ContextMenuOptions, "extraRows" | "open">> {
  return {
    extraRows: (target) => {
      const current = context();
      const row = railRowOf(current, target.element);
      return row === null ? [] : rowMenuRows(current, row);
    },
    open: (rows, point, target, followingRows) => {
      const row = railRowOf(context(), target.element);
      if (row === null) {
        openElsewhere(rows, point, target, followingRows);
        return;
      }
      menuChatId = row.chatId;
      menuTrailingRows = followingRows;
      railMenu.open(anchorForPoint(point.x, point.y));
      m.redraw();
    },
  };
}

// The status marks

/** The status mark beside a row: a dot in the status's colour, a check for done, and an empty
 *  slot of the dot's width for an idle or stopped chat (a stopped row says so by dimming), so
 *  every title starts at the same place. */
function statusDot(row: ChatRow, extraClass: string): m.Vnode {
  const status = displayStatus(row);
  if (status === "done") {
    return m(
      "span",
      {
        class: `chat-rail-dot -mx-0.5 flex size-3 items-center text-content-success ${extraClass}`,
        "data-status": status,
      },
      m.trust(icon("check", { size: 12, strokeWidth: 3 })),
    );
  }
  return m("span", {
    class: `chat-rail-dot ${DOT_CLASS_BY_STATUS[status] ?? "size-2"} ${extraClass}`,
    "data-status": status,
  });
}

// The component

/** Open a row's menu from its kebab: the same verbs as a right-click, hung off the kebab. */
function openRowMenu(row: ChatRow, kebab: HTMLElement): void {
  menuChatId = row.chatId;
  menuTrailingRows = [];
  railMenu.open(kebab);
}

export const ChatRail: m.Component<ChatRailAttrs> = {
  onremove() {
    // A menu still open when the rail unmounts would keep its Escape listener on the window.
    railMenu.dispose();
    // A drag whose edge goes with the rail (Escape closing the drawer mid-drag) never sees its release.
    if (isResizing) {
      isResizing = false;
      saveRailWidth();
    }
  },
  view({ attrs }) {
    noteRowMenuContext(attrs);
    const menuRow = menuChatId === null ? undefined : attrs.rows.find((row) => row.chatId === menuChatId);
    return m(
      "nav",
      {
        class: [
          "chat-rail relative flex h-full flex-none flex-col",
          attrs.isTouch ? "w-full" : "border-r border-border",
          // The drawer leaves a strip of the scrim to click away on, however wide the list was dragged.
          attrs.isInDrawer && !attrs.isTouch ? "max-w-[calc(100vw-3rem)]" : "",
        ].join(" "),
        style: attrs.isTouch ? undefined : { width: `${railWidth()}px` },
        "aria-label": "Chats",
      },
      [
        attrs.isTouch ? drawerHead(attrs) : railHead(attrs),
        m(
          "div",
          {
            // A touch's allowed gestures are read from the touched row up to the first scrolling ancestor, this
            // list, so the drawer's own pan-y must be repeated here for a sideways drag over the rows to reach it.
            class: `chat-rail-list min-h-0 flex-1 overflow-x-hidden overflow-y-auto px-2 pb-2${attrs.isTouch ? " touch-pan-y" : ""}`,
          },
          railGroups(attrs),
        ),
        attrs.isTouch ? null : resizeHandle(),
        menuRow === undefined
          ? null
          : railMenu.view(
              menuRowsOfContextMenu(rowMenuRows(attrs, menuRow, menuTrailingRows), () => railMenu.close()),
            ),
      ],
    );
  },
};

/** The rows, the main chat alone in a container of its own above a rule; its helpers lead the rest, under it. */
function railGroups(attrs: ChatRailAttrs): m.Vnode[] {
  const split = startsWithMainChat(attrs.rows) ? 1 : 0;
  const rest = attrs.rows.slice(split).map((row) => railRow(attrs, row));
  if (split === 0) return [m("div", { key: "rest" }, rest)];
  return [
    m(
      "div",
      { key: "main", class: "chat-rail-main-group mb-1 border-b border-border pb-1" },
      attrs.rows.slice(0, split).map((row) => railRow(attrs, row)),
    ),
    m("div", { key: "rest" }, rest),
  ];
}

// Whether a drag on the list's edge has moved it without yet being released.
let isResizing = false;

/** The width the list is drawn at, which a drag or an arrow key moves from: the drawer can draw it narrower than its
 *  width, held back from the window's edge. */
function drawnRailWidth(handle: HTMLElement): number {
  const drawnWidth = handle.parentElement?.getBoundingClientRect().width ?? 0;
  return drawnWidth > 0 ? Math.min(railWidth(), drawnWidth) : railWidth();
}

/** The list's right edge, dragged to resize it. The drawer's own drag never sees the press. */
function resizeHandle(): m.Children {
  return m(ResizeHandle, {
    edge: "right",
    width: railWidth(),
    min: MIN_RAIL_WIDTH_PX,
    max: MAX_RAIL_WIDTH_PX,
    drawnWidth: drawnRailWidth,
    label: "Resize the chat list",
    extra: "chat-rail-resize",
    onResize: (width: number) => {
      isResizing = true;
      setRailWidth(width);
    },
    onCommit: () => {
      isResizing = false;
      saveRailWidth();
    },
    onReset: () => {
      setRailWidth(DEFAULT_RAIL_WIDTH_PX);
      saveRailWidth();
    },
  });
}

function railHead(attrs: ChatRailAttrs): m.Vnode {
  return m("div", { class: "chat-rail-head flex flex-none items-center gap-1 overflow-hidden p-2" }, [
    m(
      "button",
      {
        type: "button",
        class: listRowClass({
          extra:
            "chat-rail-new flex h-control-row min-w-0 flex-1 items-center gap-2 px-2 type-body text-content-subtle hover:text-content",
        }),
        "aria-label": "New chat",
        onclick: () => attrs.onNew(),
      },
      [plusGlyph(), m("span", "New chat")],
    ),
  ]);
}

/** A button in the phone layout's bars on a touchscreen, the header's and the drawer's, which read as one bar: a
 *  ghost icon button at the touch size. */
export const BAR_ICON_BUTTON_CLASS = buttonClass("ghost", { icon: true, touch: true });

/** The drawer's header: its name, and "New chat" as a plus at the far end. As tall as the phone header it opens
 *  over, so the two read as one bar. */
function drawerHead(attrs: ChatRailAttrs): m.Vnode {
  return m(
    "div",
    {
      class:
        "chat-rail-head flex h-control-touch flex-none items-center justify-between border-b border-border pr-2 pl-4",
    },
    [
      m("h1", { class: "type-heading text-content" }, "Chats"),
      m(
        "button",
        {
          type: "button",
          class: `chat-rail-new ${BAR_ICON_BUTTON_CLASS}`,
          "aria-label": "New chat",
          onclick: () => attrs.onNew(),
        },
        plusGlyph(20),
      ),
    ],
  );
}

function railRow(attrs: ChatRailAttrs, row: ChatRow): m.Vnode {
  const isSelected = row.chatId === attrs.selectedChatId;
  if (rename !== null && rename.chatId === row.chatId) return renameRow(row, isSelected, attrs.isTouch);
  const status = displayStatus(row);
  return m(
    "button",
    {
      key: row.chatId,
      type: "button",
      class: listRowClass({
        current: isSelected,
        extra: [
          "chat-rail-row group flex w-full items-center gap-1.5 py-1.5 text-left",
          // A finger's height in the drawer; the rail's rows stay dense under a pointer.
          attrs.isTouch ? "min-h-control-touch" : "",
          isAgentStarted(row) ? "chat-rail-row--nested pr-2 pl-5" : "px-2",
          isSelected ? "chat-rail-row--selected" : "text-content",
          status === "done" ? "chat-rail-row--done font-bold" : "",
          // Stopped works, but is not running: dimmed.
          row.status === "stopped" ? "chat-rail-row--stopped opacity-dimmed" : "",
          row.isMain ? "chat-rail-row--main font-medium" : "",
        ]
          .filter((part) => part !== "")
          .join(" "),
      }),
      "data-chat-id": row.chatId,
      "data-status": status,
      "data-main": row.isMain ? "true" : undefined,
      "aria-current": isSelected ? "true" : undefined,
      ...LIST_ROW_PART,
      // In the drawer the chat on screen is picked again to close it.
      onclick: () => {
        if (!isSelected || attrs.isInDrawer) attrs.onPick(row.chatId);
      },
      ondblclick: () => beginRename(row),
    },
    [
      // A room wears the people glyph where an idle chat wears its dot; while an agent it asked works, the dot.
      isRoom(row) && status === "idle"
        ? m(
            "span",
            { class: "chat-rail-room-glyph -mx-0.5 flex size-3 flex-none items-center text-content-subtlest" },
            peopleGlyph(14),
          )
        : statusDot(row, "flex-none"),
      m(
        "span",
        {
          class: `chat-rail-title min-w-0 flex-1 truncate type-body${status === "done" ? " text-content-success" : ""}`,
        },
        row.title,
      ),
      row.hasMention ? mentionMark() : null,
      participantPhotos(row),
      row.lastActiveMs === null
        ? null
        : m(Age, {
            atMs: row.lastActiveMs,
            format: shortAge,
            tooltipLead: "Last message",
            class: "chat-rail-age flex-none type-caption text-content-subtlest tabular-nums group-hover:hidden",
          }),
      attrs.isTouch ? rowKebab(row) : [renamePencil(row), hoverKebab(row)],
    ],
  );
}

/** Who has written in the chat, as a stack of little pictures at the row's end (the multiplayer spec, section
 *  5.4): drawn only when two or more have, and stepping aside under the pointer, where the pencil and the kebab
 *  come out. Each picture tucks under the one before it with a ring of the rail's surface, like the tray's stack.
 *  The owner's two keys fold into one owner before counting and drawing (section 11), so an owner annotated under
 *  ``owner`` before the workspace was shared and under their account key after is one person, not two. */
function participantPhotos(row: ChatRow): m.Vnode | null {
  const keys = [...new Set(row.participants.map(foldOwnerKey))];
  if (keys.length < 2) return null;
  return m(
    "span",
    { class: "chat-row-people flex flex-none items-center group-hover:hidden", "data-chat-row-people": row.chatId },
    keys.map((key, index) => {
      const entry = getParticipant(key);
      return participantPicture({
        name: participantName(key, null),
        pictureUrl: entry?.profile_picture_url ?? null,
        color: entry?.color ?? null,
        size: 16,
        extra: "ring-1 ring-surface-raised" + (index > 0 ? " -ml-1" : ""),
      });
    }),
  );
}

/** The ``@`` a row wears while the viewer has a mention in the chat they have not looked at (section 7.4). */
function mentionMark(): m.Vnode {
  return m(
    "span",
    {
      class: "chat-rail-mention flex-none rounded-sm px-1 type-caption font-bold text-content-accent",
      "data-chat-row-mention": "",
      ...hoverTooltipAttrs("You were mentioned here", "above"),
    },
    "@",
  );
}

/** A control inside the row's button, which buttons cannot nest: a span that acts as one. */
function innerButtonAttrs(label: string, onPress: (element: HTMLElement) => void): m.Attributes {
  return {
    role: "button",
    tabindex: 0,
    "aria-label": label,
    onclick: (event: MouseEvent) => {
      event.stopPropagation();
      onPress(event.currentTarget as HTMLElement);
    },
    onkeydown: (event: KeyboardEvent) => {
      if (event.key !== "Enter" && event.key !== " ") return;
      event.preventDefault();
      event.stopPropagation();
      onPress(event.currentTarget as HTMLElement);
    },
  };
}

/** A control at the row's end that shows only while the row is under the pointer or the control has the keyboard.
 *  Out of sight it takes no room, the row's gap included, so the title runs to the row's end. Narrowed to nothing
 *  rather than hidden, so a tab still reaches it. */
function revealedOnHover(control: m.Vnode): m.Vnode {
  return m(
    "span",
    {
      class:
        "-ml-2 flex w-0 flex-none overflow-hidden opacity-0 group-hover:ml-0 group-hover:w-auto " +
        "group-hover:overflow-visible group-hover:opacity-100 focus-within:ml-0 focus-within:w-auto " +
        "focus-within:overflow-visible focus-within:opacity-100",
    },
    control,
  );
}

function renamePencil(row: ChatRow): m.Vnode {
  return revealedOnHover(
    m(
      "span",
      {
        class: buttonClass("ghost", { icon: true, xs: true, extra: "chat-rail-rename" }),
        ...innerButtonAttrs("Rename chat", () => beginRename(row)),
      },
      m.trust(icon("edit", { size: 16 })),
    ),
  );
}

/** The row's menu under a pointer: shown beside the pencil while the row is under the pointer, as the pencil is. */
function hoverKebab(row: ChatRow): m.Vnode {
  return revealedOnHover(
    m(
      "span",
      {
        class: buttonClass("ghost", { icon: true, xs: true, extra: "chat-rail-row-menu" }),
        "data-chat-row-menu": row.chatId,
        ...innerButtonAttrs("Chat actions", (kebab) => openRowMenu(row, kebab)),
      },
      kebabGlyph(14),
    ),
  );
}

/** The row's verbs on a phone, where the pencil's hover never happens and nothing right-clicks. */
function rowKebab(row: ChatRow): m.Vnode {
  return m(
    "span",
    {
      class: buttonClass("ghost", { icon: true, sm: true, extra: "chat-rail-row-menu -my-1" }),
      "data-chat-row-menu": row.chatId,
      ...innerButtonAttrs("Chat actions", (kebab) => openRowMenu(row, kebab)),
    },
    kebabGlyph(),
  );
}

/** The field a rename is typed into. */
export function renameField(row: ChatRow): m.Vnode {
  const state = rename;
  if (state === null) throw new Error("renameField rendered with no rename in progress");
  return m("span", { class: "chat-rail-rename-field flex min-w-0 flex-1 flex-col gap-0.5" }, [
    m("input", {
      class: inputClass({ inline: true, extra: "chat-rail-rename-input" }),
      type: "text",
      value: state.draft,
      "aria-label": "Chat name",
      "aria-invalid": state.error === null ? undefined : "true",
      maxlength: 256,
      oncreate: ({ dom }: m.VnodeDOM) => {
        const input = dom as HTMLInputElement;
        input.focus();
        input.select();
      },
      oninput: (event: InputEvent) => {
        if (rename === null) return;
        rename = { ...rename, draft: (event.target as HTMLInputElement).value, error: null };
      },
      onkeydown: (event: KeyboardEvent) => {
        event.stopPropagation();
        if (isHandledByInputMethod(event)) return;
        if (event.key === "Enter") {
          event.preventDefault();
          commitRename(row, false);
        } else if (event.key === "Escape") {
          event.preventDefault();
          endRename();
        }
      },
      onblur: () => commitRename(row, true),
    }),
    state.error === null
      ? null
      : m(
          "span",
          { class: "chat-rail-rename-error px-1 type-caption text-content-danger", role: "alert" },
          state.error,
        ),
  ]);
}

function renameRow(row: ChatRow, isSelected: boolean, isTouch: boolean): m.Vnode {
  return m(
    "div",
    {
      key: row.chatId,
      class: [
        "chat-rail-row chat-rail-row--renaming flex w-full items-center gap-1.5 rounded-md py-1.5 text-content",
        isTouch ? "min-h-control-touch" : "",
        isAgentStarted(row) ? "pr-2 pl-5" : "px-2",
        isSelected ? "bg-surface-selected" : "",
      ].join(" "),
      "data-chat-id": row.chatId,
    },
    [statusDot(row, "flex-none"), renameField(row)],
  );
}

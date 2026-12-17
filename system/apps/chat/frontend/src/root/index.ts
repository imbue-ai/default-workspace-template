/**
 * The chat root: the chat list beside an inner frame of the selected chat, served by the chat
 * app at ``/`` (``/?chat=<id>`` selects). See docs/system/blueprint/desktop-interface/plan-desktop-interface.md
 * section 9.1 and docs/system/blueprint/post-launch-paths/plan-post-launch-paths.md section 3.6.
 *
 * The root owns the shell connection: it reports ``/?chat=<id>`` and the selected chat's
 * title as its location, handles ``shell:navigate`` by changing the selection, applies the
 * pending intake an ``intake=<token>`` in its URL names (a draft into a composer, a choice of
 * chat through the picker, or a first message that launches a chat) exactly once and then
 * reports the selection alone, opens the provider chooser once when its URL carries
 * ``open=providers`` (the Imbue Studio app's sign-in button), draws the coach mark at its New chat
 * button when its URL carries ``open=new-chat-pointer`` (another app's page asked the chat app for
 * it, and the chat on screen stays as it is), points a one-time hint at the Lounge's row the first time the
 * list is seen with the Lounge in it (``loungeHints.ts``), opens the chooser whenever the chat it shows awaits
 * its first send with nothing signed in, and once with no chat to show while nothing is signed in
 * (``models/firstSendChooser.ts``), tells the Imbue Studio chrome once when a chooser of its is on
 * screen (``minds:provider-chooser-on-screen``), tells the shell whether the workspace's first conversation is still
 * following its tree (``firstConversationReport.ts``), and drives its inner pages
 * directly (they share an origin) with its shown and hidden states, so each page's presence
 * reports key on the chat it shows. A page calls back the same way for what is the root's to draw: the
 * provider chooser, and a coach mark at the New chat button. The shell's handshake goes down to the inner pages, and their
 * messages for the shell and the minds chrome go up, through ``relay.ts``, which says which
 * kinds; a page asking for a sibling chat is answered here, by selecting it.
 */

import m from "mithril";
import "../style.css";
import { connectToShell } from "@imbue/workspace-ui/src/app_contract";
import type { ShellConnection, ShellHandshake } from "@imbue/workspace-ui/src/app_contract";
import { createContextMenuOpener } from "@imbue/workspace-ui/src/components/contextMenuOpener";
import { installElementContextMenu } from "@imbue/workspace-ui/src/context_menu";
import { installCursorHidingWhileTyping } from "@imbue/workspace-ui/src/hideCursorWhileTyping";
import { scopeOfHandshake } from "@imbue/workspace-ui/src/element_reference";
import { getBasePath } from "@imbue/workspace-ui/src/base-path";
import { adoptClientIdentity } from "@imbue/workspace-ui/src/models/ClientIdentity";
import { ReconnectBackoff } from "@imbue/workspace-ui/src/models/backoff";
import {
  PendingIntakeGoneError,
  addChatsUpdatedListener,
  addMentionsUpdatedListener,
  applyPendingIntake,
  awaitingChatForEmptyList,
  discardPendingIntake,
  fetchPendingIntake,
  getChatById,
  getChats,
  getMainChatId,
  getProvisionalChat,
  getProvisionalChats,
  hasReceivedChatList,
  initChats,
  isFirstConversationPending,
  isTourAskedByFirstConversation,
  launchChat,
  removeChatsUpdatedListener,
} from "../models/Chats";
import { isNothingSignedIn, makeRootFirstSendChooser } from "../models/firstSendChooser";
import { noteProviderRelayDeclined } from "../models/providerRelay";
import type { AppliedIntake, PendingIntake } from "../models/Chats";
import {
  accountForFirstSend,
  areAccountsLoaded,
  areLanesLoaded,
  closeProviderChooser,
  getFlow,
  isFirstRunProviderStepPending,
  isProviderChooserOpen,
  loadAccountsWithRetry,
  onFirstRunProviderStepDoneElsewhere,
  openProviderChooser,
  whenAccountsReadyToChoose,
} from "../models/Providers";
import { Button } from "@imbue/workspace-ui/src/components/Button";
import { reportProviderChooserOnScreenOnce } from "../shell";
import { EMBEDDER_CAPABILITIES, setEmbedderMessageHandler } from "@imbue/workspace-ui/src/embed";
import { ProviderChooserModal } from "../views/ProviderChooserModal";
import { TOUCH_MEDIA_QUERY } from "@imbue/workspace-ui/src/device_queries";
import { COMPACT_MEDIA_QUERY } from "../compactLayout";
import { ChatDrawer } from "./ChatDrawer";
import { ChatHeader } from "./ChatHeader";
import { ChatRail, endRenameOfUnlisted } from "./ChatRail";
import type { ChatRailAttrs } from "./ChatRail";
import { SendPicker } from "./SendPicker";
import { initChatUnread, noteStatuses, noteTouched } from "./chatUnread";
import { initRailWidth } from "./railWidth";
import { startNewChat } from "./newChat";
import { requestTailEvents } from "../models/Response";
import { makeNewChatPointerAsk, showNewChatCoachMark } from "./newChatCoachMark";
import { makeLoungeRowHint } from "./loungeHints";
import { isLounge } from "../models/loungeHints";
import { InnerFramePool } from "./framePool";
import { TranscriptPrefetch } from "./transcriptPrefetch";
import { startInnerFrameRelay } from "./relay";
import type { InnerFrameRelay } from "./relay";
import { getMentionedChatIds, watchPendingMentions } from "../models/Mentions";
import { ensureParticipants } from "../models/Participants";
import { hasPendingDelete, settlePendingDeletes, withoutPendingDeletes } from "./pendingDeletes";
import { settleAcceptedRenames, titleWithPendingRename, withPendingTitles } from "./pendingRenames";
import { FirstRunProvidersPage } from "../views/FirstRunProvidersPage";
import { connectFirstRunCoverToShell } from "./firstRunCover";
import { makeFirstConversationReport } from "./firstConversationReport";
import { groupedRows, provisionalTitle, rowsFromSnapshots } from "./rows";
import type { ChatRow } from "./rows";
import {
  intakeTokenFromSearch,
  firstRunClientIdFromSearch,
  isFirstRunProvidersViewRequested,
  isNewChatPointerRequested,
  isProviderChooserRequested,
  rootPathFor,
  selectionFromSearch,
  slotFill,
} from "./selection";
import type { SlotFill } from "./selection";
import { prependToComposer, setComposerHint } from "../views/MessageInput";
import { plainFailureLines } from "../views/failure-lines";
import { describeRequestFailure } from "@imbue/workspace-ui/src/models/request-error";
import { ChatToasts, toastChatFailure, toastNewChatFailure, tryAgainToastAction } from "../chatToasts";
import { RootConfirmView, isRootConfirmUp } from "./rootConfirm";
import { describeIntakeApplyFailure } from "./rootFailures";
import { wearThemeFromMessage } from "@imbue/workspace-ui/src/themes/themeClient";
import { createRootDictation } from "./rootDictation";

const ROOT_TITLE = "Chats";

let selectedChatId: string | null = null;
let connection: ShellConnection | null = null;
let handshake: ShellHandshake | null = null;
let isRootShown = true;
let pool: InnerFramePool | null = null;
let relay: InnerFrameRelay | null = null;
const transcripts = new TranscriptPrefetch(requestTailEvents, (chatId) => getChatById(chatId) !== undefined);
const rootDictation = createRootDictation();
// The intake the root's URL named and has not yet applied or given up (waiting for the chats, fetched, offered
// through the picker); null otherwise. While one is pending the shell holds the window at the token path it put it
// at, and the root reports no other location, so a reload or another client finds the token too.
let pendingToken: string | null = null;
// A held intake whose chat the user has to pick, while its picker is open; null otherwise.
let pendingPick: { token: string; intake: PendingIntake } | null = null;
// The chats started from this root: on top of the list until their first message.
const startedHere = new Set<string>();
// The chats this root created that no push has named yet. The socket's connect-time replay can land after the create
// returned, with a chat list from before it, and the chat's provisional record only follows that replay.
const awaitingListing = new Set<string>();
// The phone layout (compactLayout.ts): a header over the chat, and the list in a drawer over it.
const compactQuery = window.matchMedia(COMPACT_MEDIA_QUERY);
// A touchscreen: the drawer takes the finger's form of the list rather than the rail's.
const touchQuery = window.matchMedia(TOUCH_MEDIA_QUERY);
// Whether the phone layout's drawer is open. It opens whenever nothing is selected, and closes when a chat is picked.
let isDrawerOpen = false;

function selectedTitle(): string {
  if (selectedChatId === null) return "";
  const provisional = getProvisionalChat(selectedChatId);
  const title = getChatById(selectedChatId)?.title ?? (provisional === undefined ? "" : provisionalTitle(provisional));
  return titleWithPendingRename(selectedChatId, title);
}

interface ReportedLocation {
  path: string;
  title: string;
}

// The last location told to the shell: every chat list push and redraw re-derives it, and only a change goes up.
let reportedLocation: ReportedLocation | null = null;

function reportLocation(): void {
  if (pendingToken !== null) return;
  const path = rootPathFor(selectedChatId);
  const title = selectedTitle();
  if (reportedLocation !== null && reportedLocation.path === path && reportedLocation.title === title) return;
  reportedLocation = { path, title };
  document.title = title || ROOT_TITLE;
  connection?.location(path, title);
}

// Whether a chat for the empty list is being asked for, so the list asks once.
let isOpeningChatForEmptyList = false;
// Paces asking again after a failure: the app refuses until it has read its agent list, and a list that is still
// empty after that brings no push to ask again on (an unchanged list is not passed on).
const emptyListChatBackoff = new ReconnectBackoff();

/** Every row's source: the chats (rooms among them), the chats not yet agents, the main chat, and the viewer's
 *  mentions, each row carrying a rename's pending title. */
function allRows(): ChatRow[] {
  return withPendingTitles(
    rowsFromSnapshots(getChats(), getProvisionalChats(), getMainChatId(), getMentionedChatIds()),
  );
}

/** The rail's rows in display order: the main chat first, then the most recent. */
function railRows(): ChatRow[] {
  return groupedRows(withoutPendingDeletes(allRows()), startedHere);
}

function isIntakeUnderWay(): boolean {
  return pendingToken !== null || pendingPick !== null;
}

function slotFillFor(chatId: string | null): SlotFill {
  return slotFill({
    selectedChatId: chatId,
    chatIds: railRows().map((row) => row.chatId),
    isChatListKnown: hasReceivedChatList(),
    isChoosing: isIntakeUnderWay(),
    isCompact: compactQuery.matches,
    isShown: isRootShown,
    isDeletePending: hasPendingDelete(),
    canStartNew: areAccountsLoaded() && !isNothingSignedIn() && !firstSendChooser.isLaunchPending(),
  });
}

/** Show ``chatId``: the URL, the frame, and the shell's location follow. Asked to show nothing, the root shows the
 *  main chat instead (else the most recent), or with no chats and an account signed in one awaiting its first send
 *  (``slotFill``). Showing a chat leaves its unread mark: a person's touch takes it off (``chatUnread.ts``). */
function select(chatId: string | null): void {
  const fill = slotFillFor(chatId);
  const shown = fill.kind === "select" ? fill.chatId : chatId;
  selectedChatId = shown;
  isDrawerOpen = shown === null;
  history.replaceState(null, "", `${getBasePath()}${rootPathFor(shown)}`);
  pool?.show(shown);
  reportLocation();
  m.redraw();
  if (fill.kind === "open_new") openChatForEmptyList();
}

/** Fill an empty slot now that something it depends on changed (the chat list or the accounts arrived, the root came
 *  on screen, the layout left the phone width, a delete was refused). */
function fillSlot(): void {
  if (selectedChatId === null && slotFillFor(null).kind !== "keep") select(null);
}

function openChatForEmptyList(): void {
  if (isOpeningChatForEmptyList) return;
  isOpeningChatForEmptyList = true;
  awaitingChatForEmptyList()
    .then((chatId) => {
      emptyListChatBackoff.reset();
      awaitingListing.add(chatId);
      if (selectedChatId === null) select(chatId);
    })
    .catch((error: unknown) => {
      console.warn("[chat-root] could not open a chat for the empty list; asking again", error);
      setTimeout(fillSlot, emptyListChatBackoff.nextDelay());
    })
    .finally(() => {
      isOpeningChatForEmptyList = false;
    });
}

/** The New chat button: a chat on the account the chat app picks, or with nothing signed in the chat awaiting its
 *  first send, whose page asks for a provider. A create the chat app refuses says why rather than opening a chat. */
async function openNewChat(): Promise<void> {
  const outcome = await startNewChat();
  if (outcome.kind === "refused") {
    toastNewChatFailure(outcome.error, openNewChat);
    return;
  }
  if (outcome.kind === "created") startedHere.add(outcome.chatId);
  awaitingListing.add(outcome.chatId);
  select(outcome.chatId);
}

/** Put the chat list on screen where it is not: the phone layout keeps it in a drawer, opened and drawn here. */
function revealChatList(): void {
  if (!compactQuery.matches || isDrawerOpen) return;
  isDrawerOpen = true;
  m.redraw.sync();
}

// The pointer at the New chat button that the root's path asks for (``open=new-chat-pointer``).
const newChatPointerAsk = makeNewChatPointerAsk(() => void showNewChatCoachMark(revealChatList));

/** Show ``chatId`` once the pending intake is applied or given up, reporting the selection even when it is the one
 *  reported before the token path: the shell holds that path as this window's location until the root reports
 *  another. */
function settleIntake(chatId: string | null): void {
  pendingToken = null;
  reportedLocation = null;
  select(chatId);
}

/** Put ``text`` in a chat's composer, unsent: the live page's when it is loaded, else where the composer reads
 *  its persisted draft on mount. Either way an element reference in it is attached as a file (the page's
 *  ``prependToComposer`` does it, and so does this document's, which the page's store reads on load). */
function draftInto(chatId: string, text: string): void {
  if (pool?.draftInto(chatId, text) === true) return;
  prependToComposer(chatId, text);
}

/** Launch a chat awaiting its first send with ``text`` (an intake that could not launch it at once): on the account
 *  the chat was minted for when it names one, else the signed-in account when one has appeared meanwhile. With
 *  nothing signed in the text goes into the chat's composer, whose page asks for a provider. */
async function launchWithFirstMessage(chatId: string, text: string): Promise<void> {
  // A launch the chat app refuses leaves the text in the chat's composer, where the chat shows what it needs.
  const launchOrDraft = (accountId: string): void => {
    launchChat(chatId, accountId, text).catch((error: unknown) => {
      console.warn("[chat-root] could not launch the chat with its first message; drafting it", error);
      draftInto(chatId, text);
    });
  };
  await whenAccountsReadyToChoose();
  const minted = getProvisionalChats().find((chat) => chat.chat_id === chatId);
  const account = accountForFirstSend(minted?.account_id);
  if (account !== null) {
    launchOrDraft(account.id);
    return;
  }
  draftInto(chatId, text);
}

/** A reference drafted from the root's own chrome (the rail, the empty slot): into the selected chat's composer,
 *  else through the shell, which lands it in the chat on screen (element-reference-menu plan section 3.4). */
function draftReference(text: string): void {
  if (selectedChatId !== null) {
    draftInto(selectedChatId, text);
    return;
  }
  connection?.draftText(text);
}

/** Whether a reference drafted from the root has somewhere to go: a selected chat, or a shell to ask. */
function isReferenceDraftAvailable(): boolean {
  return selectedChatId !== null || (connection?.hasShell() ?? false);
}

/** Put ``hint`` on a chat's composer as its placeholder, focused: the live page's when it is loaded, else where the
 *  composer reads it on mount. */
function hintInto(chatId: string, hint: string): void {
  if (pool?.hintComposer(chatId, hint) === true) return;
  setComposerHint(chatId, hint);
}

/** What an applied intake asks of the root (post-launch-paths plan section 3.6.1): the chat is selected, a draft
 *  goes into its composer, a first message launches it, a hint becomes its composer's placeholder (the multiplayer
 *  spec, section 9.2). */
function takeApplied(applied: AppliedIntake): void {
  startedHere.add(applied.chatId);
  settleIntake(applied.chatId);
  if (applied.composerText !== null) draftInto(applied.chatId, applied.composerText);
  if (applied.firstMessage !== null) void launchWithFirstMessage(applied.chatId, applied.firstMessage);
  if (applied.hint !== null) hintInto(applied.chatId, applied.hint);
}

/** Apply a held intake on the chat it resolved to, or on ``pickedChatId``; a token already gone (another client
 *  applied it, or it expired) leaves the chat shown as it stands, which for a token path naming a chat is that
 *  chat. */
async function applyIntake(token: string, pickedChatId: string | null, intake: PendingIntake): Promise<void> {
  try {
    takeApplied(await applyPendingIntake(token, pickedChatId));
  } catch (error) {
    if (error instanceof PendingIntakeGoneError) {
      settleIntake(selectedChatId);
      return;
    }
    const failure = describeRequestFailure(error);
    const chatId = pickedChatId ?? intake.chatId;
    // A refusal means the message went nowhere, so it goes into the chat's composer to be sent again; with no answer
    // it may have arrived, so it is not put there too.
    const isDrafted = failure.cause !== "not_answered" && chatId !== null;
    settleIntake(chatId ?? selectedChatId);
    if (isDrafted && chatId !== null) {
      draftInto(chatId, intake.message);
      // Told over that chat's composer, where the message now is, once its page is loaded; else in a toast naming it.
      if (pool?.tellFailure(chatId, describeIntakeApplyFailure(error, { kind: "here" })) === true) return;
      const title = allRows().find((row) => row.chatId === chatId)?.title ?? "its chat";
      toastChatFailure(describeIntakeApplyFailure(error, { kind: "chat", title }), { isAgentWithheld: true });
      return;
    }
    // An ask would reach its chat through the same intake route the message did.
    toastChatFailure(describeIntakeApplyFailure(error, { kind: "none" }), { isAgentWithheld: true });
  }
}

/** The ``intake`` the root's URL carries: fetched, then applied at once, or offered through the picker when the
 *  chat is the user's to choose. Once applied or given up (a pick, a dismissal, a token already gone), the root
 *  reports the selection alone, so the window's stored path drops the token and a reload applies nothing again;
 *  while the picker is open the selection and the token path stand as they are. */
async function takeIntake(token: string): Promise<void> {
  let intake: PendingIntake;
  try {
    intake = await fetchPendingIntake(token);
  } catch (error) {
    settleIntake(selectedChatId);
    if (!(error instanceof PendingIntakeGoneError)) {
      // A failed read leaves the message held, so reading it again can pick it up.
      const lines = plainFailureLines(error, "Couldn't pick up the message you sent", {
        requestKind: "read",
        retry: "button",
      });
      toastChatFailure(lines, {
        isAgentWithheld: true,
        actions: [
          tryAgainToastAction(() => {
            pendingToken = token;
            void takeIntake(token);
          }),
        ],
      });
    }
    return;
  }
  if (intake.needsPick) {
    pendingPick = { token, intake };
    m.redraw();
    return;
  }
  await applyIntake(token, null, intake);
}

/** Open the provider chooser a URL asked for, once the accounts have loaded (the chooser lists them). The
 *  root's own URL drops the request first, and so does the location the shell holds for this window (reported
 *  even when the selection is the one reported before), so neither a reload nor the next layout load opens it
 *  again. */
function openRequestedProviderChooser(accountsLoaded: Promise<void>): void {
  if (pendingToken === null) history.replaceState(null, "", `${getBasePath()}${rootPathFor(selectedChatId)}`);
  reportedLocation = null;
  reportLocation();
  void accountsLoaded.then(() => openProviderChooser());
}

// What the shell was last told about the first run's provider page, so a redraw with nothing new says nothing.
let reportedFirstRunProviderStep: boolean | null = null;

/** Tell the shell whether the first run's provider page is owed, once the accounts say; it covers the desktop
 *  with the page while it is. */
function reportFirstRunProviderStep(shell: ShellConnection): void {
  if (!areAccountsLoaded()) return;
  const isPending = isFirstRunProviderStepPending();
  if (isPending === reportedFirstRunProviderStep) return;
  reportedFirstRunProviderStep = isPending;
  shell.firstRunProviderStep(isPending);
}

// Where the workspace's first conversation stands, as the shell was last told.
const firstConversationReport = makeFirstConversationReport((step) =>
  connection?.firstConversationStep(step.isPending, step.isTourAsked),
);

/** The chooser's room row: the chat on screen, awaiting its first send, becomes a room with nothing said yet; with no
 *  chat on screen, a new one does. */
async function makeRoom(chatId: string | null): Promise<void> {
  try {
    const roomId = chatId ?? (await awaitingChatForEmptyList());
    if (chatId === null) {
      awaitingListing.add(roomId);
      select(roomId);
    }
    await launchChat(roomId, "", "", "room");
  } catch (error) {
    toastChatFailure(plainFailureLines(error, "The room couldn't be made", { retry: "button" }), {
      actions: [tryAgainToastAction(() => void makeRoom(chatId))],
    });
  }
  m.redraw();
}

// The chooser for a chat on screen that awaits its first send with nothing signed in, or for the chat still to come
// while the slot is empty. Over the whole root, so it stays up, sign-in and all, when the selection moves (the seeded
// welcome chat arriving).
const firstSendChooser = makeRootFirstSendChooser({
  shownChatId: () => selectedChatId,
  isIntakeUnderWay,
  makeRoom: (chatId) => void makeRoom(chatId),
});

// The one-time hint at the Lounge's row, held back while the root is hidden or one of its dialogs is up.
const loungeRowHint = makeLoungeRowHint({
  loungeChatId: () => withoutPendingDeletes(allRows()).find(isLounge)?.chatId ?? null,
  shownChatId: () => selectedChatId,
  isRootInView: () => isRootShown && pendingPick === null && !isRootConfirmUp() && !isProviderChooserOpen(),
});

/** After every draw of the root: the chooser it owes, the chrome's report once one of its choosers is drawn with
 *  its providers listed in a shown window, and the Lounge's hint once its row can be seen. */
function afterRootDraw(): void {
  // A first-run seed that landed after this root opened its chooser: the shell's cover asks now, so the root's
  // own chooser stands down unless a sign-in is already under way in it.
  if (isFirstRunProviderStepPending() && isProviderChooserOpen() && getFlow() === null) closeProviderChooser();
  if (isProviderChooserOpen() && areLanesLoaded()) reportProviderChooserOnScreenOnce(isRootShown);
  firstSendChooser.afterDraw();
  loungeRowHint.afterDraw();
}

/** What the empty slot says: with nothing signed in, that a provider comes first, and the button that opens the
 *  chooser again once dismissed. */
function emptySlotContent(): m.Children {
  if (!isNothingSignedIn()) return "Pick a chat, or start a new one.";
  return m("div", { class: "flex flex-col items-center gap-3" }, [
    m("span", "Connect an AI provider to start chatting."),
    m(
      Button,
      { variant: "primary", sm: true, extra: "chat-root-choose-provider", onclick: () => firstSendChooser.open() },
      "Choose a provider",
    ),
  ]);
}

function pickFor(chatId: string): void {
  const pick = pendingPick;
  pendingPick = null;
  if (pick === null) return;
  void applyIntake(pick.token, chatId, pick.intake);
}

function dismissPick(): void {
  const pick = pendingPick;
  pendingPick = null;
  if (pick !== null) void discardPendingIntake(pick.token);
  settleIntake(selectedChatId);
}

function onChatsUpdated(): void {
  settleAcceptedRenames();
  const rows = allRows();
  noteStatuses(new Map(rows.map((row) => [row.chatId, row.status])), isRootShown ? selectedChatId : null);
  // A chat that has been active is no longer new; a deleted chat's frame goes with it.
  for (const chatId of startedHere) {
    if (rows.some((row) => row.chatId === chatId && row.lastActiveMs !== null)) startedHere.delete(chatId);
  }
  const listed = new Set(rows.map((row) => row.chatId));
  endRenameOfUnlisted(listed);
  // A chat opened here can be deleted while it still waits for a push to name it, and none will now.
  for (const chatId of settlePendingDeletes(listed)) awaitingListing.delete(chatId);
  for (const chatId of listed) awaitingListing.delete(chatId);
  const isKept = (chatId: string): boolean => listed.has(chatId) || awaitingListing.has(chatId);
  if (pool !== null) {
    for (const heldId of pool.heldChatIds()) {
      if (!isKept(heldId)) pool.destroy(heldId);
    }
  }
  if (selectedChatId !== null && !isKept(selectedChatId)) {
    select(null);
    return;
  }
  fillSlot();
  reportLocation();
}

const ChatRoot: m.Component = {
  oncreate: afterRootDraw,
  onupdate() {
    // A rename reaches the window's title as it reaches the list, ahead of any chat list carrying it.
    reportLocation();
    afterRootDraw();
  },
  view() {
    if (connection !== null) {
      reportFirstRunProviderStep(connection);
      firstConversationReport.note(
        hasReceivedChatList()
          ? { isPending: isFirstConversationPending(), isTourAsked: isTourAskedByFirstConversation() }
          : null,
      );
    }
    const rows = railRows();
    const isCompact = compactQuery.matches;
    const rail = railAttrs(rows, isCompact);
    return m(
      "div",
      {
        class: ["chat-root relative flex h-svh w-screen overflow-hidden bg-surface", isCompact ? "flex-col" : ""].join(
          " ",
        ),
        "data-compact": isCompact ? "true" : "false",
      },
      [
        // The slot stays the second child in both layouts, so its frames outlive a change between them.
        isCompact
          ? m(ChatHeader, {
              row: rows.find((row) => row.chatId === selectedChatId) ?? null,
              context: rail,
              isListOpen: isDrawerOpen,
              onOpenList: () => {
                isDrawerOpen = true;
              },
              isTouch: rail.isTouch,
            })
          : m(ChatRail, rail),
        m("div", { class: "chat-root-slot relative min-h-0 min-w-0 flex-1" }, [
          m("div", {
            class: "chat-root-frames absolute inset-0",
            // The frames are the pool's DOM, not mithril's: never reconciled.
            oncreate: ({ dom }: m.VnodeDOM) => {
              pool = new InnerFramePool(dom as HTMLElement, transcripts, (inner) => {
                relay?.forgetPage(inner);
                rootDictation.releasePage(inner);
              });
              pool.setCompact(isCompact);
              if (handshake !== null) pool.setHandshake(handshake);
              pool.setRootShown(isRootShown);
              pool.show(selectedChatId);
            },
            onremove: () => {
              // The frames go with their container, and what their pages said that the shell keeps.
              for (const inner of pool?.innerWindows() ?? []) relay?.forgetPage(inner);
              pool = null;
            },
            onbeforeupdate: () => false,
          }),
          selectedChatId === null
            ? m(
                "div",
                {
                  class:
                    "chat-root-empty absolute inset-0 flex items-center justify-center type-body text-content-subtle",
                },
                emptySlotContent(),
              )
            : null,
        ]),
        isCompact && isDrawerOpen
          ? m(ChatDrawer, {
              rail,
              isCovered: pendingPick !== null || isRootConfirmUp(),
              onDismiss: () => {
                isDrawerOpen = false;
              },
            })
          : null,
        pendingPick === null
          ? null
          : m(SendPicker, {
              rows,
              text: pendingPick.intake.message,
              isDraft: pendingPick.intake.isDraft,
              onPick: pickFor,
              onDismiss: dismissPick,
            }),
        m(RootConfirmView),
        m(ChatToasts, { connection }),
        // Opened over the whole root when its URL asks for it, and for a chat on screen with no provider to start on;
        // a chat page opens its own for its other asks (the model bar's "+ Add a provider", a provider-fault notice).
        isProviderChooserOpen() ? m(ProviderChooserModal, { onDismiss: closeProviderChooser }) : null,
      ],
    );
  },
};

/** The person picked a chat in the list: it is on screen because they asked for it. */
function pickByPerson(chatId: string | null): void {
  select(chatId);
  if (chatId !== null) noteTouched(chatId);
}

/** A click or key press while the root shows a chat, in the root's own chrome or in the chat's page. */
function noteTouchOf(chatId: string | null): void {
  if (chatId === null || !isRootShown || chatId !== selectedChatId) return;
  if (noteTouched(chatId)) m.redraw();
}

function railAttrs(rows: readonly ChatRow[], isCompact: boolean): ChatRailAttrs {
  return {
    rows,
    selectedChatId,
    isInDrawer: isCompact,
    isTouch: isCompact && touchQuery.matches,
    onPick: pickByPerson,
    onDeleteRefused: fillSlot,
    onNew: () => void openNewChat(),
    referenceScope: scopeOfHandshake(handshake),
    onDraftReference: draftReference,
    isReferenceDraftAvailable: isReferenceDraftAvailable(),
  };
}

/** Run ``take`` once the chats have arrived (which chat an intake lands on is decided against them) and the
 *  accounts have loaded (a launch before they load would run on none). */
function onceListedAndAccountsLoaded(accountsLoaded: Promise<void>, take: () => void): void {
  const onceListed = (): void => {
    removeChatsUpdatedListener(onceListed);
    void accountsLoaded.then(take);
  };
  addChatsUpdatedListener(onceListed);
}

function connectRootToShell(accountsLoaded: Promise<void>): ShellConnection {
  const shell = connectToShell({
    capabilities: { navigation: true, closeChord: false },
    onTheme: (theme, revision, isPreview, workspaceColor) =>
      void wearThemeFromMessage({ theme, revision, isPreview, workspaceColor }),
    onHandshake: (received) => {
      handshake = received;
      noteProviderRelayDeclined(received.declinesProviderRelay);
      adoptClientIdentity({ clientId: received.clientId, desktopId: received.desktopId });
      pool?.setHandshake(received);
      // Whatever went up before the shell was listening is told again.
      reportedLocation = null;
      reportLocation();
      reportedFirstRunProviderStep = null;
      firstConversationReport.forgetTold();
      relay?.repeatToShell();
      m.redraw();
    },
    onShown: () => {
      isRootShown = true;
      pool?.setRootShown(true);
      fillSlot();
      m.redraw();
      newChatPointerAsk.noteShown();
    },
    onHidden: () => {
      isRootShown = false;
      pool?.setRootShown(false);
      m.redraw();
    },
    // Files the shell picked for the request it drafted go to the chat on screen, where that draft is. While the
    // draft is still on its way (being fetched, or waiting for its chat to be picked) the chat on screen is not yet
    // that one, so the files are refused and the shell offers them again.
    onAttachFiles: (files) => (isIntakeUnderWay() ? false : (pool?.attachToShown(files) ?? false)),
    onFocusRequest: () => {
      // The shell asks again whenever this window is raised, a press into it included, and again a beat later; once
      // this window holds the keyboard, whoever put it there (the person, or the earlier answer) decides where it is.
      if (!document.hasFocus()) pool?.focusShown();
    },
    onNavigate: (path) => {
      const target = new URL(path, window.location.origin);
      const token = intakeTokenFromSearch(target.search);
      const requested = selectionFromSearch(target.search);
      if (isProviderChooserRequested(target.search)) openRequestedProviderChooser(accountsLoaded);
      if (isNewChatPointerRequested(target.search)) {
        newChatPointerAsk.ask(isRootShown);
        if (requested === null && token === null) {
          // The ask names no chat, so the chat on screen stays. The shell holds this window at the path it asked
          // with until the root reports another, and is told the one the root is still at.
          reportedLocation = null;
          reportLocation();
          return;
        }
      }
      if (token !== null) {
        // The window is at the chat's path already; a picker path names none and leaves the shown chat standing.
        pendingToken = token;
        if (requested !== null) select(requested);
        void accountsLoaded.then(() => takeIntake(token));
        return;
      }
      select(requested);
    },
  });
  connection = shell;
  // The chrome can say what it does after the shell greeted the root. The pages the root frames hear the chrome
  // only through the handshake the root hands them, so the root keeps that up to date.
  setEmbedderMessageHandler(EMBEDDER_CAPABILITIES, (message) => {
    if (handshake === null) return;
    handshake = {
      ...handshake,
      opensWorkspaceSettings: message.opensWorkspaceSettings === true,
      showsCoachMarks: message.showsCoachMarks === true,
      declinesProviderRelay: message.declinesProviderRelay === true,
    };
    noteProviderRelayDeclined(handshake.declinesProviderRelay);
    pool?.setHandshake(handshake);
  });
  // Hidden until the shell says shown: the root can load into a background tab.
  if (shell.isFramed) isRootShown = false;
  window.addEventListener("focus", () => shell.focused());
  return shell;
}

function bootstrap(): void {
  initChatUnread();
  initRailWidth();
  // The first run's provider page held the keyboard over the desktop; as it comes down, the chat under it takes it.
  onFirstRunProviderStepDoneElsewhere(() => pool?.focusShown());
  initChats();
  const accountsLoaded = loadAccountsWithRetry();
  // An empty list starts a chat only once an account is signed in.
  void accountsLoaded.then(fillSlot);
  addChatsUpdatedListener(onChatsUpdated);
  // The rows' ``@`` marks: the viewer's unseen mentions, re-read on every push that changes them.
  void watchPendingMentions().then(() => m.redraw());
  // The rows' participant pictures name and draw their authors off the roster, which this entry loads for itself:
  // the models are singletons per entry, so the chat page's load does nothing for the root. Read again when
  // someone's mentions change, which is the one push that follows a sender joining.
  void ensureParticipants();
  addMentionsUpdatedListener(() => void ensureParticipants());
  compactQuery.addEventListener("change", () => {
    pool?.setCompact(compactQuery.matches);
    fillSlot();
    m.redraw();
  });
  touchQuery.addEventListener("change", () => m.redraw());
  const rootElement = document.getElementById("app");
  if (rootElement === null) return;
  if (isFirstRunProvidersViewRequested(window.location.search)) {
    const cover = connectFirstRunCoverToShell();
    const clientId = firstRunClientIdFromSearch(window.location.search);
    m.mount(rootElement, { view: () => m(FirstRunProvidersPage, { shell: cover, clientId }) });
    return;
  }
  const shell = connectRootToShell(accountsLoaded);
  relay = startInnerFrameRelay(
    (source) => pool?.isInnerWindow(source) ?? false,
    () => pool?.innerWindows() ?? [],
    (chatId) => select(chatId),
  );
  window.chatRootEmbed = {
    takeTranscriptSnapshot: (chatId) => transcripts.take(chatId),
    chooseProviderForFirstSend: () => firstSendChooser.open(),
    showNewChatCoachMark: () => void showNewChatCoachMark(revealChatList),
    openMicrophone: (constraints) => rootDictation.openMicrophone(constraints),
    createSpeechDetector: (options, page) => rootDictation.createSpeechDetector(options, page),
    noteTouched: noteTouchOf,
  };
  for (const type of ["pointerdown", "keydown"]) {
    window.addEventListener(type, () => noteTouchOf(selectedChatId), { capture: true, passive: true });
  }
  selectedChatId = selectionFromSearch(window.location.search);
  isDrawerOpen = selectedChatId === null;
  pendingToken = intakeTokenFromSearch(window.location.search);
  m.mount(rootElement, ChatRoot);
  // The element menu over the root's own chrome (element-reference-menu plan section 7.3); the rail's rows append
  // the reference rows to their own menu instead.
  installElementContextMenu({
    connection: shell,
    handshake: () => handshake,
    draft: draftReference,
    isDraftAvailable: isReferenceDraftAvailable,
    open: createContextMenuOpener().open,
  });
  // The pointer hides while text is typed into the root's own fields (the send picker); the inner
  // chat frame does the same for itself.
  installCursorHidingWhileTyping(document);
  reportLocation();
  const token = pendingToken;
  if (token !== null) onceListedAndAccountsLoaded(accountsLoaded, () => void takeIntake(token));
  if (isProviderChooserRequested(window.location.search)) openRequestedProviderChooser(accountsLoaded);
  if (isNewChatPointerRequested(window.location.search)) newChatPointerAsk.ask(isRootShown);
}

window.addEventListener("load", bootstrap);

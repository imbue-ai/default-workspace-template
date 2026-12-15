/**
 * The switch dialog (spec 5.1): "Switch to Codex?" with the model the chat should run on after the
 * switch, "Switch this chat" as the thing it is for, and "Start a new chat" for leaving this chat
 * alone. One dialog per page, opened by the provider menu, by a failed turn's switch button,
 * by the composer's "Change" link, and by the model bar's armed Model row, so they all open the
 * same one.
 *
 * "Switch this chat" applies nothing yet: it arms the pending switch (``PendingLane``), which the
 * composer's next send carries out. Only a switch that will write a summary asks when the account is
 * pressed (``beginSwitchTo``): a chat that has had no user turn has no context to hand over and
 * switches at once, a rebind keeps the agent, its conversation, and by default its model, so it is
 * armed at once, and so is a switch off an account that was signed out, which leaves the chat no
 * provider to stay on. The rebind's variant of the dialog is what "Change" opens for it: the same
 * picker, starting from "Keep the current model".
 *
 * A switch begun from a failed turn's card is the exception: the messages that turn refused are what
 * the next send would have said, so the switch is carried out at once with them, rather than armed.
 */

import m from "mithril";
import { Checkbox } from "@imbue/workspace-ui/src/components/Checkbox";
import { makeNoticeDialog } from "@imbue/workspace-ui/src/components/NoticeDialog";
import { Dropdown } from "@imbue/workspace-ui/src/components/dropdown";
import { FailureState } from "@imbue/workspace-ui/src/components/FailureButtons";
import { getShellConnection } from "../shellConnection";
import { failureSentence } from "@imbue/workspace-ui/src/models/failure";
import type { Failure } from "@imbue/workspace-ui/src/models/failure";
import { describeRequestError, describeRequestFailure } from "@imbue/workspace-ui/src/models/request-error";
import { composerFailureKindOf, describeSwitchFailure } from "./composer-failures";
import { plainFailureLines } from "./failure-lines";
import { fetchAccountModelOptions } from "../models/AccountModelOptions";
import { getChatById, launchChat } from "../models/Chats";
import type { ChatSnapshot, TransitionKind } from "../models/Chats";
import { switchChat } from "../models/Handoffs";
import { effortInEffect, startingEffort } from "../models/HarnessCatalog";
import type { CatalogModelOption } from "../models/HarnessCatalog";
import type { ModelIdentity } from "../models/ModelSettings";
import { addOutgoing, dropOutgoing } from "../models/OutgoingMessages";
import {
  getPendingAccountId,
  getPendingPick,
  isSwitchSending,
  isSwitchTarget,
  setPendingAccount,
  setPendingSwitch,
  setSwitchSending,
  switchKind,
} from "../models/PendingLane";
import type { PendingPick } from "../models/PendingLane";
import { accountForAgent, isAccountSignedOut } from "../models/Providers";
import type { ProviderAccount } from "../models/Providers";
import { getEventsForChat, isTranscriptLoaded, mintMessageId, whenTranscriptLoadSettles } from "../models/Response";
import type { AssistantMessageEvent, UserMessageEvent } from "../models/Response";
import { startChatOnAccount } from "../shell";
import {
  messagesToSendAgain,
  refusedStillUnsent,
  resendStateOf,
  sendAgain,
  setResendState,
  wordsOf,
} from "./auth-recovery";
import type { FailureFamily } from "./auth-recovery";
import { harnessLabel } from "./harness-labels";
import { capitalizeEffort, modelPickLabel } from "./model-pick-label";
import { prependToComposer, raiseFailureNotice, restoreComposerDraft, takeComposerDraft } from "./MessageInput";
import { toastNewChatFailure } from "../chatToasts";
import type { TakenComposerDraft } from "./MessageInput";
import { hasUserTurn } from "./turn-grouping";

/** The failed turn a switch was begun from, whose refused messages the switch sends again. */
export interface FailedTurn {
  event: AssistantMessageEvent;
  isFailure: FailureFamily;
}

/** The value of the model select's first row: no pick, so the target harness's default on a handoff and the
 *  agent's own model on a rebind. */
const DEFAULT_MODEL_VALUE = "";

interface OpenDialog {
  chatId: string;
  target: ProviderAccount;
  /** What the switch does, read when the dialog opens: it decides the words and what no pick means. */
  kind: TransitionKind;
  /** The target account's pickable models, once fetched; null while loading. */
  options: CatalogModelOption[] | null;
  /** Why the models could not be fetched, when they could not be; null otherwise. */
  optionsError: Failure | null;
  modelId: string;
  effort: string | null;
  fast: boolean;
  isBusy: boolean;
  /** The failed turn the switch was begun from, whose refused messages "Switch this chat" sends; null for none. */
  failedTurn: FailedTurn | null;
}

let open: OpenDialog | null = null;

interface WaitingPress {
  target: ProviderAccount;
  failedTurn: FailedTurn | null;
}

// The press made for each chat whose transcript load the press is waiting out.
const pressWaitingOnLoadByChat = new Map<string, WaitingPress>();

/**
 * Switch ``chatId`` to ``target``, arm the switch, or ask first; nothing, when the chat is not in
 * the chat list yet or ``target`` is the account it already runs on (a re-authenticated one, say).
 * A chat with no user turn yet has nothing to hand over, so it switches at once with no summary
 * and no dialog; the draft, if any, stays in the composer and goes out normally once the chat
 * runs on the new account. A rebind is armed at once with no dialog, keeping the pick already
 * armed for that account, if any: the next send carries it out, so a turn in progress is not cut
 * short by the press. So is a switch off a signed-out account: the chat can no longer stay where
 * it is, and choosing a provider for it is the answer the dialog would ask for. A handoff with
 * context gets the dialog.
 *
 * Begun from ``failedTurn``'s card while that turn still has refused messages to send, the switch
 * the rebind or the dialog would arm is carried out at once instead, with those messages.
 */
export function beginSwitchTo(chatId: string, target: ProviderAccount, failedTurn: FailedTurn | null = null): void {
  // A new chat's page asks for its transcript before the chat app knows the chat and asks again
  // once it does, so a press right after the chat comes up can land before that load: wait it out
  // rather than read the not-yet-loaded window.
  if (isTranscriptLoaded(chatId)) {
    pressWaitingOnLoadByChat.delete(chatId);
    decideSwitchTo(chatId, target, failedTurn);
    return;
  }
  // Only the latest press made during the wait is decided: the menu closes on a press and nothing
  // shows until the load lands, so a second press is the user's newer choice, not another switch.
  const isAlreadyWaiting = pressWaitingOnLoadByChat.has(chatId);
  pressWaitingOnLoadByChat.set(chatId, { target, failedTurn });
  if (isAlreadyWaiting) return;
  void whenTranscriptLoadSettles(chatId).then(() => {
    const latest = pressWaitingOnLoadByChat.get(chatId);
    pressWaitingOnLoadByChat.delete(chatId);
    if (latest !== undefined) decideSwitchTo(chatId, latest.target, latest.failedTurn);
  });
}

/** Take back what ``chatId`` was about to switch to: the armed switch, and a press still waiting
 *  out the transcript load. */
export function takeBackSwitch(chatId: string): void {
  pressWaitingOnLoadByChat.delete(chatId);
  setPendingAccount(chatId, null);
}

function decideSwitchTo(chatId: string, target: ProviderAccount, failedTurn: FailedTurn | null): void {
  const chat = getChatById(chatId);
  if (chat === undefined || !isSwitchTarget(chat, target)) return;
  // Only a loaded transcript can say there is no user turn: an unloaded (or failed) one reads as
  // empty, and switching a chat of hundreds of turns without asking is the worse mistake of the two.
  if (isTranscriptLoaded(chatId) && !hasUserTurn(getEventsForChat(chatId))) {
    void switchFreshChat(chatId, target);
    return;
  }
  if (switchKind(chat, target) === "rebind" || isAccountSignedOut(chat.active_agent.account_id)) {
    void carryOutOrArmSwitch(
      chatId,
      target,
      getPendingAccountId(chatId) === target.id ? getPendingPick(chatId) : null,
      failedTurn,
    );
    m.redraw();
    return;
  }
  openSwitchDialog(chatId, target, failedTurn);
}

/** Switch ``chatId`` to the account with ``accountId``, when the page knows it: what the provider
 *  chooser's pick and a finished sign-in hand back. */
export function beginSwitchToAccountId(chatId: string, accountId: string, failedTurn: FailedTurn | null = null): void {
  const account = accountForAgent(accountId);
  if (account !== null) beginSwitchTo(chatId, account, failedTurn);
}

/** Carry the switch to ``target`` out now with the messages ``failedTurn`` refused, while it has any to send again;
 *  otherwise arm it for the next send. */
function carryOutOrArmSwitch(
  chatId: string,
  target: ProviderAccount,
  pick: PendingPick | null,
  failedTurn: FailedTurn | null,
): Promise<void> {
  const refused = refusedMessagesOf(chatId, failedTurn);
  if (failedTurn !== null && refused !== null) return switchAndSendAgain(chatId, target, pick, failedTurn, refused);
  setPendingSwitch(chatId, target.id, pick);
  return Promise.resolve();
}

/** Try a refused switch from ``failedTurn``'s card again as the card's press would go now: its notice can outlast a
 *  move made another way, and the messages it was refused with may have gone since. */
function retrySwitchFromCard(
  chatId: string,
  target: ProviderAccount,
  pick: PendingPick | null,
  failedTurn: FailedTurn,
): Promise<void> {
  const chat = getChatById(chatId);
  if (chat === undefined || !isSwitchTarget(chat, target)) return Promise.resolve();
  return carryOutOrArmSwitch(chatId, target, pick, failedTurn);
}

/** The messages ``failedTurn`` refused that are still to be sent again; null for none, for no failed turn, and while
 *  a send of them is out, went through, or may have reached the agent, since sending them again would repeat them. */
function refusedMessagesOf(chatId: string, failedTurn: FailedTurn | null): UserMessageEvent[] | null {
  if (failedTurn === null) return null;
  const refused = messagesToSendAgain(getEventsForChat(chatId), failedTurn.event, failedTurn.isFailure);
  const state = resendStateOf(failedTurn.event.event_id, refused);
  return state === null || state === "failed" ? refused : null;
}

/**
 * Carry the switch to ``target`` out now, with the messages ``failedTurn`` refused as what the chat says
 * next: the first as the switch's own message, the rest sent after it, which the chat app holds for
 * the agent the chat lands on. The choice is armed as well, as the composer's send arms it, so the
 * page reads the switch as underway and, should the request fail, the next send tries it again.
 */
async function switchAndSendAgain(
  chatId: string,
  target: ProviderAccount,
  pick: PendingPick | null,
  failedTurn: FailedTurn,
  refused: UserMessageEvent[],
): Promise<void> {
  if (isSwitchSending(chatId)) return;
  const failed = failedTurn.event;
  const [first, ...rest] = refused;
  setPendingSwitch(chatId, target.id, pick);
  setSwitchSending(chatId, true);
  const messageId = mintMessageId();
  const outgoingId = addOutgoing(chatId, wordsOf(first), messageId);
  // The failed turn offers its messages again until a copy lands, so it is told the switch is sending them.
  setResendState(failed.event_id, "sending");
  m.redraw();
  try {
    const { returned_block } = await switchChat(chatId, target.id, first.content, messageId, pick?.identity ?? null);
    prependToComposer(chatId, returned_block);
  } catch (error) {
    console.error(`Failed to switch chat ${chatId} to ${target.id}: ${describeRequestError(error)}`);
    dropOutgoing(chatId, outgoingId);
    tellCardSwitchFailed(chatId, target, pick, failedTurn, refused, error);
    return;
  } finally {
    setSwitchSending(chatId, false);
    m.redraw();
  }
  if (rest.length > 0) {
    await sendAgain(chatId, failed.event_id, rest, (error, unsent) =>
      tellUnsentAfterSwitch(chatId, target, failedTurn, error, unsent),
    );
  } else {
    setResendState(failed.event_id, "sent");
  }
}

/** Tell on the composer that a switch carrying ``failedTurn``'s refused messages failed, and record on the failed
 *  turn that its messages did not go. An unanswered switch may already have moved the chat with the message, so it
 *  offers no Try again; one refused because the chat cannot move there offers a new chat there instead. */
function tellCardSwitchFailed(
  chatId: string,
  target: ProviderAccount,
  pick: PendingPick | null,
  failedTurn: FailedTurn,
  refused: UserMessageEvent[],
  error: unknown,
): void {
  const isNotAnswered = composerFailureKindOf(error) === "not_answered";
  if (isNotAnswered) {
    setResendState(failedTurn.event.event_id, "unconfirmed", refused[0].event_id);
  } else {
    setResendState(failedTurn.event.event_id, "failed");
  }
  raiseFailureNotice(chatId, {
    describe: (failure, retry) => describeSwitchFailure(failure, target.label, false, retry),
    error,
    ...(isRefusedForNewChat(error)
      ? {
          action: {
            label: "Start a new chat",
            // The refused messages were never in the composer, so they go above the draft the new chat starts with.
            onclick: () =>
              void startNewChatWithDraft(chatId, target.id, pick?.identity ?? null, refused.map(wordsOf).join("\n\n")),
          },
        }
      : isNotAnswered
        ? {}
        : { retry: () => retrySwitchFromCard(chatId, target, pick, failedTurn) }),
  });
}

/** Tell on the composer that the messages after a carried-out switch's own did not all go: the failed turn shows its
 *  card, not how a send of its messages went. A send that may have reached the agent offers no Try again. */
function tellUnsentAfterSwitch(
  chatId: string,
  target: ProviderAccount,
  failedTurn: FailedTurn,
  error: unknown,
  unsent: UserMessageEvent[],
): void {
  const others = unsent.length > 1 ? "your other messages weren't" : "your other message wasn't";
  raiseFailureNotice(chatId, {
    describe: (failure, retry) =>
      plainFailureLines(failure, `This chat moved to ${target.label}, but ${others} sent again`, { retry }),
    error,
    ...(resendStateOf(failedTurn.event.event_id, unsent) === "unconfirmed"
      ? {}
      : { retry: () => sendUnsentAfterSwitchAgain(chatId, target, failedTurn, unsent) }),
  });
}

/** Send again those of ``unsent`` the failed turn still has to send: its notice can outlast them going another way,
 *  or the user moving on from the failure. */
function sendUnsentAfterSwitchAgain(
  chatId: string,
  target: ProviderAccount,
  failedTurn: FailedTurn,
  unsent: UserMessageEvent[],
): Promise<void> {
  const failed = failedTurn.event;
  const state = resendStateOf(failed.event_id, unsent);
  if (state !== null && state !== "failed") return Promise.resolve();
  const stillUnsent = refusedStillUnsent(getEventsForChat(chatId), failed, failedTurn.isFailure, unsent);
  if (stillUnsent.length === 0) return Promise.resolve();
  return sendAgain(chatId, failed.event_id, stillUnsent, (again, notSent) =>
    tellUnsentAfterSwitch(chatId, target, failedTurn, again, notSent),
  );
}

/** Make the chat a room (the multiplayer spec, section 7.6): a switch with nothing to hand over, since the room
 *  takes no prompt; the conversation so far stays as the chat's earlier segments. Nothing to pick, so no dialog. */
export async function switchToRoom(chatId: string): Promise<void> {
  setPendingAccount(chatId, null);
  try {
    await switchChat(chatId, "", "", mintMessageId(), null, "room");
  } catch (error) {
    raiseFailureNotice(chatId, {
      describe: (failed, retry) => plainFailureLines(failed, "This chat couldn't be made a room", { retry }),
      error,
    });
  }
  m.redraw();
}

/** Launch a chat awaiting its first send as a room, with nothing said yet (section 7.3): what the provider
 *  chooser's room row comes to when the awaiting chat's provider chip or its no-provider notice opened it. */
export async function launchAwaitingChatAsRoom(chatId: string): Promise<void> {
  try {
    await launchChat(chatId, "", "", "room");
  } catch (error) {
    raiseFailureNotice(chatId, {
      describe: (failed, retry) => plainFailureLines(failed, "The room couldn't be made", { retry }),
      error,
    });
  }
  m.redraw();
}

async function switchFreshChat(chatId: string, target: ProviderAccount): Promise<void> {
  setPendingAccount(chatId, null);
  try {
    await switchChat(chatId, target.id, "", mintMessageId());
  } catch (error) {
    raiseFailureNotice(chatId, {
      describe: (failure, retry) => describeSwitchFailure(failure, target.label, false, retry),
      error,
      ...(isRefusedForNewChat(error)
        ? { action: { label: "Start a new chat", onclick: () => void startNewChatWithDraft(chatId, target.id, null) } }
        : { retry: () => switchChat(chatId, target.id, "", mintMessageId()).then(() => undefined) }),
    });
  }
  m.redraw();
}

/** Open the dialog for switching ``chatId`` to ``target``; the picker loads the target's models, starting from the
 *  pick already armed for that account, if any. */
export function openSwitchDialog(chatId: string, target: ProviderAccount, failedTurn: FailedTurn | null = null): void {
  const chat = getChatById(chatId);
  const armedPick = getPendingAccountId(chatId) === target.id ? getPendingPick(chatId) : null;
  open = {
    chatId,
    target,
    kind: chat === undefined ? "handoff" : switchKind(chat, target),
    options: null,
    optionsError: null,
    modelId: armedPick?.identity.model_id ?? DEFAULT_MODEL_VALUE,
    effort: armedPick?.identity.effort ?? null,
    fast: armedPick?.identity.fast ?? false,
    isBusy: false,
    failedTurn,
  };
  loadModelOptions(chatId, target);
}

/** Read ``target``'s models into the open dialog, which is still the one for ``chatId`` and ``target``. */
function loadModelOptions(chatId: string, target: ProviderAccount): void {
  m.redraw();
  void fetchAccountModelOptions(target.id)
    .then((options) => {
      if (open !== null && open.chatId === chatId && open.target.id === target.id) open.options = options;
    })
    .catch((error: unknown) => {
      console.warn(`Failed to load the models of account ${target.id}`, error);
      // Said, not swallowed: an empty option list means "this harness offers no pick", which is a
      // claim about the harness rather than a report that the request failed.
      if (open !== null && open.chatId === chatId && open.target.id === target.id) {
        open.options = [];
        open.optionsError = describeRequestFailure(error, "read");
      }
    })
    .finally(() => {
      m.redraw();
    });
}

export function closeSwitchDialog(): void {
  open = null;
  m.redraw();
}

/** The model the chat runs on now, as a pick for a new agent of the same harness and lane; null when it is unknown. */
function currentModelIdentity(chat: ChatSnapshot | undefined): ModelIdentity | null {
  if (chat === undefined) return null;
  const choice = chat.active_agent.model_choice;
  if (choice === null || choice.matched === null) return null;
  return {
    model_id: choice.matched.id,
    effort: effortInEffect(choice.identity.effort, choice.matched),
    fast: choice.identity.fast,
  };
}

/** The chosen option, or null for the default. */
function chosenOption(dialog: OpenDialog): CatalogModelOption | null {
  return (dialog.options ?? []).find((option) => option.id === dialog.modelId) ?? null;
}

/** The pick the dialog's state amounts to: null for the default, else the identity, the option it
 *  names, and the label the page shows. */
function pickOf(dialog: OpenDialog): PendingPick | null {
  const option = chosenOption(dialog);
  if (option === null) return null;
  const identity: ModelIdentity = {
    model_id: option.id,
    effort: option.efforts.length > 0 ? dialog.effort : null,
    fast: option.supports_fast ? dialog.fast : false,
  };
  return { identity, label: modelPickLabel(option.label, identity.effort, identity.fast), option };
}

function renderPicker(dialog: OpenDialog): m.Children {
  // With no pick, a handoff's successor starts on its harness's default and a rebound agent keeps its model.
  const harness = harnessLabel(dialog.target.harness);
  const whenNothingIsPicked =
    dialog.kind === "rebind" ? `${harness} keeps its current model` : `${harness} starts on its default model`;
  if (dialog.options === null) {
    return m("p", { class: "switch-dialog-loading type-caption text-content-subtle" }, "Loading models…");
  }
  if (dialog.optionsError !== null) {
    const fallback =
      dialog.kind === "rebind"
        ? `${harness} will keep its current model`
        : `${harness} will start on its default model`;
    return m(FailureState, {
      connection: getShellConnection(),
      failure: {
        message:
          `${failureSentence(dialog.optionsError, "Couldn't load the list of models", { retry: "button" }).message} ` +
          `${fallback}, and you can change it once it's running.`,
        details: dialog.optionsError.details,
        isHelpOwed: false,
      },
      action: {
        label: "Try again",
        onclick: () => {
          dialog.options = null;
          dialog.optionsError = null;
          loadModelOptions(dialog.chatId, dialog.target);
        },
      },
      inline: true,
      extra: "switch-dialog-models-failed mb-4",
    });
  }
  if (dialog.options.length === 0) {
    return m(
      "p",
      { class: "switch-dialog-no-models type-caption text-content-subtle" },
      `${whenNothingIsPicked}; you can change it once it is running.`,
    );
  }
  const option = chosenOption(dialog);
  const shownEfforts = option === null ? [] : option.efforts.filter((effort) => effort.in_picker);
  return m("div", { class: "switch-dialog-picker mb-4 flex flex-wrap items-center gap-2" }, [
    m(Dropdown<string>, {
      "aria-label": "Model",
      placeholder: "Model",
      extra: "switch-dialog-model",
      value: dialog.modelId,
      options: [
        { value: DEFAULT_MODEL_VALUE, label: dialog.kind === "rebind" ? "Keep the current model" : "Default model" },
        ...dialog.options.map((candidate) => ({ value: candidate.id, label: candidate.label })),
      ],
      onSelect: (modelId) => {
        dialog.modelId = modelId;
        const chosen = chosenOption(dialog);
        dialog.effort = chosen === null ? null : startingEffort(chosen);
        dialog.fast = false;
      },
    }),
    shownEfforts.length > 1
      ? m(Dropdown<string>, {
          "aria-label": "Reasoning effort",
          placeholder: "Reasoning effort",
          extra: "switch-dialog-effort",
          value: dialog.effort,
          options: shownEfforts.map((effort) => ({ value: effort.level, label: capitalizeEffort(effort.level) })),
          onSelect: (level) => {
            dialog.effort = level;
          },
        })
      : null,
    option !== null && option.supports_fast
      ? m("label", { class: "switch-dialog-fast flex items-center gap-2 type-body" }, [
          m(Checkbox, {
            checked: dialog.fast,
            onchange: (event: Event) => {
              dialog.fast = (event.target as HTMLInputElement).checked;
            },
          }),
          "Fast mode",
        ])
      : null,
  ]);
}

/** Leave this chat as it is and open a new one on the target, on the picked model, with the draft --
 *  its attachments included -- moved over. With nothing picked, a rebind's new chat takes the model this
 *  chat runs on. A draft the composer refuses to give up leaves the dialog where it is, with the
 *  composer's own notice saying why. */
async function startNewChat(dialog: OpenDialog): Promise<void> {
  const pick =
    pickOf(dialog)?.identity ?? (dialog.kind === "rebind" ? currentModelIdentity(getChatById(dialog.chatId)) : null);
  dialog.isBusy = true;
  m.redraw();
  const isDraftTaken = await startNewChatWithDraft(dialog.chatId, dialog.target.id, pick);
  if (!isDraftTaken) {
    dialog.isBusy = false;
    m.redraw();
    return;
  }
  if (open === dialog) open = null;
  m.redraw();
}

/** Open a new chat on ``accountId`` beside ``chatId`` with ``chatId``'s draft moved over, below ``opening`` when
 *  given; a failure puts the draft (with the opening) back and is told on ``chatId``'s composer. False when the
 *  composer would not give up its draft (its own notice says why), so nothing was started. */
export async function startNewChatWithDraft(
  chatId: string,
  accountId: string,
  pick: ModelIdentity | null,
  opening: string = "",
): Promise<boolean> {
  const fromComposer = await takeComposerDraft(chatId);
  if (fromComposer === null) return false;
  const draft = opening === "" ? fromComposer : withOpening(fromComposer, opening);
  setPendingAccount(chatId, null);
  const startWith = async (taken: TakenComposerDraft): Promise<void> => {
    try {
      await startChatOnAccount(accountId, taken.finalText, pick);
    } catch (error) {
      restoreComposerDraft(chatId, taken);
      throw error;
    }
  };
  try {
    await startWith(draft);
  } catch (error) {
    toastNewChatFailure(error, async () => {
      const again = await takeComposerDraft(chatId);
      if (again !== null) await startWith(again);
    });
  }
  return true;
}

function withOpening(taken: TakenComposerDraft, opening: string): TakenComposerDraft {
  const above = (text: string): string => (text.trim() === "" ? opening : `${opening}\n\n${text}`);
  return { ...taken, text: above(taken.text), finalText: above(taken.finalText) };
}

/** A switch refusal whose way forward is a new chat on the target, not another try. */
export function isRefusedForNewChat(error: unknown): boolean {
  return describeRequestFailure(error).kind === "cannot_move_to_account";
}

export function SwitchDialog(): m.Component<{ chatId: string }> {
  const dialog = makeNoticeDialog();
  return {
    view(vnode) {
      const current = open;
      if (current === null || current.chatId !== vnode.attrs.chatId) return null;
      const chat: ChatSnapshot | undefined = getChatById(current.chatId);
      const from = harnessLabel(chat?.active_agent.harness ?? "");
      const target = current.target;
      const isRebind = current.kind === "rebind";
      const refused = refusedMessagesOf(current.chatId, current.failedTurn);
      const resent = refused !== null && refused.length > 1 ? "your messages" : "your message";
      const handoffBody = isAccountSignedOut(chat?.active_agent.account_id)
        ? `This conversation moves to ${target.label}, starting with your next message.`
        : refused !== null
          ? `${from} hands the conversation to ${target.label} and sends ${resent} again.`
          : chat?.status === "working"
            ? `${from} wraps up what it is doing and hands the conversation to ${target.label}, ` +
              "starting with your next message."
            : `${from} hands the conversation to ${target.label}, starting with your next message.`;
      return m(
        dialog,
        {
          title: `Switch to ${isRebind ? target.label : harnessLabel(target.harness)}?`,
          body: [
            isRebind
              ? `${from} restarts on ${target.label} and keeps this conversation, starting with your next message.`
              : handoffBody,
          ],
          dismissLabel: "Cancel",
          isDismissable: !current.isBusy,
          onDismiss: closeSwitchDialog,
          actions: [
            {
              label: current.isBusy ? "Starting…" : "Start a new chat",
              tooltip: `Leaves this chat as it is and opens a new one on ${target.label}, with your draft`,
              isSecondary: true,
              isDisabled: current.isBusy,
              run: () => void startNewChat(current),
            },
            {
              label: "Switch this chat",
              tooltip:
                refused !== null
                  ? `Moves this chat to ${target.label} now and sends ${resent} again`
                  : `Your next message moves this chat to ${target.label}`,
              isDisabled: current.isBusy,
              run: () => {
                void carryOutOrArmSwitch(current.chatId, target, pickOf(current), current.failedTurn);
                closeSwitchDialog();
              },
            },
          ],
        },
        renderPicker(current),
      );
    },
  };
}

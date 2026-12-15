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
 * A switch begun from a failed turn's card starts ``"now"``: what the rebind or the dialog would arm is
 * carried out at once with nothing to say, and the chat app tells the agent the chat lands on to carry on
 * with the work the failure stopped.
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
import { startChatOnAccount } from "../shell";
import { harnessLabel } from "./harness-labels";
import { capitalizeEffort, modelPickLabel } from "./model-pick-label";
import { prependToComposer, raiseFailureNotice, restoreComposerDraft, takeComposerDraft } from "./MessageInput";
import { toastNewChatFailure } from "../chatToasts";
import type { TakenComposerDraft } from "./MessageInput";
import { hasUserTurn } from "./turn-grouping";

/** When a switch the press does not carry out on its own starts: with the composer's next send, which carries
 *  it out, or at once. */
export type SwitchStart = "next-send" | "now";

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
  /** Whether "Switch this chat" arms the switch for the next send or carries it out. */
  start: SwitchStart;
}

let open: OpenDialog | null = null;

interface WaitingPress {
  target: ProviderAccount;
  start: SwitchStart;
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
 * context gets the dialog. A ``start`` of ``"now"`` carries out what either would arm instead, and has the
 * dialog's "Switch this chat" carry the handoff out rather than arm it.
 */
export function beginSwitchTo(chatId: string, target: ProviderAccount, start: SwitchStart = "next-send"): void {
  // A new chat's page asks for its transcript before the chat app knows the chat and asks again
  // once it does, so a press right after the chat comes up can land before that load: wait it out
  // rather than read the not-yet-loaded window.
  if (isTranscriptLoaded(chatId)) {
    pressWaitingOnLoadByChat.delete(chatId);
    decideSwitchTo(chatId, target, start);
    return;
  }
  // Only the latest press made during the wait is decided: the menu closes on a press and nothing
  // shows until the load lands, so a second press is the user's newer choice, not another switch.
  const isAlreadyWaiting = pressWaitingOnLoadByChat.has(chatId);
  pressWaitingOnLoadByChat.set(chatId, { target, start });
  if (isAlreadyWaiting) return;
  void whenTranscriptLoadSettles(chatId).then(() => {
    const latest = pressWaitingOnLoadByChat.get(chatId);
    pressWaitingOnLoadByChat.delete(chatId);
    if (latest !== undefined) decideSwitchTo(chatId, latest.target, latest.start);
  });
}

/** Take back what ``chatId`` was about to switch to: the armed switch, and a press still waiting
 *  out the transcript load. */
export function takeBackSwitch(chatId: string): void {
  pressWaitingOnLoadByChat.delete(chatId);
  setPendingAccount(chatId, null);
}

function decideSwitchTo(chatId: string, target: ProviderAccount, start: SwitchStart): void {
  const chat = getChatById(chatId);
  if (chat === undefined || !isSwitchTarget(chat, target)) return;
  // Only a loaded transcript can say there is no user turn: an unloaded (or failed) one reads as
  // empty, and switching a chat of hundreds of turns without asking is the worse mistake of the two.
  if (isTranscriptLoaded(chatId) && !hasUserTurn(getEventsForChat(chatId))) {
    void switchFreshChat(chatId, target);
    return;
  }
  if (switchKind(chat, target) === "rebind" || isAccountSignedOut(chat.active_agent.account_id)) {
    const pick = getPendingAccountId(chatId) === target.id ? getPendingPick(chatId) : null;
    if (start === "now") {
      void switchNow(chatId, target, pick);
      return;
    }
    setPendingSwitch(chatId, target.id, pick);
    m.redraw();
    return;
  }
  openSwitchDialog(chatId, target, start);
}

/** Switch ``chatId`` to the account with ``accountId``, when the page knows it: what the provider
 *  chooser's pick and a finished sign-in hand back. */
export function beginSwitchToAccountId(chatId: string, accountId: string, start: SwitchStart = "next-send"): void {
  const account = accountForAgent(accountId);
  if (account !== null) beginSwitchTo(chatId, account, start);
}

/**
 * Carry the switch to ``target`` out now, with nothing to say: the chat app tells the agent the chat lands on
 * where it runs and to carry on with the work it was doing. The choice is armed as the composer's send arms it,
 * so the page reads the switch as underway while each attempt is out and, should it fail, the next send still
 * carries it out. A failed attempt raises its own notice, so a Try again that fails is told afresh.
 */
async function switchNow(chatId: string, target: ProviderAccount, pick: PendingPick | null): Promise<void> {
  // A Try again can come after the chat already moved to ``target`` another way.
  const chat = getChatById(chatId);
  if (chat === undefined || !isSwitchTarget(chat, target) || isSwitchSending(chatId)) return;
  const identity = pick?.identity ?? null;
  setPendingSwitch(chatId, target.id, pick);
  setSwitchSending(chatId, true);
  m.redraw();
  try {
    prependToComposer(chatId, (await switchChat(chatId, target.id, "", mintMessageId(), identity)).returned_block);
  } catch (error) {
    console.error(`Failed to switch chat ${chatId} to ${target.id}: ${describeRequestError(error)}`);
    raiseFailureNotice(chatId, {
      describe: (failure, retry) => describeSwitchFailure(failure, target.label, false, retry),
      error,
      // An unanswered switch may already have moved the chat, so it offers no Try again; the choice stays armed.
      ...(isRefusedForNewChat(error)
        ? {
            action: {
              label: "Start a new chat",
              onclick: () => void startNewChatWithDraft(chatId, target.id, identity),
            },
          }
        : composerFailureKindOf(error) === "not_answered"
          ? {}
          : { retry: () => switchNow(chatId, target, pick) }),
    });
  } finally {
    setSwitchSending(chatId, false);
    m.redraw();
  }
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
export function openSwitchDialog(chatId: string, target: ProviderAccount, start: SwitchStart = "next-send"): void {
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
    start,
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

/** Open a new chat on ``accountId`` beside ``chatId`` with ``chatId``'s draft moved over; a failure puts the draft
 *  back and is told on ``chatId``'s composer. False when the composer would not give up its draft (its own notice
 *  says why), so nothing was started. */
export async function startNewChatWithDraft(
  chatId: string,
  accountId: string,
  pick: ModelIdentity | null,
): Promise<boolean> {
  const draft = await takeComposerDraft(chatId);
  if (draft === null) return false;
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
      const isNow = current.start === "now";
      const handoffBody = isAccountSignedOut(chat?.active_agent.account_id)
        ? `This conversation moves to ${target.label}, starting with your next message.`
        : isNow
          ? `${from} hands the conversation to ${target.label}, which picks up where it stopped.`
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
              tooltip: isNow
                ? `Moves this chat to ${target.label} now`
                : `Your next message moves this chat to ${target.label}`,
              isDisabled: current.isBusy,
              run: () => {
                if (isNow) {
                  void switchNow(current.chatId, target, pickOf(current));
                } else {
                  setPendingSwitch(current.chatId, target.id, pickOf(current));
                }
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

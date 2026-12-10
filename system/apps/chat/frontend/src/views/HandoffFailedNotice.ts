/**
 * The page of a chat whose switch failed (spec 5.10, 6): the reason the agent could not be started
 * or put on the model picked for it, over the composer, with a retry and a way to start a new chat
 * instead. A failed handoff retries on any signed-in account; a failed rebind retries on an account
 * of the same harness and lane, since its agent stays the chat's. A failed start leaves the chat
 * with no running agent meanwhile; either way the composer keeps working, since the chat app holds
 * what is typed for the retry.
 */

import m from "mithril";
import { bannerClass } from "@imbue/workspace-ui/src/components/notice";
import { Button } from "@imbue/workspace-ui/src/components/Button";
import { Dropdown } from "@imbue/workspace-ui/src/components/dropdown";
import { SeeDetails } from "@imbue/workspace-ui/src/components/SeeDetails";
import { FailureRemedies } from "@imbue/workspace-ui/src/components/FailureButtons";
import { getChatById } from "../models/Chats";
import type { ChatSnapshot, HandoffState } from "../models/Chats";
import { retryHandoff } from "../models/Handoffs";
import { getAccounts } from "../models/Providers";
import type { ProviderAccount } from "../models/Providers";
import { startChatOnAccount } from "../shell";
import { getShellConnection } from "../shellConnection";
import { raiseNewChatFailure } from "./MessageInput";
import { harnessLabel } from "./harness-labels";
import { plainFailureLines, plainFailureSentence, shownFailureOfLines } from "./failure-lines";
import type { FailureLines } from "./failure-lines";

/** The accounts a failed switch may be retried on: any for a handoff, the agent's own harness and lane for a rebind. */
export function retryableAccounts(chat: ChatSnapshot, handoff: HandoffState): ProviderAccount[] {
  const accounts = getAccounts();
  if (handoff.kind !== "rebind") return accounts;
  return accounts.filter(
    (account) => account.harness === chat.active_agent.harness && account.lane === handoff.target_lane,
  );
}

export function HandoffFailedNotice(): m.Component<{ chatId: string }> {
  // The account the retry runs on, once the user picks one; the failed target until then.
  let chosenAccountId: string | null = null;
  let isRetrying = false;
  let retryError: FailureLines | null = null;

  return {
    view(vnode) {
      const { chatId } = vnode.attrs;
      const chat = getChatById(chatId);
      const handoff = chat?.handoff ?? null;
      if (chat === undefined || handoff === null || handoff.phase !== "failed") {
        chosenAccountId = null;
        retryError = null;
        return null;
      }
      const accounts = retryableAccounts(chat, handoff);
      const failedTargetId = handoff.target_account_id;
      const selectedId = chosenAccountId ?? failedTargetId;
      // A handoff names the harness it moves to; a rebind's agent keeps its harness.
      const harness = harnessLabel(handoff.kind === "rebind" ? chat.active_agent.harness : handoff.target_harness);
      const title =
        handoff.failed_step === "model"
          ? `Could not set the model on ${harness}`
          : handoff.kind === "rebind"
            ? `Could not restart ${harness}`
            : `Could not start ${harness}`;

      async function retry(): Promise<void> {
        if (isRetrying) return;
        isRetrying = true;
        retryError = null;
        m.redraw();
        try {
          // Read at the press, not at the render: the picker may have changed since.
          await retryHandoff(chatId, chosenAccountId ?? failedTargetId);
        } catch (error) {
          retryError = plainFailureLines(error, "Couldn't try the move again", {
            notAnswered: "The workspace didn't answer. The move may not have been tried again.",
          });
        } finally {
          isRetrying = false;
          m.redraw();
        }
      }

      return m(
        "div",
        {
          class: `${bannerClass("handoff-failed-notice", "danger", { block: true })} mx-auto mb-3 w-full max-w-(--width-message-column)`,
          role: "alert",
        },
        m("div", { class: "flex flex-col gap-2 py-1" }, [
          m("p", { class: "handoff-failed-title type-label" }, title),
          m(
            "p",
            { class: "handoff-failed-reason type-caption" },
            handoff.failed_step === "model"
              ? `${harness} is running, but the model you picked couldn't be set on it.`
              : `Imbue Studio couldn't start this chat on ${harness}. Try again, or start a new chat.`,
          ),
          m("div", { class: "type-caption" }, m(SeeDetails, { details: handoff.error })),
          m("div", { class: "flex flex-wrap items-center gap-2" }, [
            m(Dropdown<string>, {
              "aria-label": "Account to try",
              placeholder: "Account to try",
              extra: "handoff-retry-account",
              value: selectedId,
              options: accounts.map((account) => ({ value: account.id, label: account.label })),
              onSelect: (accountId) => {
                chosenAccountId = accountId;
              },
            }),
            m(
              Button,
              {
                variant: "primary",
                sm: true,
                extra: "handoff-retry-button",
                readonly: isRetrying,
                onclick: () => void retry(),
              },
              isRetrying ? "Starting…" : "Try again",
            ),
            m(
              Button,
              {
                sm: true,
                extra: "handoff-new-chat-button",
                readonly: isRetrying,
                onclick: () => {
                  const startNewChat = (): Promise<void> => startChatOnAccount(chosenAccountId ?? failedTargetId);
                  startNewChat().catch((error: unknown) => raiseNewChatFailure(chatId, error, startNewChat));
                },
              },
              "Start a new chat instead",
            ),
          ]),
          retryError !== null
            ? m("div", { class: "flex flex-col gap-1" }, [
                m(
                  "p",
                  { class: "handoff-retry-error type-body text-content-danger" },
                  plainFailureSentence(retryError),
                ),
                m("div", { class: "type-caption" }, m(SeeDetails, { details: retryError.details })),
                retryError.isHelpOwed
                  ? m(
                      "div",
                      { class: "flex flex-wrap items-center gap-2" },
                      m(FailureRemedies, {
                        connection: getShellConnection(),
                        failure: shownFailureOfLines(retryError),
                        sm: true,
                      }),
                    )
                  : null,
              ])
            : null,
        ]),
      );
    },
  };
}

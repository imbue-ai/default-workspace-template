/**
 * The dialog a permission card's review button opens first, while the account's
 * own cloud connections are on offer (`cloud-connections-offer.ts`): "Use your
 * Claude connectors?", with the two ways to go on as a pair of options and one
 * Continue button. The recommended option is chosen to begin with.
 *
 *   - "Re-connect through Studio" (recommended) turns the offer down for the
 *     whole workspace and goes on to the request's own review modal, which is
 *     where the button would have gone without the offer.
 *   - "Use existing Claude connectors" takes the offer: the workspace's switch
 *     is turned on and the chat's agent restarted, which the dialog waits out.
 *
 * Either answer ends the offer, so the workspace is asked once. Closing the
 * dialog without answering (Escape, a press on the backdrop) answers nothing,
 * and the review button asks again.
 *
 * One dialog per page, like the switch dialog: the card opens it, and the chat
 * panel mounts it.
 */

import m from "mithril";
import { badgeClass } from "@imbue/workspace-ui/src/components/Badge";
import { Button } from "@imbue/workspace-ui/src/components/Button";
import { MODAL_MESSAGE_CLASS, Modal } from "@imbue/workspace-ui/src/components/Modal";
import type { CloudConnectionsOffer } from "./cloud-connections-offer";
import { declineCloudConnections, enableCloudConnections } from "./cloud-connections-offer";

/** The two answers: connect the service through Imbue Studio, or use the account's connectors. */
export type ConnectorChoice = "studio" | "cloud";

interface OpenDialog {
  chatId: string;
  requestId: string;
  offer: CloudConnectionsOffer;
  /** Opens the request's own review modal. */
  onReview: () => void;
  choice: ConnectorChoice;
  isBusy: boolean;
  error: string | null;
}

/** The option marked as recommended, which the dialog opens with chosen. */
const RECOMMENDED_CHOICE: ConnectorChoice = "studio";

let open: OpenDialog | null = null;

/** How many connectors the dialog names before it counts the rest. */
const MAX_NAMED_CONNECTORS = 4;

/** Open the dialog for the request `requestId` of `chatId`, on which `offer` was made. */
export function openCloudConnectionsDialog(
  chatId: string,
  requestId: string,
  offer: CloudConnectionsOffer,
  onReview: () => void,
): void {
  open = { chatId, requestId, offer, onReview, choice: RECOMMENDED_CHOICE, isBusy: false, error: null };
  m.redraw();
}

export function closeCloudConnectionsDialog(): void {
  open = null;
  m.redraw();
}

/** Whether the dialog is up for `chatId`. */
export function isCloudConnectionsDialogOpen(chatId: string): boolean {
  return open !== null && open.chatId === chatId;
}

/** Close the dialog so the next test starts from a quiet page. */
export function resetCloudConnectionsDialogForTesting(): void {
  open = null;
}

/** What the user calls the account: "Claude", "ChatGPT", or the provider's name when the backend names no account. */
function accountNameOf(offer: CloudConnectionsOffer): string {
  return offer.account_name ?? offer.provider_name ?? "provider";
}

/** "Gmail, Google Drive, Slack, and Notion": the first few connectors by name, and a count of the rest. */
export function connectorList(names: readonly string[]): string {
  const named = names.slice(0, MAX_NAMED_CONNECTORS);
  const remaining = names.length - named.length;
  const parts = remaining > 0 ? [...named, `${remaining} more`] : named;
  if (parts.length <= 2) return parts.join(" and ");
  return `${parts.slice(0, -1).join(", ")}, and ${parts[parts.length - 1]}`;
}

/** The sentence under the title: which services the account already connects to. */
export function connectorSummary(offer: CloudConnectionsOffer): string {
  const names =
    offer.connector_names.length > 0
      ? offer.connector_names
      : offer.connector_name !== null
        ? [offer.connector_name]
        : [];
  const account = accountNameOf(offer);
  if (names.length === 0) return `Your ${account} account already has connectors. Do you want to use them?`;
  const question = names.length === 1 ? "Do you want to use it?" : "Do you want to use them?";
  return `Your ${account} account already connects to ${connectorList(names)}. ${question}`;
}

/** One of the two options: a bordered card that is the label of its radio button. */
function renderOption(
  dialog: OpenDialog,
  choice: ConnectorChoice,
  title: string,
  description: m.Children,
  isRecommended: boolean,
): m.Vnode {
  const isChosen = dialog.choice === choice;
  return m(
    "label",
    {
      // The marker classes are interpolated (they are invisible to the Tailwind scanner); the
      // border colour comes from one of two whole literals.
      class:
        `cloud-connections-option cloud-connections-option--${choice} ` +
        "relative flex min-w-[220px] flex-1 basis-0 cursor-pointer items-start gap-2.5 rounded-lg border " +
        "bg-surface px-3.5 py-3 transition-[border-color] duration-(--dur-base) " +
        (isChosen ? "border-accent" : "border-default"),
    },
    [
      isRecommended
        ? m(
            "span",
            { class: badgeClass("success", { extra: "cloud-connections-recommended absolute -top-2.5 right-3" }) },
            "Recommended",
          )
        : null,
      m("input", {
        type: "radio",
        name: "cloud-connections-choice",
        class: "cloud-connections-radio mt-0.5 shrink-0",
        value: choice,
        checked: isChosen,
        disabled: dialog.isBusy,
        onchange: () => {
          dialog.choice = choice;
          dialog.error = null;
        },
      }),
      m("div", { class: "min-w-0" }, [
        m("div", { class: "cloud-connections-option-title type-label text-primary" }, title),
        m(
          "div",
          {
            class:
              "cloud-connections-option-description mt-1 text-(length:--font-size-helper) leading-[1.45] " +
              "text-secondary",
          },
          description,
        ),
      ]),
    ],
  );
}

/** Carry out the chosen answer. */
async function continueWith(dialog: OpenDialog): Promise<void> {
  if (dialog.isBusy) return;
  if (dialog.choice === "studio") {
    // The review does not wait for the choice to be recorded: the page stops offering at once.
    void declineCloudConnections(dialog.chatId);
    if (open === dialog) open = null;
    dialog.onReview();
    m.redraw();
    return;
  }
  dialog.isBusy = true;
  dialog.error = null;
  m.redraw();
  const outcome = await enableCloudConnections(dialog.chatId, dialog.requestId);
  dialog.isBusy = false;
  if (outcome.ok) {
    if (open === dialog) open = null;
  } else {
    dialog.error = outcome.detail;
  }
  m.redraw();
}

export function CloudConnectionsDialog(): m.Component<{ chatId: string }> {
  return {
    view(vnode) {
      const current = open;
      if (current === null || current.chatId !== vnode.attrs.chatId) return null;
      const account = accountNameOf(current.offer);
      const dismiss = (): void => {
        // Not while the chat is restarting: the request is already on its way.
        if (!current.isBusy) closeCloudConnectionsDialog();
      };
      return m(
        Modal,
        {
          onDismiss: dismiss,
          onEscape: dismiss,
          width: 620,
          title: `Use your ${account} connectors?`,
          card: { role: "dialog", "aria-modal": "true", "aria-label": `Use your ${account} connectors?` },
        },
        [
          m("p", { class: `cloud-connections-summary ${MODAL_MESSAGE_CLASS}` }, connectorSummary(current.offer)),
          m("div", { class: "cloud-connections-options mt-5 mb-5 flex flex-wrap gap-3", role: "radiogroup" }, [
            renderOption(
              current,
              "studio",
              "Re-connect through Studio",
              [
                "Studio provides ",
                m("em", "fine-grained control"),
                " over what agents and apps can see or do. You will have to re-authorize these services.",
              ],
              true,
            ),
            renderOption(
              current,
              "cloud",
              `Use existing ${account} connectors`,
              [
                `Quick to start, but less secure. Agents will have all of the access you gave ${account}. `,
                m("em", "Studio can't limit or review it."),
              ],
              false,
            ),
          ]),
          m("div", { class: "cloud-connections-footer flex items-center justify-between gap-3" }, [
            // Why the connectors could not be turned on takes the note's place while there is one to say.
            current.error !== null
              ? m(
                  "div",
                  { class: "cloud-connections-error min-w-0 text-(length:--font-size-helper) text-warning" },
                  current.error,
                )
              : m(
                  "div",
                  { class: "cloud-connections-note min-w-0 text-(length:--font-size-helper) text-secondary" },
                  "You can change this later in Settings.",
                ),
            m(
              Button,
              {
                variant: "primary",
                extra: "cloud-connections-continue shrink-0",
                disabled: current.isBusy,
                onclick: () => void continueWith(current),
              },
              current.isBusy ? "Restarting the chat…" : "Continue",
            ),
          ]),
        ],
      );
    },
  };
}

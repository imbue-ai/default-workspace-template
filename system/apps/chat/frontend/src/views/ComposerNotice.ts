/**
 * The notice over a chat's composer: what went wrong with something done in this chat (a send, a stop, a switch, a
 * model change), or why the composer held a message back, in that chat rather than over the whole page, since the
 * person may be looking at another chat by the time it lands. One sentence, its "See details", the case's own ways
 * forward and, for a failure that owes help, its remedies, the first of them primary and the rest secondary (the
 * caller orders them, the most likely to help first); a dismiss control on the right. A danger banner for a
 * failure, a neutral one for a message the composer held back on purpose. The composer keeps one per chat and
 * draws it; this file only draws.
 */

import m from "mithril";
import { failureButtonVariant } from "@imbue/workspace-ui/src/app_contract";
import type { AgentFixRequest, ShellConnection, ShownFailure } from "@imbue/workspace-ui/src/app_contract";
import { Button } from "@imbue/workspace-ui/src/components/Button";
import { FailureRemedies } from "@imbue/workspace-ui/src/components/FailureButtons";
import { SeeDetails } from "@imbue/workspace-ui/src/components/SeeDetails";
import { hoverTooltipAttrs } from "@imbue/workspace-ui/src/components/hoverTooltip";
import { icon } from "@imbue/workspace-ui/src/components/icons";
import { bannerClass } from "@imbue/workspace-ui/src/components/notice";

export interface ComposerNoticeButton {
  readonly label: string;
  readonly onclick: () => void;
  readonly tooltip?: string;
  /** A marker class, for tests and styles. */
  readonly extra?: string;
}

export interface ComposerNoticeRemedies {
  readonly failure: ShownFailure;
  /** What the agent is asked: the failure as it was told, before any line the composer added. */
  readonly request: AgentFixRequest;
  /** Offer no agent: the ask would go through what failed. */
  readonly isAgentWithheld: boolean;
  /** What carries the ask, where that is not the page's shell (a chat that is already running). */
  readonly asker?: ComposerNoticeAttrs["connection"];
}

export interface ComposerNoticeAttrs {
  readonly tone: "danger" | "neutral";
  readonly message: string;
  readonly details: string | null;
  readonly buttons: readonly ComposerNoticeButton[];
  /** The remedies of a failure that owes help, after the buttons; null for one that owes none. */
  readonly remedies: ComposerNoticeRemedies | null;
  readonly connection: Pick<ShellConnection, "hasShell" | "askAgent" | "canReportBug" | "reportBug"> | null;
  /** One of the notice's buttons is under way: none of them, nor the dismiss control, can be pressed until it
   *  settles, since what it started reports its own outcome here. */
  readonly isBusy: boolean;
  readonly onDismiss: () => void;
}

export const ComposerNotice: m.Component<ComposerNoticeAttrs> = {
  view(vnode) {
    const { tone, message, details, buttons, remedies, connection, isBusy, onDismiss } = vnode.attrs;
    return m(
      "div",
      {
        class: `${bannerClass("composer-notice", tone, { block: true })} composer-notice--${tone} mb-2 flex flex-col gap-1.5`,
        role: tone === "danger" ? "alert" : "status",
      },
      [
        m("div", { class: "flex items-start gap-2" }, [
          m("p", { class: "composer-notice-message min-w-0 flex-1 wrap-break-word" }, message),
          m(
            Button,
            {
              variant: "ghost",
              icon: true,
              xs: true,
              extra: "composer-notice-dismiss mt-px",
              "aria-label": "Dismiss",
              disabled: isBusy,
              onclick: onDismiss,
            },
            m.trust(icon("close", { size: 16 })),
          ),
        ]),
        m(SeeDetails, { details }),
        m("div", { class: "composer-notice-actions flex flex-wrap items-center gap-2 empty:hidden" }, [
          ...buttons.map((button, index) =>
            m(
              Button,
              {
                variant: failureButtonVariant(index === 0, false),
                sm: true,
                readonly: isBusy,
                extra: button.extra,
                ...hoverTooltipAttrs(button.tooltip ?? null),
                onclick: () => {
                  if (!isBusy) button.onclick();
                },
              },
              button.label,
            ),
          ),
          remedies === null
            ? null
            : m(FailureRemedies, {
                connection: remedies.asker ?? connection,
                failure: remedies.failure,
                request: remedies.request,
                isAgentWithheld: remedies.isAgentWithheld,
                sm: true,
                variant: failureButtonVariant(buttons.length === 0, false),
              }),
        ]),
      ],
    );
  },
};

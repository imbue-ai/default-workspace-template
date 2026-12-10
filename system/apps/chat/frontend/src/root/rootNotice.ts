/**
 * The chat root's notice: a failure of something done from the chat list, told in a dialog over the list rather
 * than a browser alert. A fixed line saying what did not happen, the chat app's reason under it, and a button to
 * try again where trying again can help. Notices raised while one is up wait their turn behind it, and none shows
 * while held.
 */

import m from "mithril";
import { makeNoticeDialog } from "@imbue/workspace-ui/src/components/NoticeDialog";
import { HttpError } from "@imbue/workspace-ui/src/models/http";
import { failureSentence } from "@imbue/workspace-ui/src/models/failure";
import { describeRequestFailure } from "@imbue/workspace-ui/src/models/request-error";
import type { FailureLines } from "../views/failure-lines";

export interface RootNoticeRetry {
  readonly label: string;
  readonly run: () => void;
}

export interface RootNotice {
  readonly title: string;
  readonly body: readonly (string | null)[];
  readonly retry: RootNoticeRetry | null;
}

interface QueuedNotice {
  readonly id: number;
  readonly notice: RootNotice;
}

let queue: readonly QueuedNotice[] = [];
let nextId = 1;
let isHeld = false;

export function raiseRootNotice(notice: RootNotice): void {
  queue = [...queue, { id: nextId, notice }];
  nextId += 1;
  m.redraw();
}

/** Keep notices off screen while ``held``; they show, in order, once released. */
export function holdRootNotices(held: boolean): void {
  isHeld = held;
}

/** Whether a notice is up, so what lies under it leaves Escape to it. */
export function isRootNoticeUp(): boolean {
  return !isHeld && queue.length > 0;
}

function closeRootNotice(): void {
  queue = queue.slice(1);
}

/** A notice's body for a list action that failed: ``refused``, a fixed line saying what did not happen, with the chat
 *  app's reason under it; or ``unanswered`` when no answer came, so whether it happened is not known. */
export function failureBody(
  error: unknown,
  lines: { readonly refused: string; readonly unanswered: string },
): readonly string[] {
  return error instanceof HttpError ? [lines.refused, error.message] : [lines.unanswered];
}

/** Mounted once by the chat root, over everything else. */
export function RootNoticeView(): m.Component {
  const dialog = makeNoticeDialog();
  return {
    view() {
      const queued = queue[0];
      if (isHeld || queued === undefined) return null;
      const { notice } = queued;
      const retry = notice.retry;
      // In a keyed list, so the next notice in the queue mounts afresh and takes the focus.
      return [
        m(dialog, {
          key: queued.id,
          title: notice.title,
          body: notice.body,
          dismissLabel: "OK",
          onDismiss: closeRootNotice,
          actions:
            retry === null
              ? []
              : [
                  {
                    label: retry.label,
                    run: () => {
                      closeRootNotice();
                      retry.run();
                    },
                  },
                ],
        }),
      ];
    },
  };
}

/** A Stop chat or Restart chat from the list, refused or unanswered. */
export function describeRunVerbFailure(error: unknown, title: string, isRestart: boolean): FailureLines {
  const failure = describeRequestFailure(error);
  const named = `"${title}"`;
  if (failure.cause === "not_answered") {
    return {
      body: [`The workspace didn't answer. ${named} may not have ${isRestart ? "restarted" : "stopped"}.`],
      details: failure.details,
      isHelpOwed: false,
    };
  }
  if (failure.kind === "chat_gone") {
    const gone = failureSentence(failure);
    return { body: [gone.message], details: gone.details, isHelpOwed: gone.isHelpOwed };
  }
  const lead = isRestart
    ? `Couldn't restart ${named}. It's still stopped`
    : `Couldn't stop ${named}. It's still running`;
  if (failure.cause === "user_facing") {
    return {
      body: [`${lead}.`, failure.userFacingMessage],
      details: failure.details,
      isHelpOwed: !failure.isRoutine,
    };
  }
  const told = failureSentence(failure, lead);
  return { body: [told.message], details: told.details, isHelpOwed: told.isHelpOwed };
}

/** A Delete chat from the list, refused or unanswered. */
export function describeDeleteFailure(error: unknown, title: string): FailureLines {
  const failure = describeRequestFailure(error);
  const named = `"${title}"`;
  if (failure.cause === "not_answered") {
    return {
      body: [`The workspace didn't answer. ${named} may not have been deleted.`],
      details: failure.details,
      isHelpOwed: false,
    };
  }
  const told = failureSentence(failure, `Couldn't delete ${named}. It's still here`);
  return { body: [told.message], details: told.details, isHelpOwed: told.isHelpOwed };
}

/** A message sent from outside a chat (the launcher, a desktop draft) that the chat would not take, or that got no
 *  answer; ``isDrafted`` when it was put back in the chat's composer. */
export function describeIntakeApplyFailure(error: unknown, isDrafted: boolean): FailureLines {
  const failure = describeRequestFailure(error);
  if (failure.cause === "not_answered") {
    return {
      body: ["The workspace didn't answer. Your message may not have reached this chat."],
      details: failure.details,
      isHelpOwed: false,
    };
  }
  return {
    body: [
      isDrafted
        ? "Your message couldn't be sent to this chat. It's in the box below."
        : "Your message couldn't be sent to a chat.",
      failure.cause === "user_facing" ? failure.userFacingMessage : null,
    ],
    details: failure.details,
    isHelpOwed: failureSentence(failure).isHelpOwed,
  };
}

/**
 * What the chat list says when something done to a chat from it fails (stop, restart, rename, delete, make main), and
 * what the root says about a message sent from outside a chat that did not reach it. Each sentence names the chat,
 * since it is told in a toast that can land after the person has moved on.
 */

import { failureSentence } from "@imbue/workspace-ui/src/models/failure";
import { HttpError } from "@imbue/workspace-ui/src/models/http";
import { describeRequestFailure } from "@imbue/workspace-ui/src/models/request-error";
import type { FailureLines } from "../views/failure-lines";

/** Whether a list verb got no answer: its request failed before any (the list's verbs reject with an ``HttpError``
 *  for every answer), or a gateway gave up on it. */
export function isListVerbUnanswered(error: unknown): boolean {
  return !(error instanceof HttpError) || describeRequestFailure(error).cause === "not_answered";
}

/** What the list's run verbs do: Stop chat, Restart chat on a stopped chat (a start), and Restart chat on a running one. */
export type RunVerb = "stop" | "start" | "restart";

// How a refusal leaves the chat, and what may not have happened when nothing answered, per verb.
const RUN_VERB_WORDS: Record<RunVerb, { readonly lead: string; readonly unanswered: string }> = {
  stop: { lead: "Couldn't stop {chat}. It's still running", unanswered: "{chat} may not have stopped." },
  start: { lead: "Couldn't restart {chat}. It's still stopped", unanswered: "{chat} may not have restarted." },
  restart: { lead: "Couldn't restart {chat}", unanswered: "{chat} may not have restarted." },
};

/** A Stop chat or Restart chat from the list, refused or unanswered. */
export function describeRunVerbFailure(error: unknown, title: string, verb: RunVerb): FailureLines {
  const failure = describeRequestFailure(error);
  const words = RUN_VERB_WORDS[verb];
  const named = `"${title}"`;
  if (isListVerbUnanswered(error)) {
    return {
      body: [`The workspace didn't answer. ${words.unanswered.replace("{chat}", named)}`],
      details: failure.details,
      isHelpOwed: false,
    };
  }
  if (failure.kind === "chat_gone") {
    const gone = failureSentence(failure);
    return { body: [gone.message], details: gone.details, isHelpOwed: gone.isHelpOwed };
  }
  const lead = words.lead.replace("{chat}", named);
  if (failure.cause === "user_facing") {
    return {
      body: [`${lead}.`, failure.userFacingMessage],
      details: failure.details,
      isHelpOwed: !failure.isRoutine,
    };
  }
  const told = failureSentence(failure, lead, { retry: "button" });
  return { body: [told.message], details: told.details, isHelpOwed: told.isHelpOwed };
}

// The chat app's kind for a delete that ended the chat's agents but could not remove its folder.
const PARTLY_DELETED_KIND = "partly_deleted";

/** A Delete chat from the list, refused or unanswered. */
export function describeDeleteFailure(error: unknown, title: string): FailureLines {
  const failure = describeRequestFailure(error);
  const named = `"${title}"`;
  if (isListVerbUnanswered(error)) {
    return {
      body: [`The workspace didn't answer. ${named} may not have been deleted.`],
      details: failure.details,
      isHelpOwed: false,
    };
  }
  if (failure.cause === "user_facing" && failure.kind === PARTLY_DELETED_KIND) {
    // The chat app's sentence for this says "This chat", which a toast landing after the person moved on cannot.
    return {
      body: [
        `${named} was only partly deleted: its agent is gone, but its conversation couldn't be removed. If it comes ` +
          "back later, delete it again.",
      ],
      details: failure.details,
      isHelpOwed: !failure.isRoutine,
    };
  }
  const told = failureSentence(failure, `Couldn't delete ${named}. It's still here`, { retry: "button" });
  return { body: [told.message], details: told.details, isHelpOwed: told.isHelpOwed };
}

/** Where a message from outside a chat that the chat would not take went: back into the box of the chat whose
 *  page tells it (``here``), into a chat's box that a toast tells (``chat``), or nowhere. */
export type IntakeDraft =
  { readonly kind: "here" } | { readonly kind: "chat"; readonly title: string } | { readonly kind: "none" };

/** A message sent from outside a chat (the launcher, a desktop draft) that the chat would not take, or that got no
 *  answer. */
export function describeIntakeApplyFailure(error: unknown, draft: IntakeDraft): FailureLines {
  const failure = describeRequestFailure(error);
  if (failure.cause === "not_answered") {
    return {
      body: ["The workspace didn't answer. Your message may not have reached its chat."],
      details: failure.details,
      isHelpOwed: false,
    };
  }
  const lead =
    draft.kind === "here"
      ? "Your message couldn't be sent to this chat. It's in the box below."
      : draft.kind === "chat"
        ? `Your message couldn't be sent to "${draft.title}". It's in that chat's box.`
        : "Your message couldn't be sent to a chat.";
  return {
    body: [lead, failure.cause === "user_facing" ? failure.userFacingMessage : null],
    details: failure.details,
    isHelpOwed: failureSentence(failure).isHelpOwed,
  };
}

/** A rename from the list to ``typed``, refused or unanswered. A name another chat has is not this: it is told at the
 *  name field. */
export function describeRenameFailure(error: unknown, title: string, typed: string): FailureLines {
  const failure = describeRequestFailure(error);
  const named = `"${title}"`;
  if (isListVerbUnanswered(error)) {
    return {
      body: [`The workspace didn't answer. ${named} may not have been renamed to "${typed}".`],
      details: failure.details,
      isHelpOwed: false,
    };
  }
  const told = failureSentence(failure, `Couldn't rename ${named} to "${typed}"`, { retry: "button" });
  return { body: [told.message], details: told.details, isHelpOwed: told.isHelpOwed };
}

/** A Make main chat from the list, refused or unanswered. */
export function describeMakeMainFailure(error: unknown, title: string): FailureLines {
  const failure = describeRequestFailure(error);
  const named = `"${title}"`;
  if (isListVerbUnanswered(error)) {
    return {
      body: [`The workspace didn't answer. ${named} may not have become the main chat.`],
      details: failure.details,
      isHelpOwed: false,
    };
  }
  const told = failureSentence(failure, `Couldn't make ${named} the main chat`, { retry: "button" });
  return { body: [told.message], details: told.details, isHelpOwed: told.isHelpOwed };
}

/**
 * What the chat root tells the shell of the workspace's first conversation (``shell:first-conversation-step``).
 *
 * A new workspace's first chat opens on a short conversation that follows a tree (the backend's
 * ``first_run_tree.py``), and the shell holds back what it would show by itself on the agent's first work until that
 * is over, so the two never run on top of each other. Every chat list the chat app pushes says whether the
 * conversation is still following its tree, and whether it ended asking to see what Studio can do, which the shell
 * answers with its show-around tour; the root, which is always loaded in the shell's chat window, passes both on:
 * once it has a chat list, each time either changes, and again when a shell greets it, since a shell forgets what a
 * page said when the page's frame loads.
 */

/** What the root tells the shell of the first conversation. */
export interface FirstConversationStep {
  readonly isPending: boolean;
  readonly isTourAsked: boolean;
}

export interface FirstConversationReport {
  /** What the last chat list said; null while none has arrived, which is told to nobody. */
  note(step: FirstConversationStep | null): void;
  /** A shell greeted the root, having heard nothing from this page: the next answer is told even when unchanged. */
  forgetTold(): void;
}

/** A report that calls ``tell`` with each answer the shell has not been told. */
export function makeFirstConversationReport(tell: (step: FirstConversationStep) => void): FirstConversationReport {
  let told: FirstConversationStep | null = null;
  return {
    note: (step) => {
      if (step === null) return;
      if (told !== null && told.isPending === step.isPending && told.isTourAsked === step.isTourAsked) return;
      told = step;
      tell(step);
    },
    forgetTold: () => {
      told = null;
    },
  };
}

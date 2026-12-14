/**
 * What this page reports of the onboarding surfaces for the shell's client-activity log (desktop-interface
 * contracts.md sections 5.1 and 6): how the show-around tour ran, and what a page the shell frames said of a click
 * on the onboarding checklist, an entry of it shown done, or a use of Getting Started (``shell:onboarding-activity``). A report names members
 * of fixed sets and short identifiers only; the shell's server refuses anything else, so what a page sends is read
 * for its shape here and judged there.
 */

/** What began a run of the tour: the agent going to work, the launcher's "Show me around", a page's
 *  ``shell:start-tour`` (the onboarding checklist's tour entry), or a paused tour coming back. */
export type TourTrigger = "auto" | "launcher" | "checklist" | "resume";

export type TourOutcome = "completed" | "exited";

export type TourActivity =
  | { readonly kind: "tour_started"; readonly trigger: TourTrigger; readonly cardId: string }
  | {
      readonly kind: "tour_card_shown";
      readonly cardId: string;
      readonly cardIndex: number;
      readonly cardCount: number;
    }
  | { readonly kind: "tour_paused"; readonly cardId: string; readonly resumeCardId: string }
  | {
      readonly kind: "tour_ended";
      readonly outcome: TourOutcome;
      readonly cardId: string;
      readonly cardIndex: number;
      readonly cardCount: number;
    };

/** What a page the shell frames said (``shell:onboarding-activity``), with the app of the window it is in. The
 *  strings are the page's, unread here: the shell's server holds the sets they must belong to. */
export type PageActivity =
  | {
      readonly kind: "checklist_item_clicked";
      readonly app: string;
      readonly itemId: string;
      readonly isDone: boolean;
    }
  | { readonly kind: "checklist_item_done"; readonly app: string; readonly itemId: string }
  | {
      readonly kind: "getting_started_action";
      readonly app: string;
      readonly actionKind: string;
      readonly actionKey: string;
    };

export type OnboardingActivity = TourActivity | PageActivity;

/** The report the ``shell:onboarding-activity`` payload of a page of ``app`` carries, or null when it is not one
 *  this build knows (the page may be newer than this shell). */
export function pageActivityOf(payload: Readonly<Record<string, unknown>>, app: string): PageActivity | null {
  if (payload.kind === "checklist_item_clicked") {
    const { itemId, isDone } = payload;
    if (typeof itemId !== "string" || typeof isDone !== "boolean") return null;
    return { kind: "checklist_item_clicked", app, itemId, isDone };
  }
  if (payload.kind === "checklist_item_done") {
    const { itemId } = payload;
    if (typeof itemId !== "string") return null;
    return { kind: "checklist_item_done", app, itemId };
  }
  if (payload.kind === "getting_started_action") {
    const { actionKind, actionKey } = payload;
    if (typeof actionKind !== "string" || typeof actionKey !== "string") return null;
    return { kind: "getting_started_action", app, actionKind, actionKey };
  }
  return null;
}

/** The body of ``POST /api/onboarding-activity`` for one report of ``clientId``. */
export function onboardingActivityBody(clientId: string, activity: OnboardingActivity): Record<string, unknown> {
  const base = { kind: activity.kind, client_id: clientId };
  switch (activity.kind) {
    case "tour_started":
      return { ...base, trigger: activity.trigger, card_id: activity.cardId };
    case "tour_card_shown":
      return { ...base, card_id: activity.cardId, card_index: activity.cardIndex, card_count: activity.cardCount };
    case "tour_paused":
      return { ...base, card_id: activity.cardId, resume_card_id: activity.resumeCardId };
    case "tour_ended":
      return {
        ...base,
        outcome: activity.outcome,
        card_id: activity.cardId,
        card_index: activity.cardIndex,
        card_count: activity.cardCount,
      };
    case "checklist_item_clicked":
      return { ...base, app: activity.app, item_id: activity.itemId, is_done: activity.isDone };
    case "checklist_item_done":
      return { ...base, app: activity.app, item_id: activity.itemId };
    case "getting_started_action":
      return { ...base, app: activity.app, action_kind: activity.actionKind, action_key: activity.actionKey };
  }
}

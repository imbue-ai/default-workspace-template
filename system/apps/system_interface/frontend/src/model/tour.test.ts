import { describe, expect, it, vi } from "vitest";
import {
  CHECKLIST_WAIT_AFTER_WORKING_MS,
  FIRST_CONVERSATION_WORD_WAIT_MS,
  IDLE_TOUR,
  TourController,
  cardShown,
  checklistWaitFromSearch,
  chromeAnchorShown,
  dismissBadge,
  dismissCoach,
  dismissPause,
  exitTour,
  interruptTour,
  isLastCardShown,
  nextCard,
  parseTourRecord,
  previousCard,
  showCoach,
  startTour,
  UNSEEN_TOUR,
} from "./tour";
import type { TourRecord } from "./tour";
import type { TourActivity } from "./onboardingActivity";
import type { TourAction, TourCard } from "./tourCards";
import { TOUR_CARDS, isPageTarget } from "./tourCards";
import { makeAgentWorkingSignal } from "./agentWorking";
import { FAKE_TOUR_CARDS as CARDS, FakeTourApi } from "../testing/fakeTour";

describe("the tour's state machine", () => {
  it("walks the cards forward and back, ends on Done with no badge, and leaves a badge on an early exit", () => {
    let state = startTour();
    expect(cardShown(state, CARDS)?.id).toBe("a");
    expect(previousCard(state)).toBe(state);
    state = nextCard(state, CARDS);
    expect(cardShown(state, CARDS)?.id).toBe("b");
    expect(chromeAnchorShown(state, CARDS)).toBe("share");
    state = previousCard(state);
    expect(cardShown(state, CARDS)?.id).toBe("a");
    expect(chromeAnchorShown(state, CARDS)).toBeNull();
    state = nextCard(nextCard(state, CARDS), CARDS);
    expect(cardShown(state, CARDS)?.id).toBe("c");
    expect(nextCard(state, CARDS)).toEqual(IDLE_TOUR);
    expect(exitTour(state)).toEqual({ phase: "exit-badge" });
    expect(cardShown(exitTour(state), CARDS)).toBeNull();
    expect(dismissBadge(exitTour(state))).toEqual(IDLE_TOUR);
    expect(exitTour(IDLE_TOUR)).toEqual(IDLE_TOUR);
    expect(nextCard(IDLE_TOUR, CARDS)).toEqual(IDLE_TOUR);
  });

  it("pauses on the Next after an interruption, holding the card that would have come next, and not after the last card", () => {
    const interrupted = interruptTour(startTour(1));
    expect(cardShown(interrupted, CARDS)?.id).toBe("b");
    expect(previousCard(interrupted)).toEqual({ phase: "card", index: 0, isInterrupted: true });
    expect(nextCard(interrupted, CARDS)).toEqual({ phase: "paused", resumeIndex: 2 });
    expect(cardShown(nextCard(interrupted, CARDS), CARDS)).toBeNull();
    expect(dismissPause(nextCard(interrupted, CARDS))).toEqual(IDLE_TOUR);
    expect(nextCard(interruptTour(startTour(2)), CARDS)).toEqual(IDLE_TOUR);
    expect(interruptTour(IDLE_TOUR)).toEqual(IDLE_TOUR);
    expect(dismissPause(IDLE_TOUR)).toEqual(IDLE_TOUR);
  });

  it("ships ten cards, each with words, ending on a Done card at the launcher", () => {
    expect(TOUR_CARDS.map((card) => card.id)).toEqual([
      "agent",
      "workspace",
      "providers",
      "connect",
      "security",
      "share",
      "devices",
      "feedback",
      "durable",
      "done",
    ]);
    for (const card of TOUR_CARDS) expect(card.text.length).toBeGreaterThan(0);
    const last = TOUR_CARDS[TOUR_CARDS.length - 1];
    expect(last.target).toBe("launcher");
    expect(last.buttonLabel).toBe("Done");
    expect(last.text.split("\n\n")).toEqual([
      "That’s the tour.",
      "You can take it again anytime from the launcher.",
      "Click on any of the entries in the onboarding checklist to learn more!",
    ]);
    // The cards about controls in the agent's chat point at those controls: the model picker under the composer, and
    // the composer's "+".
    expect(
      TOUR_CARDS.filter((card) => card.target !== null && isPageTarget(card.target)).map((card) => [
        card.id,
        card.target,
      ]),
    ).toEqual([
      ["providers", "model-picker"],
      ["connect", "composer-plus"],
    ]);
    expect(TOUR_CARDS.filter((card) => card.image !== null).map((card) => card.id)).toEqual(["connect", "devices"]);
    for (const card of TOUR_CARDS) {
      if (card.image !== null) expect(card.image.aspect, card.id).toBeGreaterThan(0);
    }
    expect(TOUR_CARDS.find((card) => card.id === "connect")?.bullets).toHaveLength(2);
  });

  it("reads the record's fields tolerantly, and the checklist's wait from the query string", () => {
    expect(parseTourRecord({ is_seen: true, resume_card_id: "connect" })).toEqual({
      isSeen: true,
      resumeCardId: "connect",
      isFinished: false,
      isChecklistOffered: false,
    });
    expect(
      parseTourRecord({ is_seen: true, resume_card_id: null, is_finished: true, is_checklist_offered: true }),
    ).toEqual({
      isSeen: true,
      resumeCardId: null,
      isFinished: true,
      isChecklistOffered: true,
    });
    expect(
      parseTourRecord({ is_seen: "yes", resume_card_id: 3, is_finished: "yes", is_checklist_offered: "yes" }),
    ).toEqual(UNSEEN_TOUR);
    expect(parseTourRecord({ resume_card_id: "" })).toEqual(UNSEEN_TOUR);
    expect(parseTourRecord({})).toEqual(UNSEEN_TOUR);
    expect(checklistWaitFromSearch("")).toBe(CHECKLIST_WAIT_AFTER_WORKING_MS);
    expect(checklistWaitFromSearch("?checklist_wait_ms=0")).toBe(0);
    expect(checklistWaitFromSearch("?checklist_wait_ms=4000")).toBe(4000);
    expect(checklistWaitFromSearch("?checklist_wait_ms=soon")).toBe(CHECKLIST_WAIT_AFTER_WORKING_MS);
    expect(checklistWaitFromSearch("?checklist_wait_ms=-1")).toBe(CHECKLIST_WAIT_AFTER_WORKING_MS);
    expect(checklistWaitFromSearch("?tour_start_ms=0")).toBe(CHECKLIST_WAIT_AFTER_WORKING_MS);
  });
});

/** A tour's record as the controller writes it: seen, with the card it resumes at, whether it is finished, and
 *  whether the checklist has been put on screen. */
function seenRecord(resumeCardId: string | null, isFinished: boolean, isChecklistOffered = false): TourRecord {
  return { isSeen: true, resumeCardId, isFinished, isChecklistOffered };
}

/** The record of a fresh workspace whose checklist the agent's work put on screen by itself. */
const CHECKLIST_OFFERED: TourRecord = { ...UNSEEN_TOUR, isChecklistOffered: true };

/** Let every record write the controller started settle, and what it does once one has. */
function settle(): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, 0));
}

/** How many of the controller's asks of the shell were for the checklist. */
function checklistAsks(actions: readonly TourAction[]): number {
  return actions.filter((action) => action === "show-onboarding-checklist").length;
}

/** Tell the controller the workspace's first conversation is over and asked to see what Studio can do. */
function endFirstConversationAskingForTheTour(tour: TourController): void {
  tour.noteFirstConversationPending(false, true, true);
}

/** A controller over ``api`` that a page has told the workspace's first conversation is over, as a chat page does
 *  soon after a shell loads; ``isFirstConversationUnheard`` leaves it having heard from no page. */
function controller(
  api: FakeTourApi,
  options: {
    isAllowed?: boolean;
    checklistWaitMs?: number;
    isViewerOwner?: () => boolean;
    isFirstConversationUnheard?: boolean;
    cards?: readonly TourCard[];
  } = {},
) {
  const highlights: (string | null)[] = [];
  const actions: TourAction[] = [];
  const scheduled: { callback: () => void; delayMs: number }[] = [];
  let redraws = 0;
  const tour = new TourController({
    api,
    highlightChrome: (anchor) => highlights.push(anchor),
    isAutoStartAllowed: () => options.isAllowed ?? true,
    isViewerOwner: options.isViewerOwner ?? (() => true),
    performAction: (action) => actions.push(action),
    redraw: () => {
      redraws += 1;
    },
    schedule: (callback, delayMs) => scheduled.push({ callback, delayMs }),
    cards: options.cards ?? CARDS,
    checklistWaitMs: options.checklistWaitMs,
  });
  if (options.isFirstConversationUnheard !== true) tour.noteFirstConversationPending(false, true, false);
  return { tour, highlights, actions, scheduled, redraws: () => redraws };
}

/** The delays of the starts the controller scheduled and not yet run. */
function delays(scheduled: readonly { delayMs: number }[]): number[] {
  return scheduled.map((entry) => entry.delayMs);
}

/** Run every start the controller scheduled and not yet run. */
function fire(scheduled: { callback: () => void }[]): void {
  const pending = scheduled.splice(0);
  for (const entry of pending) entry.callback();
}

describe("TourController", () => {
  it("puts the checklist up on a fresh workspace once the agent has worked for the configured stretch, not the tour", async () => {
    const api = new FakeTourApi();
    const { tour, scheduled, actions } = controller(api, { checklistWaitMs: 4000 });
    await tour.load();
    expect(scheduled).toEqual([]);
    tour.noteAgentWorking(true);
    expect(delays(scheduled)).toEqual([4000]);
    fire(scheduled);
    await settle();

    expect(actions).toEqual(["show-onboarding-checklist"]);
    expect(tour.getState()).toEqual(IDLE_TOUR);
    expect(api.writes).toEqual([CHECKLIST_OFFERED]);
  });

  it("puts the checklist up once per workspace", async () => {
    const api = new FakeTourApi();
    const { tour, scheduled, actions } = controller(api);
    await tour.load();
    tour.noteAgentWorking(true);
    fire(scheduled);
    tour.noteAgentWorking(false);
    tour.noteAgentWorking(true);
    expect(scheduled).toEqual([]);
    await settle();

    // A later visit reads the record that says so.
    const { tour: laterVisit, scheduled: laterScheduled } = controller(api);
    await laterVisit.load();
    laterVisit.noteAgentWorking(true);
    expect(laterScheduled).toEqual([]);
    await settle();
    expect(checklistAsks(actions)).toBe(1);
  });

  it("drops a checklist the agent finished before its stretch was up, and puts it up when it works again", async () => {
    const api = new FakeTourApi();
    const { tour, scheduled, actions } = controller(api);
    await tour.load();
    tour.noteAgentWorking(true);
    tour.noteAgentWorking(false);
    const firstStretch = scheduled.splice(0);
    tour.noteAgentWorking(true);
    expect(delays(scheduled)).toEqual([CHECKLIST_WAIT_AFTER_WORKING_MS]);

    // The first stretch's wait runs out while the agent is at work again.
    fire(firstStretch);
    await settle();
    expect(actions).toEqual([]);

    fire(scheduled);
    await settle();
    expect(actions).toEqual(["show-onboarding-checklist"]);
  });

  it("starts the checklist's wait as the record arrives when the agent was already working", async () => {
    const api = new FakeTourApi();
    const { tour, scheduled, actions } = controller(api);
    tour.noteAgentWorking(true);
    expect(scheduled).toEqual([]);
    await tour.load();
    expect(delays(scheduled)).toEqual([CHECKLIST_WAIT_AFTER_WORKING_MS]);
    fire(scheduled);
    await settle();
    expect(actions).toEqual(["show-onboarding-checklist"]);
  });

  it("begins the tour in the checklist's place when the first conversation asked to see what Studio can do", async () => {
    const api = new FakeTourApi();
    const { tour, scheduled, actions } = controller(api);
    await tour.load();
    endFirstConversationAskingForTheTour(tour);
    tour.noteAgentWorking(true);
    fire(scheduled);

    expect(tour.shownCard()?.id).toBe("a");
    await settle();
    expect(actions).toEqual([]);
    expect(api.writes).toEqual([seenRecord(null, false)]);

    // Its end puts the checklist up, its tour item done.
    tour.next();
    tour.next();
    await settle();
    expect(checklistAsks(actions)).toBe(1);
    expect(api.writes).toEqual([seenRecord(null, false), seenRecord(null, true, true)]);
  });

  it("puts the checklist up, not the tour, when the tour a first conversation asked for has already run", async () => {
    const api = new FakeTourApi({ isSeen: true, isFinished: true });
    const { tour, scheduled, actions } = controller(api);
    await tour.load();
    endFirstConversationAskingForTheTour(tour);
    tour.noteAgentWorking(true);
    fire(scheduled);
    await settle();

    expect(tour.getState()).toEqual(IDLE_TOUR);
    expect(actions).toEqual(["show-onboarding-checklist"]);
  });

  it("puts nothing up by itself once the checklist has been, when the read fails, or when the moment is wrong", async () => {
    const offered = new FakeTourApi({ isSeen: true, isFinished: true, isChecklistOffered: true });
    const { tour: offeredTour, scheduled: offeredScheduled } = controller(offered);
    await offeredTour.load();
    endFirstConversationAskingForTheTour(offeredTour);
    offeredTour.noteAgentWorking(true);
    expect(offeredScheduled).toEqual([]);

    const failing = new FakeTourApi();
    failing.isFetchFailing = true;
    const { tour: failingTour, scheduled: failingScheduled } = controller(failing);
    await failingTour.load();
    failingTour.noteAgentWorking(true);
    expect(failingScheduled).toEqual([]);

    const phone = new FakeTourApi();
    const { tour: phoneTour, scheduled: phoneScheduled, actions } = controller(phone, { isAllowed: false });
    await phoneTour.load();
    phoneTour.noteAgentWorking(true);
    fire(phoneScheduled);
    await settle();
    expect(phoneTour.getState()).toEqual(IDLE_TOUR);
    expect(actions).toEqual([]);
    expect(phone.writes).toEqual([]);
  });

  it("is interrupted by the agent's reply: Next then pauses, remembering the next card, which the next work resumes", async () => {
    const api = new FakeTourApi();
    const { tour, scheduled, highlights } = controller(api);
    await tour.load();
    endFirstConversationAskingForTheTour(tour);
    tour.noteAgentWorking(true);
    fire(scheduled);
    tour.next();
    expect(tour.shownCard()?.id).toBe("b");
    tour.noteAgentWorking(false);
    // The card stays up; the interruption shows on the next Next.
    expect(tour.shownCard()?.id).toBe("b");
    tour.next();
    expect(tour.getState()).toEqual({ phase: "paused", resumeIndex: 2 });
    expect(highlights).toEqual(["share", null]);
    await settle();
    expect(api.writes).toEqual([seenRecord(null, false), seenRecord("c", false)]);
    tour.dismissPause();
    expect(tour.getState()).toEqual(IDLE_TOUR);
    tour.noteAgentWorking(true);
    fire(scheduled);
    expect(tour.shownCard()?.id).toBe("c");
    await Promise.resolve();
    // The resumed tour reached its last card, which finished it.
    expect(api.writes[2]).toEqual(seenRecord(null, true, true));
  });

  it("resumes at once when the pause is acknowledged while the agent is already working again", async () => {
    const api = new FakeTourApi();
    const { tour, scheduled } = controller(api);
    await tour.load();
    endFirstConversationAskingForTheTour(tour);
    tour.noteAgentWorking(true);
    fire(scheduled);
    tour.noteAgentWorking(false);
    tour.next();
    tour.noteAgentWorking(true);
    expect(tour.getState()).toEqual({ phase: "paused", resumeIndex: 1 });
    tour.dismissPause();
    fire(scheduled);
    expect(tour.shownCard()?.id).toBe("b");
  });

  it("resumes from the record's card on a later visit, and a pause after the last card ends the tour", async () => {
    const api = new FakeTourApi({ isSeen: true, resumeCardId: "c" });
    const { tour, scheduled } = controller(api);
    await tour.load();
    tour.noteAgentWorking(true);
    fire(scheduled);
    expect(tour.shownCard()?.id).toBe("c");
    tour.noteAgentWorking(false);
    tour.next();
    expect(tour.getState()).toEqual(IDLE_TOUR);
    await Promise.resolve();
    expect(api.writes).toEqual([seenRecord(null, true, true)]);
  });

  it("keeps what the launcher's start recorded when the read answers with an older record after it", async () => {
    const api = new FakeTourApi();
    api.isFetchDeferred = true;
    const { tour, scheduled } = controller(api);
    const loading = tour.load();
    tour.start();
    tour.next();
    tour.next();
    tour.next();
    expect(tour.getState()).toEqual(IDLE_TOUR);
    api.resolveFetch();
    await loading;
    // The read's unseen record is stale: the tour has run and put the checklist up, so the agent's work starts
    // nothing.
    tour.noteAgentWorking(true);
    await settle();
    expect(scheduled).toEqual([]);
    expect(api.writes).toEqual([seenRecord(null, false), seenRecord(null, true, true)]);
  });

  it("resumes at the record's card wherever the list now has it, after cards before it were dropped", async () => {
    const api = new FakeTourApi({ isSeen: true, resumeCardId: "c" });
    const { tour, scheduled } = controller(api, { cards: [CARDS[0], CARDS[2]] });
    await tour.load();
    tour.noteAgentWorking(true);
    fire(scheduled);
    expect(tour.getState()).toEqual(startTour(1));
    expect(tour.shownCard()?.id).toBe("c");
  });

  it("resumes nothing from a record whose card this build does not have, while the launcher still starts the tour", async () => {
    const api = new FakeTourApi({ isSeen: true, resumeCardId: "gone" });
    const { tour, scheduled } = controller(api);
    await tour.load();
    tour.noteAgentWorking(true);
    expect(scheduled).toEqual([]);
    expect(tour.getState()).toEqual(IDLE_TOUR);
    tour.start();
    expect(tour.shownCard()?.id).toBe("a");
  });

  it("runs again from the launcher whatever the record says, leaving the desktop's windows as they are", async () => {
    const api = new FakeTourApi({ isSeen: true, resumeCardId: "b" });
    const { tour, highlights, actions, redraws } = controller(api);
    await tour.load();
    tour.start();
    expect(tour.shownCard()?.id).toBe("a");
    expect(highlights).toEqual([]);
    tour.next();
    expect(actions).toEqual([]);
    expect(highlights).toEqual(["share"]);
    tour.next();
    expect(highlights).toEqual(["share", null]);
    tour.back();
    expect(highlights).toEqual(["share", null, "share"]);
    tour.exit();
    expect(tour.getState()).toEqual({ phase: "exit-badge" });
    expect(highlights).toEqual(["share", null, "share", null]);
    tour.dismissBadge();
    expect(tour.getState()).toEqual(IDLE_TOUR);
    expect(redraws()).toBe(6);
    await settle();
    // The launcher's start clears the card that waited to resume, and reaching the last card finishes it.
    expect(api.writes).toEqual([seenRecord(null, false), seenRecord(null, true, true)]);
  });

  it("has the avatar's window put on screen as each card about it shows, and not while one stays up", async () => {
    const aboutTheWindow: readonly TourCard[] = [
      CARDS[0],
      { ...CARDS[0], id: "models", target: "model-picker" },
      { ...CARDS[0], id: "connect", target: "composer-plus" },
      CARDS[2],
    ];
    const { tour, actions } = controller(new FakeTourApi({ isSeen: true }), { cards: aboutTheWindow });
    await tour.load();
    tour.start();
    expect(actions).toEqual([]);
    tour.next();
    expect(actions).toEqual(["show-avatar-window"]);
    tour.next();
    expect(actions).toEqual(["show-avatar-window", "show-avatar-window"]);
    // The agent's reply marks the card on screen interrupted: the same card stays up, and asks for nothing.
    tour.noteAgentWorking(true);
    tour.noteAgentWorking(false);
    expect(tour.getState()).toEqual({ phase: "card", index: 2, isInterrupted: true });
    expect(actions).toHaveLength(2);
    tour.back();
    expect(tour.shownCard()?.id).toBe("models");
    expect(actions).toHaveLength(3);
    // Exit asks for the checklist once its write has settled, and for no window of the avatar's.
    tour.exit();
    await settle();
    expect(actions).toEqual([
      "show-avatar-window",
      "show-avatar-window",
      "show-avatar-window",
      "show-onboarding-checklist",
    ]);
  });
});

describe("the checklist's wait, which the tour's own begin and resume do not wait out", () => {
  it("puts the checklist up only after the default wait of work", async () => {
    const api = new FakeTourApi();
    const { tour, scheduled, actions } = controller(api);
    await tour.load();
    tour.noteAgentWorking(true);
    expect(delays(scheduled)).toEqual([15000]);
    fire(scheduled);
    await settle();
    expect(actions).toEqual(["show-onboarding-checklist"]);
  });

  it("begins the tour a first conversation asked for with no wait, however long the checklist's is", async () => {
    const { tour, scheduled } = controller(new FakeTourApi(), { checklistWaitMs: 60000 });
    await tour.load();
    endFirstConversationAskingForTheTour(tour);
    tour.noteAgentWorking(true);
    expect(delays(scheduled)).toEqual([0]);
    fire(scheduled);
    expect(tour.shownCard()?.id).toBe("a");
  });

  it("resumes a paused tour with no wait, on a later visit and when the pause is acknowledged mid-work", async () => {
    const later = controller(new FakeTourApi({ isSeen: true, resumeCardId: "c" }), { checklistWaitMs: 60000 });
    await later.tour.load();
    later.tour.noteAgentWorking(true);
    expect(delays(later.scheduled)).toEqual([0]);
    fire(later.scheduled);
    expect(later.tour.shownCard()?.id).toBe("c");

    const { tour, scheduled } = controller(new FakeTourApi(), { checklistWaitMs: 60000 });
    await tour.load();
    tour.start();
    tour.noteAgentWorking(true);
    tour.noteAgentWorking(false);
    tour.next();
    tour.noteAgentWorking(true);
    tour.dismissPause();
    expect(delays(scheduled)).toEqual([0]);
    fire(scheduled);
    expect(tour.shownCard()?.id).toBe("b");
  });

  it("begins at once a tour a page asks for while the checklist's wait is under way, and drops that wait", async () => {
    const api = new FakeTourApi();
    const { tour, scheduled, actions } = controller(api);
    await tour.load();
    tour.noteAgentWorking(true);
    expect(delays(scheduled)).toEqual([CHECKLIST_WAIT_AFTER_WORKING_MS]);

    endFirstConversationAskingForTheTour(tour);
    expect(delays(scheduled)).toEqual([CHECKLIST_WAIT_AFTER_WORKING_MS, 0]);
    const checklistWait = scheduled.splice(0, 1);
    fire(checklistWait);
    await settle();
    expect(tour.getState()).toEqual(IDLE_TOUR);
    expect(api.writes).toEqual([]);

    fire(scheduled);
    await settle();
    expect(tour.shownCard()?.id).toBe("a");
    expect(actions).toEqual([]);
    expect(api.writes).toEqual([seenRecord(null, false)]);
  });

  it("puts the checklist up only after its own full wait when it becomes due in place of a tour waiting to begin", async () => {
    for (const unask of [
      // The page that asked for the tour went away, or loaded again.
      (tour: TourController) => tour.noteFirstConversationPending(false, false, false),
      // A page says the tour was not asked for.
      (tour: TourController) => tour.noteFirstConversationPending(false, true, false),
    ]) {
      const { tour, scheduled, actions } = controller(new FakeTourApi());
      await tour.load();
      endFirstConversationAskingForTheTour(tour);
      tour.noteAgentWorking(true);
      expect(delays(scheduled)).toEqual([0]);

      unask(tour);
      const tourStart = scheduled.splice(0, 1);
      fire(tourStart);
      await settle();
      expect(tour.getState()).toEqual(IDLE_TOUR);
      expect(actions).toEqual([]);
      expect(delays(scheduled)).toEqual([CHECKLIST_WAIT_AFTER_WORKING_MS]);

      fire(scheduled);
      await settle();
      expect(actions).toEqual(["show-onboarding-checklist"]);
    }
  });

  it("does not start the checklist's wait over when a page says again what it said, or loads again", async () => {
    const { tour, scheduled, actions } = controller(new FakeTourApi());
    await tour.load();
    tour.noteAgentWorking(true);
    tour.noteFirstConversationPending(false, true, false);
    tour.noteFirstConversationPending(false, false, false);
    tour.noteFirstConversationPending(false, true, false);
    expect(delays(scheduled)).toEqual([CHECKLIST_WAIT_AFTER_WORKING_MS]);
    fire(scheduled);
    await settle();
    expect(actions).toEqual(["show-onboarding-checklist"]);
  });
});

describe("the checklist and the tour while the workspace's first conversation is following its script", () => {
  it("puts nothing up while a page says so, whether the avatar or a page says an agent works", async () => {
    for (const noteWork of ["noteAvatar", "notePages"] as const) {
      const api = new FakeTourApi();
      const { tour, scheduled, actions } = controller(api);
      const agentWorking = makeAgentWorkingSignal((isWorking) => tour.noteAgentWorking(isWorking));
      await tour.load();
      tour.noteFirstConversationPending(true, true, false);

      agentWorking[noteWork](true);
      fire(scheduled);
      agentWorking[noteWork](false);
      agentWorking[noteWork](true);
      fire(scheduled);

      await settle();
      expect(tour.getState()).toEqual(IDLE_TOUR);
      expect(actions).toEqual([]);
      expect(api.writes).toEqual([]);
    }
  });

  it("starts the checklist's wait when a page says the conversation is over while an agent is at work", async () => {
    const api = new FakeTourApi();
    const { tour, scheduled, actions } = controller(api);
    await tour.load();
    tour.noteFirstConversationPending(true, true, false);
    tour.noteAgentWorking(true);
    fire(scheduled);
    expect(tour.getState()).toEqual(IDLE_TOUR);

    tour.noteFirstConversationPending(false, true, false);
    expect(delays(scheduled)).toEqual([CHECKLIST_WAIT_AFTER_WORKING_MS]);
    fire(scheduled);
    await settle();

    expect(tour.getState()).toEqual(IDLE_TOUR);
    expect(actions).toEqual(["show-onboarding-checklist"]);
    expect(api.writes).toEqual([CHECKLIST_OFFERED]);
  });

  it("begins the tour at once instead when the conversation that ends asked to see what Studio can do", async () => {
    const api = new FakeTourApi();
    const { tour, scheduled, actions } = controller(api);
    await tour.load();
    tour.noteFirstConversationPending(true, true, false);
    tour.noteAgentWorking(true);
    fire(scheduled);

    endFirstConversationAskingForTheTour(tour);
    fire(scheduled);
    await settle();

    expect(tour.shownCard()?.id).toBe("a");
    expect(actions).toEqual([]);
    expect(api.writes).toEqual([seenRecord(null, false)]);
  });

  it("puts the checklist up the next time an agent works when the conversation ends while none is", async () => {
    const { tour, scheduled, actions } = controller(new FakeTourApi());
    await tour.load();
    tour.noteFirstConversationPending(true, true, false);
    tour.noteAgentWorking(true);
    fire(scheduled);
    tour.noteAgentWorking(false);

    tour.noteFirstConversationPending(false, true, false);
    expect(scheduled).toEqual([]);

    tour.noteAgentWorking(true);
    fire(scheduled);
    await settle();
    expect(actions).toEqual(["show-onboarding-checklist"]);
  });

  it("holds back a checklist that was waiting out its stretch of work when a page says so, and waits anew as it ends", async () => {
    const { tour, scheduled, actions } = controller(new FakeTourApi());
    await tour.load();
    tour.noteAgentWorking(true);
    tour.noteFirstConversationPending(true, true, false);
    const heldWait = scheduled.splice(0);
    fire(heldWait.slice());
    await settle();
    expect(actions).toEqual([]);

    tour.noteFirstConversationPending(false, true, false);
    expect(delays(scheduled)).toEqual([CHECKLIST_WAIT_AFTER_WORKING_MS]);
    fire(heldWait);
    await settle();
    expect(actions).toEqual([]);

    fire(scheduled);
    await settle();
    expect(actions).toEqual(["show-onboarding-checklist"]);
  });

  it("puts nothing up when the page that held it loads again while the agent works", async () => {
    for (const isWorkFirst of [false, true]) {
      const api = new FakeTourApi();
      const { tour, scheduled, actions } = controller(api);
      await tour.load();
      // With the work first, the checklist's wait is under way before the page holds it.
      if (isWorkFirst) tour.noteAgentWorking(true);
      tour.noteFirstConversationPending(true, true, false);
      tour.noteAgentWorking(true);

      tour.noteFirstConversationPending(false, false, false);
      fire(scheduled);
      await settle();

      expect(actions).toEqual([]);
      expect(api.writes).toEqual([]);
    }
  });

  it("holds a tour that waits to resume the same way, and resumes it as the conversation ends", async () => {
    const api = new FakeTourApi({ isSeen: true, resumeCardId: "c" });
    const { tour, scheduled } = controller(api);
    await tour.load();
    tour.noteFirstConversationPending(true, true, false);
    tour.noteAgentWorking(true);
    fire(scheduled);
    await settle();
    expect(tour.getState()).toEqual(IDLE_TOUR);
    expect(api.writes).toEqual([]);

    tour.noteFirstConversationPending(false, true, false);
    fire(scheduled);
    expect(tour.shownCard()?.id).toBe("c");
  });

  it("holds a pause that is acknowledged while an agent works until the conversation ends", async () => {
    const { tour, scheduled } = controller(new FakeTourApi());
    await tour.load();
    tour.start();
    tour.noteAgentWorking(true);
    tour.noteAgentWorking(false);
    tour.next();
    expect(tour.getState()).toEqual({ phase: "paused", resumeIndex: 1 });
    tour.noteFirstConversationPending(true, true, false);
    tour.noteAgentWorking(true);

    tour.dismissPause();
    fire(scheduled);
    expect(tour.getState()).toEqual(IDLE_TOUR);

    tour.noteFirstConversationPending(false, true, false);
    fire(scheduled);
    expect(tour.shownCard()?.id).toBe("b");
  });

  it("starts from the launcher all the same, and leaves that tour on screen as the conversation ends", async () => {
    const api = new FakeTourApi();
    const { tour, scheduled } = controller(api);
    await tour.load();
    tour.noteFirstConversationPending(true, true, false);
    tour.noteAgentWorking(true);
    fire(scheduled);

    tour.start();
    expect(tour.shownCard()?.id).toBe("a");
    tour.next();
    tour.noteFirstConversationPending(false, true, false);
    fire(scheduled);

    expect(tour.shownCard()?.id).toBe("b");
    await Promise.resolve();
    expect(api.writes).toEqual([seenRecord(null, false)]);
  });

  it("puts nothing up when the word is dropped with its page while an agent works, and stops holding", async () => {
    const { tour, scheduled, actions } = controller(new FakeTourApi());
    await tour.load();
    tour.noteFirstConversationPending(true, true, false);
    tour.noteAgentWorking(true);
    fire(scheduled);

    // The page loaded again in the middle of a reply: it says the same once it is up, and nothing starts between.
    tour.noteFirstConversationPending(false, false, false);
    expect(scheduled).toEqual([]);
    tour.noteFirstConversationPending(true, true, false);
    tour.noteAgentWorking(false);
    tour.noteAgentWorking(true);
    fire(scheduled);
    await settle();
    expect(actions).toEqual([]);

    // A page that never comes back holds nothing: the next work puts the checklist up.
    tour.noteFirstConversationPending(false, false, false);
    tour.noteAgentWorking(false);
    tour.noteAgentWorking(true);
    fire(scheduled);
    await settle();
    expect(actions).toEqual(["show-onboarding-checklist"]);
  });

  it("neither finishes a tour that was never offered nor keeps a cut-off one from being settled", async () => {
    const unseen = new FakeTourApi();
    const { tour: fresh } = controller(unseen);
    fresh.noteFirstConversationPending(true, true, false);
    await fresh.load();
    fresh.noteViewerChanged();
    fresh.noteFirstConversationPending(false, true, false);
    await settle();
    expect(unseen.writes).toEqual([]);

    const cutOff = new FakeTourApi({ isSeen: true });
    const { tour: reloaded } = controller(cutOff);
    reloaded.noteFirstConversationPending(true, true, false);
    await reloaded.load();
    expect(cutOff.writes).toEqual([seenRecord(null, true)]);
  });
});

describe("the checklist and the tour before any page has spoken of the workspace's first conversation", () => {
  it("puts nothing up for an agent already at work as the shell loads, however the news of it arrives", async () => {
    for (const record of [{}, { isSeen: true, resumeCardId: "c" }]) {
      const api = new FakeTourApi(record);
      const { tour, scheduled, actions } = controller(api, { isFirstConversationUnheard: true });
      tour.noteAgentWorking(true);
      await tour.load();
      tour.noteAgentWorking(false);
      tour.noteAgentWorking(true);
      // A word dropped with its page is no page's word.
      tour.noteFirstConversationPending(false, false, false);

      expect(delays(scheduled)).toEqual([FIRST_CONVERSATION_WORD_WAIT_MS]);
      await settle();
      expect(tour.getState()).toEqual(IDLE_TOUR);
      expect(actions).toEqual([]);
      expect(api.writes).toEqual([]);
    }
  });

  it("goes on holding when the first page to speak says the conversation is under way", async () => {
    const api = new FakeTourApi();
    const { tour, scheduled, actions } = controller(api, { isFirstConversationUnheard: true });
    await tour.load();
    tour.noteAgentWorking(true);
    tour.noteFirstConversationPending(true, true, false);
    // The wait running out after a page spoke changes nothing.
    fire(scheduled);
    await settle();

    expect(scheduled).toEqual([]);
    expect(actions).toEqual([]);
    expect(api.writes).toEqual([]);
  });

  it("starts the checklist's wait when the first page to speak says it is over while an agent works", async () => {
    const api = new FakeTourApi();
    const { tour, scheduled, actions } = controller(api, { isFirstConversationUnheard: true });
    await tour.load();
    tour.noteAgentWorking(true);
    const wordWait = scheduled.splice(0);

    tour.noteFirstConversationPending(false, true, false);
    expect(delays(scheduled)).toEqual([CHECKLIST_WAIT_AFTER_WORKING_MS]);
    fire(scheduled);
    await settle();
    expect(actions).toEqual(["show-onboarding-checklist"]);
    expect(api.writes).toEqual([CHECKLIST_OFFERED]);

    fire(wordWait);
    await settle();
    expect(scheduled).toEqual([]);
    expect(checklistAsks(actions)).toBe(1);
  });

  it("begins the tour instead when the first page to speak says the conversation asked for it", async () => {
    const api = new FakeTourApi();
    const { tour, scheduled, actions } = controller(api, { isFirstConversationUnheard: true });
    await tour.load();
    tour.noteAgentWorking(true);
    scheduled.splice(0);

    endFirstConversationAskingForTheTour(tour);
    fire(scheduled);
    await settle();

    expect(tour.shownCard()?.id).toBe("a");
    expect(actions).toEqual([]);
    expect(api.writes).toEqual([seenRecord(null, false)]);
  });

  it("puts the checklist up with the next work when the first page to speak says it is over while none is", async () => {
    const { tour, scheduled, actions } = controller(new FakeTourApi(), { isFirstConversationUnheard: true });
    await tour.load();
    scheduled.splice(0);
    tour.noteFirstConversationPending(false, true, false);
    expect(scheduled).toEqual([]);

    tour.noteAgentWorking(true);
    fire(scheduled);
    await settle();
    expect(actions).toEqual(["show-onboarding-checklist"]);
  });

  it("stops waiting once the wait has run out with no page speaking: at once for an agent at work, else with the next work", async () => {
    const working = new FakeTourApi();
    const { tour, scheduled, actions } = controller(working, { isFirstConversationUnheard: true });
    await tour.load();
    tour.noteAgentWorking(true);
    fire(scheduled);
    expect(delays(scheduled)).toEqual([CHECKLIST_WAIT_AFTER_WORKING_MS]);
    fire(scheduled);
    await settle();
    expect(actions).toEqual(["show-onboarding-checklist"]);
    expect(working.writes).toEqual([CHECKLIST_OFFERED]);

    const resting = controller(new FakeTourApi({ isSeen: true, resumeCardId: "b" }), {
      isFirstConversationUnheard: true,
    });
    await resting.tour.load();
    fire(resting.scheduled);
    expect(resting.scheduled).toEqual([]);
    resting.tour.noteAgentWorking(true);
    fire(resting.scheduled);
    expect(resting.tour.shownCard()?.id).toBe("b");
  });

  it("starts from the launcher all the same, and does not wait at all for a page that spoke before the record was read", async () => {
    const { tour } = controller(new FakeTourApi(), { isFirstConversationUnheard: true });
    await tour.load();
    tour.start();
    expect(tour.shownCard()?.id).toBe("a");

    const heard = controller(new FakeTourApi(), { isFirstConversationUnheard: true });
    heard.tour.noteFirstConversationPending(true, true, false);
    await heard.tour.load();
    expect(heard.scheduled).toEqual([]);
  });
});

describe("what the tour reports of a run", () => {
  /** A controller whose reports are collected, over cards ``a``, ``b`` and ``c``. */
  function reporting(api: FakeTourApi) {
    const reports: TourActivity[] = [];
    const scheduled: { callback: () => void; delayMs: number }[] = [];
    const tour = new TourController({
      api,
      highlightChrome: () => undefined,
      isAutoStartAllowed: () => true,
      isViewerOwner: () => true,
      redraw: () => undefined,
      report: (activity) => reports.push(activity),
      schedule: (callback, delayMs) => scheduled.push({ callback, delayMs }),
      cards: CARDS,
    });
    tour.noteFirstConversationPending(false, true, false);
    return { tour, reports, scheduled };
  }

  const shown = (cardId: string, cardIndex: number): TourActivity => ({
    kind: "tour_card_shown",
    cardId,
    cardIndex,
    cardCount: 3,
  });

  it("says the launcher started it, each card as it shows, a card gone back to, and Done on the last card", async () => {
    const { tour, reports } = reporting(new FakeTourApi());
    tour.start();
    tour.next();
    tour.back();
    tour.next();
    tour.next();
    expect(reports).toEqual([
      { kind: "tour_started", trigger: "launcher", cardId: "a" },
      shown("a", 0),
      shown("b", 1),
      shown("a", 0),
      shown("b", 1),
      shown("c", 2),
    ]);
    tour.next();
    expect(reports.slice(6)).toEqual([
      { kind: "tour_ended", outcome: "completed", cardId: "c", cardIndex: 2, cardCount: 3 },
    ]);
  });

  it("says a page started it, and Exit on the card it was left from, the last card included", async () => {
    const { tour, reports } = reporting(new FakeTourApi());
    tour.start("checklist");
    tour.next();
    tour.exit();
    expect(reports).toEqual([
      { kind: "tour_started", trigger: "checklist", cardId: "a" },
      shown("a", 0),
      shown("b", 1),
      { kind: "tour_ended", outcome: "exited", cardId: "b", cardIndex: 1, cardCount: 3 },
    ]);
    // Got it on the badge the exit leaves is no second end.
    tour.dismissBadge();
    tour.exit();
    expect(reports).toHaveLength(4);

    reports.length = 0;
    tour.start();
    tour.next();
    tour.next();
    tour.exit();
    expect(reports[reports.length - 1]).toEqual({
      kind: "tour_ended",
      outcome: "exited",
      cardId: "c",
      cardIndex: 2,
      cardCount: 3,
    });
  });

  it("says the agent's work started it, the pause once it is acknowledged, and the resume at the card it kept", async () => {
    const { tour, reports, scheduled } = reporting(new FakeTourApi());
    await tour.load();
    endFirstConversationAskingForTheTour(tour);
    tour.noteAgentWorking(true);
    fire(scheduled);
    expect(reports).toEqual([{ kind: "tour_started", trigger: "auto", cardId: "a" }, shown("a", 0)]);

    tour.noteAgentWorking(false);
    tour.next();
    // The pause notice is up: nothing is reported until it is acknowledged, and no end, since the tour resumes.
    expect(reports).toHaveLength(2);
    tour.dismissPause();
    expect(reports.slice(2)).toEqual([{ kind: "tour_paused", cardId: "a", resumeCardId: "b" }]);
    // A second acknowledgement has no notice to acknowledge.
    tour.dismissPause();
    expect(reports).toHaveLength(3);

    tour.noteAgentWorking(true);
    fire(scheduled);
    expect(reports.slice(3)).toEqual([{ kind: "tour_started", trigger: "resume", cardId: "b" }, shown("b", 1)]);
  });

  it("says a tour run again from the card already up started again, and showed that card again", () => {
    const { tour, reports } = reporting(new FakeTourApi());
    tour.start();
    tour.start("checklist");
    expect(reports).toEqual([
      { kind: "tour_started", trigger: "launcher", cardId: "a" },
      shown("a", 0),
      { kind: "tour_started", trigger: "checklist", cardId: "a" },
      shown("a", 0),
    ]);
  });

  it("says Done for a last card a page's coach card closed, and nothing for the coach card itself", () => {
    const { tour, reports } = reporting(new FakeTourApi());
    tour.start();
    tour.next();
    tour.next();
    reports.length = 0;
    tour.showCoachCard("Try this.", { chromeAnchor: "share" });
    tour.dismissCoach();
    expect(reports).toEqual([{ kind: "tour_ended", outcome: "completed", cardId: "c", cardIndex: 2, cardCount: 3 }]);
  });

  it("says nothing of the checklist put on screen, which is no run of the tour", async () => {
    const { tour, reports, scheduled } = reporting(new FakeTourApi());
    await tour.load();
    tour.noteAgentWorking(true);
    fire(scheduled);
    await settle();
    expect(reports).toEqual([]);
  });
});

describe("the record's writes", () => {
  it("go out one at a time, in the order they were made, each a whole record", async () => {
    const api = new FakeTourApi();
    api.isWriteDeferred = true;
    const { tour, actions } = controller(api);
    await tour.load();
    tour.start();
    tour.exit();
    await settle();
    // Two posts in flight could land out of order, and the shell would keep the unfinished record.
    expect(api.writes).toEqual([seenRecord(null, false)]);

    api.resolveWrites();
    await settle();
    expect(api.writes).toEqual([seenRecord(null, false), seenRecord(null, true, true)]);
    expect(actions).toEqual([]);

    api.resolveWrites();
    await settle();
    expect(actions).toEqual(["show-onboarding-checklist"]);
  });

  it("are not held back by one before them that failed", async () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => undefined);
    const api = new FakeTourApi();
    const { tour } = controller(api);
    await tour.load();
    api.isWriteFailing = true;
    tour.start();
    await settle();
    api.isWriteFailing = false;
    tour.exit();
    await settle();

    expect(api.writes).toEqual([seenRecord(null, false), seenRecord(null, true, true)]);
    expect(api.record).toEqual(seenRecord(null, true, true));
    expect(warn).toHaveBeenCalledTimes(1);
    warn.mockRestore();
  });
});

describe("whether the tour is finished", () => {
  it("is recorded as the last card shows, with the checklist put up", async () => {
    const api = new FakeTourApi();
    const { tour } = controller(api);
    await tour.load();
    tour.start();
    tour.next();
    await settle();
    expect(api.writes).toEqual([seenRecord(null, false)]);
    tour.next();
    expect(tour.shownCard()?.id).toBe("c");
    await settle();
    expect(api.writes).toEqual([seenRecord(null, false), seenRecord(null, true, true)]);
    // Done changes nothing the record holds.
    tour.next();
    await settle();
    expect(tour.getState()).toEqual(IDLE_TOUR);
    expect(api.writes).toHaveLength(2);
  });

  it("is recorded when the tour is left early", async () => {
    const api = new FakeTourApi();
    const { tour } = controller(api);
    await tour.load();
    tour.start();
    tour.exit();
    await settle();
    expect(api.writes).toEqual([seenRecord(null, false), seenRecord(null, true, true)]);
    // The badge's button changes nothing the record holds.
    tour.dismissBadge();
    await settle();
    expect(api.writes).toHaveLength(2);
  });

  it("is not recorded for a tour that waits to resume, on the pause or on a later load", async () => {
    const api = new FakeTourApi();
    const { tour } = controller(api);
    await tour.load();
    tour.start();
    tour.noteAgentWorking(true);
    tour.noteAgentWorking(false);
    tour.next();
    expect(tour.getState()).toEqual({ phase: "paused", resumeIndex: 1 });
    tour.dismissPause();
    await settle();
    expect(api.writes).toEqual([seenRecord(null, false), seenRecord("b", false)]);

    const { tour: laterVisit } = controller(api);
    await laterVisit.load();
    laterVisit.noteViewerChanged();
    await settle();
    expect(api.writes).toHaveLength(2);
    expect(api.record).toEqual(seenRecord("b", false));
  });

  it("is recorded by the owner's page for a seen record with nothing to resume: a tour a reload cut off, or one never offered", async () => {
    const api = new FakeTourApi({ isSeen: true });
    const { tour } = controller(api);
    await tour.load();
    expect(api.writes).toEqual([seenRecord(null, true)]);
    // Once is enough: nothing is written again for a record that already says so.
    tour.noteViewerChanged();
    const { tour: laterVisit } = controller(api);
    await laterVisit.load();
    expect(api.writes).toHaveLength(1);
  });

  it("is left alone by a visitor's page, and settled once the viewer turns out to be the owner", async () => {
    const api = new FakeTourApi({ isSeen: true });
    let isOwner = false;
    const { tour } = controller(api, { isViewerOwner: () => isOwner });
    await tour.load();
    tour.noteViewerChanged();
    await settle();
    expect(api.writes).toEqual([]);

    isOwner = true;
    tour.noteViewerChanged();
    await settle();
    expect(api.writes).toEqual([seenRecord(null, true)]);
  });

  it("is left alone by a page the tour could not begin on, such as a pulled-out window", async () => {
    const api = new FakeTourApi({ isSeen: true });
    const { tour } = controller(api, { isAllowed: false });
    await tour.load();
    tour.noteViewerChanged();
    await settle();
    expect(api.writes).toEqual([]);
  });

  it("is not settled under a tour that is on screen, nor for a workspace the tour is still to be offered in", async () => {
    const unseen = new FakeTourApi();
    const { tour: fresh } = controller(unseen);
    await fresh.load();
    expect(unseen.writes).toEqual([]);

    fresh.start();
    fresh.noteViewerChanged();
    await settle();
    expect(unseen.writes).toEqual([seenRecord(null, false)]);
  });

  it("stays recorded through every later write: the tour run again, and paused again", async () => {
    const api = new FakeTourApi({ isSeen: true, isFinished: true });
    const { tour, scheduled } = controller(api);
    await tour.load();
    tour.start();
    await settle();
    // The launcher's start changes nothing a finished record holds, so nothing is written for it.
    expect(api.writes).toEqual([]);
    tour.noteAgentWorking(true);
    tour.noteAgentWorking(false);
    tour.next();
    await settle();
    expect(tour.getState()).toEqual({ phase: "paused", resumeIndex: 1 });
    expect(api.writes).toEqual([seenRecord("b", true)]);
    tour.dismissPause();
    tour.noteAgentWorking(true);
    fire(scheduled);
    expect(tour.shownCard()?.id).toBe("b");
    await settle();
    expect(api.writes).toEqual([seenRecord("b", true), seenRecord(null, true)]);
  });
});

describe("the onboarding checklist at the tour's end", () => {
  it("says which card is the last", () => {
    expect(isLastCardShown(startTour(2), CARDS)).toBe(true);
    expect(isLastCardShown(startTour(1), CARDS)).toBe(false);
    expect(isLastCardShown(IDLE_TOUR, CARDS)).toBe(false);
    expect(isLastCardShown({ phase: "paused", resumeIndex: 2 }, CARDS)).toBe(false);
  });

  it("is asked for as the last card shows, not when Done is pressed", async () => {
    const api = new FakeTourApi();
    const { tour, actions } = controller(api);
    await tour.load();
    tour.start();
    tour.next();
    await settle();
    expect(checklistAsks(actions)).toBe(0);

    tour.next();
    expect(tour.shownCard()?.id).toBe("c");
    // Once the record that says the tour is finished is written, so the checklist reads its tour item done.
    expect(checklistAsks(actions)).toBe(0);
    await settle();
    expect(checklistAsks(actions)).toBe(1);

    tour.next();
    await settle();
    expect(tour.getState()).toEqual(IDLE_TOUR);
    expect(checklistAsks(actions)).toBe(1);
  });

  it("is asked for when the tour is left early from any card before the last", async () => {
    const api = new FakeTourApi();
    const { tour, actions } = controller(api);
    await tour.load();
    tour.start();
    tour.exit();
    expect(tour.getState()).toEqual({ phase: "exit-badge" });
    await settle();
    expect(checklistAsks(actions)).toBe(1);

    // The badge's own button asks for nothing more.
    tour.dismissBadge();
    await settle();
    expect(checklistAsks(actions)).toBe(1);
  });

  it("is not asked for a second time when the tour is left from its last card, which asked as it showed", async () => {
    const api = new FakeTourApi();
    const { tour, actions } = controller(api);
    await tour.load();
    tour.start();
    tour.next();
    tour.next();
    await settle();
    expect(checklistAsks(actions)).toBe(1);

    tour.exit();
    await settle();
    expect(tour.getState()).toEqual({ phase: "exit-badge" });
    expect(checklistAsks(actions)).toBe(1);
  });

  it("is asked for again by a tour run again from the launcher, and by a last card come back to", async () => {
    const api = new FakeTourApi({ isSeen: true, isFinished: true });
    const { tour, actions } = controller(api);
    await tour.load();
    tour.start();
    tour.next();
    tour.next();
    await settle();
    expect(checklistAsks(actions)).toBe(1);

    tour.back();
    tour.next();
    await settle();
    expect(checklistAsks(actions)).toBe(2);
  });

  it("is asked for by a last card come back to only once the record's write still under way has settled", async () => {
    const api = new FakeTourApi();
    api.isWriteDeferred = true;
    const { tour, actions } = controller(api);
    await tour.load();
    tour.start();
    tour.next();
    tour.next();
    tour.back();
    tour.next();
    await settle();
    // The record that says finished goes out once the write before it has settled.
    expect(api.writes).toEqual([seenRecord(null, false)]);
    api.resolveWrites();
    await settle();
    expect(api.writes).toEqual([seenRecord(null, false), seenRecord(null, true, true)]);
    expect(checklistAsks(actions)).toBe(0);

    api.resolveWrites();
    await settle();
    expect(checklistAsks(actions)).toBe(2);
  });

  it("is asked for by a tour that resumes at its last card, and never by the pause notice", async () => {
    const api = new FakeTourApi();
    const { tour, scheduled, actions } = controller(api);
    await tour.load();
    tour.start();
    tour.next();
    tour.noteAgentWorking(true);
    tour.noteAgentWorking(false);
    tour.next();
    expect(tour.getState()).toEqual({ phase: "paused", resumeIndex: 2 });
    tour.dismissPause();
    await settle();
    expect(checklistAsks(actions)).toBe(0);

    tour.noteAgentWorking(true);
    fire(scheduled);
    expect(tour.shownCard()?.id).toBe("c");
    await settle();
    expect(checklistAsks(actions)).toBe(1);
  });

  it("is not asked for by a record the owner's page settles as finished", async () => {
    const api = new FakeTourApi({ isSeen: true });
    const { tour, actions } = controller(api, { isViewerOwner: () => true });
    await tour.load();
    await settle();
    expect(api.writes).toEqual([seenRecord(null, true)]);
    expect(actions).toEqual([]);
  });
});

describe("a coach card", () => {
  it("takes an idle tour's place and another coach card's, goes back to idle, and leaves the tour's own states as they are", () => {
    const coach = showCoach(IDLE_TOUR, "Your connections live here.", { chromeAnchor: "permissions" });
    expect(coach).toEqual({
      phase: "coach",
      text: "Your connections live here.",
      place: { chromeAnchor: "permissions" },
    });
    expect(chromeAnchorShown(coach, CARDS)).toBe("permissions");
    expect(cardShown(coach, CARDS)).toBeNull();
    expect(dismissCoach(coach)).toEqual(IDLE_TOUR);
    expect(showCoach(coach, "Another.", { chromeAnchor: "share" })).toEqual({
      phase: "coach",
      text: "Another.",
      place: { chromeAnchor: "share" },
    });

    const atAvatar = showCoach(IDLE_TOUR, "Tell me what to build.", { target: "avatar" });
    expect(atAvatar).toEqual({ phase: "coach", text: "Tell me what to build.", place: { target: "avatar" } });
    expect(chromeAnchorShown(atAvatar, CARDS)).toBeNull();

    const card = startTour();
    expect(showCoach(card, "Another.", { chromeAnchor: "share" })).toBe(card);
    expect(showCoach({ phase: "exit-badge" }, "Another.", { chromeAnchor: "share" })).toEqual({
      phase: "exit-badge",
    });
    expect(showCoach({ phase: "paused", resumeIndex: 1 }, "Another.", { chromeAnchor: "share" })).toEqual({
      phase: "paused",
      resumeIndex: 1,
    });
    expect(dismissCoach(card)).toBe(card);
    // The tour's own buttons do nothing to a coach card.
    expect(nextCard(coach, CARDS)).toBe(coach);
    expect(dismissBadge(coach)).toBe(coach);
    expect(dismissPause(coach)).toBe(coach);
  });

  it("is shown while the tour is idle, rings its control, and clears the ring when Got it is pressed", async () => {
    const api = new FakeTourApi({ isSeen: true, isFinished: true });
    const { tour, highlights, actions } = controller(api);
    await tour.load();
    tour.showCoachCard("Your connections live here.", { chromeAnchor: "permissions" });
    expect(tour.getState()).toEqual({
      phase: "coach",
      text: "Your connections live here.",
      place: { chromeAnchor: "permissions" },
    });
    expect(tour.shownCard()).toBeNull();
    expect(highlights).toEqual(["permissions"]);
    tour.dismissCoach();
    await settle();
    expect(tour.getState()).toEqual(IDLE_TOUR);
    expect(highlights).toEqual(["permissions", null]);
    expect(api.writes).toEqual([]);
    expect(actions).toEqual([]);
  });

  it("at the avatar rings no control of the chrome and has the avatar's window put on screen", async () => {
    const api = new FakeTourApi({ isSeen: true, isFinished: true });
    const { tour, highlights, actions } = controller(api);
    await tour.load();
    tour.showCoachCard("Tell me what to build.", { target: "avatar" });
    expect(tour.getState()).toEqual({ phase: "coach", text: "Tell me what to build.", place: { target: "avatar" } });
    expect(highlights).toEqual([]);
    expect(actions).toEqual(["show-avatar-window"]);
    tour.dismissCoach();
    expect(tour.getState()).toEqual(IDLE_TOUR);
    expect(highlights).toEqual([]);
  });

  it("takes the place of a coach card that is up, moving the ring to its own control", async () => {
    const api = new FakeTourApi({ isSeen: true, isFinished: true });
    const { tour, highlights } = controller(api);
    await tour.load();
    tour.showCoachCard("First.", { chromeAnchor: "permissions" });
    tour.showCoachCard("Second.", { chromeAnchor: "share" });
    expect(tour.getState()).toEqual({ phase: "coach", text: "Second.", place: { chromeAnchor: "share" } });
    tour.showCoachCard("Third.", { target: "avatar" });
    expect(tour.getState()).toEqual({ phase: "coach", text: "Third.", place: { target: "avatar" } });
    expect(highlights).toEqual(["permissions", "share", null]);
  });

  it("is dropped while a tour card before the last, or the pause notice, is up", async () => {
    const api = new FakeTourApi({ isSeen: true, isFinished: true });
    const { tour, highlights, actions } = controller(api);
    await tour.load();
    tour.start();
    tour.showCoachCard("Over a card.", { chromeAnchor: "help" });
    tour.showCoachCard("Over a card, at the avatar.", { target: "avatar" });
    expect(tour.shownCard()?.id).toBe("a");
    tour.noteAgentWorking(true);
    tour.noteAgentWorking(false);
    tour.next();
    tour.showCoachCard("Over the pause.", { chromeAnchor: "help" });
    expect(tour.getState()).toEqual({ phase: "paused", resumeIndex: 1 });
    expect(highlights).toEqual([]);
    expect(actions).toEqual([]);
  });

  it("closes the tour's last card as Done would and is shown in its place", async () => {
    const api = new FakeTourApi();
    const { tour, highlights } = controller(api);
    await tour.load();
    tour.start();
    tour.next();
    tour.next();
    expect(tour.shownCard()?.id).toBe("c");
    await settle();
    expect(api.writes).toEqual([seenRecord(null, false), seenRecord(null, true, true)]);

    tour.showCoachCard("Your connections live here.", { chromeAnchor: "permissions" });

    expect(tour.getState()).toEqual({
      phase: "coach",
      text: "Your connections live here.",
      place: { chromeAnchor: "permissions" },
    });
    await settle();
    expect(api.writes).toEqual([seenRecord(null, false), seenRecord(null, true, true)]);
    expect(highlights).toEqual(["share", null, "permissions"]);
  });

  it("closes the exit badge as Got it would and is shown in its place", async () => {
    const api = new FakeTourApi();
    const { tour, actions } = controller(api);
    await tour.load();
    tour.start();
    tour.exit();
    expect(tour.getState()).toEqual({ phase: "exit-badge" });
    await settle();

    tour.showCoachCard("Tell me what to build.", { target: "avatar" });

    await settle();
    expect(tour.getState()).toEqual({ phase: "coach", text: "Tell me what to build.", place: { target: "avatar" } });
    expect(api.writes).toEqual([seenRecord(null, false), seenRecord(null, true, true)]);
    expect(actions).toEqual(["show-onboarding-checklist", "show-avatar-window"]);
  });

  it("gives way to a tour that starts, from the launcher or by itself, and its ring goes with it", async () => {
    const api = new FakeTourApi({ isSeen: true, resumeCardId: "b", isFinished: true });
    const { tour, scheduled, highlights } = controller(api);
    await tour.load();
    tour.noteAgentWorking(true);
    tour.showCoachCard("Your connections live here.", { chromeAnchor: "permissions" });
    expect(highlights).toEqual(["permissions"]);
    // The start the agent's work scheduled comes due under the coach card, and takes its place.
    fire(scheduled);
    expect(tour.shownCard()?.id).toBe("b");
    expect(highlights).toEqual(["permissions", "share"]);
    tour.exit();
    tour.dismissBadge();

    tour.showCoachCard("Your connections live here.", { chromeAnchor: "permissions" });
    tour.start();
    expect(tour.shownCard()?.id).toBe("a");
    expect(highlights).toEqual(["permissions", "share", null, "permissions", null]);
  });
});

import { describe, expect, it, vi } from "vitest";
import {
  CHECKLIST_WAIT_AFTER_WORKING_MS,
  FIRST_CONVERSATION_WORD_WAIT_MS,
  IDLE_TOUR,
  TourController,
  cardShown,
  checklistWaitFromSearch,
  chromeAnchorShown,
  dismissCoach,
  exitTour,
  isLastCardShown,
  nextCard,
  parseTourRecord,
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
  it("walks the cards forward, and ends on Done after the last card or on Exit from any", () => {
    let state = startTour();
    expect(cardShown(state, CARDS)?.id).toBe("a");
    expect(chromeAnchorShown(state, CARDS)).toBeNull();
    expect(exitTour(state)).toEqual(IDLE_TOUR);
    state = nextCard(state, CARDS);
    expect(cardShown(state, CARDS)?.id).toBe("b");
    expect(chromeAnchorShown(state, CARDS)).toBe("share");
    state = nextCard(state, CARDS);
    expect(cardShown(state, CARDS)?.id).toBe("c");
    expect(chromeAnchorShown(state, CARDS)).toBeNull();
    expect(nextCard(state, CARDS)).toEqual(IDLE_TOUR);
    expect(exitTour(state)).toEqual(IDLE_TOUR);
    expect(exitTour(IDLE_TOUR)).toEqual(IDLE_TOUR);
    expect(nextCard(IDLE_TOUR, CARDS)).toEqual(IDLE_TOUR);
  });
  it("ships nine cards, each a title, a description and one line to act on, ending on a Done card at the launcher", () => {
    expect(TOUR_CARDS.map((card) => card.id)).toEqual([
      "agent",
      "workspace",
      "providers",
      "connect",
      "security",
      "share",
      "devices",
      "feedback",
      "done",
    ]);
    for (const card of TOUR_CARDS) {
      const paragraphs = card.text.split("\n\n");
      // The title is the one paragraph wholly in bold; the first card says what to do in its description's line.
      expect(paragraphs[0], card.id).toMatch(/^\*\*[^*]+\*\*$/);
      expect(
        paragraphs.slice(1).some((paragraph) => paragraph.startsWith("**")),
        card.id,
      ).toBe(false);
      expect(paragraphs, card.id).toHaveLength(card.id === "agent" ? 2 : 3);
    }
    const last = TOUR_CARDS[TOUR_CARDS.length - 1];
    expect(last.target).toBe("launcher");
    expect(last.buttonLabel).toBe("Done");
    expect(last.text.split("\n\n")).toEqual([
      "**You’re all set!**",
      "Try something from your checklist, or just ask me anything.",
      "Replay this anytime: “Show me around”, in the launcher.",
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
    // What the cards carry under their words: the logos on the card about connecting, the phone's code on the card
    // about devices, under Share where the code is found again, and the community's link, with its code, on the card
    // about feedback. None carries a picture or a list.
    const idsWhere = (has: (card: TourCard) => boolean): string[] => TOUR_CARDS.filter(has).map((card) => card.id);
    expect(idsWhere((card) => card.hasLogoStrip)).toEqual(["connect"]);
    expect(idsWhere((card) => card.hasPhoneQr)).toEqual(["devices"]);
    expect(TOUR_CARDS.find((card) => card.id === "devices")?.chromeAnchor).toBe("share");
    expect(idsWhere((card) => card.links.length > 0)).toEqual(["feedback"]);
    expect(TOUR_CARDS.find((card) => card.id === "feedback")?.links).toEqual([
      { label: "Join Discord", url: "https://discord.com/invite/x6yc5dduzq", brand: "discord", hasQr: true },
      { label: "Join Slack", url: "https://tryimbue.link/studioslack", brand: "slack", hasQr: true },
    ]);
    expect(idsWhere((card) => card.image !== null || card.bullets !== null)).toEqual([]);
    // The icons a card's words name are ones the card can draw.
    const iconsNamed = TOUR_CARDS.flatMap((card) =>
      [...card.text.matchAll(/\{icon:([a-z]+)\}/g)].map((run) => run[1]),
    );
    expect(iconsNamed).toEqual(["plus", "settings"]);
  });

  it("reads the record's fields tolerantly, and the checklist's wait from the query string", () => {
    expect(parseTourRecord({ is_seen: true })).toEqual({ isSeen: true, isFinished: false, isChecklistOffered: false });
    expect(parseTourRecord({ is_seen: true, is_finished: true, is_checklist_offered: true })).toEqual({
      isSeen: true,
      isFinished: true,
      isChecklistOffered: true,
    });
    expect(parseTourRecord({ is_seen: "yes", is_finished: "yes", is_checklist_offered: "yes" })).toEqual(UNSEEN_TOUR);
    expect(parseTourRecord({})).toEqual(UNSEEN_TOUR);
    // A record from a build whose tour the agent's reply paused names the card it was to resume at: no tour resumes
    // any more, so the page reads past it.
    const paused: Record<string, unknown> = { is_seen: true, resume_card_id: "connect" };
    expect(parseTourRecord(paused)).toEqual({ isSeen: true, isFinished: false, isChecklistOffered: false });
    expect(checklistWaitFromSearch("")).toBe(CHECKLIST_WAIT_AFTER_WORKING_MS);
    expect(checklistWaitFromSearch("?checklist_wait_ms=0")).toBe(0);
    expect(checklistWaitFromSearch("?checklist_wait_ms=4000")).toBe(4000);
    expect(checklistWaitFromSearch("?checklist_wait_ms=soon")).toBe(CHECKLIST_WAIT_AFTER_WORKING_MS);
    expect(checklistWaitFromSearch("?checklist_wait_ms=-1")).toBe(CHECKLIST_WAIT_AFTER_WORKING_MS);
    expect(checklistWaitFromSearch("?tour_start_ms=0")).toBe(CHECKLIST_WAIT_AFTER_WORKING_MS);
  });
});

/** A tour's record as the controller writes it: seen, with whether it is finished and whether the checklist has been
 *  put on screen. */
function seenRecord(isFinished: boolean, isChecklistOffered = false): TourRecord {
  return { isSeen: true, isFinished, isChecklistOffered };
}

/** The record of a fresh workspace whose checklist the agent's work put on screen by itself. */
const CHECKLIST_OFFERED: TourRecord = { ...UNSEEN_TOUR, isChecklistOffered: true };

/** Let every record write the controller started settle, and what it does once one has. */
function settle(): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, 0));
}

/** The controller's asks of the shell for the checklist, in order: put up with its introduction by the agent's work,
 *  or put up as it is at the tour's end. */
function checklistAsks(actions: readonly TourAction[]): TourAction[] {
  return actions.filter(
    (action) => action === "show-onboarding-checklist" || action === "introduce-onboarding-checklist",
  );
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

    expect(actions).toEqual(["introduce-onboarding-checklist"]);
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
    expect(checklistAsks(actions)).toEqual(["introduce-onboarding-checklist"]);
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
    expect(actions).toEqual(["introduce-onboarding-checklist"]);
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
    expect(actions).toEqual(["introduce-onboarding-checklist"]);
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
    expect(api.writes).toEqual([seenRecord(false)]);

    // Its end puts the checklist up, its tour item done.
    tour.next();
    tour.next();
    await settle();
    expect(checklistAsks(actions)).toEqual(["show-onboarding-checklist"]);
    expect(api.writes).toEqual([seenRecord(false), seenRecord(true, true)]);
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
    expect(actions).toEqual(["introduce-onboarding-checklist"]);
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

  it("stays on screen through the agent's reply, and goes on to the next card on Next", async () => {
    const api = new FakeTourApi();
    const { tour, scheduled, highlights } = controller(api);
    await tour.load();
    endFirstConversationAskingForTheTour(tour);
    tour.noteAgentWorking(true);
    fire(scheduled);
    tour.next();
    expect(tour.shownCard()?.id).toBe("b");
    // The agent answers, goes back to work and answers again: the person taking the tour is the one who ends it.
    tour.noteAgentWorking(false);
    tour.noteAgentWorking(true);
    fire(scheduled);
    tour.noteAgentWorking(false);
    expect(tour.getState()).toEqual(startTour(1));
    tour.next();
    expect(tour.getState()).toEqual(startTour(2));
    expect(highlights).toEqual(["share", null]);
    await settle();
    expect(api.writes).toEqual([seenRecord(false), seenRecord(true, true)]);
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
    expect(api.writes).toEqual([seenRecord(false), seenRecord(true, true)]);
  });
  it("runs again from the launcher whatever the record says, leaving the desktop's windows as they are, and Exit puts it away", async () => {
    const api = new FakeTourApi({ isSeen: true, isFinished: true, isChecklistOffered: true });
    const { tour, highlights, actions, redraws } = controller(api);
    await tour.load();
    tour.start();
    expect(tour.shownCard()?.id).toBe("a");
    expect(highlights).toEqual([]);
    tour.next();
    expect(highlights).toEqual(["share"]);
    tour.exit();
    // Nothing takes the card's place: no badge, no checklist, no window.
    expect(tour.getState()).toEqual(IDLE_TOUR);
    expect(highlights).toEqual(["share", null]);
    expect(redraws()).toBe(3);
    // Exit with no card up does nothing.
    tour.exit();
    expect(redraws()).toBe(3);
    await settle();
    expect(actions).toEqual([]);
    // The record already said all of it.
    expect(api.writes).toEqual([]);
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
    // The agent's reply leaves the card on screen as it is: the same card stays up, and asks for nothing.
    tour.noteAgentWorking(true);
    tour.noteAgentWorking(false);
    expect(tour.getState()).toEqual(startTour(2));
    expect(actions).toHaveLength(2);
    // Exit asks for nothing either: no window of the avatar's, and no checklist.
    tour.exit();
    await settle();
    expect(actions).toEqual(["show-avatar-window", "show-avatar-window"]);
  });
});

describe("the checklist's wait, which the tour's own begin does not wait out", () => {
  it("puts the checklist up only after the default wait of work", async () => {
    const api = new FakeTourApi();
    const { tour, scheduled, actions } = controller(api);
    await tour.load();
    tour.noteAgentWorking(true);
    expect(delays(scheduled)).toEqual([15000]);
    fire(scheduled);
    await settle();
    expect(actions).toEqual(["introduce-onboarding-checklist"]);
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
    expect(api.writes).toEqual([seenRecord(false)]);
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
      expect(actions).toEqual(["introduce-onboarding-checklist"]);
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
    expect(actions).toEqual(["introduce-onboarding-checklist"]);
  });

  it("drops its wait for a tour started from the launcher, and after Exit waits it out in full in the next stretch of work", async () => {
    // Exit comes before the dropped wait would have run out, or after it.
    for (const isExitFirst of [true, false]) {
      const api = new FakeTourApi();
      const { tour, scheduled, actions } = controller(api);
      await tour.load();
      tour.noteAgentWorking(true);
      const droppedWait = scheduled.splice(0);
      expect(delays(droppedWait)).toEqual([CHECKLIST_WAIT_AFTER_WORKING_MS]);

      tour.start();
      if (isExitFirst) tour.exit();
      fire(droppedWait);
      await settle();
      expect(checklistAsks(actions)).toEqual([]);
      if (!isExitFirst) {
        expect(tour.shownCard()?.id).toBe("a");
        tour.exit();
        await settle();
      }
      expect(tour.getState()).toEqual(IDLE_TOUR);
      expect(api.record).toEqual(seenRecord(true));

      // The rest of that stretch brings nothing; the next one puts the checklist up after its whole wait.
      expect(scheduled).toEqual([]);
      tour.noteAgentWorking(false);
      tour.noteAgentWorking(true);
      expect(delays(scheduled)).toEqual([CHECKLIST_WAIT_AFTER_WORKING_MS]);
      fire(scheduled);
      await settle();
      expect(checklistAsks(actions)).toEqual(["introduce-onboarding-checklist"]);
      expect(api.record).toEqual(seenRecord(true, true));
    }
  });

  it("puts nothing up over a tour started from the launcher while its wait ran, which puts the checklist up at its end", async () => {
    const api = new FakeTourApi();
    const { tour, scheduled, actions } = controller(api);
    await tour.load();
    tour.noteAgentWorking(true);
    const droppedWait = scheduled.splice(0);

    tour.start();
    fire(droppedWait);
    await settle();
    expect(tour.shownCard()?.id).toBe("a");
    expect(checklistAsks(actions)).toEqual([]);

    tour.next();
    tour.next();
    await settle();
    expect(checklistAsks(actions)).toEqual(["show-onboarding-checklist"]);
    tour.next();
    tour.noteAgentWorking(false);
    tour.noteAgentWorking(true);
    expect(scheduled).toEqual([]);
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
    expect(actions).toEqual(["introduce-onboarding-checklist"]);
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
    expect(api.writes).toEqual([seenRecord(false)]);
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
    expect(actions).toEqual(["introduce-onboarding-checklist"]);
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
    expect(actions).toEqual(["introduce-onboarding-checklist"]);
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
    expect(api.writes).toEqual([seenRecord(false)]);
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
    expect(actions).toEqual(["introduce-onboarding-checklist"]);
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
    expect(cutOff.writes).toEqual([seenRecord(true)]);
  });
});

describe("the checklist and the tour before any page has spoken of the workspace's first conversation", () => {
  it("puts nothing up for an agent already at work as the shell loads, however the news of it arrives", async () => {
    for (const record of [{}, { isSeen: true, isFinished: true }]) {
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
    expect(actions).toEqual(["introduce-onboarding-checklist"]);
    expect(api.writes).toEqual([CHECKLIST_OFFERED]);

    fire(wordWait);
    await settle();
    expect(scheduled).toEqual([]);
    expect(checklistAsks(actions)).toEqual(["introduce-onboarding-checklist"]);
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
    expect(api.writes).toEqual([seenRecord(false)]);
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
    expect(actions).toEqual(["introduce-onboarding-checklist"]);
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
    expect(actions).toEqual(["introduce-onboarding-checklist"]);
    expect(working.writes).toEqual([CHECKLIST_OFFERED]);

    const resting = controller(new FakeTourApi(), { isFirstConversationUnheard: true });
    await resting.tour.load();
    fire(resting.scheduled);
    expect(resting.scheduled).toEqual([]);
    resting.tour.noteAgentWorking(true);
    fire(resting.scheduled);
    await settle();
    expect(resting.actions).toEqual(["introduce-onboarding-checklist"]);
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

  it("says the launcher started it, each card as it shows, and Done on the last card", async () => {
    const { tour, reports } = reporting(new FakeTourApi());
    tour.start();
    tour.next();
    tour.next();
    expect(reports).toEqual([
      { kind: "tour_started", trigger: "launcher", cardId: "a" },
      shown("a", 0),
      shown("b", 1),
      shown("c", 2),
    ]);
    tour.next();
    expect(reports.slice(4)).toEqual([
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
    // The tour is put away: a second Exit has no card to leave, and is no second end.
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

  it("says the agent's work started it, and the next card once the agent has stopped, with no pause between", async () => {
    const { tour, reports, scheduled } = reporting(new FakeTourApi());
    await tour.load();
    endFirstConversationAskingForTheTour(tour);
    tour.noteAgentWorking(true);
    fire(scheduled);
    expect(reports).toEqual([{ kind: "tour_started", trigger: "auto", cardId: "a" }, shown("a", 0)]);

    // The agent answering pauses nothing: Next shows the next card, and nothing is reported of a pause or an end.
    tour.noteAgentWorking(false);
    tour.next();
    expect(reports.slice(2)).toEqual([shown("b", 1)]);

    // The agent going back to work starts no second run over the one on screen.
    tour.noteAgentWorking(true);
    fire(scheduled);
    expect(reports).toHaveLength(3);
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
    const { tour } = controller(api);
    await tour.load();
    tour.start();
    tour.exit();
    await settle();
    // Two posts in flight could land out of order, and the shell would keep the unfinished record.
    expect(api.writes).toEqual([seenRecord(false)]);

    api.resolveWrites();
    await settle();
    expect(api.writes).toEqual([seenRecord(false), seenRecord(true)]);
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

    expect(api.writes).toEqual([seenRecord(false), seenRecord(true)]);
    expect(api.record).toEqual(seenRecord(true));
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
    expect(api.writes).toEqual([seenRecord(false)]);
    tour.next();
    expect(tour.shownCard()?.id).toBe("c");
    await settle();
    expect(api.writes).toEqual([seenRecord(false), seenRecord(true, true)]);
    // Done changes nothing the record holds.
    tour.next();
    await settle();
    expect(tour.getState()).toEqual(IDLE_TOUR);
    expect(api.writes).toHaveLength(2);
  });

  it("is recorded when the tour is left early, with nothing put up in its place", async () => {
    const api = new FakeTourApi();
    const { tour, actions } = controller(api);
    await tour.load();
    tour.start();
    tour.exit();
    expect(tour.getState()).toEqual(IDLE_TOUR);
    await settle();
    expect(api.writes).toEqual([seenRecord(false), seenRecord(true)]);
    expect(actions).toEqual([]);
  });
  it("is recorded by the owner's page for a seen record no tour is on screen for: one a reload cut off, one never offered, or one an older build left paused", async () => {
    const api = new FakeTourApi({ isSeen: true });
    const { tour } = controller(api);
    await tour.load();
    expect(api.writes).toEqual([seenRecord(true)]);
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
    expect(api.writes).toEqual([seenRecord(true)]);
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
    expect(unseen.writes).toEqual([seenRecord(false)]);
  });

  it("stays recorded through a tour run again, whether it is left early or seen to its end", async () => {
    const api = new FakeTourApi({ isSeen: true, isFinished: true });
    const { tour } = controller(api);
    await tour.load();
    tour.start();
    tour.next();
    tour.exit();
    await settle();
    // Neither the launcher's start nor Exit changes anything a finished record holds, so nothing is written.
    expect(api.writes).toEqual([]);

    tour.start();
    tour.next();
    tour.next();
    tour.next();
    await settle();
    // The last card put the checklist up, which is all that record gains.
    expect(api.writes).toEqual([seenRecord(true, true)]);
  });
});

describe("the onboarding checklist at the tour's end", () => {
  it("says which card is the last", () => {
    expect(isLastCardShown(startTour(2), CARDS)).toBe(true);
    expect(isLastCardShown(startTour(1), CARDS)).toBe(false);
    expect(isLastCardShown(IDLE_TOUR, CARDS)).toBe(false);
    expect(isLastCardShown(showCoach(IDLE_TOUR, "Hello.", { target: "avatar" }), CARDS)).toBe(false);
  });

  it("is asked for as the last card shows, not when Done is pressed", async () => {
    const api = new FakeTourApi();
    const { tour, actions } = controller(api);
    await tour.load();
    tour.start();
    tour.next();
    await settle();
    expect(checklistAsks(actions)).toEqual([]);

    tour.next();
    expect(tour.shownCard()?.id).toBe("c");
    // Once the record that says the tour is finished is written, so the checklist reads its tour item done.
    expect(checklistAsks(actions)).toEqual([]);
    await settle();
    expect(checklistAsks(actions)).toEqual(["show-onboarding-checklist"]);

    tour.next();
    await settle();
    expect(tour.getState()).toEqual(IDLE_TOUR);
    expect(checklistAsks(actions)).toEqual(["show-onboarding-checklist"]);
  });

  it("is not asked for when the tour is left early, and comes with the agent's next work when it has yet to", async () => {
    const api = new FakeTourApi();
    const { tour, scheduled, actions } = controller(api);
    await tour.load();
    // The tour a first conversation asked for came up in the checklist's place.
    endFirstConversationAskingForTheTour(tour);
    tour.noteAgentWorking(true);
    fire(scheduled);
    expect(tour.shownCard()?.id).toBe("a");
    tour.exit();
    expect(tour.getState()).toEqual(IDLE_TOUR);
    await settle();
    expect(checklistAsks(actions)).toEqual([]);
    expect(api.record).toEqual(seenRecord(true));

    // The workspace has still to be shown its checklist, which the agent's work brings as it would have, after the
    // checklist's whole wait.
    tour.noteAgentWorking(false);
    tour.noteAgentWorking(true);
    expect(delays(scheduled)).toEqual([CHECKLIST_WAIT_AFTER_WORKING_MS]);
    fire(scheduled);
    await settle();
    expect(tour.getState()).toEqual(IDLE_TOUR);
    expect(checklistAsks(actions)).toEqual(["introduce-onboarding-checklist"]);
    expect(api.record).toEqual(seenRecord(true, true));
  });
  it("is not asked for a second time when the tour is left from its last card, which asked as it showed", async () => {
    const api = new FakeTourApi();
    const { tour, actions } = controller(api);
    await tour.load();
    tour.start();
    tour.next();
    tour.next();
    await settle();
    expect(checklistAsks(actions)).toEqual(["show-onboarding-checklist"]);

    tour.exit();
    await settle();
    expect(tour.getState()).toEqual(IDLE_TOUR);
    expect(checklistAsks(actions)).toEqual(["show-onboarding-checklist"]);
  });

  it("is asked for again by a tour run again from the launcher, as its last card shows again", async () => {
    const api = new FakeTourApi({ isSeen: true, isFinished: true });
    const { tour, actions } = controller(api);
    await tour.load();
    tour.start();
    tour.next();
    tour.next();
    await settle();
    expect(checklistAsks(actions)).toEqual(["show-onboarding-checklist"]);

    tour.next();
    expect(tour.getState()).toEqual(IDLE_TOUR);
    tour.start();
    tour.next();
    await settle();
    expect(checklistAsks(actions)).toEqual(["show-onboarding-checklist"]);
    tour.next();
    await settle();
    expect(checklistAsks(actions)).toEqual(["show-onboarding-checklist", "show-onboarding-checklist"]);
  });

  it("is asked for by the last card only once the record's write still under way has settled", async () => {
    const api = new FakeTourApi();
    api.isWriteDeferred = true;
    const { tour, actions } = controller(api);
    await tour.load();
    tour.start();
    tour.next();
    tour.next();
    await settle();
    // The record that says finished goes out once the write before it has settled.
    expect(api.writes).toEqual([seenRecord(false)]);
    api.resolveWrites();
    await settle();
    expect(api.writes).toEqual([seenRecord(false), seenRecord(true, true)]);
    expect(checklistAsks(actions)).toEqual([]);

    api.resolveWrites();
    await settle();
    expect(checklistAsks(actions)).toEqual(["show-onboarding-checklist"]);
  });
  it("is not asked for by a record the owner's page settles as finished", async () => {
    const api = new FakeTourApi({ isSeen: true });
    const { tour, actions } = controller(api, { isViewerOwner: () => true });
    await tour.load();
    await settle();
    expect(api.writes).toEqual([seenRecord(true)]);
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
    expect(dismissCoach(card)).toBe(card);
    // The tour's own buttons do nothing to a coach card.
    expect(nextCard(coach, CARDS)).toBe(coach);
    expect(exitTour(coach)).toBe(coach);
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

  it("is dropped while a tour card before the last is up, and shown once the tour has been left", async () => {
    const api = new FakeTourApi({ isSeen: true, isFinished: true });
    const { tour, highlights, actions } = controller(api);
    await tour.load();
    tour.start();
    tour.showCoachCard("Over a card.", { chromeAnchor: "help" });
    tour.showCoachCard("Over a card, at the avatar.", { target: "avatar" });
    expect(tour.shownCard()?.id).toBe("a");
    expect(highlights).toEqual([]);
    expect(actions).toEqual([]);

    tour.exit();
    tour.showCoachCard("After the tour.", { chromeAnchor: "help" });
    expect(tour.getState()).toEqual({ phase: "coach", text: "After the tour.", place: { chromeAnchor: "help" } });
    expect(highlights).toEqual(["help"]);
    // Exit is the tour's own button: it leaves a coach card where it is.
    tour.exit();
    expect(tour.getState().phase).toBe("coach");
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
    expect(api.writes).toEqual([seenRecord(false), seenRecord(true, true)]);

    tour.showCoachCard("Your connections live here.", { chromeAnchor: "permissions" });

    expect(tour.getState()).toEqual({
      phase: "coach",
      text: "Your connections live here.",
      place: { chromeAnchor: "permissions" },
    });
    await settle();
    expect(api.writes).toEqual([seenRecord(false), seenRecord(true, true)]);
    expect(highlights).toEqual(["share", null, "permissions"]);
  });
  it("gives way to a tour that starts, from the launcher or by itself, and its ring goes with it", async () => {
    const api = new FakeTourApi();
    const { tour, scheduled, highlights } = controller(api);
    await tour.load();
    endFirstConversationAskingForTheTour(tour);
    tour.noteAgentWorking(true);
    tour.showCoachCard("Your connections live here.", { chromeAnchor: "permissions" });
    expect(highlights).toEqual(["permissions"]);
    // The start the agent's work scheduled comes due under the coach card, and takes its place.
    fire(scheduled);
    expect(tour.shownCard()?.id).toBe("a");
    expect(highlights).toEqual(["permissions", null]);
    tour.exit();

    tour.showCoachCard("Your connections live here.", { chromeAnchor: "permissions" });
    tour.start();
    expect(tour.shownCard()?.id).toBe("a");
    expect(highlights).toEqual(["permissions", null, "permissions", null]);
  });
});

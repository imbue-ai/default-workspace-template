/**
 * The show-around tour (the new-onboarding spec, sections 2.6 and 3.4): a pure state machine over the cards, and the
 * controller that runs it in the shell. Once the workspace's agent has worked for ``checklistWaitMs`` without a
 * break, so the user has something to look at while a task takes a while, the controller has the onboarding checklist
 * put on screen (``show-onboarding-checklist``), once per workspace. The tour itself begins by itself only after a
 * first conversation that asked to see what Studio can do, in the checklist's place and as soon as the agent works;
 * otherwise it runs from the checklist's "Take a quick tour" (``shell:start-tour``) and the launcher's "Show me
 * around". The agent answering interrupts a tour on screen, so that Next then shows a pause notice and the tour
 * resumes from the card that would have come next the next time the agent works. Nothing begins or resumes by itself
 * while a page says the workspace's first conversation is still following its script
 * (``shell:first-conversation-step``), nor before any page has said anything of it, for up to
 * ``FIRST_CONVERSATION_WORD_WAIT_MS`` from the record's read. The controller reads and writes the workspace's tour
 * record through ``/api/tour``, tells the Imbue Studio chrome which of its controls to ring while a card is about
 * one, and has the avatar's window put on screen in front as a card about a control in it shows.
 *
 * The record also says whether the tour is finished, which the rest of the workspace reads as "nothing of the tour is
 * left to show" (and the checklist as its tour item done): written as the last card shows, when Exit is pressed, and
 * on the owner's page for a record that is seen with nothing to resume (a tour a reload cut off, or a workspace the
 * tour was never offered in). A tour that waits to resume is not finished. It says too whether the checklist has
 * been put on screen, so the agent's work puts it there once.
 *
 * As the last card shows, and when the tour is left early from any card before it, the controller has the
 * onboarding checklist put on screen, where it already is or where it opens; the pause notice opens nothing.
 *
 * The same box shows a coach card for a page that asks (``shell:show-coach-card``): the page's own words under a
 * control of the chrome, ringed while the card is up, or said by the agent's avatar. It is shown while the
 * tour is idle, in place of another coach card, and in place of the tour's end (its last card, or the badge it
 * leaves when exited), which it closes as that card's own button would; it gives way to a tour that starts.
 *
 * The controller reports how a run goes (``TourActivity``) for the shell's client-activity log. A run a reload cuts
 * off reports no end.
 */

import { apiUrl } from "@imbue/workspace-ui/src/base-path";
import { postJson, requestJson } from "@imbue/workspace-ui/src/models/http";
import type { TourActivity, TourTrigger } from "./onboardingActivity";
import type { ChromeAnchor, CoachPlace, TourAction, TourCard } from "./tourCards";
import { TOUR_CARDS, isPageTarget } from "./tourCards";

export type TourState =
  | { readonly phase: "idle" }
  | { readonly phase: "card"; readonly index: number; readonly isInterrupted: boolean }
  | { readonly phase: "paused"; readonly resumeIndex: number }
  | { readonly phase: "exit-badge" }
  | { readonly phase: "coach"; readonly text: string; readonly place: CoachPlace };

export const IDLE_TOUR: TourState = { phase: "idle" };

/** How long the agent has to have been working, in one unbroken stretch, before the shell puts the checklist up by
 *  itself, so it comes up beside a task that is taking a while rather than on the first message. The tour begins and
 *  resumes by itself with no wait. Overridden per visit by the ``checklist_wait_ms`` query parameter. */
export const CHECKLIST_WAIT_AFTER_WORKING_MS = 15_000;
export const CHECKLIST_WAIT_QUERY_PARAM = "checklist_wait_ms";

/** That wait for a page opened with ``search``: the query parameter when it is a whole number of milliseconds,
 *  else the default. */
export function checklistWaitFromSearch(search: string): number {
  const raw = new URLSearchParams(search).get(CHECKLIST_WAIT_QUERY_PARAM);
  if (raw === null || !/^\d+$/.test(raw)) return CHECKLIST_WAIT_AFTER_WORKING_MS;
  return Number(raw);
}

/** How long the shell waits to hear of the workspace's first conversation before it acts as if there were none: a
 *  chat page says whether one is under way only once its frame has loaded and has a chat list, which the shell's own
 *  news of an agent at work outruns, and a shell with no chat window on screen is never told. */
export const FIRST_CONVERSATION_WORD_WAIT_MS = 10_000;

export function startTour(index = 0): TourState {
  return { phase: "card", index, isInterrupted: false };
}

/** Forward: the next card, or the end after the last; after an interruption, the pause notice instead, holding
 *  the card that would have come next. */
export function nextCard(state: TourState, cards: readonly TourCard[] = TOUR_CARDS): TourState {
  if (state.phase !== "card") return state;
  const next = state.index + 1;
  if (next >= cards.length) return IDLE_TOUR;
  return state.isInterrupted ? { phase: "paused", resumeIndex: next } : startTour(next);
}

export function previousCard(state: TourState): TourState {
  if (state.phase !== "card" || state.index === 0) return state;
  return { phase: "card", index: state.index - 1, isInterrupted: state.isInterrupted };
}

/** The agent answered while a card was up: the card stays, and the next Next pauses the tour. */
export function interruptTour(state: TourState): TourState {
  return state.phase === "card" ? { ...state, isInterrupted: true } : state;
}

/** Leaving early shows the exit badge; "Done" on the last card goes through ``nextCard`` and shows none. */
export function exitTour(state: TourState): TourState {
  return state.phase === "card" ? { phase: "exit-badge" } : IDLE_TOUR;
}

export function dismissBadge(state: TourState): TourState {
  return state.phase === "exit-badge" ? IDLE_TOUR : state;
}

export function dismissPause(state: TourState): TourState {
  return state.phase === "paused" ? IDLE_TOUR : state;
}

/** A page's coach card, which an idle tour makes room for and another coach card gives way to; any other state is
 *  kept. */
export function showCoach(state: TourState, text: string, place: CoachPlace): TourState {
  return isOpenToTour(state) ? { phase: "coach", text, place } : state;
}

export function dismissCoach(state: TourState): TourState {
  return state.phase === "coach" ? IDLE_TOUR : state;
}

/** Whether nothing of the tour itself is on screen, so one may begin: idle, or a coach card, which gives way. */
function isOpenToTour(state: TourState): boolean {
  return state.phase === "idle" || state.phase === "coach";
}

/** Whether the last card is the one shown: the tour's end, which tells the user to click the checklist. */
export function isLastCardShown(state: TourState, cards: readonly TourCard[] = TOUR_CARDS): boolean {
  return state.phase === "card" && state.index === cards.length - 1;
}

export function cardShown(state: TourState, cards: readonly TourCard[] = TOUR_CARDS): TourCard | null {
  return state.phase === "card" ? cards[state.index] : null;
}

/** The chrome control the shown card is about, a coach card's included, or null (no card, or a card about the
 *  shell's own things). */
export function chromeAnchorShown(state: TourState, cards: readonly TourCard[] = TOUR_CARDS): ChromeAnchor | null {
  if (state.phase === "coach") return "chromeAnchor" in state.place ? state.place.chromeAnchor : null;
  return cardShown(state, cards)?.chromeAnchor ?? null;
}

/** What the workspace remembers of the tour (``tour.json``): whether it has started, the id of the card it resumes
 *  at, whether it has nothing left to show, and whether the onboarding checklist has been put on screen for it. */
export interface TourRecord {
  readonly isSeen: boolean;
  readonly resumeCardId: string | null;
  readonly isFinished: boolean;
  readonly isChecklistOffered: boolean;
}

export const UNSEEN_TOUR: TourRecord = {
  isSeen: false,
  resumeCardId: null,
  isFinished: false,
  isChecklistOffered: false,
};

/** The routes the controller calls, injectable so it is tested against a fake. */
export interface TourApi {
  fetch(): Promise<TourRecord>;
  write(record: TourRecord): Promise<void>;
}

interface TourRecordWire {
  readonly is_seen?: unknown;
  readonly resume_card_id?: unknown;
  readonly is_finished?: unknown;
  readonly is_checklist_offered?: unknown;
}

export function parseTourRecord(body: TourRecordWire): TourRecord {
  const resumeCardId = body.resume_card_id;
  return {
    isSeen: body.is_seen === true,
    resumeCardId: typeof resumeCardId === "string" && resumeCardId !== "" ? resumeCardId : null,
    isFinished: body.is_finished === true,
    isChecklistOffered: body.is_checklist_offered === true,
  };
}

export async function fetchTourRecord(): Promise<TourRecord> {
  return parseTourRecord(await requestJson<TourRecordWire>("GET", apiUrl("/api/tour")));
}

export async function writeTourRecord(record: TourRecord): Promise<void> {
  await postJson<unknown>(apiUrl("/api/tour"), {
    is_seen: record.isSeen,
    resume_card_id: record.resumeCardId,
    is_finished: record.isFinished,
    is_checklist_offered: record.isChecklistOffered,
  });
}

export const TOUR_API: TourApi = { fetch: fetchTourRecord, write: writeTourRecord };

export interface TourControllerDependencies {
  readonly api: TourApi;
  /** Ask the Imbue Studio chrome to ring one of its controls, or clear the ring. */
  readonly highlightChrome: (anchor: ChromeAnchor | null) => void;
  /** Whether the shell may show the checklist or the tour by itself right now: the desktop layout, no solo window,
   *  the owner looking. */
  readonly isAutoStartAllowed: () => boolean;
  /** Whether the person looking at this page is known to be the workspace's owner, whose page alone settles a
   *  record nobody finished. */
  readonly isViewerOwner: () => boolean;
  readonly redraw: () => void;
  /** Do in the shell what the tour asks for (``TourAction``). A controller without one skips the actions. */
  readonly performAction?: (action: TourAction) => void;
  /** Take a report of how the tour runs, for the shell's activity log. A controller without one reports nothing. */
  readonly report?: (activity: TourActivity) => void;
  readonly schedule?: (callback: () => void, delayMs: number) => void;
  readonly cards?: readonly TourCard[];
  readonly checklistWaitMs?: number;
}

export class TourController {
  private state: TourState = IDLE_TOUR;
  private lastAnchor: ChromeAnchor | null = null;
  /** The workspace's record once read; null until then, so nothing starts by itself before it is known. */
  private record: TourRecord | null = null;
  /** The write of the record as it stands, settled once that write has. Each write posts the whole record, so one
   *  goes out only once the one before it has settled: two in flight could reach the shell's server out of order,
   *  and the older record would be the one kept. */
  private lastWrite: Promise<void> = Promise.resolve();
  private isAgentWorking = false;
  /** Whether a page has said anything of the workspace's first conversation since this shell loaded, or the wait
   *  for one to has run out. Until then nothing begins by itself: a shell that has heard nothing cannot tell a
   *  conversation that is over from one its chat page has yet to speak of. */
  private isFirstConversationKnown = false;
  private isFirstConversationPending = false;
  private isTourAskedByFirstConversation = false;
  /** Bumped whenever a scheduled start is no longer wanted, so a stale callback does nothing. */
  private startGeneration = 0;
  private readonly cards: readonly TourCard[];
  private readonly schedule: (callback: () => void, delayMs: number) => void;
  private readonly checklistWaitMs: number;

  constructor(private readonly deps: TourControllerDependencies) {
    this.cards = deps.cards ?? TOUR_CARDS;
    this.schedule = deps.schedule ?? ((callback, delayMs) => setTimeout(callback, delayMs));
    this.checklistWaitMs = deps.checklistWaitMs ?? CHECKLIST_WAIT_AFTER_WORKING_MS;
  }

  getState(): TourState {
    return this.state;
  }

  getCards(): readonly TourCard[] {
    return this.cards;
  }

  /** The card on screen, or null. */
  shownCard(): TourCard | null {
    return cardShown(this.state, this.cards);
  }

  /** Read what the workspace remembers, so the checklist or the tour can come up once the agent works, and give
   *  the pages ``FIRST_CONVERSATION_WORD_WAIT_MS`` to say whether the first conversation is under way. A read that
   *  fails leaves nothing to show by itself; ``start`` still runs the tour. */
  async load(): Promise<void> {
    if (!this.isFirstConversationKnown) {
      this.schedule(() => this.settleFirstConversationKnown(), FIRST_CONVERSATION_WORD_WAIT_MS);
    }
    let fetched: TourRecord;
    try {
      fetched = await this.deps.api.fetch();
    } catch (error) {
      console.warn("[si-tour] could not read the tour record", error);
      return;
    }
    // A record written while the read was out (the launcher's start) is newer than what the read answers.
    if (this.record === null) this.record = fetched;
    this.settleFinished();
    if (this.isAgentWorking) this.considerStart();
  }

  /** Who is looking became known, or changed: the owner's page settles a record nobody finished. */
  noteViewerChanged(): void {
    this.settleFinished();
  }

  /** Record as finished a tour that is seen, waits to resume nowhere, and is not on screen: one a reload cut off,
   *  or one this workspace never offered. Only the owner's page does, so a visitor's never ends the owner's tour,
   *  and only a page the tour could begin on: a pulled-out window or a phone loading beside a desktop whose tour
   *  is on screen reads the same record, and would end that tour under its cards. */
  private settleFinished(): void {
    const record = this.record;
    if (record === null || !record.isSeen || record.resumeCardId !== null || record.isFinished) return;
    if (this.state.phase === "card" || !this.deps.isViewerOwner() || !this.deps.isAutoStartAllowed()) return;
    void this.persist({ isFinished: true });
  }

  /** Whether an agent is at work, as the shell hears it from the avatar's status or a page it frames
   *  (``model/agentWorking.ts``): one went to work (the checklist's wait starts, or the tour begins or resumes) or
   *  none is working any more (a card on screen is interrupted, and a start not yet begun is dropped). */
  noteAgentWorking(isWorking: boolean): void {
    if (isWorking === this.isAgentWorking) return;
    this.isAgentWorking = isWorking;
    if (isWorking) {
      this.considerStart();
      return;
    }
    this.startGeneration += 1;
    if (this.state.phase === "card") this.apply(interruptTour(this.state));
  }

  /** Whether a page the shell frames says the workspace's first conversation is still following its script, and
   *  whether it ended asking to see what Studio can do (``shell:first-conversation-step``). While one says it is
   *  under way, neither the checklist nor the tour comes up by itself, so neither shows on top of that
   *  conversation; ``start`` runs the tour all the same. ``isSaidByPage`` tells a page's own word from one dropped
   *  with its page (it went away, or loaded again). A page saying the conversation is over, as the first thing any
   *  page says or after one said it was under way, lets the shell act right then when an agent is already at work,
   *  since the reply to the message that ended it is the first the shell may show something beside. A page's word
   *  that changes what is due while an agent works schedules that instead, so a tour now asked for does not wait out
   *  the checklist's wait. A dropped word only stops holding, so a page that loads again in the middle of that
   *  conversation, and says so again, starts nothing in between. */
  noteFirstConversationPending(isPending: boolean, isSaidByPage: boolean, isTourAsked: boolean): void {
    const wasHeld = !this.isFirstConversationKnown || this.isFirstConversationPending;
    const dueBefore = this.dueNow();
    if (isSaidByPage) this.isFirstConversationKnown = true;
    this.isFirstConversationPending = isPending;
    this.isTourAskedByFirstConversation = isTourAsked;
    if (isPending) {
      this.startGeneration += 1;
      return;
    }
    if (!isSaidByPage || !this.isAgentWorking) return;
    if (wasHeld || this.dueNow() !== dueBefore) this.considerStart();
  }

  /** The wait for a page's word ran out: no page will say (no chat window on screen), so there is nothing to hold
   *  for. */
  private settleFirstConversationKnown(): void {
    if (this.isFirstConversationKnown) return;
    this.isFirstConversationKnown = true;
    if (this.isAgentWorking) this.considerStart();
  }

  /** Bring up what ``startDue`` finds due: the checklist after ``checklistWaitMs`` more of work, the tour at once.
   *  Nothing when the record is unknown, while the workspace's first conversation is still following its script, or
   *  while the shell has yet to learn whether it is. No wait starts or lasts under that conversation, so a page that
   *  loads again in the middle of it, its word dropped, has no wait run out before it speaks again. */
  private considerStart(): void {
    if (this.record === null || !this.isFirstConversationKnown || this.isFirstConversationPending) return;
    if (!isOpenToTour(this.state)) return;
    const due = this.startDue(this.record);
    if (due === null) return;
    const isChecklistWait = due === "checklist";
    const generation = (this.startGeneration += 1);
    this.schedule(
      () => {
        if (generation !== this.startGeneration || !this.isAgentWorking || !isOpenToTour(this.state)) return;
        if (!this.deps.isAutoStartAllowed() || this.record === null) return;
        const dueAtEnd = this.startDue(this.record);
        if (dueAtEnd === "checklist") {
          // What was due when this was scheduled may have been the tour, which waits for nothing.
          if (isChecklistWait) this.offerChecklist();
          else this.considerStart();
        } else if (dueAtEnd !== null) this.begin(dueAtEnd, this.record.resumeCardId !== null ? "resume" : "auto");
      },
      isChecklistWait ? this.checklistWaitMs : 0,
    );
  }

  /** What ``startDue`` finds due, or null while the record is unknown. */
  private dueNow(): number | "checklist" | null {
    return this.record === null ? null : this.startDue(this.record);
  }

  /** What the agent's work brings up by itself as the record stands: the tour at a card, the checklist, or nothing.
   *  A card to resume at that this build does not have (a record from a build with other cards) resumes nothing. */
  private startDue(record: TourRecord): number | "checklist" | null {
    if (record.resumeCardId !== null) {
      const index = this.cards.findIndex((card) => card.id === record.resumeCardId);
      return index === -1 ? null : index;
    }
    if (record.isChecklistOffered) return null;
    return this.isTourAskedByFirstConversation && !record.isSeen ? 0 : "checklist";
  }

  /** Record ``change`` and that the checklist has been put on screen, then put it there once the write has
   *  settled, so a checklist that reads its items as it opens reads the record's word on the tour. */
  private offerChecklist(change: Partial<TourRecord> = {}): void {
    void this.persist({ ...change, isChecklistOffered: true }).then(() =>
      this.deps.performAction?.("show-onboarding-checklist"),
    );
  }

  /** Start from the first card, whether or not the tour has run before; ``trigger`` says what asked. */
  start(trigger: "launcher" | "checklist" = "launcher"): void {
    this.startGeneration += 1;
    this.begin(0, trigger);
  }

  /** Show the card at ``index``, as the first of a run ``trigger`` began. A record that says finished stays so: the
   *  tour run again is still one the workspace has been through. */
  private begin(index: number, trigger: TourTrigger): void {
    this.deps.report?.({ kind: "tour_started", trigger, cardId: this.cards[index].id });
    this.apply(startTour(index), true);
    void this.persist({ isSeen: true, resumeCardId: null });
  }

  next(): void {
    const before = this.state;
    const next = nextCard(before, this.cards);
    this.apply(next);
    if (next.phase === "paused") {
      void this.persist({ isSeen: true, resumeCardId: this.cards[next.resumeIndex].id });
    } else if (before.phase === "card" && next.phase === "idle") {
      this.reportEnded("completed", before.index);
      void this.persist({ isSeen: true, resumeCardId: null, isFinished: true });
    }
  }

  private reportEnded(outcome: "completed" | "exited", index: number): void {
    this.deps.report?.({
      kind: "tour_ended",
      outcome,
      cardId: this.cards[index].id,
      cardIndex: index,
      cardCount: this.cards.length,
    });
  }

  back(): void {
    this.apply(previousCard(this.state));
  }

  exit(): void {
    const before = this.state;
    // The last card put the checklist on screen as it showed; where the user has it since is theirs.
    const isChecklistOwed = before.phase === "card" && !isLastCardShown(before, this.cards);
    this.apply(exitTour(before));
    if (before.phase !== "card") return;
    this.reportEnded("exited", before.index);
    const finished: Partial<TourRecord> = { isSeen: true, resumeCardId: null, isFinished: true };
    if (isChecklistOwed) this.offerChecklist(finished);
    else void this.persist(finished);
  }

  /** A page asked for a coach card (``shell:show-coach-card``). It is shown while the tour is idle, in place of a
   *  coach card that is up, and in place of the tour's end, closed as its own button would close it: the last
   *  card as Done does, which finishes the tour, and the exit badge as Got it does. During any other card, or the
   *  pause notice, it is dropped. A card at the avatar has the avatar's window put on screen. */
  showCoachCard(text: string, place: CoachPlace): void {
    if (isLastCardShown(this.state, this.cards)) this.next();
    else if (this.state.phase === "exit-badge") this.dismissBadge();
    const shown = showCoach(this.state, text, place);
    if (shown === this.state) return;
    this.apply(shown);
    if ("target" in place) this.deps.performAction?.("show-avatar-window");
  }

  dismissCoach(): void {
    this.apply(dismissCoach(this.state));
  }

  dismissBadge(): void {
    this.apply(dismissBadge(this.state));
  }

  /** The pause notice acknowledged: the tour resumes the next time the agent works, or right away when it is. */
  dismissPause(): void {
    if (this.state.phase === "paused") {
      const resumeIndex = this.state.resumeIndex;
      this.deps.report?.({
        kind: "tour_paused",
        cardId: this.cards[resumeIndex - 1].id,
        resumeCardId: this.cards[resumeIndex].id,
      });
    }
    this.apply(dismissPause(this.state));
    if (this.isAgentWorking) this.considerStart();
  }

  /** Write the record with ``change`` over what it holds, unless that changes nothing, once the writes before it
   *  have settled; settles once the write of the record that results has (a write still under way when nothing
   *  changed), whether or not it went through. */
  private persist(change: Partial<TourRecord>): Promise<void> {
    const record: TourRecord = { ...(this.record ?? UNSEEN_TOUR), ...change };
    if (
      this.record !== null &&
      this.record.isSeen === record.isSeen &&
      this.record.resumeCardId === record.resumeCardId &&
      this.record.isFinished === record.isFinished &&
      this.record.isChecklistOffered === record.isChecklistOffered
    ) {
      return this.lastWrite;
    }
    this.record = record;
    this.lastWrite = this.lastWrite
      .then(() => this.deps.api.write(record))
      .catch((error: unknown) => {
        console.warn("[si-tour] could not record the tour's progress", error);
      });
    return this.lastWrite;
  }

  /** Move to ``next``; ``isRunBeginning`` says its card is the first of a run, shown anew even when the same card
   *  was already up. */
  private apply(next: TourState, isRunBeginning = false): void {
    const isLastCardArriving = !isLastCardShown(this.state, this.cards) && isLastCardShown(next, this.cards);
    const cardBefore = cardShown(this.state, this.cards);
    this.state = next;
    const cardNow = cardShown(next, this.cards);
    if (next.phase === "card" && (isRunBeginning || cardNow !== cardBefore)) {
      this.deps.report?.({
        kind: "tour_card_shown",
        cardId: this.cards[next.index].id,
        cardIndex: next.index,
        cardCount: this.cards.length,
      });
    }
    const anchor = chromeAnchorShown(next, this.cards);
    if (anchor !== this.lastAnchor) {
      this.lastAnchor = anchor;
      this.deps.highlightChrome(anchor);
    }
    if (cardNow !== null && cardNow !== cardBefore && cardNow.target !== null && isPageTarget(cardNow.target)) {
      this.deps.performAction?.("show-avatar-window");
    }
    this.deps.redraw();
    // The tour's end: its item on the checklist is done, and the checklist comes up beside the last card.
    if (isLastCardArriving) this.offerChecklist({ isSeen: true, resumeCardId: null, isFinished: true });
  }
}

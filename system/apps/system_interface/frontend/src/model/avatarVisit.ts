/**
 * The agent's avatar visiting a window that has just come on screen by itself, and saying something there: the
 * onboarding checklist's entrance as the agent's work first puts it up (the onboarding prototype's "vanishes and
 * reappears"). The avatar spins out where it floats, spins in over the window's top-left corner as the window slides
 * down into place, says its lines in a speech bubble at its right, and spins back home.
 *
 * ``AvatarVisit`` is the one owner of a visit. The shell asks it to watch for a window it is about to show by itself
 * (``expect``); the store's changes tell it when one of those windows comes on screen here (``noteDesktop``), and it
 * then holds that window's drawing unseen until its page has said how tall it is, so the window slides in at its
 * real size. The visit is a fixed list of steps at fixed times from its start; ending it, however that happens, drops
 * every step still to come, so it is idle again with nothing left to run. Each redraw of the desktop checks the visit
 * against what could get in its way (``visitBlocker``): a visit that cannot start becomes the window's slide alone,
 * and one under way ends there and then, the avatar back home at once.
 */

/** What the avatar says as it visits the onboarding checklist, as the prototype says it. */
export const CHECKLIST_VISIT_LINES: readonly [string, string] = [
  "Here are a few tips on how to use Studio, while you wait!",
  "Enjoy!",
];

/** How long a window that has come on screen is drawn unseen while its page says how tall it is, before the visit
 *  starts anyway: a page that never says must not keep its window off the screen. */
export const WINDOW_SIZE_WAIT_MS = 1000;

/** How long the shell keeps watching for the window after the shell's server has answered the show: the window's
 *  layout reaches this page on its own path, usually before the answer and sometimes just after it. */
export const EXPECTED_WINDOW_WAIT_MS = 5000;

/** How long the window's slide into place lasts (``window-arrive`` in style.css). */
export const WINDOW_SLIDE_MS = 320;

/** The avatar's spin out and spin in. */
export const AVATAR_SPIN_OUT_MS = 280;
export const AVATAR_SPIN_IN_MS = 360;

/** How long the avatar's floor shadow takes to come back once it spins in at home (``avatarSpin.ts``). */
export const AVATAR_SHADOW_IN_MS = 520;

/** One trip of the avatar's: it spins out, is moved while out of sight, and spins in, ``MOVE_AFTER_MS`` and
 *  ``SPIN_IN_AFTER_MS`` after it set off. */
const MOVE_AFTER_MS = 290;
const SPIN_IN_AFTER_MS = 330;

/** When each line is said, when the bubble goes, and when the avatar sets off home, from the visit's start. */
const FIRST_LINE_AT_MS = 860;
const SECOND_LINE_AT_MS = 3160;
const QUIET_AT_MS = 4460;
const HOMEWARD_AT_MS = 4660;

/** A window coming on screen by itself: drawn unseen and out of reach, or sliding down into place (style.css). */
export type WindowArrival = "held" | "sliding";

/** A spin of the avatar's, with the step that started it, so each spin is told from the one before. */
export interface AvatarSpin {
  readonly kind: "out" | "in";
  readonly step: number;
}

/** How the visit has the desktop drawn right now. */
export interface VisitFrame {
  readonly windowId: string;
  /** How the window is coming on screen, or null once it is drawn as usual. */
  readonly window: WindowArrival | null;
  /** Whether the avatar is drawn at the window rather than at home. */
  readonly isAvatarAway: boolean;
  /** The spin the avatar is in, or null when the visit has not moved it. */
  readonly spin: AvatarSpin | null;
  /** What the bubble says, or null when there is no bubble. */
  readonly line: string | null;
}

/** One step of a visit: when it comes, from the visit's start, and how the desktop is drawn from then on. */
interface VisitStep {
  readonly atMs: number;
  readonly window: VisitFrame["window"];
  readonly isAvatarAway: boolean;
  readonly spin: AvatarSpin["kind"] | null;
  readonly line: string | null;
}

/** The visit's steps in order, the last one its end. A spin keeps going across the steps after it until the next
 *  one, so the avatar stays out of sight between spinning out and spinning in. */
function visitSteps(lines: readonly [string, string]): readonly VisitStep[] {
  const away = { window: null, isAvatarAway: true } as const;
  return [
    { atMs: 0, window: "held", isAvatarAway: false, spin: "out", line: null },
    { atMs: MOVE_AFTER_MS, window: "held", isAvatarAway: true, spin: null, line: null },
    { atMs: SPIN_IN_AFTER_MS, window: "sliding", isAvatarAway: true, spin: "in", line: null },
    { atMs: FIRST_LINE_AT_MS, ...away, spin: null, line: lines[0] },
    { atMs: SECOND_LINE_AT_MS, ...away, spin: null, line: lines[1] },
    { atMs: QUIET_AT_MS, ...away, spin: null, line: null },
    { atMs: HOMEWARD_AT_MS, ...away, spin: "out", line: null },
    { atMs: HOMEWARD_AT_MS + MOVE_AFTER_MS, window: null, isAvatarAway: false, spin: null, line: null },
    { atMs: HOMEWARD_AT_MS + SPIN_IN_AFTER_MS, window: null, isAvatarAway: false, spin: "in", line: null },
  ];
}

/** When a visit is over, from its start: once the avatar's shadow is back at home, since the end cancels whatever
 *  the last spin still runs. */
export const VISIT_MS = HOMEWARD_AT_MS + SPIN_IN_AFTER_MS + AVATAR_SHADOW_IN_MS;

/** What can get in a visit's way, each read off the desktop as it is drawn. */
export interface VisitConditions {
  /** The window is on this client's desktop screen: not minimized, pulled out, or closed, on the active desktop
   *  of the desktop layout with no solo window, the overview closed, and no other desktop viewed. */
  readonly isWindowShown: boolean;
  readonly isMotionWelcome: boolean;
  readonly isDocumentVisible: boolean;
  /** The avatar floats over the desktop drawn as the agent's character: not moved to the taskbar, and no image design. */
  readonly isAvatarFloatingCharacter: boolean;
  /** A page draws the character itself (``shell:avatar-hold``). */
  readonly isAvatarHeld: boolean;
  /** A page's character is flying into the avatar (``shell:avatar-flight``). */
  readonly isAvatarFlying: boolean;
  /** The tour shows a card, or a page's coach card is up. */
  readonly isTourShowing: boolean;
  /** A press is moving or resizing something on the desktop. */
  readonly isGestureUnderWay: boolean;
  /** The avatar's place at the window lies inside the backdrop, with room for its bubble's width beside it. */
  readonly doesVisitFit: boolean;
}

export type VisitBlocker =
  | "window-not-shown"
  | "motion-not-welcome"
  | "document-hidden"
  | "avatar-not-floating-character"
  | "avatar-held"
  | "avatar-flying"
  | "tour-showing"
  | "gesture"
  | "no-room";

/** What stops the avatar visiting now, or null when nothing does. */
export function visitBlocker(conditions: VisitConditions): VisitBlocker | null {
  if (!conditions.isWindowShown) return "window-not-shown";
  if (!conditions.isMotionWelcome) return "motion-not-welcome";
  if (!conditions.isDocumentVisible) return "document-hidden";
  if (!conditions.isAvatarFloatingCharacter) return "avatar-not-floating-character";
  if (conditions.isAvatarHeld) return "avatar-held";
  if (conditions.isAvatarFlying) return "avatar-flying";
  if (conditions.isTourShowing) return "tour-showing";
  if (conditions.isGestureUnderWay) return "gesture";
  if (!conditions.doesVisitFit) return "no-room";
  return null;
}

export interface AvatarVisitDependencies {
  /** The windows of ``apps`` on this client's desktop screen now. */
  readonly shownWindowsOf: (apps: ReadonlySet<string>) => readonly string[];
  /** Whether the window is drawn at the height it keeps: its page has said how tall it is, or it does not fit its
   *  page. */
  readonly isWindowSized: (windowId: string) => boolean;
  readonly isMotionWelcome: () => boolean;
  readonly redraw: () => void;
  readonly schedule?: (callback: () => void, delayMs: number) => void;
}

/** The shell watching for a window of ``apps`` to come on screen, apart from those already on it. */
interface Expectation {
  readonly apps: ReadonlySet<string>;
  readonly shownBefore: ReadonlySet<string>;
}

type Visit =
  /** Drawn unseen until its page has said how tall it is, or the wait for that is over; a refused one then slides
   *  in alone. */
  | { readonly kind: "held"; readonly windowId: string; readonly isWaitOver: boolean; readonly isRefused: boolean }
  | { readonly kind: "sliding"; readonly windowId: string }
  | { readonly kind: "visiting"; readonly windowId: string; readonly stepIndex: number };

export class AvatarVisit {
  private expectation: Expectation | null = null;
  private visit: Visit | null = null;
  /** Bumped whenever a visit ends or another begins, so a step scheduled for an earlier one does nothing. */
  private generation = 0;
  private readonly steps = visitSteps(CHECKLIST_VISIT_LINES);
  private readonly schedule: (callback: () => void, delayMs: number) => void;

  constructor(private readonly deps: AvatarVisitDependencies) {
    this.schedule = deps.schedule ?? ((callback, delayMs) => setTimeout(callback, delayMs));
  }

  /** The shell is about to show a window of one of ``apps`` by itself (``shown`` settles with the windows it
   *  showed): the first of them to come on screen here that was not on it already is visited. A show that shows
   *  nothing new (no window, or only windows already on screen), or fails, ends the watch, and so does a window that
   *  has not come ``EXPECTED_WINDOW_WAIT_MS`` after it was shown. Where motion is not welcome as the window comes, it
   *  is not held. */
  expect(apps: ReadonlySet<string>, shown: Promise<readonly string[]>): void {
    const expectation: Expectation = { apps, shownBefore: new Set(this.deps.shownWindowsOf(apps)) };
    this.expectation = expectation;
    const drop = (): void => {
      if (this.expectation === expectation) this.expectation = null;
    };
    shown.then((windowIds) => {
      if (windowIds.every((windowId) => expectation.shownBefore.has(windowId))) drop();
      else this.schedule(drop, EXPECTED_WINDOW_WAIT_MS);
    }, drop);
  }

  /** The desktop changed: a window watched for may have come on screen, which is held from its first drawing on. */
  noteDesktop(): void {
    const expectation = this.expectation;
    if (expectation === null || this.visit !== null) return;
    const arrived = this.deps
      .shownWindowsOf(expectation.apps)
      .find((windowId) => !expectation.shownBefore.has(windowId));
    if (arrived === undefined) return;
    this.expectation = null;
    if (!this.deps.isMotionWelcome()) return;
    const generation = (this.generation += 1);
    this.visit = { kind: "held", windowId: arrived, isWaitOver: false, isRefused: false };
    this.schedule(() => {
      if (generation !== this.generation || this.visit?.kind !== "held") return;
      this.visit = { ...this.visit, isWaitOver: true };
      this.deps.redraw();
    }, WINDOW_SIZE_WAIT_MS);
  }

  /** Move the visit on as the desktop is about to be drawn, given what is in its way: a held window whose page has
   *  said its height (or that has waited long enough) is visited, or slides in alone when the visit cannot start; a
   *  visit under way that is now in the way ends, the avatar home at once; and a window no longer on screen, or
   *  motion no longer welcome, ends whatever was under way. Every change of a visit's course happens here, so the
   *  drawing that follows shows it. */
  check(blocker: VisitBlocker | null): void {
    const visit = this.visit;
    if (visit === null) return;
    if (blocker === "window-not-shown" || blocker === "motion-not-welcome") {
      this.end();
      return;
    }
    switch (visit.kind) {
      case "held":
        if (!visit.isWaitOver && !this.deps.isWindowSized(visit.windowId)) return;
        if (blocker === null && !visit.isRefused) this.begin(visit.windowId);
        else this.slideAlone(visit.windowId);
        return;
      case "sliding":
        return;
      case "visiting":
        if (blocker !== null) this.end();
        return;
    }
  }

  /** How the desktop is drawn for the visit now, or null with none under way. */
  frame(): VisitFrame | null {
    const visit = this.visit;
    if (visit === null) return null;
    switch (visit.kind) {
      case "held":
        return { windowId: visit.windowId, window: "held", isAvatarAway: false, spin: null, line: null };
      case "sliding":
        return { windowId: visit.windowId, window: "sliding", isAvatarAway: false, spin: null, line: null };
      case "visiting": {
        const step = this.steps[visit.stepIndex];
        return {
          windowId: visit.windowId,
          window: step.window,
          isAvatarAway: step.isAvatarAway,
          spin: this.spinAt(visit.stepIndex),
          line: step.line,
        };
      }
    }
  }

  /** Whether a visit (or a window's slide) is under way. */
  isActive(): boolean {
    return this.visit !== null;
  }

  /** Something got in the visit's way at once (a press, a page's character flying in, the page put out of sight): a
   *  visit under way ends, the avatar home at once, and a window still held is not visited, sliding in alone once
   *  its page has said its height. A window already sliding in alone goes on. */
  interrupt(): void {
    const visit = this.visit;
    if (visit?.kind === "held") this.visit = { ...visit, isRefused: true };
    else if (visit?.kind === "visiting") this.end();
  }

  /** End what is under way, with nothing left to run: the avatar home, its bubble gone, the window as usual. */
  private end(): void {
    if (this.visit === null) return;
    this.generation += 1;
    this.visit = null;
    this.deps.redraw();
  }

  /** The spin the step at ``stepIndex`` is in: the last one started at or before it. */
  private spinAt(stepIndex: number): AvatarSpin | null {
    for (let index = stepIndex; index >= 0; index -= 1) {
      const kind = this.steps[index].spin;
      if (kind !== null) return { kind, step: index };
    }
    return null;
  }

  /** Start the visit's steps, each at its own time from now. */
  private begin(windowId: string): void {
    const generation = (this.generation += 1);
    this.visit = { kind: "visiting", windowId, stepIndex: 0 };
    this.steps.forEach((step, stepIndex) => {
      if (stepIndex === 0) return;
      this.schedule(() => {
        if (generation !== this.generation) return;
        this.visit = { kind: "visiting", windowId, stepIndex };
        this.deps.redraw();
      }, step.atMs);
    });
    this.schedule(() => {
      if (generation === this.generation) this.end();
    }, VISIT_MS);
  }

  /** The window slides into place with no visit, and is drawn as usual once it has. */
  private slideAlone(windowId: string): void {
    const generation = (this.generation += 1);
    this.visit = { kind: "sliding", windowId };
    this.schedule(() => {
      if (generation === this.generation) this.end();
    }, WINDOW_SLIDE_MS);
  }
}

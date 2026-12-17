import { describe, expect, it } from "vitest";
import {
  AvatarVisit,
  CHECKLIST_VISIT_LINES,
  EXPECTED_WINDOW_WAIT_MS,
  VISIT_MS,
  WINDOW_SIZE_WAIT_MS,
  WINDOW_SLIDE_MS,
  visitBlocker,
} from "./avatarVisit";
import type { VisitBlocker, VisitConditions, VisitFrame } from "./avatarVisit";

const CHECKLIST_APPS: ReadonlySet<string> = new Set(["onboarding_checklist"]);
const [FIRST_LINE, SECOND_LINE] = CHECKLIST_VISIT_LINES;

/** A clock the test moves by hand: callbacks run in the order they fall due as it passes them. */
class FakeClock {
  private now = 0;
  private queue: { dueAt: number; order: number; callback: () => void }[] = [];
  private scheduledCount = 0;

  readonly schedule = (callback: () => void, delayMs: number): void => {
    this.queue.push({ dueAt: this.now + delayMs, order: (this.scheduledCount += 1), callback });
  };

  advance(ms: number): void {
    const until = this.now + ms;
    for (;;) {
      this.queue.sort((a, b) => a.dueAt - b.dueAt || a.order - b.order);
      const next = this.queue[0];
      if (next === undefined || next.dueAt > until) break;
      this.queue.shift();
      this.now = next.dueAt;
      next.callback();
    }
    this.now = until;
  }

  pendingCount(): number {
    return this.queue.length;
  }
}

/** A visit over a fake desktop the test changes, the way the shell's App drives it: each redraw checks it against
 *  ``blocker`` and reads its frame. */
function harness(options: { isMotionWelcome?: boolean; shown?: string[] } = {}) {
  const clock = new FakeClock();
  const desktop = { shown: options.shown ?? [], sized: new Set<string>() };
  let isMotionWelcome = options.isMotionWelcome ?? true;
  let blocker: VisitBlocker | null = null;
  const frames: (VisitFrame | null)[] = [];
  const visit = new AvatarVisit({
    shownWindowsOf: () => desktop.shown,
    isWindowSized: (windowId) => desktop.sized.has(windowId),
    isMotionWelcome: () => isMotionWelcome,
    redraw: () => draw(),
    schedule: clock.schedule,
  });
  const draw = (): VisitFrame | null => {
    visit.check(blocker);
    const frame = visit.frame();
    frames.push(frame);
    return frame;
  };
  /** The checklist window comes on screen, the store tells the visit, and the desktop is drawn. */
  const arrive = (windowId = "w-checklist"): VisitFrame | null => {
    desktop.shown = [...desktop.shown, windowId];
    visit.noteDesktop();
    return draw();
  };
  return {
    clock,
    desktop,
    visit,
    frames,
    draw,
    arrive,
    setBlocker: (next: VisitBlocker | null) => (blocker = next),
    setMotionWelcome: (next: boolean) => (isMotionWelcome = next),
  };
}

/** Let the show's promise settle. */
function settle(): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, 0));
}

/** A frame of the visit, filled in from the defaults: the window drawn as usual, the avatar home and still, and no
 *  bubble. */
function frameOf(change: Partial<VisitFrame>): VisitFrame {
  return { windowId: "w-checklist", window: null, isAvatarAway: false, spin: null, line: null, ...change };
}

/** Arm a visit for the checklist and have its window arrive and size itself, starting the visit. */
async function startedVisit() {
  const h = harness();
  h.visit.expect(CHECKLIST_APPS, Promise.resolve(["w-checklist"]));
  h.arrive();
  h.desktop.sized.add("w-checklist");
  h.draw();
  await settle();
  return h;
}

describe("visitBlocker", () => {
  const CLEAR: VisitConditions = {
    isWindowShown: true,
    isMotionWelcome: true,
    isDocumentVisible: true,
    isAvatarFloatingCharacter: true,
    isAvatarHeld: false,
    isAvatarFlying: false,
    isTourShowing: false,
    isGestureUnderWay: false,
    doesVisitFit: true,
  };

  it("lets the visit go ahead with nothing in its way", () => {
    expect(visitBlocker(CLEAR)).toBeNull();
  });
  it.each<[Partial<VisitConditions>, VisitBlocker]>([
    [{ isWindowShown: false }, "window-not-shown"],
    [{ isMotionWelcome: false }, "motion-not-welcome"],
    [{ isDocumentVisible: false }, "document-hidden"],
    [{ isAvatarFloatingCharacter: false }, "avatar-not-floating-character"],
    [{ isAvatarHeld: true }, "avatar-held"],
    [{ isAvatarFlying: true }, "avatar-flying"],
    [{ isTourShowing: true }, "tour-showing"],
    [{ isGestureUnderWay: true }, "gesture"],
    [{ doesVisitFit: false }, "no-room"],
  ])("is stopped by %o as %s", (change, expected) => {
    expect(visitBlocker({ ...CLEAR, ...change })).toBe(expected);
  });
  it("names a window gone from the screen before anything else, so the visit ends rather than slides", () => {
    expect(visitBlocker({ ...CLEAR, isWindowShown: false, isMotionWelcome: false, doesVisitFit: false })).toBe(
      "window-not-shown",
    );
  });
});

describe("AvatarVisit", () => {
  it("holds a window watched for from the first drawing after it comes on screen", () => {
    const h = harness();
    h.visit.expect(CHECKLIST_APPS, Promise.resolve(["w-checklist"]));
    expect(h.arrive()).toEqual(frameOf({ window: "held" }));
  });

  it("starts once the window's page has said its height, and runs each step at its time from then", async () => {
    const h = harness();
    h.visit.expect(CHECKLIST_APPS, Promise.resolve(["w-checklist"]));
    h.arrive();
    h.clock.advance(400);
    expect(h.draw()).toEqual(frameOf({ window: "held" }));
    h.desktop.sized.add("w-checklist");
    const started = h.draw();
    await settle();
    expect(started).toEqual(frameOf({ window: "held", spin: { kind: "out", step: 0 } }));

    const at = (ms: number): VisitFrame | null => {
      h.clock.advance(ms);
      return h.visit.frame();
    };
    // Each step comes exactly at its time: the frame just before it is the step before's.
    expect(at(289)).toEqual(started);
    expect(at(1)).toEqual(frameOf({ window: "held", isAvatarAway: true, spin: { kind: "out", step: 0 } }));
    expect(at(39)?.window).toBe("held");
    expect(at(1)).toEqual(frameOf({ window: "sliding", isAvatarAway: true, spin: { kind: "in", step: 2 } }));
    expect(at(529)?.line).toBeNull();
    expect(at(1)).toEqual(frameOf({ isAvatarAway: true, spin: { kind: "in", step: 2 }, line: FIRST_LINE }));
    expect(at(2299)?.line).toBe(FIRST_LINE);
    expect(at(1)?.line).toBe(SECOND_LINE);
    expect(at(1299)?.line).toBe(SECOND_LINE);
    expect(at(1)).toEqual(frameOf({ isAvatarAway: true, spin: { kind: "in", step: 2 }, line: null }));
    expect(at(199)?.spin).toEqual({ kind: "in", step: 2 });
    expect(at(1)).toEqual(frameOf({ isAvatarAway: true, spin: { kind: "out", step: 6 } }));
    expect(at(289)?.isAvatarAway).toBe(true);
    expect(at(1)).toEqual(frameOf({ spin: { kind: "out", step: 6 } }));
    expect(at(39)?.spin).toEqual({ kind: "out", step: 6 });
    expect(at(1)).toEqual(frameOf({ spin: { kind: "in", step: 8 } }));
    // Over once the shadow's return has run its 520 ms at home, so the end cancels nothing still to draw.
    expect(at(519)).not.toBeNull();
    expect(at(1)).toBeNull();
    expect(h.clock.pendingCount()).toBe(0);
    expect(h.visit.isActive()).toBe(false);
  });

  it("lasts as long as the prototype's entrance, the shadow's return at home included", () => {
    expect(VISIT_MS).toBe(5510);
  });

  it("starts anyway once the window has waited WINDOW_SIZE_WAIT_MS for its page to say its height", () => {
    const h = harness();
    h.visit.expect(CHECKLIST_APPS, Promise.resolve(["w-checklist"]));
    h.arrive();
    h.clock.advance(WINDOW_SIZE_WAIT_MS - 1);
    expect(h.frames[h.frames.length - 1]).toEqual(frameOf({ window: "held" }));
    h.clock.advance(1);
    expect(h.frames[h.frames.length - 1]).toEqual(frameOf({ window: "held", spin: { kind: "out", step: 0 } }));
  });

  it("slides the window in alone, once its page has said its height, when the visit cannot start", () => {
    for (const blocker of ["no-room", "avatar-held", "avatar-not-floating-character", "tour-showing"] as const) {
      const h = harness();
      h.visit.expect(CHECKLIST_APPS, Promise.resolve(["w-checklist"]));
      h.setBlocker(blocker);
      expect(h.arrive(), blocker).toEqual(frameOf({ window: "held" }));
      h.desktop.sized.add("w-checklist");
      expect(h.draw(), blocker).toEqual(frameOf({ window: "sliding" }));
      h.clock.advance(WINDOW_SLIDE_MS - 1);
      expect(h.visit.frame(), blocker).toEqual(frameOf({ window: "sliding" }));
      h.clock.advance(1);
      expect(h.visit.frame(), blocker).toBeNull();
      h.clock.advance(VISIT_MS);
      expect(h.frames[h.frames.length - 1], blocker).toBeNull();
    }
  });

  it("slides the window in alone once the hold's wait is over when its page never says its height", () => {
    const h = harness();
    h.visit.expect(CHECKLIST_APPS, Promise.resolve(["w-checklist"]));
    h.setBlocker("avatar-not-floating-character");
    h.arrive();
    h.clock.advance(WINDOW_SIZE_WAIT_MS - 1);
    expect(h.draw()).toEqual(frameOf({ window: "held" }));
    h.clock.advance(1);
    expect(h.visit.frame()).toEqual(frameOf({ window: "sliding" }));
  });

  it("holds nothing and runs nothing where motion is not welcome", async () => {
    const h = harness({ isMotionWelcome: false });
    h.visit.expect(CHECKLIST_APPS, Promise.resolve(["w-checklist"]));
    expect(h.arrive()).toBeNull();
    await settle();
    h.clock.advance(VISIT_MS);
    expect(h.frames.every((frame) => frame === null)).toBe(true);
    expect(h.clock.pendingCount()).toBe(0);
  });

  it("holds nothing when motion stopped being welcome between the show and the window's coming", () => {
    const h = harness();
    h.visit.expect(CHECKLIST_APPS, Promise.resolve(["w-checklist"]));
    h.setMotionWelcome(false);
    expect(h.arrive()).toBeNull();
  });

  it("never visits a window that was already on screen when the show was asked for", () => {
    const h = harness({ shown: ["w-checklist"] });
    h.visit.expect(CHECKLIST_APPS, Promise.resolve(["w-checklist"]));
    h.visit.noteDesktop();
    expect(h.draw()).toBeNull();
  });

  it("stops watching once the show only raised a window already on screen, so putting it away and back is no visit", async () => {
    const h = harness({ shown: ["w-checklist"] });
    h.visit.expect(CHECKLIST_APPS, Promise.resolve(["w-checklist"]));
    await settle();
    h.desktop.shown = [];
    h.visit.noteDesktop();
    expect(h.arrive()).toBeNull();
  });

  it("visits a minimized window the show brings on screen, as one that was not on it", () => {
    // Minimized, the window is not among those shown when the show is asked for; it comes as the show restores it.
    const h = harness({ shown: [] });
    h.visit.expect(CHECKLIST_APPS, Promise.resolve(["w-checklist"]));
    expect(h.arrive()).toEqual(frameOf({ window: "held" }));
  });

  it("stops watching when the show shows nothing, or fails", async () => {
    for (const shown of [() => Promise.resolve([]), () => Promise.reject(new Error("relay down"))]) {
      const h = harness();
      h.visit.expect(CHECKLIST_APPS, shown());
      await settle();
      expect(h.arrive()).toBeNull();
    }
  });

  it("stops watching EXPECTED_WINDOW_WAIT_MS after the show when the window has not come", async () => {
    const h = harness();
    h.visit.expect(CHECKLIST_APPS, Promise.resolve(["w-checklist"]));
    await settle();
    h.clock.advance(EXPECTED_WINDOW_WAIT_MS - 1);
    h.visit.noteDesktop();
    expect(h.visit.frame()).toBeNull();
    h.clock.advance(1);
    expect(h.arrive()).toBeNull();
  });

  it("visits only once per watch", async () => {
    const h = await startedVisit();
    h.clock.advance(VISIT_MS);
    expect(h.visit.frame()).toBeNull();
    expect(h.arrive("w-checklist-2")).toBeNull();
  });

  describe("ends with nothing left to run, the avatar home at once with no spin", () => {
    /** After the visit ends, nothing it scheduled changes the drawing again. */
    function expectIdleForGood(h: ReturnType<typeof harness>): void {
      expect(h.visit.frame()).toBeNull();
      expect(h.visit.isActive()).toBe(false);
      const drawnBefore = h.frames.length;
      h.clock.advance(VISIT_MS);
      expect(h.visit.frame()).toBeNull();
      expect(h.frames.slice(drawnBefore).every((frame) => frame === null)).toBe(true);
    }

    it("when something gets in its way, such as a tour card", async () => {
      const h = await startedVisit();
      h.clock.advance(1000);
      h.setBlocker("tour-showing");
      expect(h.draw()).toBeNull();
      expectIdleForGood(h);
    });

    it("when the window leaves the screen, even while it is still held", () => {
      const h = harness();
      h.visit.expect(CHECKLIST_APPS, Promise.resolve(["w-checklist"]));
      h.arrive();
      h.setBlocker("window-not-shown");
      expect(h.draw()).toBeNull();
      expectIdleForGood(h);
    });

    it("when motion stops being welcome while the window is held", () => {
      const h = harness();
      h.visit.expect(CHECKLIST_APPS, Promise.resolve(["w-checklist"]));
      h.arrive();
      h.setBlocker("motion-not-welcome");
      expect(h.draw()).toBeNull();
      expectIdleForGood(h);
    });

    it("when the window leaves the screen as it slides in alone", () => {
      const h = harness();
      h.visit.expect(CHECKLIST_APPS, Promise.resolve(["w-checklist"]));
      h.setBlocker("no-room");
      h.arrive();
      h.desktop.sized.add("w-checklist");
      expect(h.draw()).toEqual(frameOf({ window: "sliding" }));
      h.setBlocker("window-not-shown");
      expect(h.draw()).toBeNull();
      expectIdleForGood(h);
    });

    it("when something gets in its way at once, as a press or a flight does", async () => {
      const h = await startedVisit();
      h.clock.advance(3000);
      const drawnBefore = h.frames.length;
      h.visit.interrupt();
      expect(h.frames.length).toBe(drawnBefore + 1);
      expectIdleForGood(h);
    });

    it("when it has run its course", async () => {
      const h = await startedVisit();
      h.clock.advance(VISIT_MS);
      expectIdleForGood(h);
    });
  });

  describe("when something gets in its way at once, as a press does, before it has started", () => {
    it("keeps the window held until its page has said its height, and then slides it in alone", () => {
      const h = harness();
      h.visit.expect(CHECKLIST_APPS, Promise.resolve(["w-checklist"]));
      h.arrive();
      h.visit.interrupt();
      expect(h.draw()).toEqual(frameOf({ window: "held" }));
      h.desktop.sized.add("w-checklist");
      expect(h.draw()).toEqual(frameOf({ window: "sliding" }));
      h.clock.advance(WINDOW_SLIDE_MS);
      expect(h.visit.frame()).toBeNull();
      h.clock.advance(VISIT_MS);
      expect(h.frames.every((frame) => frame === null || frame.spin === null)).toBe(true);
    });

    it("slides it in alone once the hold's wait is over when its page never says its height", () => {
      const h = harness();
      h.visit.expect(CHECKLIST_APPS, Promise.resolve(["w-checklist"]));
      h.arrive();
      h.visit.interrupt();
      h.clock.advance(WINDOW_SIZE_WAIT_MS);
      expect(h.visit.frame()).toEqual(frameOf({ window: "sliding" }));
    });

    it("lets a window already sliding in alone go on", () => {
      const h = harness();
      h.visit.expect(CHECKLIST_APPS, Promise.resolve(["w-checklist"]));
      h.setBlocker("no-room");
      h.arrive();
      h.desktop.sized.add("w-checklist");
      h.draw();
      h.visit.interrupt();
      expect(h.draw()).toEqual(frameOf({ window: "sliding" }));
      h.clock.advance(WINDOW_SLIDE_MS);
      expect(h.visit.frame()).toBeNull();
    });
  });
});

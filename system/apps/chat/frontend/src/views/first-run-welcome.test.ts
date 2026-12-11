// @vitest-environment jsdom
import m from "mithril";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// vi.mock factories are hoisted above module scope, so what they close over comes from vi.hoisted.
const mocks = vi.hoisted(() => ({
  // Null leaves the answer to the page's own document.
  isWelcomeUnanswered: true as boolean | null,
  hasSpoken: false as boolean | null,
  isTranscriptLoaded: true,
  areAccountsLoaded: true,
  isProviderPageUp: false,
  events: [] as unknown[],
  reportAvatarHold: vi.fn(),
  askAvatarFlight: vi.fn(),
  motion: {
    matches: false,
    listeners: [] as Array<() => void>,
    addEventListener(_type: string, listener: () => void): void {
      this.listeners.push(listener);
    },
  },
}));

vi.mock("../document-meta", async (importOriginal) => {
  const original = await importOriginal<typeof import("../document-meta")>();
  return { ...original, isWelcomeUnanswered: () => mocks.isWelcomeUnanswered ?? original.isWelcomeUnanswered() };
});
vi.mock("../models/Response", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../models/Response")>()),
  getEventsForChat: () => mocks.events,
  isTranscriptLoaded: () => mocks.isTranscriptLoaded,
}));
vi.mock("../models/Providers", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../models/Providers")>()),
  areAccountsLoaded: () => mocks.areAccountsLoaded,
  isFirstRunProviderPageUp: () => mocks.isProviderPageUp,
}));
vi.mock("./last-reply", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./last-reply")>()),
  hasUserMessage: () => mocks.hasSpoken,
}));
vi.mock("../shell", () => ({ reportAvatarHold: mocks.reportAvatarHold, askAvatarFlight: mocks.askAvatarFlight }));

import { hasReceivedChatList } from "../models/Chats";
import {
  hasWelcomePlayed,
  isWelcomeComingIn,
  resetFirstRunWelcomeForTests,
  welcomePhase,
  welcomeStage,
} from "../models/FirstRunWelcome";
import type { WelcomeCue } from "../models/FirstRunWelcome";
import { assistantMessageFixture } from "../models/transcriptEventFixture";
import { welcomeCueAtMs } from "../models/welcomeTimelineFixture";
import { followFirstRunWelcome, welcomeStaging } from "./first-run-welcome";
import type { StretchStaging } from "./machine-bubbles";
import type { WelcomeCharacterAttrs } from "./WelcomeCharacter";

const CHAT = "agent-first-run";
const WELCOME = [`${CHAT}:seed:0`, `${CHAT}:seed:1`, `${CHAT}:seed:2`];

function cueAt(kind: WelcomeCue["kind"], nth = 0): number {
  return welcomeCueAtMs(WELCOME.length, kind, nth);
}

function expectNothingDrawn(staging: StretchStaging | null): void {
  expect(staging).toMatchObject({ isNameShown: false, isFaceShown: false });
  expect(WELCOME.map((eventId) => staging?.partClass(eventId))).toEqual(["invisible", "invisible", "invisible"]);
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.spyOn(m, "redraw").mockImplementation(() => undefined);
  vi.stubGlobal(
    "matchMedia",
    vi.fn(() => mocks.motion),
  );
  resetFirstRunWelcomeForTests();
  localStorage.clear();
  Object.assign(mocks, {
    isWelcomeUnanswered: true,
    hasSpoken: false,
    isTranscriptLoaded: true,
    areAccountsLoaded: true,
    isProviderPageUp: false,
    events: WELCOME.map((eventId, index) => assistantMessageFixture(eventId, `message ${index}`)),
  });
  mocks.motion.matches = false;
  mocks.motion.listeners = [];
  mocks.reportAvatarHold.mockReset();
  mocks.askAvatarFlight.mockReset();
});

afterEach(() => {
  resetFirstRunWelcomeForTests();
  document.head.replaceChildren();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("following the first-run welcome", () => {
  it("keeps the suggestions waiting from the first draw that finds the welcome chat unspoken in", () => {
    mocks.isProviderPageUp = true;
    followFirstRunWelcome(CHAT, true);
    expect(isWelcomeComingIn(CHAT)).toBe(true);
    expect(welcomePhase(CHAT)).toBe("held");
    expect(hasWelcomePlayed(CHAT)).toBe(false);
  });

  it("plays the agent's messages once the user can see them", () => {
    mocks.isProviderPageUp = true;
    mocks.areAccountsLoaded = false;
    mocks.isTranscriptLoaded = false;
    followFirstRunWelcome(CHAT, false);
    mocks.isProviderPageUp = false;
    followFirstRunWelcome(CHAT, false);
    mocks.areAccountsLoaded = true;
    followFirstRunWelcome(CHAT, false);
    mocks.isTranscriptLoaded = true;
    followFirstRunWelcome(CHAT, false);
    expect(welcomePhase(CHAT)).toBe("held");

    followFirstRunWelcome(CHAT, true);
    expect(welcomePhase(CHAT)).toBe("playing");
    expect(welcomeStage(CHAT)?.eventIds).toEqual(WELCOME);
    expect(isWelcomeComingIn(CHAT)).toBe(true);
  });

  it("waits for a transcript that has not loaded, where a chat awaiting its first send already reads as unspoken in", () => {
    const welcome = mocks.events;
    mocks.isTranscriptLoaded = false;
    mocks.events = [];
    followFirstRunWelcome(CHAT, true);
    expect(welcomePhase(CHAT)).toBe("held");
    expect(hasWelcomePlayed(CHAT)).toBe(false);

    mocks.isTranscriptLoaded = true;
    mocks.events = welcome;
    followFirstRunWelcome(CHAT, true);
    expect(welcomePhase(CHAT)).toBe("playing");
    expect(welcomeStage(CHAT)?.eventIds).toEqual(WELCOME);
  });

  it("starts its clock only once the provider page is off the chat", () => {
    mocks.isProviderPageUp = true;
    followFirstRunWelcome(CHAT, true);
    vi.advanceTimersByTime(cueAt("end"));
    expect(welcomePhase(CHAT)).toBe("held");
    expect(hasWelcomePlayed(CHAT)).toBe(false);

    mocks.isProviderPageUp = false;
    followFirstRunWelcome(CHAT, true);
    vi.advanceTimersByTime(cueAt("move") - 1);
    expect(welcomeStage(CHAT)?.move).toBeNull();
    vi.advanceTimersByTime(1);
    expect(welcomeStage(CHAT)?.move?.spot).toEqual({ kind: "middle" });
  });

  it("leaves alone a chat that is not the welcome chat, one not yet loaded, and one spoken in", () => {
    mocks.isWelcomeUnanswered = false;
    followFirstRunWelcome(CHAT, true);
    expect(welcomePhase(CHAT)).toBe("none");

    mocks.isWelcomeUnanswered = true;
    mocks.hasSpoken = null;
    followFirstRunWelcome(CHAT, true);
    expect(welcomePhase(CHAT)).toBe("none");

    mocks.hasSpoken = true;
    followFirstRunWelcome(CHAT, true);
    expect(welcomePhase(CHAT)).toBe("over");
    expect(isWelcomeComingIn(CHAT)).toBe(false);
  });

  it("does not play again on a page that finds it played", () => {
    followFirstRunWelcome(CHAT, true);
    resetFirstRunWelcomeForTests();

    followFirstRunWelcome(CHAT, true);
    expect(welcomePhase(CHAT)).toBe("over");
    expect(welcomeStage(CHAT)).toBeNull();
    expect(isWelcomeComingIn(CHAT)).toBe(false);
  });

  it("does not play on a page that was holding it when another page of the browser played it", async () => {
    followFirstRunWelcome(CHAT, false);
    expect(welcomePhase(CHAT)).toBe("held");

    // The other page: a second copy of the modules, over the same storage.
    vi.resetModules();
    const otherPage = await import("./first-run-welcome");
    otherPage.followFirstRunWelcome(CHAT, true);
    expect(hasWelcomePlayed(CHAT)).toBe(true);

    followFirstRunWelcome(CHAT, true);
    expect(welcomePhase(CHAT)).toBe("over");
    expect(welcomeStage(CHAT)).toBeNull();
    expect(isWelcomeComingIn(CHAT)).toBe(false);
  });

  it("does not play under reduced motion, never keeps the suggestions waiting, and is not owed later", () => {
    mocks.motion.matches = true;
    followFirstRunWelcome(CHAT, true);
    expect(welcomePhase(CHAT)).toBe("over");
    expect(isWelcomeComingIn(CHAT)).toBe(false);
    expect(hasWelcomePlayed(CHAT)).toBe(true);

    mocks.motion.matches = false;
    followFirstRunWelcome(CHAT, true);
    expect(welcomeStage(CHAT)).toBeNull();
  });

  it("ends at once when the user sends a message while it plays", () => {
    followFirstRunWelcome(CHAT, true);
    vi.advanceTimersByTime(cueAt("show"));
    mocks.hasSpoken = true;
    followFirstRunWelcome(CHAT, true);
    expect(welcomeStage(CHAT)).toBeNull();
    expect(isWelcomeComingIn(CHAT)).toBe(false);
  });

  it("ends at once when reduced motion is turned on while it plays", () => {
    followFirstRunWelcome(CHAT, true);
    vi.advanceTimersByTime(cueAt("show"));
    mocks.motion.matches = true;
    followFirstRunWelcome(CHAT, true);
    expect(welcomeStage(CHAT)).toBeNull();
    expect(isWelcomeComingIn(CHAT)).toBe(false);
  });

  it("only reads the motion preference as it follows a welcome: the page watches it, and is drawn again when it changes", async () => {
    // A copy of the module that has followed nothing yet, so a listener it registered on its first read would show.
    vi.resetModules();
    const fresh = await import("./first-run-welcome");
    fresh.followFirstRunWelcome(CHAT, true);
    expect(mocks.motion.listeners).toEqual([]);

    fresh.watchMotionPreference();
    vi.mocked(m.redraw).mockClear();
    for (const listener of mocks.motion.listeners) listener();
    expect(m.redraw).toHaveBeenCalledTimes(1);
  });

  it("ends a welcome chat with nothing of the agent's to bring in, and lets the suggestions rise", () => {
    mocks.events = [];
    followFirstRunWelcome(CHAT, true);
    expect(welcomePhase(CHAT)).toBe("over");
    expect(isWelcomeComingIn(CHAT)).toBe(false);
  });
});

describe("staging the welcome's stretch", () => {
  it("draws nothing of a held welcome before the page has read its accounts, nor as it then starts to play", () => {
    mocks.areAccountsLoaded = false;
    followFirstRunWelcome(CHAT, true);
    expect(welcomePhase(CHAT)).toBe("held");
    const held = welcomeStaging(CHAT, WELCOME[0], true);
    expectNothingDrawn(held);
    expect(held?.overlay).toBeNull();

    mocks.areAccountsLoaded = true;
    followFirstRunWelcome(CHAT, true);
    expect(welcomePhase(CHAT)).toBe("playing");
    expectNothingDrawn(welcomeStaging(CHAT, WELCOME[0], true));
  });

  it("draws nothing of the welcome on a page the chat list has not reached, which goes by its own document", () => {
    mocks.isWelcomeUnanswered = null;
    document.head.append(
      Object.assign(document.createElement("meta"), { name: "system-interface-chat-welcome", content: "true" }),
    );
    expect(hasReceivedChatList()).toBe(false);

    mocks.areAccountsLoaded = false;
    followFirstRunWelcome(CHAT, true);
    expect(welcomePhase(CHAT)).toBe("held");
    expectNothingDrawn(welcomeStaging(CHAT, WELCOME[0], true));

    mocks.areAccountsLoaded = true;
    followFirstRunWelcome(CHAT, true);
    expect(welcomePhase(CHAT)).toBe("playing");
    expectNothingDrawn(welcomeStaging(CHAT, WELCOME[0], true));
  });

  it("draws a held welcome whole once the accounts are read, for a viewer the provider page does not cover", () => {
    mocks.areAccountsLoaded = false;
    followFirstRunWelcome(CHAT, true);
    mocks.areAccountsLoaded = true;
    mocks.isProviderPageUp = true;
    followFirstRunWelcome(CHAT, true);
    expect(welcomePhase(CHAT)).toBe("held");
    expect(welcomeStaging(CHAT, WELCOME[0], true)).toBeNull();
  });

  it("draws nothing of a welcome held while the chat is off screen, so it is not seen whole as the chat is shown", () => {
    followFirstRunWelcome(CHAT, false);
    expect(welcomePhase(CHAT)).toBe("held");
    expect(welcomeStaging(CHAT, WELCOME[0], false)).toMatchObject({ isNameShown: false, isFaceShown: false });
    expect(welcomeStaging(CHAT, WELCOME[0], false)?.partClass(WELCOME[0])).toBe("invisible");
  });

  it("draws every other stretch, and every stretch once the welcome is over, as usual", () => {
    expect(welcomeStaging(CHAT, WELCOME[0], true)).toBeNull();
    followFirstRunWelcome(CHAT, true);
    expect(welcomeStaging(CHAT, "some-other-event", true)).toBeNull();
    expect(welcomeStaging(CHAT, WELCOME[0], true)).not.toBeNull();
    vi.advanceTimersByTime(cueAt("end"));
    expect(welcomeStaging(CHAT, WELCOME[0], true)).toBeNull();
  });

  it("keeps the messages not yet in unseen in their places, fades in those that are, and leaves anything else", () => {
    followFirstRunWelcome(CHAT, true);
    vi.advanceTimersByTime(cueAt("show", 1));
    const staging = welcomeStaging(CHAT, WELCOME[0], true);
    expect(WELCOME.map((eventId) => staging?.partClass(eventId))).toEqual([
      "welcome-message--arriving",
      "welcome-message--arriving",
      "invisible",
    ]);
    expect(staging?.partClass(null)).toBe("");
    expect(staging?.partClass("follow-up")).toBe("");
  });

  it("holds the name back until the character first lands, and the face until it hands over", () => {
    followFirstRunWelcome(CHAT, true);
    vi.advanceTimersByTime(cueAt("land") - 1);
    expect(welcomeStaging(CHAT, WELCOME[0], true)).toMatchObject({ isNameShown: false, isFaceShown: false });
    vi.advanceTimersByTime(1);
    expect(welcomeStaging(CHAT, WELCOME[0], true)).toMatchObject({ isNameShown: true, isFaceShown: false });
    vi.advanceTimersByTime(cueAt("hand-over") - cueAt("land"));
    expect(welcomeStaging(CHAT, WELCOME[0], true)).toMatchObject({ isNameShown: true, isFaceShown: true });
  });
});

describe("what the page tells the shell of the welcome", () => {
  const BOX = { left: 32, top: 222, width: 19.2, height: 19.2 };

  /** What the page last told the shell of holding the avatar; null before it told anything. */
  function lastHold(): boolean | null {
    const calls = mocks.reportAvatarHold.mock.calls;
    return calls.length === 0 ? null : (calls[calls.length - 1][0] as boolean);
  }

  /** Tell the welcome, as its character does, where the character leaves from. */
  function leaveFrom(box: typeof BOX | null): void {
    const overlay = welcomeStaging(CHAT, WELCOME[0], true)?.overlay as m.Vnode<WelcomeCharacterAttrs>;
    overlay.attrs.onLeave(box);
  }

  it("holds the avatar on screen from the first draw, before the transcript or the provider page lets it play", () => {
    mocks.hasSpoken = null;
    mocks.isTranscriptLoaded = false;
    followFirstRunWelcome(CHAT, true);
    expect(lastHold()).toBe(true);

    mocks.hasSpoken = false;
    mocks.isTranscriptLoaded = true;
    mocks.isProviderPageUp = true;
    followFirstRunWelcome(CHAT, true);
    expect(welcomePhase(CHAT)).toBe("held");
    expect(lastHold()).toBe(true);

    mocks.isProviderPageUp = false;
    followFirstRunWelcome(CHAT, true);
    expect(welcomePhase(CHAT)).toBe("playing");
    expect(lastHold()).toBe(true);

    vi.advanceTimersByTime(cueAt("end"));
    followFirstRunWelcome(CHAT, true);
    expect(lastHold()).toBe(false);
  });

  it("holds nothing for a welcome still to play while the chat is off screen", () => {
    mocks.hasSpoken = null;
    followFirstRunWelcome(CHAT, false);
    expect(lastHold()).toBe(false);

    mocks.hasSpoken = false;
    followFirstRunWelcome(CHAT, false);
    expect(welcomePhase(CHAT)).toBe("held");
    expect(lastHold()).toBe(false);

    followFirstRunWelcome(CHAT, true);
    expect(lastHold()).toBe(true);
  });

  it("lets go as soon as the transcript says someone has spoken", () => {
    mocks.hasSpoken = null;
    followFirstRunWelcome(CHAT, true);
    expect(lastHold()).toBe(true);

    mocks.hasSpoken = true;
    followFirstRunWelcome(CHAT, true);
    expect(lastHold()).toBe(false);
  });

  it("holds nothing in a chat that is not the welcome chat, one that played, or under reduced motion", () => {
    mocks.hasSpoken = null;
    mocks.isWelcomeUnanswered = false;
    followFirstRunWelcome(CHAT, true);
    expect(lastHold()).toBe(false);

    mocks.isWelcomeUnanswered = true;
    mocks.motion.matches = true;
    followFirstRunWelcome(CHAT, true);
    expect(lastHold()).toBe(false);
  });

  it("holds nothing on a page that finds the welcome played", () => {
    followFirstRunWelcome(CHAT, true);
    resetFirstRunWelcomeForTests();
    mocks.reportAvatarHold.mockReset();

    mocks.hasSpoken = null;
    followFirstRunWelcome(CHAT, true);
    expect(lastHold()).toBe(false);
  });

  it("asks the shell to fly the character from where it leaves, and lets it go with the shell when it is taken", () => {
    followFirstRunWelcome(CHAT, true);
    vi.advanceTimersByTime(cueAt("leave"));
    leaveFrom(BOX);
    expect(mocks.askAvatarFlight).toHaveBeenCalledTimes(1);
    const [box, onAnswer] = mocks.askAvatarFlight.mock.calls[0] as [typeof BOX, (isTaken: boolean) => void];
    expect(box).toEqual(BOX);
    expect(welcomeStage(CHAT)?.isFlown).toBe(false);

    // No draw follows: the shell hears it as the character is taken.
    onAnswer(true);
    expect(welcomeStage(CHAT)?.isFlown).toBe(true);
    expect(lastHold()).toBe(false);
  });

  it("lets go of the avatar once the welcome is over, though the page is not drawn again", () => {
    followFirstRunWelcome(CHAT, true);
    vi.advanceTimersByTime(cueAt("end") - 1);
    expect(lastHold()).toBe(true);
    vi.advanceTimersByTime(1);
    expect(lastHold()).toBe(false);
  });

  it("slides the character back when the shell does not take it", () => {
    followFirstRunWelcome(CHAT, true);
    vi.advanceTimersByTime(cueAt("leave"));
    leaveFrom(BOX);
    const [, onAnswer] = mocks.askAvatarFlight.mock.calls[0] as [typeof BOX, (isTaken: boolean) => void];

    onAnswer(false);
    expect(welcomeStage(CHAT)).toMatchObject({ isFlown: false, move: { spot: { kind: "seat", index: 0 } } });
  });

  it("slides it back without asking when it is drawn nowhere", () => {
    followFirstRunWelcome(CHAT, true);
    vi.advanceTimersByTime(cueAt("leave"));
    leaveFrom(null);

    expect(mocks.askAvatarFlight).not.toHaveBeenCalled();
    expect(welcomeStage(CHAT)?.move).toMatchObject({ spot: { kind: "seat", index: 0 }, motion: "slide" });
  });

  it("asks the shell once, whatever else draws the character and says where it leaves", () => {
    followFirstRunWelcome(CHAT, true);
    vi.advanceTimersByTime(cueAt("leave"));
    leaveFrom(BOX);
    leaveFrom(BOX);
    leaveFrom(null);

    expect(mocks.askAvatarFlight).toHaveBeenCalledTimes(1);
    expect(welcomeStage(CHAT)?.move?.spot).toEqual({ kind: "seat", index: 2 });
  });

  it("asks nothing once the welcome has sent the character back itself", () => {
    followFirstRunWelcome(CHAT, true);
    vi.advanceTimersByTime(cueAt("depart"));
    leaveFrom(BOX);

    expect(mocks.askAvatarFlight).not.toHaveBeenCalled();
  });
});

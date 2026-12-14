// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import m from "mithril";

vi.mock("@imbue/workspace-ui/src/base-path", () => ({ apiUrl: (path: string) => path }));
// The real listeners, wrapped so a test can see which function was registered and which was taken off.
vi.mock("../models/Response", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../models/Response")>();
  return {
    ...actual,
    addMessageSentListener: vi.fn(actual.addMessageSentListener),
    removeMessageSentListener: vi.fn(actual.removeMessageSentListener),
  };
});

import { DEFAULT_CHAT_SETTINGS, resetChatSettingsForTests } from "../models/ChatSettings";
import { hasSeenLoungeHint, resetLoungeHintsForTests } from "../models/loungeHints";
import { addMessageSentListener, announceMessageSent, removeMessageSentListener } from "../models/Response";
import { LOUNGE_COMPOSER_HINT_TEXT, showLoungeComposerHintOnce } from "./LoungeHint";
import { PICKER_SEND_HINT_TEXT, showPickerSendHintOnce } from "./PickerSendHint";

const LOUNGE = { kind: "room", title: "Lounge" };

async function settle(): Promise<void> {
  for (let turn = 0; turn < 6; turn++) await Promise.resolve();
}

function hintTexts(): (string | null)[] {
  return [...document.querySelectorAll(".coach-mark-text")].map((text) => text.textContent);
}

function pressGotIt(): void {
  document.querySelector<HTMLButtonElement>(".coach-mark-dismiss")?.click();
}

function mountComposer(): HTMLTextAreaElement {
  const textbox = document.createElement("textarea");
  textbox.className = "message-input-textbox";
  const sendButton = document.createElement("button");
  sendButton.className = "message-input-send-button";
  document.body.append(textbox, sendButton);
  return textbox;
}

beforeEach(() => {
  window.localStorage.clear();
  resetLoungeHintsForTests();
  resetChatSettingsForTests();
  vi.mocked(addMessageSentListener).mockClear();
  vi.mocked(removeMessageSentListener).mockClear();
  // The picker-send hint, which the precedence tests show beside this one, reads the workspace's chat settings.
  vi.spyOn(m, "redraw").mockImplementation(() => undefined);
  vi.spyOn(m, "request").mockImplementation((async () => ({ settings: { ...DEFAULT_CHAT_SETTINGS } })) as never);
});

afterEach(() => {
  pressGotIt();
  document.body.replaceChildren();
  vi.restoreAllMocks();
});

describe("showLoungeComposerHintOnce", () => {
  it("points at the Lounge's composer once its page is shown, and records both hints as seen", () => {
    mountComposer();

    showLoungeComposerHintOnce(LOUNGE, true);

    expect(hintTexts()).toEqual([LOUNGE_COMPOSER_HINT_TEXT]);
    expect(LOUNGE_COMPOSER_HINT_TEXT).toBe(
      "Type @ to mention a person or an agent. An agent only replies when mentioned.",
    );
    expect(hasSeenLoungeHint("composer")).toBe(true);
    // Whoever has the Lounge open has found it: the hint at its row is not owed any more.
    expect(hasSeenLoungeHint("row")).toBe(true);
  });

  it("shows once, on this page or the next one this browser loads", () => {
    mountComposer();
    showLoungeComposerHintOnce(LOUNGE, true);
    showLoungeComposerHintOnce(LOUNGE, true);
    expect(hintTexts()).toHaveLength(1);

    pressGotIt();
    showLoungeComposerHintOnce(LOUNGE, true);
    expect(hintTexts()).toEqual([]);

    resetLoungeHintsForTests();
    showLoungeComposerHintOnce(LOUNGE, true);
    expect(hintTexts()).toEqual([]);
  });

  it("waits for the page to be on screen, recording nothing until then", () => {
    mountComposer();

    showLoungeComposerHintOnce(LOUNGE, false);
    expect(hintTexts()).toEqual([]);
    expect(hasSeenLoungeHint("composer")).toBe(false);
    expect(hasSeenLoungeHint("row")).toBe(false);

    showLoungeComposerHintOnce(LOUNGE, true);
    expect(hintTexts()).toEqual([LOUNGE_COMPOSER_HINT_TEXT]);
  });

  it("shows nothing on a page whose chat is not the Lounge, or is not listed yet", () => {
    mountComposer();

    showLoungeComposerHintOnce({ kind: "room", title: "Planning" }, true);
    showLoungeComposerHintOnce({ kind: "agent", title: "Lounge" }, true);
    showLoungeComposerHintOnce(undefined, true);

    expect(hintTexts()).toEqual([]);
    expect(hasSeenLoungeHint("composer")).toBe(false);
    expect(hasSeenLoungeHint("row")).toBe(false);
  });

  it("records nothing on a page with no composer to point at", () => {
    showLoungeComposerHintOnce(LOUNGE, true);

    expect(hintTexts()).toEqual([]);
    expect(hasSeenLoungeHint("composer")).toBe(false);
  });

  it("goes when the composer is clicked, when something is typed, and when a message is sent", () => {
    const textbox = mountComposer();

    showLoungeComposerHintOnce(LOUNGE, true);
    textbox.click();
    expect(hintTexts()).toEqual([]);

    window.localStorage.clear();
    resetLoungeHintsForTests();
    showLoungeComposerHintOnce(LOUNGE, true);
    expect(hintTexts()).toEqual([LOUNGE_COMPOSER_HINT_TEXT]);
    textbox.dispatchEvent(new Event("input"));
    expect(hintTexts()).toEqual([]);

    window.localStorage.clear();
    resetLoungeHintsForTests();
    showLoungeComposerHintOnce(LOUNGE, true);
    expect(hintTexts()).toEqual([LOUNGE_COMPOSER_HINT_TEXT]);
    announceMessageSent("room-lounge");
    expect(hintTexts()).toEqual([]);
  });

  it("listens for a send and for typing only while it is up", () => {
    const textbox = mountComposer();
    const removeFromTextbox = vi.spyOn(textbox, "removeEventListener");
    showLoungeComposerHintOnce(LOUNGE, true);
    expect(addMessageSentListener).toHaveBeenCalledTimes(1);
    const listener = vi.mocked(addMessageSentListener).mock.calls[0]?.[0];
    expect(removeMessageSentListener).not.toHaveBeenCalled();

    pressGotIt();

    expect(removeMessageSentListener).toHaveBeenCalledTimes(1);
    expect(removeMessageSentListener).toHaveBeenCalledWith(listener);
    expect(removeFromTextbox).toHaveBeenCalledWith("input", expect.any(Function));
  });

  it("does not take the picker-send hint's place, and shows once that one is gone", async () => {
    mountComposer();
    showPickerSendHintOnce();
    await settle();
    expect(hintTexts()).toEqual([PICKER_SEND_HINT_TEXT]);

    showLoungeComposerHintOnce(LOUNGE, true);
    expect(hintTexts()).toEqual([PICKER_SEND_HINT_TEXT]);
    expect(hasSeenLoungeHint("composer")).toBe(false);
    expect(hasSeenLoungeHint("row")).toBe(false);

    pressGotIt();
    showLoungeComposerHintOnce(LOUNGE, true);
    expect(hintTexts()).toEqual([LOUNGE_COMPOSER_HINT_TEXT]);
    expect(hasSeenLoungeHint("composer")).toBe(true);
  });

  it("gives way to a picker-send hint asked for while it is up, having been seen", async () => {
    mountComposer();
    showLoungeComposerHintOnce(LOUNGE, true);
    expect(hintTexts()).toEqual([LOUNGE_COMPOSER_HINT_TEXT]);

    showPickerSendHintOnce();
    await settle();
    expect(hintTexts()).toEqual([PICKER_SEND_HINT_TEXT]);

    pressGotIt();
    showLoungeComposerHintOnce(LOUNGE, true);
    expect(hintTexts()).toEqual([]);
  });
});

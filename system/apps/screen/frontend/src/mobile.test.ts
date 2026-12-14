// @vitest-environment jsdom
/** Which viewers get the phone layout (the Screen is never resized from one, and a small desktop window is not
 *  one), and what the phone's controls send: a one-finger drag as a touch on the Screen, or a pan once zoomed, the
 *  Scroll buttons as wheel steps, Clear field as a chord, Backspace repeating while held, and the text field's text
 *  as key presses once it is submitted and keys reach the Screen. */
import { afterEach, describe, expect, it } from "vitest";

import { PHONE_MEDIA_QUERY, TOUCH_MEDIA_QUERY } from "@imbue/workspace-ui/src/device_queries";
import { MOVE_THRESHOLD_PX, PINCH_THRESHOLD_PX } from "./gestures";
import {
  ENTER_SENT_STATUS,
  KEY_REPEAT_DELAY_MS,
  KEY_REPEAT_INTERVAL_MS,
  MobileControls,
  SCROLL_BUTTON_STEPS,
  TYPED_ON_SCREEN_STATUS,
  isPhoneViewer,
  isShiftedUsCharacter,
} from "./mobile";
import type { MobileActions } from "./mobile";
import { XK_BACKSPACE, XK_CONTROL_L, XK_RETURN, XK_SHIFT_L } from "./modifier_latch";
import { FakeScheduler } from "./testing/fakeScheduler";
import type { Point } from "./view_transform";

class RecordingActions implements MobileActions {
  readonly log: string[] = [];
  isTouchSupported = true;
  /** Where the drawn video starts: a point above it is the letterbox band, where no touch can begin. */
  videoTop = 0;

  tapAt(clientX: number, clientY: number): void {
    this.log.push(`tap ${clientX},${clientY}`);
  }

  clickAt(clientX: number, clientY: number, button: number): void {
    this.log.push(`click${button} ${clientX},${clientY}`);
  }

  scroll(steps: Point): void {
    this.log.push(`scroll ${steps.x},${steps.y}`);
  }

  touchBegin(clientX: number, clientY: number): boolean {
    if (!this.isTouchSupported || clientY < this.videoTop) return false;
    this.log.push(`touchbegin ${clientX},${clientY}`);
    return true;
  }

  touchMove(clientX: number, clientY: number): void {
    this.log.push(`touchmove ${clientX},${clientY}`);
  }

  touchEnd(clientX: number, clientY: number): void {
    this.log.push(`touchend ${clientX},${clientY}`);
  }

  /** Whether keys reach the Screen now; a Send made while they do not waits on ``prepared``. */
  isReady = true;
  readonly prepared: Array<(isReady: boolean) => void> = [];

  isInputReady(): boolean {
    return this.isReady;
  }

  prepareToSend(): Promise<boolean> {
    this.log.push("prepare");
    return new Promise((resolve) => this.prepared.push(resolve));
  }

  showStatus(message: string): void {
    this.log.push(`status ${message}`);
  }
}

function pointer(type: string, pointerId: number, clientX: number, clientY: number): PointerEvent {
  return new PointerEvent(type, {
    pointerId,
    pointerType: "touch",
    clientX,
    clientY,
    bubbles: true,
    cancelable: true,
  });
}

function build(): {
  controls: MobileControls;
  actions: RecordingActions;
  stage: HTMLDivElement;
  video: HTMLDivElement;
  keys: string[];
  scheduler: FakeScheduler;
} {
  const stage = document.createElement("div");
  // jsdom lays nothing out; the pan clamps to the stage's size, so the stage needs one.
  stage.getBoundingClientRect = () =>
    ({ left: 0, top: 0, width: 400, height: 600, right: 400, bottom: 600, x: 0, y: 0, toJSON: () => ({}) }) as DOMRect;
  const video = document.createElement("div");
  stage.append(video);
  document.body.append(stage);
  const actions = new RecordingActions();
  const keys: string[] = [];
  const scheduler = new FakeScheduler();
  const controls = new MobileControls(
    stage,
    video,
    actions,
    {
      keyDown: (keysym) => keys.push(`down ${keysym.toString(16)}`),
      keyUp: (keysym) => keys.push(`up ${keysym.toString(16)}`),
    },
    scheduler,
  );
  // The viewer puts the bar in the page; a form submits only there.
  document.body.append(controls.bar);
  controls.setEnabled(true);
  return { controls, actions, stage, video, keys, scheduler };
}

/** Lets a Send that waited on ``prepareToSend`` run on after its answer. */
async function settle(): Promise<void> {
  await new Promise((resolve) => setTimeout(resolve, 0));
}

function keyButton(bar: HTMLElement, key: string): HTMLButtonElement {
  const button = bar.querySelector<HTMLButtonElement>(`[data-screen-key="${key}"]`);
  if (!button) throw new Error(`the bar is missing its ${key} key`);
  return button;
}

/** One press and its release, as the X server sees them. */
function pressed(keysym: number): string[] {
  return [`down ${keysym.toString(16)}`, `up ${keysym.toString(16)}`];
}

/** The key presses of ``text``, one down and one up per character, as the remote sees them typed; a character at
 *  the Shift level of the US layout (a capital, a shifted symbol) has Shift held around it, since neko presses the
 *  character's key bare and X would type the unshifted one otherwise. */
function typed(text: string): string[] {
  const shift = XK_SHIFT_L.toString(16);
  return Array.from(text).flatMap((character) => {
    const keysym = (character.codePointAt(0) ?? 0).toString(16);
    const press = [`down ${keysym}`, `up ${keysym}`];
    return isShiftedUsCharacter(character) ? [`down ${shift}`, ...press, `up ${shift}`] : press;
  });
}

function textEntry(bar: HTMLElement): { form: HTMLFormElement; field: HTMLInputElement; send: HTMLButtonElement } {
  const form = bar.querySelector<HTMLFormElement>("[data-screen-text-entry]");
  const field = bar.querySelector<HTMLInputElement>("[data-screen-text-input]");
  const send = bar.querySelector<HTMLButtonElement>("[data-screen-text-send]");
  if (!form || !field || !send) throw new Error("the bar is missing its text entry");
  return { form, field, send };
}

/** What the phone's keyboard does to a field: the value changes and ``input`` fires, once per edit. */
function typeInto(field: HTMLInputElement, value: string, inputType = "insertText"): void {
  field.value = value;
  field.dispatchEvent(new InputEvent("input", { inputType, bubbles: true }));
}

afterEach(() => {
  document.body.replaceChildren();
});

function dragOneFinger(stage: HTMLElement): void {
  stage.dispatchEvent(pointer("pointerdown", 1, 100, 300));
  stage.dispatchEvent(pointer("pointermove", 1, 100, 300 - MOVE_THRESHOLD_PX - 2));
  stage.dispatchEvent(pointer("pointermove", 1, 100, 200));
  stage.dispatchEvent(pointer("pointerup", 1, 100, 200));
}

describe("MobileControls", () => {
  it("sends a one-finger drag as a touch held and moved on the Screen", () => {
    const { actions, stage } = build();
    dragOneFinger(stage);
    expect(actions.log).toEqual([
      "touchbegin 100,300",
      `touchmove 100,${300 - MOVE_THRESHOLD_PX - 2}`,
      "touchmove 100,200",
      "touchend 100,200",
    ]);
  });

  it("begins the touch where the finger first reaches the video when the drag starts in the letterbox band", () => {
    const { actions, stage } = build();
    actions.videoTop = 250;
    stage.dispatchEvent(pointer("pointerdown", 1, 100, 100));
    stage.dispatchEvent(pointer("pointermove", 1, 100, 100 + MOVE_THRESHOLD_PX + 2));
    stage.dispatchEvent(pointer("pointermove", 1, 100, 300));
    stage.dispatchEvent(pointer("pointermove", 1, 100, 350));
    stage.dispatchEvent(pointer("pointerup", 1, 100, 350));
    expect(actions.log).toEqual(["touchbegin 100,300", "touchmove 100,350", "touchend 100,350"]);
    // The next drag starts afresh: its touch begins where the finger came down.
    dragOneFinger(stage);
    expect(actions.log.slice(3)).toEqual([
      "touchbegin 100,300",
      `touchmove 100,${300 - MOVE_THRESHOLD_PX - 2}`,
      "touchmove 100,200",
      "touchend 100,200",
    ]);
  });

  it("pans the view instead once the video is pinch-zoomed, and when no touch can begin", () => {
    const { controls, actions, stage, video } = build();
    stage.dispatchEvent(pointer("pointerdown", 1, 100, 300));
    stage.dispatchEvent(pointer("pointerdown", 2, 200, 300));
    stage.dispatchEvent(pointer("pointermove", 2, 200 + PINCH_THRESHOLD_PX * 4, 300));
    stage.dispatchEvent(pointer("pointerup", 2, 200 + PINCH_THRESHOLD_PX * 4, 300));
    stage.dispatchEvent(pointer("pointerup", 1, 100, 300));
    expect(controls.viewTransform.zoom).toBeGreaterThan(1);
    const transformBefore = video.style.transform;
    dragOneFinger(stage);
    expect(actions.log).toEqual([]);
    expect(video.style.transform).not.toBe(transformBefore);
    const noDriver = build();
    noDriver.actions.isTouchSupported = false;
    dragOneFinger(noDriver.stage);
    expect(noDriver.actions.log).toEqual([]);
  });

  it("sends nothing for a drag while not controlling", () => {
    const { controls, actions, stage } = build();
    controls.setEnabled(false);
    dragOneFinger(stage);
    expect(actions.log).toEqual([]);
  });

  it("puts Clear field and Backspace first in the key row, ahead of the modifiers and the rest", () => {
    const { controls } = build();
    const labels = Array.from(controls.bar.querySelectorAll(".screen-mobile-bar__key"), (key) => key.textContent);
    expect(labels).toEqual([
      "Clear field",
      "Backspace",
      "Ctrl",
      "Alt",
      "Shift",
      "Esc",
      "Tab",
      "Scroll Up",
      "Scroll Down",
      "Keyboard",
    ]);
  });

  it("clears the field focused on the Screen with Ctrl+A and Backspace, letting a latched modifier go first", () => {
    const { controls, keys } = build();
    keyButton(controls.bar, "clear-field").click();
    expect(keys).toEqual([
      `down ${XK_CONTROL_L.toString(16)}`,
      "down 61",
      "up 61",
      `up ${XK_CONTROL_L.toString(16)}`,
      ...pressed(XK_BACKSPACE),
    ]);
    keys.length = 0;
    const shift = controls.bar.querySelector<HTMLButtonElement>('[data-screen-modifier="shift"]');
    shift?.click();
    keyButton(controls.bar, "clear-field").click();
    expect(keys.slice(0, 2)).toEqual(pressed(XK_SHIFT_L));
    expect(keys.slice(2)).toEqual([
      `down ${XK_CONTROL_L.toString(16)}`,
      "down 61",
      "up 61",
      `up ${XK_CONTROL_L.toString(16)}`,
      ...pressed(XK_BACKSPACE),
    ]);
    expect(shift?.getAttribute("aria-pressed")).toBe("false");
    controls.setEnabled(false);
    keyButton(controls.bar, "clear-field").click();
    expect(keys.length).toBe(8);
  });

  it("sends Backspace at the press and repeats it while the key is held", () => {
    const { controls, keys, scheduler } = build();
    const backspace = keyButton(controls.bar, "backspace");
    backspace.dispatchEvent(pointer("pointerdown", 1, 10, 10));
    expect(keys).toEqual(pressed(XK_BACKSPACE));
    scheduler.advance(KEY_REPEAT_DELAY_MS - 1);
    expect(keys.length).toBe(2);
    scheduler.advance(1);
    expect(keys.length).toBe(4);
    scheduler.advance(KEY_REPEAT_INTERVAL_MS * 3);
    expect(keys.length).toBe(10);
    backspace.dispatchEvent(pointer("pointerup", 1, 10, 10));
    scheduler.advance(KEY_REPEAT_INTERVAL_MS * 10);
    expect(keys.length).toBe(10);
    expect(scheduler.pendingCount).toBe(0);
  });

  it("stops repeating Backspace when the finger leaves the key or the press is cancelled", () => {
    const { controls, keys, scheduler } = build();
    const backspace = keyButton(controls.bar, "backspace");
    backspace.dispatchEvent(pointer("pointerdown", 1, 10, 10));
    backspace.dispatchEvent(pointer("pointerleave", 1, 10, 10));
    scheduler.advance(KEY_REPEAT_DELAY_MS * 2);
    expect(keys.length).toBe(2);
    backspace.dispatchEvent(pointer("pointerdown", 1, 10, 10));
    backspace.dispatchEvent(pointer("pointercancel", 1, 10, 10));
    scheduler.advance(KEY_REPEAT_DELAY_MS * 2);
    expect(keys.length).toBe(4);
  });

  it("scrolls by wheel steps from the Scroll Up and Scroll Down buttons", () => {
    const { controls, actions } = build();
    const up = controls.bar.querySelector<HTMLButtonElement>('[data-screen-scroll="up"]');
    const down = controls.bar.querySelector<HTMLButtonElement>('[data-screen-scroll="down"]');
    up?.click();
    down?.click();
    expect(actions.log).toEqual([`scroll 0,${-SCROLL_BUTTON_STEPS}`, `scroll 0,${SCROLL_BUTTON_STEPS}`]);
    controls.setEnabled(false);
    down?.click();
    expect(actions.log.length).toBe(2);
  });

  it("shows a latched modifier as selected until it is released", () => {
    const { controls } = build();
    controls.setEnabled(true);
    const ctrl = controls.bar.querySelector<HTMLButtonElement>('[data-screen-modifier="ctrl"]');
    if (!ctrl) throw new Error("the bar has no Ctrl key");
    expect(ctrl.classList.contains("bg-surface-selected")).toBe(false);
    ctrl.click();
    expect(ctrl.getAttribute("aria-pressed")).toBe("true");
    expect(ctrl.classList.contains("bg-surface-selected")).toBe(true);
    controls.setEnabled(false);
    expect(ctrl.getAttribute("aria-pressed")).toBe("false");
    expect(ctrl.classList.contains("bg-surface-selected")).toBe(false);
  });
});

describe("MobileControls text field", () => {
  it("is a field the person can see, which the phone leaves as typed", () => {
    const { controls } = build();
    const { field } = textEntry(controls.bar);
    expect(field.type).toBe("text");
    expect(field.hidden).toBe(false);
    expect(field.classList.contains("screen-mobile-keyboard-input")).toBe(false);
    expect(field.getAttribute("autocorrect")).toBe("off");
    expect(field.spellcheck).toBe(false);
    expect(field.enterKeyHint).toBe("send");
  });

  it("sends nothing while the person types, corrects and pastes, and types it all on Send", () => {
    const { controls, actions, keys } = build();
    const { field, send } = textEntry(controls.bar);
    typeInto(field, "hunter");
    // Autocorrect rewrites the word, the person fixes it, then pastes the rest.
    typeInto(field, "Hunter ", "insertReplacementText");
    typeInto(field, "hunter", "deleteContentBackward");
    typeInto(field, "hunter2!é✓", "insertFromPaste");
    expect(keys).toEqual([]);

    send.click();
    expect(keys).toEqual([
      ...typed("hunter2!é"),
      // A character beyond Latin-1 is its Unicode keysym.
      "down 1002713",
      "up 1002713",
    ]);
    expect(field.value).toBe("");
    expect(actions.log).toEqual([`status ${TYPED_ON_SCREEN_STATUS}`]);
  });

  it("sends on the keyboard's Enter as on Send", () => {
    const { controls, keys } = build();
    const { form, field } = textEntry(controls.bar);
    typeInto(field, "ann@example.com");
    form.requestSubmit();
    expect(keys).toEqual(typed("ann@example.com"));
    expect(field.value).toBe("");
  });

  it("sends Enter when it is submitted empty, and says so", () => {
    const { controls, actions, keys } = build();
    const { send } = textEntry(controls.bar);
    send.click();
    expect(keys).toEqual([`down ${XK_RETURN.toString(16)}`, `up ${XK_RETURN.toString(16)}`]);
    expect(actions.log).toEqual([`status ${ENTER_SENT_STATUS}`]);
  });

  it("holds Shift around a capital and a shifted symbol, and not around the rest", () => {
    const { controls, keys } = build();
    const { field, send } = textEntry(controls.bar);
    typeInto(field, "Pa$s1!");
    send.click();
    const shift = XK_SHIFT_L.toString(16);
    expect(keys).toEqual([
      `down ${shift}`,
      "down 50",
      "up 50",
      `up ${shift}`,
      "down 61",
      "up 61",
      `down ${shift}`,
      "down 24",
      "up 24",
      `up ${shift}`,
      "down 73",
      "up 73",
      "down 31",
      "up 31",
      `down ${shift}`,
      "down 21",
      "up 21",
      `up ${shift}`,
    ]);
    expect(isShiftedUsCharacter("A")).toBe(true);
    expect(isShiftedUsCharacter("a")).toBe(false);
    expect(isShiftedUsCharacter("?")).toBe(true);
    expect(isShiftedUsCharacter("/")).toBe(false);
    expect(isShiftedUsCharacter("é")).toBe(false);
  });

  it("uses a Shift latched from the bar once for a capital, and holds its own for the next", () => {
    const { controls, keys } = build();
    const { field, send } = textEntry(controls.bar);
    const shift = controls.bar.querySelector<HTMLButtonElement>('[data-screen-modifier="shift"]');
    shift?.click();
    typeInto(field, "AB");
    send.click();
    const shiftKey = XK_SHIFT_L.toString(16);
    expect(keys).toEqual([
      `down ${shiftKey}`,
      "down 41",
      "up 41",
      `up ${shiftKey}`,
      `down ${shiftKey}`,
      "down 42",
      "up 42",
      `up ${shiftKey}`,
    ]);
    expect(shift?.getAttribute("aria-pressed")).toBe("false");
  });

  it("holds a latched modifier for the first key it sends, then releases it", () => {
    const { controls, keys } = build();
    const { field, send } = textEntry(controls.bar);
    const control = controls.bar.querySelector<HTMLButtonElement>('[data-screen-modifier="ctrl"]');
    control?.click();
    typeInto(field, "ab");
    send.click();
    expect(keys).toEqual([
      `down ${XK_CONTROL_L.toString(16)}`,
      "down 61",
      "up 61",
      `up ${XK_CONTROL_L.toString(16)}`,
      "down 62",
      "up 62",
    ]);
    expect(control?.getAttribute("aria-pressed")).toBe("false");
  });

  it("waits, busy, for keys to reach the Screen and types once they do", async () => {
    const { controls, actions, keys } = build();
    const { field, send } = textEntry(controls.bar);
    actions.isReady = false;
    typeInto(field, "kept");
    send.click();
    expect(actions.log).toEqual(["prepare"]);
    expect(send.disabled).toBe(true);
    expect(send.getAttribute("aria-busy")).toBe("true");
    expect(send.querySelector<HTMLElement>(".spinner")?.hidden).toBe(false);
    expect(keys).toEqual([]);
    expect(field.value).toBe("kept");
    // A second Send meanwhile is the same Send.
    send.click();
    expect(actions.log).toEqual(["prepare"]);

    actions.isReady = true;
    actions.prepared[0](true);
    await settle();
    expect(send.disabled).toBe(false);
    expect(send.getAttribute("aria-busy")).toBe("false");
    expect(send.querySelector<HTMLElement>(".spinner")?.hidden).toBe(true);
    expect(keys).toEqual(typed("kept"));
    expect(field.value).toBe("");
    expect(actions.log).toEqual(["prepare", `status ${TYPED_ON_SCREEN_STATUS}`]);
  });

  it("keeps its text when keys could not reach the Screen in time", async () => {
    const { controls, actions, keys } = build();
    const { field, send } = textEntry(controls.bar);
    actions.isReady = false;
    typeInto(field, "kept");
    send.click();
    actions.prepared[0](false);
    await settle();
    expect(send.disabled).toBe(false);
    expect(keys).toEqual([]);
    expect(field.value).toBe("kept");
    actions.isReady = true;
    send.click();
    expect(keys).toEqual(typed("kept"));
  });

  it("names its own field, and no other, as where a paste stays", () => {
    const { controls } = build();
    const { field } = textEntry(controls.bar);
    expect(controls.ownsTextEntry(field)).toBe(true);
    expect(controls.ownsTextEntry(controls.bar.querySelector(".screen-mobile-keyboard-input"))).toBe(false);
    expect(controls.ownsTextEntry(document.body)).toBe(false);
    expect(controls.ownsTextEntry(null)).toBe(false);
  });

  it("leaves the hidden keyboard field typing each character as it arrives", () => {
    const { controls, keys } = build();
    const hidden = controls.bar.querySelector<HTMLInputElement>(".screen-mobile-keyboard-input");
    const keyboard = controls.bar.querySelector<HTMLButtonElement>("[data-screen-keyboard]");
    if (!hidden || !keyboard) throw new Error("the bar is missing its keyboard button");
    keyboard.click();
    expect(document.activeElement).toBe(hidden);
    typeInto(hidden, "a");
    // A capital arrives with Shift held around it, as from the text field.
    typeInto(hidden, "aB");
    typeInto(hidden, "a", "deleteContentBackward");
    expect(keys).toEqual([...typed("aB"), "down ff08", "up ff08"]);
    // Shift latched from the bar applies to the hidden field's next key too.
    controls.bar.querySelector<HTMLButtonElement>('[data-screen-modifier="shift"]')?.click();
    typeInto(hidden, "ac");
    expect(keys.slice(8)).toEqual([
      `down ${XK_SHIFT_L.toString(16)}`,
      "down 63",
      "up 63",
      `up ${XK_SHIFT_L.toString(16)}`,
    ]);
  });
});

describe("MobileControls text row", () => {
  it("holds the field and Send alone: the field's own paste is the way to paste", () => {
    const { controls } = build();
    const { form } = textEntry(controls.bar);
    expect(Array.from(form.querySelectorAll("button"), (button) => button.textContent)).toEqual(["Send"]);
    expect(form.querySelector("[data-screen-paste]")).toBeNull();
  });
});

function matching(...queries: string[]): (query: string) => boolean {
  return (query) => queries.includes(query);
}

describe("isPhoneViewer", () => {
  it("is a phone-sized viewport with a finger as the primary pointer", () => {
    expect(isPhoneViewer(matching(PHONE_MEDIA_QUERY, TOUCH_MEDIA_QUERY))).toBe(true);
  });

  it("is not a small desktop window", () => {
    expect(isPhoneViewer(matching(PHONE_MEDIA_QUERY))).toBe(false);
  });

  it("is not a touchscreen with a larger viewport", () => {
    expect(isPhoneViewer(matching(TOUCH_MEDIA_QUERY))).toBe(false);
    expect(isPhoneViewer(matching())).toBe(false);
  });
});

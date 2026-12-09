// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import m from "mithril";
import { COPIED_FEEDBACK_MS, copyMessageButton } from "./copy-message-button";

function mountButton(text: string, side: "left" | "right" = "right"): HTMLButtonElement {
  const root = document.createElement("div");
  document.body.appendChild(root);
  m.render(root, copyMessageButton(text, side));
  const button = root.querySelector<HTMLButtonElement>("button[data-copy-message]");
  if (button === null) throw new Error("no copy button was drawn");
  return button;
}

/** Let the click's clipboard promise settle. */
async function settle(): Promise<void> {
  await vi.advanceTimersByTimeAsync(0);
}

function stubClipboard(writeText: (text: string) => Promise<void>): void {
  Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
}

function stubExecCommand(result: boolean | Error): ReturnType<typeof vi.fn> {
  const execCommand = vi.fn(() => {
    if (result instanceof Error) throw result;
    return result;
  });
  Object.defineProperty(document, "execCommand", { value: execCommand, configurable: true });
  return execCommand;
}

beforeEach(() => {
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
  document.body.innerHTML = "";
  Reflect.deleteProperty(navigator, "clipboard");
  Reflect.deleteProperty(document, "execCommand");
});

describe("copyMessageButton", () => {
  it("draws nothing for a message with no words to copy", () => {
    expect(copyMessageButton("", "right")).toBeNull();
    expect(copyMessageButton("  \n\t ", "left")).toBeNull();
  });

  it("sits outside the bubble on the side it is given, hidden until hovered except on a touch screen", () => {
    const left = mountButton("hi", "left");
    expect(left.className).toContain("right-full");
    expect(left.className).not.toContain("left-full");
    const right = mountButton("hi", "right");
    expect(right.className).toContain("left-full");
    expect(right.className).not.toContain("right-full");
    for (const button of [left, right]) {
      expect(button.type).toBe("button");
      expect(button.className).toContain("opacity-0");
      expect(button.className).toContain("group-hover/copyhost:opacity-100");
      expect(button.className).toContain("focus-visible:opacity-100");
      expect(button.className).toContain("[@media(hover:none)]:opacity-100");
      expect(button.getAttribute("aria-label")).toBe("Copy message");
      expect(button.title).toBe("Copy");
      expect(button.querySelector("svg")).not.toBeNull();
    }
  });

  it("puts the message on the clipboard and shows a check mark that goes after a moment", async () => {
    const writeText = vi.fn(() => Promise.resolve());
    stubClipboard(writeText);
    const button = mountButton("Line one\n\nLine two");
    const copyIcon = button.innerHTML;

    button.click();
    await settle();

    expect(writeText).toHaveBeenCalledExactlyOnceWith("Line one\n\nLine two");
    expect(button.hasAttribute("data-copied")).toBe(true);
    expect(button.title).toBe("Copied");
    expect(button.getAttribute("aria-label")).toBe("Copied");
    expect(button.innerHTML).not.toBe(copyIcon);

    await vi.advanceTimersByTimeAsync(COPIED_FEEDBACK_MS - 1);
    expect(button.hasAttribute("data-copied")).toBe(true);
    await vi.advanceTimersByTimeAsync(1);
    expect(button.hasAttribute("data-copied")).toBe(false);
    expect(button.title).toBe("Copy");
    expect(button.getAttribute("aria-label")).toBe("Copy message");
    expect(button.innerHTML).toBe(copyIcon);
  });

  it("keeps the check mark its full time after a second copy", async () => {
    stubClipboard(() => Promise.resolve());
    const button = mountButton("again");

    button.click();
    await settle();
    await vi.advanceTimersByTimeAsync(COPIED_FEEDBACK_MS - 200);
    button.click();
    await settle();
    await vi.advanceTimersByTimeAsync(400);

    expect(button.hasAttribute("data-copied")).toBe(true);
    await vi.advanceTimersByTimeAsync(COPIED_FEEDBACK_MS);
    expect(button.hasAttribute("data-copied")).toBe(false);
  });

  it("falls back to a hidden selection when the page is denied the clipboard, and leaves nothing behind", async () => {
    stubClipboard(() => Promise.reject(new Error("NotAllowedError")));
    const execCommand = stubExecCommand(true);
    let selected = "";
    execCommand.mockImplementation(() => {
      selected = document.querySelector("textarea")?.value ?? "";
      return true;
    });
    const button = mountButton("denied words");

    button.click();
    await settle();

    expect(execCommand).toHaveBeenCalledExactlyOnceWith("copy");
    expect(selected).toBe("denied words");
    expect(document.querySelector("textarea")).toBeNull();
    expect(button.hasAttribute("data-copied")).toBe(true);
  });

  it("falls back when the page has no clipboard at all", async () => {
    const execCommand = stubExecCommand(true);
    const button = mountButton("insecure page");

    button.click();
    await settle();

    expect(execCommand).toHaveBeenCalledOnce();
    expect(button.hasAttribute("data-copied")).toBe(true);
  });

  it("shows no check mark when every way of copying fails", async () => {
    stubClipboard(() => Promise.reject(new Error("denied")));
    for (const outcome of [false, new Error("unsupported")]) {
      stubExecCommand(outcome);
      const button = mountButton("nope");

      button.click();
      await settle();

      expect(button.hasAttribute("data-copied")).toBe(false);
      expect(button.title).toBe("Copy");
      expect(document.querySelector("textarea")).toBeNull();
    }
  });

  it("keeps the click to itself and asks for no redraw", () => {
    stubClipboard(() => Promise.resolve());
    const button = mountButton("words");
    const outer = vi.fn();
    button.parentElement?.addEventListener("click", outer);
    const event = new MouseEvent("click", { bubbles: true }) as MouseEvent & { redraw?: boolean };

    button.dispatchEvent(event);

    expect(outer).not.toHaveBeenCalled();
    expect(event.redraw).toBe(false);
  });
});

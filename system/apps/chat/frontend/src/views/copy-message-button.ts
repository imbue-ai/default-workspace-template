/**
 * The small copy button beside a message bubble: one click puts the message's text on the clipboard.
 *
 * It sits just outside the bubble, on the side away from the speaker (left of the viewer's own bubbles, right of
 * the agent's and other people's), at the bubble's bottom, so it never changes how the bubble lays out. It shows
 * when the pointer is over the bubble or the button has keyboard focus, and always on a touch screen, which has
 * no hover.
 *
 * The bubbles it sits in are memoized (`StableUserMessage`, `StableAssistantMessage` skip redraws), so the
 * "copied" feedback is written straight to the button's own element rather than through a redraw.
 */

import m from "mithril";
import { icon } from "@imbue/workspace-ui/src/components/icons";

/** Added to a bubble that carries a copy button: anchors the button and names the hover group it shows in. */
export const COPY_HOST_CLASS = "relative group/copyhost";

/** Which side of the bubble the button sits on. */
export type CopyButtonSide = "left" | "right";

/** How long the check mark stays after a copy before the copy icon comes back. */
export const COPIED_FEEDBACK_MS = 1500;

const COPY_ICON_SIZE = 14;

/** The pending "back to the copy icon" timer of each button, so a second copy restarts the feedback's full span. */
const feedbackTimers = new WeakMap<HTMLElement, number>();

const BUTTON_BASE_CLASS =
  "copy-message-button absolute bottom-0 flex h-7 w-7 cursor-pointer items-center justify-center rounded-md " +
  "border-0 bg-transparent p-0 text-faint opacity-0 transition-opacity duration-100 " +
  "hover:bg-fill-hover hover:text-primary focus-visible:opacity-100 group-hover/copyhost:opacity-100 " +
  "data-[copied]:opacity-100 data-[copied]:text-accent [@media(hover:none)]:opacity-100";

const SIDE_CLASS: Record<CopyButtonSide, string> = {
  left: "right-full mr-1",
  right: "left-full ml-1",
};

/** Copy through the async clipboard, falling back to a hidden selection for a page the browser denies it to. */
async function writeClipboard(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    try {
      return document.execCommand("copy");
    } catch {
      return false;
    } finally {
      area.remove();
    }
  }
}

function showCopied(button: HTMLElement, isCopied: boolean): void {
  button.innerHTML = icon(isCopied ? "check" : "copy", { size: COPY_ICON_SIZE });
  button.title = isCopied ? "Copied" : "Copy";
  button.setAttribute("aria-label", isCopied ? "Copied" : "Copy message");
  if (isCopied) {
    button.setAttribute("data-copied", "");
  } else {
    button.removeAttribute("data-copied");
  }
}

/** The copy button for a bubble whose text is `text`; null when there is nothing to copy. */
export function copyMessageButton(text: string, side: CopyButtonSide): m.Vnode | null {
  if (text.trim().length === 0) return null;
  return m(
    "button",
    {
      type: "button",
      class: `${BUTTON_BASE_CLASS} ${SIDE_CLASS[side]}`,
      title: "Copy",
      "aria-label": "Copy message",
      "data-copy-message": "",
      onclick: (event: MouseEvent & { redraw?: boolean }) => {
        event.redraw = false;
        event.stopPropagation();
        const button = event.currentTarget as HTMLElement;
        void writeClipboard(text).then((isCopied) => {
          if (!isCopied) return;
          showCopied(button, true);
          window.clearTimeout(feedbackTimers.get(button));
          feedbackTimers.set(
            button,
            window.setTimeout(() => {
              feedbackTimers.delete(button);
              showCopied(button, false);
            }, COPIED_FEEDBACK_MS),
          );
        });
      },
    },
    m.trust(icon("copy", { size: COPY_ICON_SIZE })),
  );
}

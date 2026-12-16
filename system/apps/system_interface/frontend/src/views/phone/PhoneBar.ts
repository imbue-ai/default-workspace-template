/**
 * The phone's bar (plan-phone-interface.md): home, the pill, and the chat, above the safe-area inset. Home is
 * disabled on the home grid; the pill names what is on screen (the workspace on the home grid, the avatar and the
 * app's name for the pinned window, else the window's icon and title, and "Opening…" before the page lands) with
 * the count of other open windows, opens the windows sheet on a tap and the shown window's menu on a long press;
 * the chat control, the pinned chat window's own icon, puts the chat on screen and, pressed again, goes back to
 * what was there before it. A workspace with no pinned chat has plus there instead, which opens the start sheet.
 */

import m from "mithril";
import { countPillClass } from "@imbue/workspace-ui/src/components/Badge";
import type { AppRecord, WindowRecord } from "../../model/records";
import type { AvatarState } from "../../reducers/desktopState";
import type { PhonePill } from "../../reducers/phone";
import { glyph } from "../glyphs";
import { longPressAttrs } from "./longPress";
import { windowName } from "../windowName";
import { windowIcon } from "./windowIcon";

const CONTROL_GLYPH_SIZE = 20;
const PILL_GLYPH_SIZE = 32;

/** The pinned chat window the bar's last control stands for, and whether it is the page on screen. */
export interface PhoneBarChat {
  readonly window: WindowRecord;
  readonly app: AppRecord | undefined;
  readonly isShown: boolean;
}

export interface PhoneBarAttrs {
  readonly pill: PhonePill;
  /** Null in a workspace with no pinned chat, whose bar ends in plus. */
  readonly chat: PhoneBarChat | null;
  /** Open windows other than the pinned one; the pill shows no count at zero. */
  readonly count: number;
  readonly avatar: AvatarState;
  readonly onHome: () => void;
  readonly onPill: () => void;
  readonly onPillLongPress: (target: HTMLElement) => void;
  readonly onChat: () => void;
  readonly onNew: () => void;
  readonly thresholdPx: number;
}

// Bare glyphs at rest; a circle comes up under a press.
const CONTROL_CLASS =
  "phone-control relative flex h-(--desk-phone-control-height) w-(--desk-phone-control-width) shrink-0 " +
  "items-center justify-center text-content disabled:text-content-subtlest " +
  "before:absolute before:size-(--desk-phone-control-height) before:rounded-full before:content-[''] " +
  "not-disabled:active:before:bg-neutral-pressed [&>svg]:relative";

function pillIcon(pill: PhonePill, avatar: AvatarState): m.Children {
  if (pill.kind !== "window") return null;
  return windowIcon(pill.window, pill.app, avatar, "phone-pill-icon size-(--desk-phone-pill-icon)", PILL_GLYPH_SIZE);
}

/** The chat control: the pinned window's icon (the avatar, where its pin draws one), ringed while the chat is the
 *  page on screen. */
function chatControl(chat: PhoneBarChat, avatar: AvatarState, onChat: () => void): m.Children {
  const name = chat.app?.display_name ?? chat.window.app;
  return m(
    "button",
    {
      type: "button",
      "data-phone-chat": chat.isShown ? "shown" : "hidden",
      "aria-label": chat.isShown ? `Leave ${name}` : `Show ${name}`,
      "aria-pressed": chat.isShown ? "true" : "false",
      class: CONTROL_CLASS + (chat.isShown ? " before:bg-neutral-hover" : ""),
      onclick: onChat,
    },
    windowIcon(
      chat.window,
      chat.app,
      avatar,
      "phone-chat-icon relative size-(--desk-phone-pill-icon)",
      PILL_GLYPH_SIZE,
    ),
  );
}

export const PhoneBar: m.Component<PhoneBarAttrs> = {
  view(vnode) {
    const { pill, chat, count, avatar, onHome, onPill, onPillLongPress, onChat, onNew, thresholdPx } = vnode.attrs;
    const isHome = pill.kind === "home";
    const isWindow = pill.kind === "window";
    return m(
      "nav",
      {
        "data-phone-bar": "",
        class:
          "phone-bar relative z-content flex shrink-0 items-center justify-center gap-2 border-t " +
          "border-border bg-surface px-(--desk-phone-bar-padding) pt-(--desk-phone-bar-padding) " +
          "pb-(--desk-phone-safe-bottom)",
      },
      [
        m(
          "button",
          {
            type: "button",
            "data-phone-home": "",
            "aria-label": "Home",
            disabled: isHome,
            class: CONTROL_CLASS,
            onclick: onHome,
          },
          m.trust(glyph("home", CONTROL_GLYPH_SIZE)),
        ),
        m(
          "button",
          {
            type: "button",
            "data-phone-pill": pill.kind === "window" ? pill.window.id : pill.kind,
            "aria-label": `${pill.title}: open windows`,
            class:
              "phone-pill flex h-(--desk-phone-pill-height) max-w-(--desk-phone-pill-max-width) min-w-0 flex-1 " +
              "items-center gap-2 rounded-full bg-neutral-hover pr-2 text-left select-none active:bg-neutral-pressed " +
              (isWindow ? "pl-2" : "pl-4"),
            ...longPressAttrs({ onTap: onPill, onLongPress: onPillLongPress, thresholdPx }),
          },
          [
            pillIcon(pill, avatar),
            m(
              "span",
              {
                class:
                  "phone-pill-title min-w-0 flex-1 truncate type-title " +
                  (pill.kind === "opening" ? "animate-pulse text-content-subtle" : ""),
              },
              pill.kind === "window" ? windowName(pill.app, pill.title) : pill.title,
            ),
            count === 0
              ? null
              : m(
                  "span",
                  {
                    "data-phone-count": String(count),
                    class: countPillClass({ size: "md", extra: "phone-pill-count ml-auto font-bold" }),
                  },
                  String(count),
                ),
          ],
        ),
        chat !== null
          ? chatControl(chat, avatar, onChat)
          : m(
              "button",
              {
                type: "button",
                "data-phone-new": "",
                "aria-label": "Open an app or send a message",
                class: CONTROL_CLASS,
                onclick: onNew,
              },
              m.trust(glyph("plus", CONTROL_GLYPH_SIZE)),
            ),
      ],
    );
  },
};

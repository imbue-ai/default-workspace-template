/**
 * The phone's bar (plan-phone-interface.md): home, the pill, and the chat, above the safe-area inset. Home is
 * disabled on the home grid; the pill names what is on screen (the workspace on the home grid, the avatar and the
 * app's name for the pinned window, else the window's icon and title, and "Opening…" before the page lands) with
 * the count of other open windows, opens the windows sheet on a tap and the shown window's menu on a long press;
 * the chat control, the workspace's avatar, puts the chat on screen and, pressed again, goes back to what was there
 * before it. It is drawn the same whatever the workspace holds: what a press does where no chat window is there is
 * the layout's to say. A dot on the avatar marks a chat waiting on the user (amber) or one that stopped on an error
 * (red), in the chat list's colours for those states; a workspace with no chat app draws none.
 */

import m from "mithril";
import { statusDotClass } from "@imbue/workspace-ui/src/components/activityDot";
import { countPillClass } from "@imbue/workspace-ui/src/components/Badge";
import type { ChatAlert } from "../../model/ChatsActivity";
import type { AvatarState } from "../../reducers/desktopState";
import type { PhonePill } from "../../reducers/phone";
import { glyph } from "../glyphs";
import { longPressAttrs } from "./longPress";
import { windowName } from "../windowName";
import { avatarIcon, windowIcon } from "./windowIcon";

const CONTROL_GLYPH_SIZE = 20;
const PILL_GLYPH_SIZE = 32;

/** What the chat control says it does in a workspace with no chat app, where it opens the start sheet. */
export const NO_CHAT_APP_LABEL = "Open an app or send a message";

export interface PhoneBarAttrs {
  readonly pill: PhonePill;
  /** The chat app's name, for the control's label; null in a workspace with no chat app. */
  readonly chatName: string | null;
  /** Whether the chat is the page on screen, so that a press leaves it. */
  readonly isChatShown: boolean;
  /** What the chats ask of the user, marked on the chat control; null for nothing. */
  readonly chatAlert: ChatAlert | null;
  /** Open windows other than the pinned one; the pill shows no count at zero. */
  readonly count: number;
  readonly avatar: AvatarState;
  readonly onHome: () => void;
  readonly onPill: () => void;
  readonly onPillLongPress: (target: HTMLElement) => void;
  readonly onChat: () => void;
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

/** What the chat control's label adds for each alert. */
const ALERT_LABEL: Record<ChatAlert, string> = {
  "needs-you": "the agent needs you",
  error: "a chat hit an error",
};

/** The dot on the avatar: 8px of the alert's colour in a 2px ring of the bar's, centred on the avatar's rim. */
function alertDot(alert: ChatAlert): m.Children {
  return m("span", {
    "data-phone-chat-alert": alert,
    "aria-hidden": "true",
    class: statusDotClass(alert === "needs-you" ? "warning" : "danger", {
      extra: "phone-chat-alert pointer-events-none absolute top-0 right-0 ring-2 ring-surface",
    }),
  });
}

/** The chat control: the workspace's avatar, ringed while the chat is the page on screen, with the dot of a chat
 *  that needs the user. A workspace with no chat app has no chat to point at, so it draws no dot. */
function chatControl(
  chatName: string | null,
  isChatShown: boolean,
  chatAlert: ChatAlert | null,
  avatar: AvatarState,
  onChat: () => void,
): m.Children {
  const alert = chatName === null ? null : chatAlert;
  const action = chatName === null ? NO_CHAT_APP_LABEL : isChatShown ? `Leave ${chatName}` : `Show ${chatName}`;
  const label = alert === null ? action : `${action}: ${ALERT_LABEL[alert]}`;
  return m(
    "button",
    {
      type: "button",
      "data-phone-chat": isChatShown ? "shown" : "hidden",
      "aria-label": label,
      "aria-pressed": isChatShown ? "true" : "false",
      class: CONTROL_CLASS + (isChatShown ? " before:bg-neutral-hover" : ""),
      onclick: onChat,
    },
    m("span", { class: "relative flex" }, [
      avatarIcon(avatar, "phone-chat-icon size-(--desk-phone-pill-icon)"),
      alert === null ? null : alertDot(alert),
    ]),
  );
}

export const PhoneBar: m.Component<PhoneBarAttrs> = {
  view(vnode) {
    const {
      pill,
      chatName,
      isChatShown,
      chatAlert,
      count,
      avatar,
      onHome,
      onPill,
      onPillLongPress,
      onChat,
      thresholdPx,
    } = vnode.attrs;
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
        chatControl(chatName, isChatShown, chatAlert, avatar, onChat),
      ],
    );
  },
};

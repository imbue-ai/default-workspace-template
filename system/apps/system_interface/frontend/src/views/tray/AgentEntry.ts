/**
 * The agent's tray entry (the multiplayer spec, section 6.4): the workspace avatar at 36px, in its mood, attending
 * while the pinned chat window is focused. The one avatar creature's home in the tray: while a client floats the
 * avatar it is drawn above the windows instead, and the tray draws none. A click shows the pinned chat window on
 * the chat it holds (the main chat when there is no such window); hovering opens its card; a right-click offers
 * the card's actions as a menu, the way the floating creature's does.
 */

import m from "mithril";
import type { AvatarState } from "../../reducers/desktopState";
import { AvatarImage } from "../AvatarImage";

export interface AgentEntryAttrs {
  readonly avatar: AvatarState;
  readonly workspaceName: string;
  readonly isAttending: boolean;
  /** Whether the agent just posted into a room or a chat just notified the user, which the entry hops for. */
  readonly isHopping: boolean;
  readonly onClick: () => void;
  readonly onContextMenu: (x: number, y: number) => void;
  /** Spread onto the entry: resting on it opens its card (the caller's menu). */
  readonly cardTrigger: m.Attributes;
}

export const AgentEntry: m.Component<AgentEntryAttrs> = {
  view(vnode) {
    const attrs = vnode.attrs;
    return m(
      "button",
      {
        type: "button",
        "data-tray-agent": "",
        "data-mood": attrs.avatar.status.mood,
        class:
          "tray-agent flex size-9 shrink-0 cursor-pointer items-center justify-center rounded-xl border-0 bg-transparent p-0 " +
          "in-data-touch:size-control-touch " +
          "focus-ring-gap [&>img]:size-full [&>svg]:size-full " +
          (attrs.isHopping ? "tray-hop " : ""),
        ...attrs.cardTrigger,
        "aria-label": attrs.workspaceName === "" ? "The agent" : attrs.workspaceName,
        onclick: attrs.onClick,
        oncontextmenu: (event: MouseEvent) => {
          event.preventDefault();
          attrs.onContextMenu(event.clientX, event.clientY);
        },
      },
      m(AvatarImage, {
        design: attrs.avatar.design,
        defaultDesign: attrs.avatar.defaultDesign,
        mood: attrs.avatar.status.mood,
        isAttending: attrs.isAttending,
        class: "size-full",
      }),
    );
  },
};

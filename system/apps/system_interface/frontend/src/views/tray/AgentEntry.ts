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

export const AGENT_PICTURE_SIZE_PX = 36;

export interface AgentEntryAttrs {
  readonly avatar: AvatarState;
  readonly workspaceName: string;
  readonly isAttending: boolean;
  /** Whether the agent just posted into a room or a chat just notified the user, which the entry hops for. */
  readonly isHopping: boolean;
  readonly onClick: () => void;
  readonly onContextMenu: (x: number, y: number) => void;
  readonly onHoverStart: (element: HTMLElement) => void;
  readonly onHoverEnd: () => void;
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
          "tray-agent flex shrink-0 cursor-pointer items-center justify-center rounded-2xl border-0 bg-transparent p-0 " +
          "outline-none focus-visible:ring-2 focus-visible:ring-selected [&>img]:size-full [&>svg]:size-full " +
          (attrs.isHopping ? "tray-hop " : ""),
        style: { width: `${AGENT_PICTURE_SIZE_PX}px`, height: `${AGENT_PICTURE_SIZE_PX}px` },
        "aria-label": attrs.workspaceName === "" ? "The agent" : attrs.workspaceName,
        onclick: attrs.onClick,
        oncontextmenu: (event: MouseEvent) => {
          event.preventDefault();
          attrs.onContextMenu(event.clientX, event.clientY);
        },
        onmouseenter: (event: MouseEvent) => attrs.onHoverStart(event.currentTarget as HTMLElement),
        onmouseleave: attrs.onHoverEnd,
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

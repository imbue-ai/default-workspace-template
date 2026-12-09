/**
 * The agent's card (the multiplayer spec, section 6.4), a menu: its header is the face, the workspace name, "Working"
 * or "Idle"; then "Working on" (the chats whose status is working or background) and "Needs you" (the chats whose
 * status is attention) under section labels, one row each with the chat's status dot and title, a click opening that
 * chat; then the actions -- "Change avatar..." and "Float" (the card only shows while the avatar is in the tray, so
 * Float is always the way out).
 */

import m from "mithril";
import { activityDotClass, statusDotClass } from "@imbue/workspace-ui/src/components/activityDot";
import type { MenuRow } from "@imbue/workspace-ui/src/components/menu";
import type { ChatActivity } from "../../model/records";
import type { AvatarState } from "../../reducers/desktopState";
import { AvatarImage } from "../AvatarImage";

export interface AgentCardAttrs {
  readonly avatar: AvatarState;
  readonly workspaceName: string;
  readonly workingOn: readonly ChatActivity[];
  readonly needsYou: readonly ChatActivity[];
  readonly onChangeAvatar: () => void;
  /** Move the one avatar creature out of the tray, floating above the windows. */
  readonly onFloat: () => void;
  readonly onOpenChat: (chatId: string) => void;
}

/** A chat's status dot, as a row's leading glyph: pulsing while the chat works, still while it waits on you. */
const WORKING_DOT = `<span class="${activityDotClass("inline-block size-2")}"></span>`;
const NEEDS_YOU_DOT = `<span class="${statusDotClass("warning")}"></span>`;

function chatRows(
  label: string,
  chats: readonly ChatActivity[],
  dot: string,
  onOpenChat: (chatId: string) => void,
): MenuRow[] {
  if (chats.length === 0) return [];
  return [
    { kind: "section", label },
    ...chats.map((chat): MenuRow => ({
      kind: "action",
      key: `chat:${chat.chat_id}`,
      label: chat.title,
      icon: { markup: dot },
      onSelect: () => onOpenChat(chat.chat_id),
    })),
  ];
}

/** The card's rows, for the desktop's menu. */
export function agentCardRows(attrs: AgentCardAttrs): MenuRow[] {
  const name = attrs.workspaceName === "" ? "The agent" : attrs.workspaceName;
  const isWorking = attrs.avatar.status.mood === "working";
  const chats = [
    ...chatRows("Working on", attrs.workingOn, WORKING_DOT, attrs.onOpenChat),
    ...chatRows("Needs you", attrs.needsYou, NEEDS_YOU_DOT, attrs.onOpenChat),
  ];
  return [
    {
      kind: "header",
      key: "agent",
      render: () =>
        m("div", { class: "flex items-center gap-2" }, [
          m(
            "span",
            { class: "flex size-9 shrink-0 items-center justify-center [&>img]:size-full [&>svg]:size-full" },
            m(AvatarImage, {
              design: attrs.avatar.design,
              defaultDesign: attrs.avatar.defaultDesign,
              mood: attrs.avatar.status.mood,
              class: "size-full",
            }),
          ),
          m("div", { class: "flex min-w-0 flex-col gap-0.5" }, [
            m("span", { class: "truncate type-title text-content", "data-tray-card-name": "" }, name),
            m("div", { class: "flex items-center gap-1.5 type-caption text-content-subtle" }, [
              m("span", { class: isWorking ? activityDotClass("inline-block size-2") : statusDotClass("neutral") }),
              m("span", { "data-tray-card-status": "" }, isWorking ? "Working" : "Idle"),
            ]),
          ]),
        ]),
    },
    ...chats,
    ...(chats.length === 0 ? [] : [{ kind: "divider" } as const]),
    { kind: "action", key: "change-avatar", label: "Change avatar...", onSelect: attrs.onChangeAvatar },
    { kind: "action", key: "float", label: "Float", onSelect: attrs.onFloat },
  ];
}

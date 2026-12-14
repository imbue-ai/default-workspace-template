/**
 * A person's card (the multiplayer spec, section 6.3), a menu: its header is the picture, the name ("(you)",
 * "(owner)"), the status line with its dot, then, when connected, what they are looking at (the window at the top of
 * the stack on the active desktop of their newest client); then their desktops (the ones they own, section 8.1) under
 * a section label, one row each, the one they are on marked "There now" and the one the viewer is on marked
 * "Viewing", a click viewing it (section 8.3); your own card lists your own desktops (a click switches) and ends with
 * "New desktop". A visiting agent's card shows its name, "Visiting agent", and the status line, and no desktops. On
 * an unshared workspace the owner's own entry is a neutral silhouette and the card reads "You".
 */

import m from "mithril";
import { statusDotClass, type StatusDotTone } from "@imbue/workspace-ui/src/components/activityDot";
import type { MenuRow } from "@imbue/workspace-ui/src/components/menu";
import { desktopsOf, isClientOf } from "../../model/Ownership";
import type { AppRecord, ClientRecord, Desktop, RosterParticipant, WindowRecord } from "../../model/records";
import { OWNER_KEY, type PresenceState, presenceStateOf, statusLineOf } from "../../model/Roster";
import { windowGlyph } from "../glyphs";
import { windowName } from "../windowName";
import { TrayAvatar } from "./TrayAvatar";
const CARD_PICTURE_SIZE_PX = 32;
const LOOKING_AT_ICON_SIZE = 16;

/** What a person is looking at: the window at the top of the stack on the active desktop of their newest connected
 *  client; null when they have no window open or no client of theirs is known. */
export interface LookingAt {
  readonly window: WindowRecord;
  readonly app: AppRecord | undefined;
  readonly desktop: Desktop;
}

/** A person's newest client: the most recently seen connected one, else the most recently seen; undefined when no
 *  client of theirs is known. */
function newestClientOf(entry: RosterParticipant, clients: readonly ClientRecord[]): ClientRecord | undefined {
  const own = clients
    .filter((client) => isClientOf(entry, client))
    .sort((left, right) => right.last_seen.localeCompare(left.last_seen));
  return own.find((client) => client.is_connected) ?? own[0];
}

/** The desktop a person is on: their newest connected client's active desktop; null when no connected client of
 *  theirs is known. */
export function desktopOfPerson(entry: RosterParticipant, clients: readonly ClientRecord[]): string | null {
  const newest = newestClientOf(entry, clients);
  return newest === undefined || !newest.is_connected ? null : newest.active_desktop;
}

export function lookingAtOf(
  entry: RosterParticipant,
  clients: readonly ClientRecord[],
  desktops: readonly Desktop[],
  apps: readonly AppRecord[],
): LookingAt | null {
  const newest = newestClientOf(entry, clients);
  if (newest === undefined || newest.active_desktop === null) return null;
  const desktop = desktops.find((candidate) => candidate.id === newest.active_desktop);
  if (desktop === undefined) return null;
  const [windowId] = newest.shown;
  const window = windowId === undefined ? undefined : desktop.windows.find((candidate) => candidate.id === windowId);
  if (window === undefined) return null;
  return { window, app: apps.find((app) => app.name === window.app), desktop };
}

export interface PersonCardAttrs {
  readonly entry: RosterParticipant;
  readonly isOwn: boolean;
  readonly now: Date;
  readonly clients: readonly ClientRecord[];
  readonly desktops: readonly Desktop[];
  readonly apps: readonly AppRecord[];
  readonly activeDesktopId: string | null;
  /** A click on a desktop row: a switch onto your own, a viewing of anyone else's. */
  readonly onOpenDesktop: (desktopId: string) => void;
  readonly onNewDesktop: () => void;
}

/** The part of an address after the @, or null when there is none to read it from. */
export function domainOf(email: string | null): string | null {
  if (email === null) return null;
  const at = email.lastIndexOf("@");
  return at === -1 || at === email.length - 1 ? null : email.slice(at + 1);
}

const TONE_BY_PRESENCE: Record<PresenceState, StatusDotTone> = {
  active: "success",
  idle: "warning",
  offline: "neutral",
  invited: "neutral",
};

/** The header's line of what they are looking at, or null when there is nothing to say. */
function lookingAtLine(looking: LookingAt, isIdle: boolean): m.Vnode {
  return m("div", { class: "mt-2 flex flex-col gap-1", "data-tray-card-looking": looking.window.id }, [
    m("div", { class: "type-caption text-content-subtlest" }, isIdle ? "Last seen in" : "Looking at"),
    m("div", { class: "flex items-center gap-1.5" }, [
      m(
        "span",
        { class: "flex size-icon shrink-0 items-center [&>svg]:size-full" },
        m.trust(windowGlyph(looking.app, LOOKING_AT_ICON_SIZE)),
      ),
      m(
        "span",
        { class: "truncate" },
        looking.window.title !== ""
          ? windowName(looking.app, looking.window.title)
          : (looking.app?.display_name ?? looking.window.app),
      ),
    ]),
  ]);
}

/** A desktop row's marks: "There now" where they are, "Viewing" where the viewer is. */
function desktopMarks(
  desktop: Desktop,
  entry: RosterParticipant,
  theirDesktopId: string | null,
  activeDesktopId: string | null,
): m.Children {
  return [
    desktop.id === theirDesktopId
      ? m(
          "span",
          {
            class: "flex shrink-0 items-center gap-1 type-caption text-content-subtlest",
            "data-tray-card-there": desktop.id,
          },
          [
            // Their own colour, the one their picture and the viewing outline wear.
            m("span", {
              class: "inline-block size-1.5 shrink-0 rounded-full bg-fill",
              style: { "--fill-color": entry.color },
            }),
            "There now",
          ],
        )
      : null,
    desktop.id === activeDesktopId
      ? m("span", { class: "shrink-0 type-caption text-content-subtlest" }, "Viewing")
      : null,
  ];
}

/** The card's rows, for the desktop's menu. */
export function personCardRows(attrs: PersonCardAttrs): MenuRow[] {
  const { entry, isOwn, now } = attrs;
  const isAnonymousOwner = entry.key === OWNER_KEY;
  const name = isAnonymousOwner ? "You" : entry.display_name + (isOwn ? " (you)" : entry.is_owner ? " (owner)" : "");
  const state = presenceStateOf(entry, now);
  const isVisitingAgent = entry.kind === "visiting_agent";
  const looking =
    state === "offline" || state === "invited" || isVisitingAgent
      ? null
      : lookingAtOf(entry, attrs.clients, attrs.desktops, attrs.apps);
  const desktops = isVisitingAgent || entry.kind === "invited" ? [] : desktopsOf(entry, attrs.desktops);
  // Where they are now, as the clients were read when the card opened; your own card says where you are
  // through "Viewing" alone.
  const theirDesktopId = isOwn || state === "offline" ? null : desktopOfPerson(entry, attrs.clients);
  const rows: MenuRow[] = [
    {
      kind: "header",
      key: "person",
      render: () => [
        m("div", { class: "flex items-center gap-2" }, [
          m(TrayAvatar, { entry, sizePx: CARD_PICTURE_SIZE_PX, isFaded: false }),
          m("div", { class: "flex min-w-0 flex-col gap-0.5" }, [
            m("div", { class: "truncate type-title text-content", "data-tray-card-name": "" }, name),
            m("div", { class: "flex items-center gap-1.5 type-caption text-content-subtle" }, [
              m("span", { class: statusDotClass(TONE_BY_PRESENCE[state], { dashed: state === "invited" }) }),
              m(
                "span",
                { "data-tray-card-status": "" },
                isVisitingAgent ? `Visiting agent · ${statusLineOf(entry, now)}` : statusLineOf(entry, now),
              ),
            ]),
            // Nobody granted them by name: their email's domain is what lets them in, so a granter looking for
            // them in the share panel finds the domain, not a row of their own.
            entry.is_admitted_by_domain
              ? m(
                  "div",
                  { class: "type-caption text-content-subtlest", "data-tray-card-domain": "" },
                  `Here through ${domainOf(entry.email) ?? "a domain grant"}`,
                )
              : null,
          ]),
        ]),
        looking === null ? null : lookingAtLine(looking, state === "idle"),
      ],
    },
  ];
  if (desktops.length === 0 && !isOwn) return rows;
  rows.push({ kind: "section", label: isOwn ? "Your desktops" : `${entry.display_name}'s desktops` });
  for (const desktop of desktops) {
    rows.push({
      kind: "action",
      key: `desktop:${desktop.id}`,
      label: desktop.name,
      icon: "columns",
      trailing: desktopMarks(desktop, entry, theirDesktopId, attrs.activeDesktopId),
      onSelect: () => attrs.onOpenDesktop(desktop.id),
    });
  }
  if (isOwn) {
    rows.push({
      kind: "action",
      key: "new-desktop",
      label: "New desktop",
      icon: "plus",
      tone: "quiet",
      onSelect: attrs.onNewDesktop,
    });
  }
  return rows;
}

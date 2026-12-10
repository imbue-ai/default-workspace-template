/**
 * The viewing chrome's chip (the multiplayer spec, section 8.3): while this window views a desktop that is not the
 * viewer's own, the tray is replaced by a filled chip in the owner's colour with their picture, "<Name> ·
 * <Desktop name>", and a "Stop viewing" button. The outline around the whole desktop is the App's; the chip runs
 * into it at the bar's corner.
 */

import m from "mithril";
import { Button } from "@imbue/workspace-ui/src/components/Button";
import type { Desktop, RosterParticipant } from "../../model/records";
import { TrayAvatar } from "./TrayAvatar";

const OWNER_PICTURE_SIZE_PX = 28;
const STOP_VIEWING_LABEL = "Stop viewing";

export interface ViewingChipAttrs {
  readonly desktop: Desktop;
  /** The desktop's owner as the roster lists them; null for one whose owner has left the roster. */
  readonly owner: RosterParticipant | null;
  /** The owner's colour, which the outline wears too. */
  readonly color: string;
  readonly onStopViewing: () => void;
}

/** The name the chip gives a desktop's owner: the roster's, or nobody's for a desktop left behind. */
function viewedOwnerName(owner: RosterParticipant | null): string {
  return owner === null ? "Left behind" : owner.display_name;
}

export const ViewingChip: m.Component<ViewingChipAttrs> = {
  view(vnode) {
    const { desktop, owner, color, onStopViewing } = vnode.attrs;
    return m(
      "div",
      {
        "data-tray-widget": "viewing",
        "data-viewing-desktop": desktop.id,
        class:
          "tray-viewing -mr-2 flex items-center gap-2 self-stretch rounded-tl-xl pr-(--desk-viewing-outline) " +
          "pb-(--desk-viewing-outline) pl-3 bg-fill text-content-on-fill",
        style: { "--fill-color": color },
      },
      [
        owner === null
          ? null
          : m(
              "span",
              { class: "flex shrink-0 items-center rounded-full ring-2 ring-surface-raised" },
              m(TrayAvatar, { entry: owner, sizePx: OWNER_PICTURE_SIZE_PX, isFaded: false }),
            ),
        m("span", { class: "flex min-w-0 items-baseline gap-1 type-label" }, [
          m("span", { class: "truncate", "data-viewing-owner": "" }, viewedOwnerName(owner)),
          m("span", { class: "truncate font-regular opacity-dimmed" }, ` · ${desktop.name}`),
        ]),
        // The system's small button: a raised chip reads on any person's colour, and carries the hover, pressed and
        // focus states every button does.
        m(
          Button,
          {
            variant: "secondary",
            sm: true,
            "data-stop-viewing": "",
            onclick: onStopViewing,
          },
          STOP_VIEWING_LABEL,
        ),
      ],
    );
  },
};

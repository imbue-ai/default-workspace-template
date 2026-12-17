/**
 * The avatar chooser (pinned-taskbar-entries plan section 4.7): a dialog on the shared Modal with every
 * design's still image (the workspace's own character drawn live, in the theme's avatar colour), the workspace's
 * choice marked, a link to the chosen design's original, and
 * "Design your own...", which drafts the design prompt into the pinned window whose app declares a launch
 * path at its home path taking a draft (the shell names no app), unsent. Choosing a design writes the
 * workspace's selection; every window, this one included, follows the shell's broadcast.
 */

import { LINK_IN_TEXT_CLASS } from "@imbue/workspace-ui/src/components/page";
import m from "mithril";
import { tileClass } from "@imbue/workspace-ui/src/components/Card";
import { Button } from "@imbue/workspace-ui/src/components/Button";
import { hoverTooltipAttrs } from "@imbue/workspace-ui/src/components/hoverTooltip";
import { icon } from "@imbue/workspace-ui/src/components/icons";
import { Modal } from "@imbue/workspace-ui/src/components/Modal";
import { startDownload } from "@imbue/workspace-ui/src/download";
import { TILE_PART, partAttrs } from "@imbue/workspace-ui/src/themes/parts";
import { avatarImageUrl, avatarSourceUrl } from "../model/api";
import type { ShownFailure } from "@imbue/workspace-ui/src/app_contract";
import { FailureState } from "@imbue/workspace-ui/src/components/FailureButtons";
import type { AvatarDesign } from "../model/records";
import type { FailureConnection } from "../store/DesktopStore";
import { STILL_BODY_SPAN } from "@imbue/workspace-ui/src/character/appearance";
import { IMBUE_CHARACTER_DESIGN_ID, ImbueCharacter } from "@imbue/workspace-ui/src/character/ImbueCharacter";

/** The disabled "Design your own..." tile's tooltip: the request goes into the pinned window of the app that takes
 *  a draft (``appName``, Chat on a stock workspace), which this desktop does not have. */
export function designOwnDisabledReason(appName: string | null): string {
  return `This needs ${appName ?? "a chat"} on this desktop.`;
}

/** The prompt "Design your own..." drafts, unsent, into the pinned window's chat. */
export const AVATAR_DESIGN_PROMPT =
  "I'd like to design my own desktop avatar. Help me draw it, show me a preview, " +
  "and replace my current avatar only after I approve the design. " +
  "Here's how I'd like it to look: ";

const CHOOSER_WIDTH_PX = 460;
/** The box a design's preview fills, `size-14`. */
const PREVIEW_PX = 56;
/** The character's width in that box: as wide as the body in the stills the other designs are previewed as. */
const CHARACTER_PREVIEW_SIZE_PX = PREVIEW_PX * STILL_BODY_SPAN;

export interface AvatarChooserDialogAttrs {
  /** The designs on offer; null while they load. */
  readonly designs: readonly AvatarDesign[] | null;
  /** Why the designs could not be read, in place of the grid; null while they load or once they have. */
  readonly loadError: ShownFailure | null;
  /** What that failure's remedies ask through (the store's ``failureConnection``). */
  readonly failureConnection: FailureConnection;
  /** Read the designs again. */
  readonly onRetry: () => void;
  /** The workspace's current design. */
  readonly selected: string;
  readonly onSelect: (design: string) => void;
  /** Null when no pinned window on this desktop takes a draft. */
  readonly onDesignOwn: (() => void) | null;
  /** Why "Design your own..." is disabled, shown on its hover. */
  readonly designOwnDisabledReason: string;
  readonly onClose: () => void;
  /** Tell the user the chosen design's original did not download. */
  readonly onDownloadFailed: (note: string) => void;
}

/** A design's preview: its still image, or, for the workspace's own character, the character itself, which wears
 *  the theme's avatar colour as it does in the taskbar (an image of it could not). */
function designPicture(design: AvatarDesign): m.Children {
  if (design.id === IMBUE_CHARACTER_DESIGN_ID) {
    return m(
      "span",
      { class: "flex size-14 items-center justify-center" },
      m(ImbueCharacter, { mood: "idle", interactive: false, shadow: false, size: CHARACTER_PREVIEW_SIZE_PX }),
    );
  }
  return m("img", {
    ...partAttrs("avatar"),
    "data-avatar-kind": "image",
    src: avatarImageUrl(design.id, "idle", true),
    alt: "",
    draggable: false,
    class: "size-14",
  });
}

function designCell(design: AvatarDesign, attrs: AvatarChooserDialogAttrs): m.Vnode {
  const isSelected = design.id === attrs.selected;
  return m(
    "button",
    {
      key: design.id,
      type: "button",
      "data-avatar-design": design.id,
      ...TILE_PART,
      "aria-pressed": isSelected ? "true" : "false",
      class: tileClass({
        selected: isSelected,
        extra: `flex min-w-0 flex-col items-center gap-1 p-2 type-caption ${isSelected ? "text-content" : "text-content-subtle"}`,
      }),
      onclick: () => attrs.onSelect(design.id),
    },
    [designPicture(design), m("span", { class: "w-full truncate text-center" }, design.label)],
  );
}

function designGrid(attrs: AvatarChooserDialogAttrs): m.Children {
  if (attrs.loadError !== null) {
    return m(FailureState, {
      connection: attrs.failureConnection,
      failure: attrs.loadError,
      action: { label: "Try again", onclick: attrs.onRetry },
      inline: true,
      extra: "avatar-designs-failure",
    });
  }
  if (attrs.designs === null)
    return m("p", { class: "type-caption text-content-subtlest", role: "status" }, "Loading designs…");
  return m("div", { class: "grid grid-cols-4 gap-2" }, [
    ...attrs.designs.map((design) => designCell(design, attrs)),
    designOwnTile(attrs),
  ]);
}

/** "Design your own...": the grid's last cell, which drafts the design prompt into the chat. */
function designOwnTile(attrs: AvatarChooserDialogAttrs): m.Vnode {
  const isDisabled = attrs.onDesignOwn === null;
  return m(
    "button",
    {
      key: "design-own",
      type: "button",
      "aria-disabled": isDisabled ? "true" : undefined,
      ...hoverTooltipAttrs(isDisabled ? attrs.designOwnDisabledReason : null),
      class: tileClass({
        dashed: true,
        disabled: isDisabled,
        extra: "avatar-design-own flex min-w-0 flex-col items-center justify-center gap-1 p-2",
      }),
      onclick: () => attrs.onDesignOwn?.(),
    },
    [
      m("span", { "aria-hidden": "true", class: "flex text-content-subtle" }, m.trust(icon("plus", { size: 20 }))),
      m("span", { class: "type-caption text-center text-content-subtle" }, "Design your own..."),
    ],
  );
}

export function AvatarChooserDialog(): m.Component<AvatarChooserDialogAttrs> {
  /** Whether a design has been pressed since the dialog opened: from then on the desktop behind is left undimmed. */
  let hasPicked = false;
  return {
    view(vnode) {
      const attrs: AvatarChooserDialogAttrs = {
        ...vnode.attrs,
        onSelect: (id) => {
          hasPicked = true;
          vnode.attrs.onSelect(id);
        },
      };
      const selected = attrs.designs?.find((design) => design.id === attrs.selected);
      return m(
        Modal,
        {
          width: CHOOSER_WIDTH_PX,
          title: "Choose avatar",
          onDismiss: attrs.onClose,
          onEscape: attrs.onClose,
          // The avatar on the desktop behind changes with each pick, so the first one fades the dimming away.
          scrim: hasPicked ? "clear" : "dim",
          card: { "data-avatar-chooser": "", role: "dialog", "aria-label": "Choose avatar" },
          actions: m(
            Button,
            {
              variant: "primary",
              extra: "avatar-chooser-done",
              onclick: attrs.onClose,
              // The menu row that opened the dialog is gone on the same redraw, so focus starts in the dialog.
              oncreate: (created) => (created.dom as HTMLButtonElement).focus(),
            },
            "Done",
          ),
        },
        m("div", { class: "mb-6" }, [
          designGrid(attrs),
          // Only a design the catalog lists has an original to fetch.
          selected === undefined
            ? null
            : m(
                "a",
                {
                  class: `type-caption mt-2 inline-block ${LINK_IN_TEXT_CLASS}`,
                  "data-avatar-source": "",
                  href: avatarSourceUrl(selected.id),
                  ...hoverTooltipAttrs(selected.source_path),
                  onclick: (event: MouseEvent) => {
                    event.preventDefault();
                    startDownload(
                      document,
                      avatarSourceUrl(selected.id),
                      `${selected.id}.svg`,
                      attrs.onDownloadFailed,
                    );
                  },
                },
                "Original SVG",
              ),
        ]),
      );
    },
  };
}

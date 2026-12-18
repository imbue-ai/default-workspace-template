/**
 * The wallpaper chooser (the multiplayer spec, section 8.2): what the desktop settings dialog became once a
 * desktop's name moved to the overview and its colour and glyph went away. Opened from "Change wallpaper..." on the
 * backdrop's context menu, it offers the bundled wallpapers and the files in the workspace's wallpapers directory,
 * and the theme's default. There is nothing to save: the wallpaper picked is the desktop's wallpaper from that
 * press on, and the dialog only closes.
 */

import m from "mithril";
import { tileClass } from "@imbue/workspace-ui/src/components/Card";
import { Button } from "@imbue/workspace-ui/src/components/Button";
import { hoverTooltipAttrs } from "@imbue/workspace-ui/src/components/hoverTooltip";
import { icon, type IconName } from "@imbue/workspace-ui/src/components/icons";
import { Modal } from "@imbue/workspace-ui/src/components/Modal";
import type { ShownFailure } from "@imbue/workspace-ui/src/app_contract";
import { FailureState } from "@imbue/workspace-ui/src/components/FailureButtons";
import type { Desktop, Wallpaper, WallpaperListing } from "../model/records";
import type { FailureConnection } from "../store/DesktopStore";

const WALLPAPER_NOT_SAVED = "The wallpaper couldn't be saved";

export interface WallpaperChooserDialogAttrs {
  readonly desktop: Desktop;
  /** The wallpapers on offer, bundled first; null while they load. */
  readonly wallpapers: readonly WallpaperListing[] | null;
  /** Why the wallpapers could not be read, in place of them; null while they load or once they have. */
  readonly loadError: ShownFailure | null;
  /** What that failure's remedies ask through (the store's ``failureConnection``). */
  readonly failureConnection: FailureConnection;
  /** Read the wallpapers again. */
  readonly onRetry: () => void;
  /** Tell a pick the shell refused, named by what failed (a sentence stem): the shell toasts it. */
  readonly onFailure: (whatFailed: string, error: unknown) => void;
  /** A wallpaper was picked: make it the desktop's. Rejects when the shell refuses it. */
  readonly onPick: (wallpaper: Wallpaper | null) => Promise<void>;
  /** Draft the request to add a wallpaper into the chat; null when no window on this desktop takes a draft. */
  readonly onAddWallpaper: (() => void) | null;
  /** Draft the request to generate a wallpaper into the chat; null when no window on this desktop takes a draft. */
  readonly onGenerateWallpaper: (() => void) | null;
  readonly onClose: () => void;
}

/**
 * The tiles: four across, filling the dialog, with four and a half rows on show so a longer list plainly scrolls.
 * With 8px gaps a 4:3 tile is three sixteenths of the width less 4.5px tall, so four and a half rows and the four
 * gaps between them come to 84.375% of the width plus 11.75px. The list clips what leaves it, so it is padded by 8px
 * (and pulled back out by as much) to leave room for the chosen tile's ring on a tile grown under the pointer. The
 * list shows its rows through its bottom padding, so only the top padding adds to the height: 84.375% of the width
 * plus 19.75px, 4.9375 steps of the spacing scale.
 */
const PICKER_GRID_CLASS =
  "-m-2 grid max-h-[calc(84.375cqw+var(--spacing)*4.9375)] grid-cols-4 gap-2 overflow-y-auto p-2";

/** Said when the picture picked for "Add wallpaper" did not reach the chat's draft. */
export const WALLPAPER_NOT_ATTACHED_NOTICE =
  "The picture could not be attached. Attach it to the message in the chat.";

/** The prompt "Add wallpaper" drafts, unsent, into the chat, which the picture picked is attached to. */
export const ADD_WALLPAPER_PROMPT = "Add the attached picture to my wallpapers.";

/** The prompt "Generate wallpaper" drafts, unsent, into the chat, for the user to finish with what they want. */
export const GENERATE_WALLPAPER_PROMPT = "Generate a wallpaper and add it to my wallpapers. Make it a picture of ";

export function isSameWallpaper(first: Wallpaper | null, second: Wallpaper | null): boolean {
  if (first === null || second === null) return first === second;
  return first.kind === second.kind && first.name === second.name;
}

export function WallpaperChooserDialog(): m.Component<WallpaperChooserDialogAttrs> {
  /** The pick on its way to the shell, lit at once; cleared when the shell has answered. */
  let pending: { readonly wallpaper: Wallpaper | null } | null = null;
  /** Whether a wallpaper has been pressed since the dialog opened: from then on the desktop behind is left undimmed. */
  let hasPicked = false;

  async function pick(attrs: WallpaperChooserDialogAttrs, wallpaper: Wallpaper | null): Promise<void> {
    hasPicked = true;
    const mine = { wallpaper };
    pending = mine;
    try {
      await attrs.onPick(wallpaper);
    } catch (e) {
      // The latest pick's refusal is toasted, and the picker goes back to the desktop's own wallpaper.
      if (pending === mine) attrs.onFailure(WALLPAPER_NOT_SAVED, e);
    }
    if (pending === mine) pending = null;
    m.redraw();
  }

  /**
   * The wallpaper the picker lights: the pick in flight, else the desktop's own, or null (the default) when the
   * wallpapers on offer do not have it.
   *
   * A reference outlives the file it names -- a bundled wallpaper the shell stopped shipping, a file taken back out
   * of the wallpapers directory -- and the backdrop already draws the default in its place. The picker says the
   * same thing rather than leaving every tile unlit. While the listings are still loading there is nothing to check
   * it against, so the reference stands.
   */
  function shownWallpaper(attrs: WallpaperChooserDialogAttrs): Wallpaper | null {
    const wallpaper = pending === null ? attrs.desktop.wallpaper : pending.wallpaper;
    const listings = attrs.wallpapers;
    if (wallpaper === null || listings === null) return wallpaper;
    return listings.some((listing) => isSameWallpaper({ kind: listing.kind, name: listing.name }, wallpaper))
      ? wallpaper
      : null;
  }

  function wallpaperChoice(
    attrs: WallpaperChooserDialogAttrs,
    label: string,
    value: Wallpaper | null,
    url: string | null,
    selected: Wallpaper | null,
  ): m.Vnode {
    const isSelected = isSameWallpaper(value, selected);
    return m("button", {
      type: "button",
      "data-wallpaper": value === null ? "default" : `${value.kind}:${value.name}`,
      class: tileClass({ selected: isSelected, extra: "aspect-4/3 w-full overflow-hidden bg-cover bg-center" }),
      // The tile is the image alone; its name is said to a screen reader and shown on hover.
      "aria-label": label,
      ...hoverTooltipAttrs(label, "above"),
      // The default tile shows the default itself: the theme's wallpaper on its backdrop.
      style:
        url === null
          ? "background-color: var(--desk-backdrop); background-image: var(--desk-default-wallpaper)"
          : `background-image: url("${url}")`,
      "aria-pressed": isSelected ? "true" : "false",
      onclick: () => pick(attrs, value),
    });
  }

  /**
   * A tile that asks the chat for a wallpaper rather than being one: "Add" drafts the request a picked picture is
   * attached to, "Generate" the request to make one. The tile says its verb to fit; its full name is said to a
   * screen reader and shown on hover.
   */
  function requestTile(dataAttr: string, verb: string, glyph: IconName, onclick: () => void): m.Vnode {
    const name = `${verb} wallpaper`;
    return m(
      "button",
      {
        type: "button",
        [dataAttr]: "",
        "aria-label": name,
        ...hoverTooltipAttrs(name, "above"),
        class: tileClass({
          dashed: true,
          extra: "flex aspect-4/3 w-full flex-col items-center justify-center gap-1",
        }),
        onclick,
      },
      [
        m("span", { "aria-hidden": "true", class: "flex text-content-subtle" }, m.trust(icon(glyph, { size: 20 }))),
        m("span", { class: "type-caption text-center text-content-subtle" }, verb),
      ],
    );
  }

  function wallpaperPicker(attrs: WallpaperChooserDialogAttrs): m.Children {
    if (attrs.loadError !== null) {
      return m(FailureState, {
        connection: attrs.failureConnection,
        failure: attrs.loadError,
        action: { label: "Try again", onclick: attrs.onRetry },
        inline: true,
        extra: "wallpapers-failure",
      });
    }
    if (attrs.wallpapers === null)
      return m("p", { class: "type-caption text-content-subtlest" }, "Loading wallpapers…");
    const selected = shownWallpaper(attrs);
    return m("div", { class: PICKER_GRID_CLASS, role: "group", "aria-label": `Wallpaper of ${attrs.desktop.name}` }, [
      wallpaperChoice(attrs, "Default", null, null, selected),
      attrs.wallpapers.map((listing) =>
        wallpaperChoice(attrs, listing.name, { kind: listing.kind, name: listing.name }, listing.url, selected),
      ),
      attrs.onAddWallpaper === null ? null : requestTile("data-add-wallpaper", "Add", "plus", attrs.onAddWallpaper),
      attrs.onGenerateWallpaper === null
        ? null
        : requestTile("data-generate-wallpaper", "Generate", "sparkle", attrs.onGenerateWallpaper),
    ]);
  }

  return {
    view(vnode) {
      const attrs = vnode.attrs;
      return m(
        Modal,
        {
          onDismiss: attrs.onClose,
          onEscape: attrs.onClose,
          // The desktop behind shows each pick as it is made, so the first one fades the dimming away.
          scrim: hasPicked ? "clear" : "dim",
          title: "Change wallpaper",
          card: { "data-wallpaper-chooser": attrs.desktop.id },
          actions: [
            m(Button, { variant: "primary", extra: "wallpaper-chooser-done", onclick: attrs.onClose }, "Done"),
          ],
        },
        m("div", { class: "mb-6" }, m("div", { class: "@container" }, wallpaperPicker(attrs))),
      );
    },
  };
}

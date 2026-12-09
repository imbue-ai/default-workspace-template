/**
 * The wallpaper chooser (the multiplayer spec, section 8.2): what the desktop settings dialog became once a
 * desktop's name moved to the overview and its colour and glyph went away. Opened from "Change wallpaper..." on the
 * backdrop's context menu, it offers the bundled wallpapers and the files in the workspace's wallpapers directory,
 * and the theme's default. A wallpaper picked here is shown on the desktop behind the dialog at once, for this
 * viewer alone; Save keeps it and Cancel puts the desktop's own back. It closes on Cancel, Escape or Save alone.
 */

import m from "mithril";
import { tileClass } from "@imbue/workspace-ui/src/components/Card";
import { FIELD_ERROR_CLASS } from "@imbue/workspace-ui/src/components/Input";
import { Button } from "@imbue/workspace-ui/src/components/Button";
import { hoverTooltipAttrs } from "@imbue/workspace-ui/src/components/hoverTooltip";
import { Modal } from "@imbue/workspace-ui/src/components/Modal";
import type { Desktop, Wallpaper, WallpaperListing } from "../model/records";

export interface WallpaperChooserDialogAttrs {
  readonly desktop: Desktop;
  /** The wallpapers on offer, bundled first; null while they load. */
  readonly wallpapers: readonly WallpaperListing[] | null;
  /** A wallpaper was picked: show it on the desktop until the dialog saves or closes. */
  readonly onPreview: (wallpaper: Wallpaper | null) => void;
  readonly onSave: (wallpaper: Wallpaper | null) => Promise<void>;
  readonly onCancel: () => void;
}

/**
 * The tiles: three across, filling the dialog, with three and a half rows on show so a longer list plainly scrolls.
 * With 8px gaps a 4:3 tile is a quarter of the width less 4px tall, so three and a half rows and the three gaps
 * between them come to 87.5% of the width plus 10px. The list clips what leaves it, so it is padded by 4px (and
 * pulled back out by as much) to leave room for the chosen tile's ring.
 */
const PICKER_GRID_CLASS = "-m-1 grid max-h-[calc(87.5cqw+18px)] grid-cols-3 gap-2 overflow-y-auto p-1";

export function isSameWallpaper(first: Wallpaper | null, second: Wallpaper | null): boolean {
  if (first === null || second === null) return first === second;
  return first.kind === second.kind && first.name === second.name;
}

export function WallpaperChooserDialog(): m.Component<WallpaperChooserDialogAttrs> {
  let wallpaper: Wallpaper | null = null;
  let isSaving = false;
  let error: string | null = null;

  async function save(attrs: WallpaperChooserDialogAttrs): Promise<void> {
    if (isSaving) return;
    isSaving = true;
    error = null;
    m.redraw();
    try {
      await attrs.onSave(resolvedWallpaper(attrs.wallpapers));
    } catch (e) {
      error = (e as Error).message;
      isSaving = false;
    }
    m.redraw();
  }

  /**
   * The held reference, or null when the wallpapers on offer do not have it.
   *
   * A reference outlives the file it names -- a bundled wallpaper the shell stopped shipping, a
   * file taken back out of the wallpapers directory -- and the backdrop already draws the default
   * in its place. The picker says the same thing rather than leaving every swatch unlit, and a
   * save writes what the picker showed, so agreeing with the backdrop also clears the dead
   * reference. While the listings are still loading there is nothing to check it against, so the
   * reference stands.
   */
  function resolvedWallpaper(listings: readonly WallpaperListing[] | null): Wallpaper | null {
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
      class: tileClass({
        selected: isSelected,
        extra: "aspect-4/3 w-full overflow-hidden bg-cover bg-center",
      }),
      // The tile is the image alone; its name is said to a screen reader and shown on hover.
      "aria-label": label,
      ...hoverTooltipAttrs(label, "above"),
      // The default tile shows the default itself: the theme's wallpaper on its backdrop.
      style:
        url === null
          ? "background-color: var(--desk-backdrop); background-image: var(--desk-default-wallpaper)"
          : `background-image: url("${url}")`,
      "aria-pressed": isSelected ? "true" : "false",
      onclick() {
        wallpaper = value;
        attrs.onPreview(value);
      },
    });
  }

  function wallpaperPicker(attrs: WallpaperChooserDialogAttrs): m.Children {
    if (attrs.wallpapers === null)
      return m("p", { class: "type-caption text-content-subtlest" }, "Loading wallpapers…");
    const selected = resolvedWallpaper(attrs.wallpapers);
    return m("div", { class: PICKER_GRID_CLASS, role: "group", "aria-label": `Wallpaper of ${attrs.desktop.name}` }, [
      wallpaperChoice(attrs, "Default", null, null, selected),
      attrs.wallpapers.map((listing) =>
        wallpaperChoice(attrs, listing.name, { kind: listing.kind, name: listing.name }, listing.url, selected),
      ),
    ]);
  }

  return {
    oninit(vnode) {
      wallpaper = vnode.attrs.desktop.wallpaper;
    },
    view(vnode) {
      const attrs = vnode.attrs;
      return m(
        Modal,
        {
          // A press outside does not close it: the desktop behind is showing the pick, and only Cancel, Escape or
          // Save says what becomes of that.
          onDismiss: () => {},
          onEscape: attrs.onCancel,
          title: "Change wallpaper",
          card: { "data-wallpaper-chooser": attrs.desktop.id },
          actions: [
            m(Button, { onclick: attrs.onCancel, disabled: isSaving }, "Cancel"),
            m(
              Button,
              {
                variant: "primary",
                extra: "wallpaper-chooser-save",
                onclick: () => save(attrs),
                // Nothing to save until the pick differs from the desktop's own wallpaper.
                disabled: isSaving || isSameWallpaper(resolvedWallpaper(attrs.wallpapers), attrs.desktop.wallpaper),
              },
              isSaving ? "Saving..." : "Save",
            ),
          ],
        },
        [
          m("div", { class: "@container mb-3" }, wallpaperPicker(attrs)),
          error ? m("p", { class: FIELD_ERROR_CLASS, role: "alert" }, error) : null,
        ],
      );
    },
  };
}

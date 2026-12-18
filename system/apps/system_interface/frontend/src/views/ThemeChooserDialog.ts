/**
 * The theme chooser (docs/system/blueprint/workspace-themes/): the desktop's theme and the workspace's default,
 * with a tile per theme pictured by how it draws the Files icon, "Make your own..." drafting the design prompt
 * into the chat, and a live preview while the desktop is on screen. Opened from "Change theme..." on the
 * backdrop's context menu (the desktop settings dialog it grew up in became the wallpaper chooser when the
 * multiplayer overview took the desktop's name; its colour and glyph went away).
 */

import m from "mithril";
import { tileClass } from "@imbue/workspace-ui/src/components/Card";
import { Button } from "@imbue/workspace-ui/src/components/Button";
import { hoverTooltipAttrs } from "@imbue/workspace-ui/src/components/hoverTooltip";
import { Checkbox } from "@imbue/workspace-ui/src/components/Checkbox";
import { Modal } from "@imbue/workspace-ui/src/components/Modal";
import { icon } from "@imbue/workspace-ui/src/components/icons";
import { TILE_PART } from "@imbue/workspace-ui/src/themes/parts";
import type { ShownFailure } from "@imbue/workspace-ui/src/app_contract";
import { FailureState } from "@imbue/workspace-ui/src/components/FailureButtons";
import type { Desktop } from "../model/records";
import type { FailureConnection } from "../store/DesktopStore";
import { availableTheme, resolveDesktopTheme, type ThemeCatalog, type ThemeRecord } from "../model/themes";
import { glyph as genericGlyph } from "./glyphs";
import { IMBUE_MARK_MARKUP, THEME_PALETTE_MARKUP } from "./themePictures";

/** A theme tile's own layout: its picture over its name, at one width. */
const THEME_TILE_LAYOUT = "flex w-28 shrink-0 flex-col items-center gap-1 p-2";

export interface ThemeChooserDialogAttrs {
  readonly desktop: Desktop;
  /** Tell a save that failed, named by what failed (a sentence stem): the shell toasts it. */
  readonly onFailure: (whatFailed: string, error: unknown) => void;
  readonly onSave: (themeChoice: ThemeChoice) => Promise<void>;
  readonly onCancel: () => void;
  /** The workspace's themes; null until they have been read. */
  readonly themes: ThemeCatalog | null;
  /** Why the themes could not be read, in place of them; null while they load or once they have. */
  readonly themesLoadError: ShownFailure | null;
  /** What that failure's remedies ask through (the store's ``failureConnection``). */
  readonly failureConnection: FailureConnection;
  /** Read the themes again. */
  readonly onRetryThemes: () => void;
  /** Draft the theme prompt into the chat and close the dialog; null when no window on this desktop takes a draft. */
  readonly onMakeTheme: (() => void) | null;
  /** Show a picked theme (a theme id, or null for the workspace's default) before it is saved. */
  readonly onPreviewTheme: (choice: string | null) => void;
  /** Whether the desktop is the one on screen, where a picked theme shows before it is saved. */
  readonly isDesktopShown: boolean;
  /** The dialog closed: put back whatever the desktop has saved by then. */
  readonly onClearPreview: () => void;
}

/** What the chooser saves: the desktop's own theme (null wears the workspace's default), and whether that theme
 *  becomes the workspace's default instead, worn by every desktop without a theme of its own. */
export interface ThemeChoice {
  readonly theme: string | null;
  readonly isWorkspaceDefault: boolean;
}

/** The app whose icon pictures a theme that draws icons of its own. */
const THEME_PREVIEW_APP = "files";

const THEME_NOT_SAVED = "The theme couldn't be saved";

/** The prompt "Make your own..." drafts, unsent, into the pinned window's chat. */
export const THEME_DESIGN_PROMPT =
  "I'd like to make my own workspace theme. Design it, show me how it looks, and let me try it " +
  "in the theme chooser before anything changes. Here's the look I want: ";

/** Under the tiles of a desktop that is not on screen, where a picked theme cannot show before it is saved. */
export const THEME_PREVIEW_ELSEWHERE_HINT = "Switch to this desktop to see a theme before you save it.";

/** Where "Make your own..." would be, when no window on this desktop takes a draft. */
export const MAKE_THEME_IN_CHAT_HINT = "To make your own theme, describe the look you want in a chat.";

export function ThemeChooserDialog(): m.Component<ThemeChooserDialogAttrs> {
  let theme: string | null = null;
  let isWorkspaceDefault = false;
  let isSaving = false;
  /** Whether a theme has been pressed since the dialog opened: from then on the desktop behind is left undimmed. */
  let hasPicked = false;

  async function save(attrs: ThemeChooserDialogAttrs): Promise<void> {
    if (isSaving) return;
    isSaving = true;
    m.redraw();
    try {
      await attrs.onSave({
        theme,
        isWorkspaceDefault:
          isWorkspaceDefault && attrs.themes !== null && availableTheme(attrs.themes, theme) !== null,
      });
    } catch (e) {
      attrs.onFailure(THEME_NOT_SAVED, e);
      isSaving = false;
    }
    m.redraw();
  }

  /** A theme's picture in its tile: its own Files icon, else its generic program icon (an icon a theme
   *  derives is drawn in the page only for the theme being worn). A theme that draws none is pictured by
   *  the workspace's own mark when it is built in, and by a painter's palette when it was added here;
   *  an unavailable theme, whose files are not served, by a generic glyph. */
  function themePicture(record: ThemeRecord): m.Children {
    const icons = record.available ? record.icons : null;
    const url = icons === null ? null : (icons.apps[THEME_PREVIEW_APP] ?? icons.fallback_url);
    if (record.available && url === null) {
      const isBuiltIn = record.source === "builtin";
      return m(
        "span",
        { "data-theme-picture": isBuiltIn ? "mark" : "palette", class: "flex size-8 [&>svg]:size-full" },
        m.trust(isBuiltIn ? IMBUE_MARK_MARKUP : THEME_PALETTE_MARKUP),
      );
    }
    if (url === null || icons === null) {
      return m(
        "span",
        { class: "flex size-8 items-center justify-center text-content-subtle" },
        m.trust(genericGlyph("app", 28)),
      );
    }
    return m("img", {
      class: "size-8",
      src: url,
      alt: "",
      style: icons.rendering === "pixelated" ? "image-rendering: pixelated" : undefined,
    });
  }

  /** One theme. The workspace's default is one of them, marked as such: picking it leaves the desktop on the
   *  default (null), and a desktop on the default shows it picked. */
  function themeTile(
    attrs: ThemeChooserDialogAttrs,
    record: ThemeRecord,
    isWorkspaceDefaultTheme: boolean,
    unavailableReason: string | null,
  ): m.Vnode {
    const value = isWorkspaceDefaultTheme ? null : record.id;
    const isSelected = theme === record.id || (theme === null && isWorkspaceDefaultTheme);
    const isDisabled = unavailableReason !== null;
    return m(
      "button",
      {
        type: "button",
        "data-theme": record.id,
        "data-workspace-default-theme": isWorkspaceDefaultTheme ? "" : undefined,
        ...TILE_PART,
        class: tileClass({ selected: isSelected, disabled: isDisabled, extra: THEME_TILE_LAYOUT }),
        "aria-pressed": isSelected ? "true" : "false",
        "aria-disabled": isDisabled ? "true" : undefined,
        ...hoverTooltipAttrs(unavailableReason, "below", { tone: "danger" }),
        onclick() {
          if (isDisabled) return;
          theme = value;
          hasPicked = true;
          attrs.onPreviewTheme(theme);
        },
      },
      [
        themePicture(record),
        m("span", { class: "type-caption text-center text-content" }, record.name),
        isWorkspaceDefaultTheme ? m("span", { class: "type-caption text-content-subtle" }, "Default") : null,
      ],
    );
  }

  /** "Make your own...": drafts the theme prompt into the chat, where the agent makes the theme. */
  function makeThemeTile(attrs: ThemeChooserDialogAttrs): m.Children {
    const onMakeTheme = attrs.onMakeTheme;
    if (onMakeTheme === null) return null;
    return m(
      "button",
      {
        type: "button",
        "data-make-theme": "",
        ...TILE_PART,
        class: tileClass({ dashed: true, extra: THEME_TILE_LAYOUT }),
        onclick: onMakeTheme,
      },
      [
        m(
          "span",
          { "aria-hidden": "true", class: "flex size-8 items-center justify-center text-content-subtle" },
          m.trust(icon("plus", { size: 20 })),
        ),
        m("span", { class: "type-caption text-center text-content-subtle" }, "Make your own..."),
      ],
    );
  }

  /** A saved choice that is no longer available (deleted, or failing its checks) is worn as the standard look. */
  function unavailableChoiceNote(catalog: ThemeCatalog): m.Children {
    if (theme === null || availableTheme(catalog, theme) !== null) return null;
    const chosen = theme;
    const name = catalog.themes.find((record) => record.id === chosen)?.name ?? chosen;
    return m(
      "p",
      { "data-theme-unavailable": "", class: "mb-2 type-caption text-content-subtle" },
      `This desktop's theme, ${name}, is not available, so it wears the standard look.`,
    );
  }

  function themeRow(attrs: ThemeChooserDialogAttrs): m.Children {
    const catalog = attrs.themes;
    if (catalog === null && attrs.themesLoadError !== null) {
      return m(FailureState, {
        connection: attrs.failureConnection,
        failure: attrs.themesLoadError,
        action: { label: "Try again", onclick: attrs.onRetryThemes },
        inline: true,
        extra: "themes-failure",
      });
    }
    if (catalog === null) {
      return m(
        "p",
        { "data-themes-loading": "", class: "mb-3 type-caption text-content-subtlest" },
        "Loading themes…",
      );
    }
    const defaultTheme = resolveDesktopTheme(catalog, null);
    // The standard look is the default when the catalog's own default is unavailable, and has no record of its own.
    const listed = catalog.themes.some((record) => record.id === defaultTheme.id)
      ? catalog.themes
      : [defaultTheme, ...catalog.themes];
    const tiles = listed.map((record) =>
      themeTile(
        attrs,
        record,
        record.id === defaultTheme.id,
        record.available ? null : `Unavailable: ${record.problems.join("; ")}`,
      ),
    );
    return [
      m("div", { class: "mb-2 flex flex-wrap gap-2", role: "group", "aria-label": `Theme of ${attrs.desktop.name}` }, [
        ...tiles,
        makeThemeTile(attrs),
      ]),
      attrs.onMakeTheme === null
        ? m(
            "p",
            { "data-make-theme-hint": "", class: "mb-2 type-caption text-content-subtle" },
            MAKE_THEME_IN_CHAT_HINT,
          )
        : null,
      attrs.isDesktopShown
        ? null
        : m(
            "p",
            { "data-theme-preview-hint": "", class: "mb-2 type-caption text-content-subtle" },
            THEME_PREVIEW_ELSEWHERE_HINT,
          ),
      unavailableChoiceNote(catalog),
      availableTheme(catalog, theme) === null
        ? null
        : m("label", { class: "mb-3 flex cursor-pointer items-center gap-2 type-body text-content" }, [
            m(Checkbox, {
              "data-theme-as-workspace-default": "",

              checked: isWorkspaceDefault,
              onchange(event: Event) {
                isWorkspaceDefault = (event.target as HTMLInputElement).checked;
              },
            }),
            "Make this the workspace default",
          ]),
    ];
  }

  return {
    oninit(vnode) {
      theme = vnode.attrs.desktop.theme;
    },
    onremove(vnode) {
      vnode.attrs.onClearPreview();
    },
    view(vnode) {
      const attrs = vnode.attrs;
      return m(
        Modal,
        {
          onDismiss: attrs.onCancel,
          onEscape: attrs.onCancel,
          // The desktop behind wears each theme picked before it is saved, so the first pick fades the dimming away.
          scrim: hasPicked ? "clear" : "dim",
          title: "Change theme",
          card: { "data-theme-chooser": attrs.desktop.id },
          actions: [
            m(Button, { onclick: attrs.onCancel, disabled: isSaving }, "Cancel"),
            m(
              Button,
              {
                variant: "primary",
                extra: "theme-chooser-save",
                onclick: () => save(attrs),
                disabled: isSaving,
              },
              isSaving ? "Saving..." : "Save",
            ),
          ],
        },
        m("div", { class: "mb-6" }, themeRow(attrs)),
      );
    },
  };
}

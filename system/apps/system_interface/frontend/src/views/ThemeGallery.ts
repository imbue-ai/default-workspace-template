/**
 * The theme gallery's page (docs/system/blueprint/workspace-themes/, section 8.2): every part of contract 1 in its
 * states, drawn by the shell's own components under the named theme, with every app's icon. `gallery/index.ts`
 * loads it at `/theme-gallery?theme=<id>`.
 *
 * A window here is laid over a stand-in page, as a live window is laid over its app's frame, so a theme that
 * paints over the page shows here as a page you cannot see.
 */

import m from "mithril";
import { Button, type ButtonVariant } from "@imbue/workspace-ui/src/components/Button";
import { Avatar } from "@imbue/workspace-ui/src/components/Avatar";
import { badgeClass } from "@imbue/workspace-ui/src/components/Badge";
import { tileClass } from "@imbue/workspace-ui/src/components/Card";
import { Checkbox } from "@imbue/workspace-ui/src/components/Checkbox";
import { Switch } from "@imbue/workspace-ui/src/components/Switch";
import { icon } from "@imbue/workspace-ui/src/components/icons";
import { inputClass } from "@imbue/workspace-ui/src/components/Input";
import { hoverTooltipAttrs, TOOLTIP_CLASS } from "@imbue/workspace-ui/src/components/hoverTooltip";
import {
  MODAL_ACTIONS_CLASS,
  MODAL_CARD_CLASS,
  MODAL_HEADER_CLASS,
  MODAL_MESSAGE_CLASS,
  MODAL_TITLE_CLASS,
} from "@imbue/workspace-ui/src/components/Modal";
import { menuCardClass, menuDividerClass, menuRowClass } from "@imbue/workspace-ui/src/components/menu";
import { SECTION_HEADING_CLASS, listRowClass, pageHeader } from "@imbue/workspace-ui/src/components/page";
import {
  BADGE_PART,
  FIELD_PART,
  LIST_ROW_PART,
  MENU_ITEM_PART,
  MENU_PART,
  MENU_SEPARATOR_PART,
  PARTS,
  TILE_PART,
  partAttrs,
} from "@imbue/workspace-ui/src/themes/parts";
import { failureSentence } from "@imbue/workspace-ui/src/models/failure";
import { describeRequestFailure } from "@imbue/workspace-ui/src/models/request-error";
import { avatarImageUrl } from "../model/api";
import type { ShownFailure } from "@imbue/workspace-ui/src/app_contract";
import { STANDARD_WINDOW_SETTINGS, type AppRecord } from "../model/records";
import { chromeOf, resolveDesktopTheme, type ThemeCatalog, type ThemeRecord } from "../model/themes";
import { IMBUE_CHARACTER_DESIGN_ID, ImbueCharacter } from "@imbue/workspace-ui/src/character/ImbueCharacter";
import { appGlyph } from "./glyphs";
import { LauncherField } from "./LauncherField";
import { TaskbarEntry } from "./TaskbarEntry";
import { TitleBar } from "./TitleBar";

const BUTTON_VARIANTS: readonly ButtonVariant[] = [
  "primary",
  "secondary",
  "ghost",
  "destructive",
  "ghost-destructive",
  "inverse",
  "primary-inverse",
  "secondary-inverse",
  "ghost-inverse",
];
/** Variants drawn for a dark surface (a toast, the image viewer's overlay), shown on one so they can be seen. */
const ON_DARK_VARIANTS: ReadonlySet<ButtonVariant> = new Set([
  "primary-inverse",
  "secondary-inverse",
  "ghost-inverse",
]);
const TERMINAL_TOKENS = [
  "--term-background",
  "--term-foreground",
  "--term-cursor",
  "--term-selection",
  ...Array.from({ length: 16 }, (_, i) => `--term-ansi-${i}`),
];

export interface GalleryState {
  /** The theme the gallery is about: its name, revision, and problems head the page. */
  readonly theme: ThemeRecord;
  /** The theme the page wears: the theme itself, or the standard look for an unavailable one, whose files are not
   *  served. */
  readonly shown: ThemeRecord;
  readonly apps: readonly AppRecord[];
}

const GALLERY_NOT_LOADED = "The theme gallery couldn't load";

/** Why the gallery could not load its themes or apps, which its page shows in the shared failure state. */
export function galleryFailure(error: unknown): ShownFailure {
  return failureSentence(describeRequestFailure(error, "read"), GALLERY_NOT_LOADED, { retry: "button" });
}

/** The gallery of the theme `requested` names, or null when the catalog has no such theme. */
export function galleryStateOf(
  catalog: ThemeCatalog,
  requested: string,
  apps: readonly AppRecord[],
): GalleryState | null {
  const theme = catalog.themes.find((candidate) => candidate.id === requested);
  if (theme === undefined) return null;
  return { theme, shown: resolveDesktopTheme(catalog, theme.id), apps: apps.filter((app) => !app.internal) };
}

function section(title: string, ...children: m.Children[]): m.Vnode {
  return m("section", { class: "mb-8" }, [m("h2", { class: `${SECTION_HEADING_CLASS} mb-3` }, title), ...children]);
}

function windowSpecimen(state: GalleryState, isFocused: boolean, title: string): m.Vnode {
  // The first app lends the specimen its icon only: the window drawn is a standard one, which shows every control.
  const lender = state.apps[0];
  const app = lender === undefined ? undefined : { ...lender, window: STANDARD_WINDOW_SETTINGS };
  return m("div", { class: "relative h-56 w-96" }, [
    // The stand-in page, under the window as an app's frame is under a live window.
    m(
      "div",
      {
        "data-gallery-page": "",
        class: "absolute inset-x-0 bottom-0 top-(--desk-title-bar-height) bg-surface p-3 type-body",
      },
      "The app's page shows through here.",
    ),
    m(
      "div",
      { ...partAttrs("window"), "data-focused": isFocused ? "true" : "false", class: "window absolute inset-0" },
      m(
        "div",
        {
          ...partAttrs("window-frame"),
          class:
            "window-frame flex h-full w-full flex-col overflow-hidden rounded-(--desk-window-radius) " +
            "shadow-(--desk-window-shadow)",
        },
        [
          m(TitleBar, {
            title,
            app,
            state: "NORMAL",
            isFocused,
            canRefresh: true,
            isMenuOpen: false,
            sizeMenuTrigger: {},
            onControl: () => undefined,
            onDoubleClick: () => undefined,
            chrome: chromeOf(state.shown),
          }),
          m("div", { ...partAttrs("window-content"), class: "window-content relative min-h-0 flex-1" }),
        ],
      ),
    ),
  ]);
}

function buttons(): m.Children {
  return m("div", { class: "flex flex-col gap-2" }, [
    ...BUTTON_VARIANTS.map((variant) =>
      m(
        "div",
        {
          class: `flex items-center gap-2${ON_DARK_VARIANTS.has(variant) ? " w-fit rounded-md bg-surface-inverse p-2" : ""}`,
        },
        [
          m(Button, { variant }, variant),
          m(Button, { variant, disabled: true }, "disabled"),
          m(Button, { variant, icon: true, sm: true, "aria-label": variant }, m.trust("&#9733;")),
        ],
      ),
    ),
    // An icon toggle on and off, as the taskbar's desktop switches are.
    m("div", { class: "flex items-center gap-2" }, [
      m(
        Button,
        { variant: "ghost", icon: true, sm: true, selected: true, "aria-pressed": "true", "aria-label": "on" },
        m.trust("&#9733;"),
      ),
      m(
        Button,
        { variant: "ghost", icon: true, sm: true, "aria-pressed": "false", "aria-label": "off" },
        m.trust("&#9733;"),
      ),
    ]),
  ]);
}

function fields(): m.Children {
  return m("div", { class: "flex w-80 flex-col gap-2" }, [
    m("input", { class: inputClass(), ...FIELD_PART, type: "text", value: "A field" }),
    m("input", { class: inputClass(), ...FIELD_PART, type: "text", placeholder: "A placeholder" }),
    m("textarea", { class: inputClass({ multiline: true }), ...FIELD_PART, rows: 2 }, "A text area"),
    m("label", { class: "flex items-center gap-2 type-body" }, [
      m(Checkbox, { checked: true, onchange: () => undefined }),
      "A checkbox",
    ]),
    m("select", { ...partAttrs("select") }, [m("option", "A choice"), m("option", "Another")]),
  ]);
}

function menu(): m.Children {
  return m("div", { class: `${menuCardClass("relative w-56")}`, ...MENU_PART }, [
    m("button", { class: menuRowClass(), ...MENU_ITEM_PART, type: "button" }, "Open"),
    m("button", { class: menuRowClass(), ...MENU_ITEM_PART, type: "button" }, "Rename"),
    m("div", { class: menuDividerClass(), ...MENU_SEPARATOR_PART, role: "separator" }),
    m("button", { class: menuRowClass(), ...MENU_ITEM_PART, type: "button", "aria-disabled": "true" }, "Unavailable"),
  ]);
}

function dialog(): m.Children {
  return m("div", { class: `${MODAL_CARD_CLASS} relative`, ...partAttrs("dialog") }, [
    m("div", { class: MODAL_HEADER_CLASS, ...partAttrs("dialog-header") }, [
      m("h3", { class: MODAL_TITLE_CLASS, ...partAttrs("dialog-title") }, "A dialog"),
      // A caption's own button, at the header's end as the provider chooser's Close is.
      m(
        Button,
        { variant: "ghost", icon: true, sm: true, "aria-label": "Close", extra: "ml-auto" },
        m.trust(icon("close", { size: 16 })),
      ),
    ]),
    m("p", { class: MODAL_MESSAGE_CLASS }, "What the dialog asks, in a sentence or two."),
    m("input", { class: inputClass({ extra: "mb-3" }), ...FIELD_PART, type: "text", value: "Its field" }),
    m("div", { class: MODAL_ACTIONS_CLASS, ...partAttrs("dialog-actions") }, [
      m(Button, {}, "Cancel"),
      m(Button, { variant: "primary" }, "Save"),
    ]),
  ]);
}

function taskbar(state: GalleryState): m.Children {
  return m(
    "div",
    {
      ...partAttrs("taskbar"),
      class: "taskbar flex h-(--desk-taskbar-height) items-center gap-2 bg-(--desk-taskbar-surface) px-2",
    },
    [
      m(LauncherField, {
        query: "",
        isOpen: false,
        isSending: false,
        onOpen: () => undefined,
        onClose: () => undefined,
        onQuery: () => undefined,
        onMoveHighlight: () => undefined,
        onRunHighlight: () => undefined,
        onRunSecondary: () => undefined,
        onRise: () => undefined,
      }),
      ...state.apps.slice(0, 3).map((app, index) =>
        m(TaskbarEntry, {
          entry: {
            window: {
              id: `gallery-${app.name}`,
              app: app.name,
              path: "/",
              title: "",
              opened_at: "",
              is_pinned: false,
              scope: "linked",
            },
            app,
            title: app.display_name,
            // The first is the window you are in; the last is out of sight.
            isMinimized: index === 2,
            isDetached: false,
            isFocused: index === 0,
            isPinned: false,
            look: null,
          },
          isMenuOpen: false,
          onClick: () => undefined,
          onContextMenu: () => undefined,
        }),
      ),
    ],
  );
}

function desktop(state: GalleryState): m.Children {
  return m(
    "div",
    {
      ...partAttrs("desktop"),
      class: "flex flex-wrap gap-6 bg-(--desk-backdrop) bg-cover bg-center bg-(image:--desk-default-wallpaper) p-6",
    },
    state.apps.map((app) =>
      m("div", { ...partAttrs("shortcut"), class: "flex w-24 flex-col items-center gap-1 text-center" }, [
        m.trust(appGlyph(app, 48)),
        m(
          "span",
          { ...partAttrs("shortcut-label"), class: "relative w-full [filter:var(--desk-shortcut-label-shadow)]" },
          m("span", { class: "rounded-sm px-1 type-caption text-content-on-primary" }, app.display_name),
        ),
      ]),
    ),
  );
}

const ROW_SPECIMEN_LAYOUT = "flex h-control-row items-center px-2 type-body";

function tilesAndRows(): m.Children {
  return m("div", { class: "flex gap-6" }, [
    m("div", { class: "grid w-96 grid-cols-2 gap-3" }, [
      m("button", { ...TILE_PART, type: "button", "aria-pressed": "false", class: tileClass({ extra: "p-4" }) }, [
        m("div", { class: "type-label" }, "A tile"),
        m("div", { class: "type-caption text-content-subtle" }, "That opens something."),
      ]),
      m(
        "button",
        { ...TILE_PART, type: "button", "aria-pressed": "true", class: tileClass({ selected: true, extra: "p-4" }) },
        [
          m("div", { class: "type-label" }, "A chosen tile"),
          m("div", { class: "type-caption text-content-subtle" }, "Pressed."),
        ],
      ),
    ]),
    m("div", { class: "flex w-56 flex-col gap-1 border-r border-border bg-surface p-2" }, [
      m(
        "div",
        {
          ...LIST_ROW_PART,
          "aria-current": "true",
          class: listRowClass({ current: true, extra: ROW_SPECIMEN_LAYOUT }),
        },
        "The current row",
      ),
      m("div", { ...LIST_ROW_PART, class: listRowClass({ extra: ROW_SPECIMEN_LAYOUT }) }, "Another row"),
      m("div", { class: "mt-2 flex gap-2" }, [
        m("span", { class: badgeClass("neutral"), ...BADGE_PART }, "badge"),
        m("span", { class: badgeClass("success"), ...BADGE_PART }, "success"),
        m(
          "span",
          {
            ...partAttrs("tooltip"),
            class: `inline-flex ${TOOLTIP_CLASS}`,
          },
          "A tooltip",
        ),
      ]),
      m("div", { class: "mt-2 flex items-center gap-3" }, [
        m(Checkbox, { checked: true, onchange: () => undefined, "aria-label": "A ticked box" }),
        m(Checkbox, { checked: false, onchange: () => undefined, "aria-label": "An empty box" }),
        m(Switch, { checked: true, onchange: () => undefined, "aria-label": "A switch, on" }),
        m(Switch, { checked: false, onchange: () => undefined, "aria-label": "A switch, off" }),
      ]),
    ]),
  ]);
}

/** The avatar both ways the contract names: the workspace's own character, in the theme's avatar colours, and a
 *  design drawn as a picture (the character's still, which the image route always serves). Then a person's. */
function avatars(): m.Children {
  return m("div", { class: "flex items-center gap-8" }, [
    m(ImbueCharacter, { mood: "idle", interactive: false, size: 56 }),
    m("img", {
      ...partAttrs("avatar"),
      "data-avatar-kind": "image",
      src: avatarImageUrl(IMBUE_CHARACTER_DESIGN_ID, "idle", true),
      alt: "",
      class: "size-14",
    }),
    m(Avatar, { name: "Ada Lovelace", size: 32 }),
  ]);
}

function terminalPalette(): m.Children {
  // A theme that sets no terminal colors leaves the terminal its own, so there is nothing to swatch.
  const isPaletteSet = getComputedStyle(document.documentElement).getPropertyValue(TERMINAL_TOKENS[0]).trim() !== "";
  if (!isPaletteSet) {
    return m(
      "p",
      { "data-gallery-terminal": "own", class: "type-caption text-content-subtlest" },
      "The terminal keeps its own colors.",
    );
  }
  return m(
    "div",
    { "data-gallery-terminal": "theme", class: "flex flex-wrap gap-1" },
    TERMINAL_TOKENS.map((token) =>
      m("span", {
        ...hoverTooltipAttrs(token),
        class: "h-6 w-6 border border-border",
        style: `background: var(${token}, transparent)`,
      }),
    ),
  );
}

export function ThemeGallery(): m.Component<{ state: GalleryState }> {
  return {
    view(vnode) {
      const { state } = vnode.attrs;
      const { theme } = state;
      return m(
        "main",
        { "data-gallery-ready": theme.id, class: "h-svh overflow-y-auto bg-surface p-8 text-content" },
        [
          m("div", { class: "mb-8" }, [
            pageHeader(theme.name, theme.description),
            m(
              "p",
              { "data-gallery-origin": "", class: "type-caption text-content-subtlest" },
              `${theme.id} · ${theme.source === "builtin" ? "built in" : "made in this workspace"} · revision ${theme.revision}`,
            ),
            theme.problems.length === 0
              ? null
              : m(
                  "ul",
                  { "data-gallery-problems": "", class: "mt-2 type-caption text-content-danger" },
                  theme.problems.map((problem) => m("li", problem)),
                ),
          ]),
          section(
            "Windows",
            m("div", { class: "flex flex-wrap gap-8" }, [
              windowSpecimen(state, true, "A focused window"),
              windowSpecimen(state, false, "A window in the background"),
            ]),
          ),
          section("Buttons", buttons()),
          section("Fields", fields()),
          section("Menus and dialogs", m("div", { class: "flex flex-wrap items-start gap-8" }, [menu(), dialog()])),
          section("The desktop", desktop(state)),
          section("The taskbar", taskbar(state)),
          section("Tiles, rows, badges, and tooltips", tilesAndRows()),
          section("The avatar", avatars()),
          section("The terminal", terminalPalette()),
          m("p", { class: "type-caption text-content-subtlest" }, `Contract 1 parts: ${PARTS.join(", ")}`),
        ],
      );
    },
  };
}

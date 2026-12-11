/**
 * A window's title bar (concepts.md section 2.7; the multiplayer spec, section 9.1), drawn from the theme's
 * chrome slots (docs/system/blueprint/workspace-themes/, section 4.3): the leading slots from the left edge, the
 * trailing ones ending at the right. The standard look is, while the window is focused, the window menu (three
 * dots), Refresh, "Chat about this app" (a speech balloon, on every window of an app that is not internal), and
 * Share (the app's share settings in the Imbue Studio chrome: for the workspace's owner, under a chrome that can
 * open them, on every window of an app built on the workspace, which is neither internal nor part of the
 * workspace itself); the app icon and the title centred over the bar;
 * then minimize, maximize (fullscreen and restore when maximized: the state control cycles on from maximized to
 * the whole viewport, the Screen spec's L2 layer), and close at the right edge. Share never sits over the centred
 * title (``shareLookOf``): it wears its word beside its glyph where the title leaves room for both, its glyph alone
 * where it leaves room for that, and is not drawn where it leaves room for neither, which leaves Share to the
 * window menu. A theme may rearrange the slots and align the title its own way, never drop a slot's
 * control: which slots a bar draws is the window's own matter (its focus, and its app's window settings, below).
 * The balloon and Share follow Refresh wherever the theme puts it, and a theme whose controls have no room for a
 * word hides Share, which its window menu still offers. Resting on the maximize control opens the
 * window's size menu, which the window menu opens under Move and resize too. It is the drag handle
 * (``data-drag-handle``); a double click toggles maximize. A pinned window keeps its close control too, so the
 * habit of reaching for it holds; the desktop answers it by minimizing the window.
 *
 * An app whose manifest asks for the compact title bar (``[window] title_bar = "compact"``, for a small panel beside
 * the work) gets a quieter bar: the app icon and the title in the bar's own run, never centred, then the window
 * controls, in the order the theme sets those slots; no rule under the bar, and the page's surface whether or not the
 * window is focused, so the bar runs on into the page (a theme that styles the title-bar part keeps its own rule and
 * colours). It has no window menu, Refresh, or title actions. A preview frame (``title_bar = "preview"``, which the
 * frame's registration gives it) gets the standard bar in the frame's own pale warning colour, focused or not, with
 * no rule under it, so the bar and the frame around the previewed page read as one; a dashed outline stands where the
 * app's icon would, with the preview's kind in front of it and the app's name after ("Sketch: [ ] Book Tracker"). An app whose manifest says its windows cannot maximize
 * (``can_maximize = false``) gets no maximize control under any bar, and a double click on its bar does nothing.
 * A window of such an app that is snapped, maximized, or fullscreen all the same (its placement was stored before
 * the app said so) gets Restore alone in the maximize slot.
 */

import m from "mithril";
import { partAttrs } from "@imbue/workspace-ui/src/themes/parts";
import { Button } from "@imbue/workspace-ui/src/components/Button";
import { hoverTooltipAttrs } from "@imbue/workspace-ui/src/components/hoverTooltip";
import { icon, shareIcon } from "@imbue/workspace-ui/src/components/icons";
import { STANDARD_WINDOW_SETTINGS } from "../model/records";
import type { AppRecord, WindowState } from "../model/records";
import type { ChromeSlot, ThemeChrome } from "../model/themes";
import { appGlyph, glyph, previewOutlineGlyph } from "./glyphs";

const CONTROL_GLYPH_SIZE = 16;
/** The bar's own actions (the window menu, Refresh, the balloon, Share): the window controls' glyph size, in a box
 *  the same size as theirs. */
const TITLE_ACTION_GLYPH_SIZE = 16;
/** The app's own tile, taller than any glyph in the bar: it is a picture rather than a mark, and
 *  at a control's size it reads as mud. 20 in a 34 bar leaves 7 above and below. */
const APP_GLYPH_SIZE = 20;
/** The compact bar's smaller tile, which sits in its row of type rather than standing over the bar. */
const COMPACT_APP_GLYPH_SIZE = 18;

/** The slots the compact bar draws, wherever the theme puts them: the window controls, and no window menu or Refresh,
 *  so none of the title actions that follow Refresh. */
const COMPACT_SLOTS: ReadonlySet<ChromeSlot> = new Set<ChromeSlot>(["icon", "title", "minimize", "maximize", "close"]);

export type WindowControl =
  "minimize" | "maximize" | "fullscreen" | "restore" | "close" | "menu" | "refresh" | "app-chat" | "share";

const APP_CHAT_LABEL = "Chat about this app";
const SHARE_LABEL = "Share";

/** The most of the bar the centred icon and title take, the ``max-w-[60%]`` their element wears. */
const CENTERED_TITLE_MAX_FRACTION = 0.6;
/** What a character of the title is taken to be wide: the bar's control type is a monospace face at 13px, whose
 *  every character is a little under 8 wide. */
const TITLE_CHARACTER_WIDTH = 8;
/** The centred icon and the gap between it and the title (``ml-1.5``). */
const CENTERED_ICON_WIDTH = APP_GLYPH_SIZE + 6;
/** The air kept between Share and the centred title. */
const SHARE_CLEARANCE = 8;

/** How far from the bar's leading edge the run that ends in Share reaches, with its glyph alone and with its word:
 *  the bar's inset, the window menu, Refresh and the balloon, then Share. The desktop pair was measured in Chromium
 *  on the standard look (124 and 174.9), the labelled run less the 10 that Share's tighter padding and gap
 *  (``.window-share--labelled``) take off it, plus the 2 its larger glyph adds; the touch pair is the same run with
 *  each square control as wide as the 44 touch target its minimum width asks for. */
interface ShareRunWidths {
  readonly glyph: number;
  readonly labelled: number;
}
const SHARE_RUN_WIDTHS: ShareRunWidths = { glyph: 124, labelled: 167 };
const SHARE_TOUCH_RUN_WIDTHS: ShareRunWidths = { glyph: 188, labelled: 215 };

/** How Share is drawn: with its word, as its glyph alone, or not at all. */
export type ShareLook = "labelled" | "glyph" | "hidden";

/** What decides how Share is drawn: the bar and the title it must stay clear of. */
export interface ShareFitting {
  /** The bar's width, which is the window's. */
  readonly barWidth: number;
  readonly title: string;
  /** Whether the theme centres the title over the bar; a title in the bar's own run cannot be sat on. */
  readonly isTitleCentered: boolean;
  /** Whether the app's icon is centred with the title. */
  readonly hasCenteredIcon: boolean;
  readonly isTouch: boolean;
}

/** How Share is drawn on a bar, so that it never sits over a centred title: the title's width is estimated from
 *  its length rather than read from the page, and the look is the fullest one the room before it holds. */
export function shareLookOf(fitting: ShareFitting): ShareLook {
  if (!fitting.isTitleCentered) return "labelled";
  const centeredWidth = Math.min(
    CENTERED_TITLE_MAX_FRACTION * fitting.barWidth,
    fitting.title.length * TITLE_CHARACTER_WIDTH + (fitting.hasCenteredIcon ? CENTERED_ICON_WIDTH : 0),
  );
  const room = (fitting.barWidth - centeredWidth) / 2 - SHARE_CLEARANCE;
  const runs = fitting.isTouch ? SHARE_TOUCH_RUN_WIDTHS : SHARE_RUN_WIDTHS;
  if (room >= runs.labelled) return "labelled";
  return room >= runs.glyph ? "glyph" : "hidden";
}

/** A preview frame's title as its bar draws it: "Sketch: Book Tracker" is the kind ("Sketch:"), which stands before
 *  the outline, and the name after it; a title without the kind is all name. */
export function previewTitleParts(title: string): { readonly kind: string | null; readonly name: string } {
  const at = title.indexOf(": ");
  return at < 0 ? { kind: null, name: title } : { kind: title.slice(0, at + 1), name: title.slice(at + 2) };
}

export interface TitleBarAttrs {
  readonly title: string;
  readonly app: AppRecord | undefined;
  readonly state: WindowState;
  readonly isFocused: boolean;
  readonly isMenuOpen: boolean;
  /** Whether the bar offers "Chat about this app": an app that is not internal, on a machine with an app-chat launch
   *  path (the multiplayer spec, section 9.1); absent reads as not offered. */
  readonly hasAppChat?: boolean;
  /** Share, where the bar offers it: an app built on the workspace that can be shared on its own
   *  (``isAppSharedFromTitleBar``), to the workspace's owner, under an Imbue Studio chrome that opens its share settings. It carries the bar's width,
   *  which is the window's, and whether the client is a touch one, which with the title decide how Share is drawn
   *  (``shareLookOf``); absent reads as not offered. */
  readonly share?: Pick<ShareFitting, "barWidth" | "isTouch">;
  /** Spread onto the maximize control: resting on it opens the window's size menu. */
  readonly sizeMenuTrigger: m.Attributes;
  readonly onControl: (control: WindowControl, event: MouseEvent) => void;
  readonly onDoubleClick: () => void;
  /** The theme's arrangement of the bar. */
  readonly chrome: ThemeChrome;
}

function control(
  name: WindowControl,
  label: string,
  markup: string,
  isOpen: boolean,
  onControl: TitleBarAttrs["onControl"],
  options: {
    readonly extra?: string;
    readonly hover?: m.Attributes;
    /** A word beside the glyph, which makes the control a labelled button as wide as the two need. */
    readonly text?: string;
  } = {},
): m.Vnode {
  // One box for every control in the bar, whatever size of glyph it holds: the hover boxes then
  // line up and read as one row of targets, and the pointer crosses between them without aiming.
  // Above the window's resize handles, whose corners reach into the title bar: a press on a control is the control's,
  // however close a theme sets it to the window's corner.
  const extra = `window-control relative z-1 shrink-0 min-h-(--desk-window-control-size) min-w-(--desk-window-control-size)${
    options.extra === undefined ? "" : ` ${options.extra}`
  }`;
  return m(
    Button,
    {
      variant: "ghost",
      icon: options.text === undefined,
      sm: true,
      extra,
      "data-window-control": name,
      ...partAttrs("window-control"),
      "data-control": name,
      "data-no-drag": "",
      "aria-label": label,
      "aria-expanded": name === "menu" ? (isOpen ? "true" : "false") : undefined,
      // A control that opens a menu on hover says what it does in the menu; a tooltip under it
      // would land in the same place at the same moment.
      ...hoverTooltipAttrs(options.hover === undefined ? label : null),
      ...(options.hover ?? {}),
      onclick: (event: MouseEvent) => {
        event.stopPropagation();
        onControl(name, event);
      },
      ondblclick: (event: MouseEvent) => event.stopPropagation(),
    },
    options.text === undefined
      ? m.trust(markup)
      : // The button's own control type, which is the title's too: the word belongs to the bar's type.
        [m.trust(markup), m("span", options.text)],
  );
}

/** The space before each slot in the standard look, where the slot is not the first of its run: the spacing
 *  between the leading items is uneven, so each carries its own leading margin. */
const SLOT_MARGIN: Readonly<Record<ChromeSlot, string>> = {
  icon: "",
  title: "ml-1.5",
  refresh: "ml-0.5",
  menu: "ml-0.5",
  minimize: "",
  maximize: "ml-1",
  close: "ml-1",
};

function slotMargin(slot: ChromeSlot, isFirst: boolean): string {
  return isFirst ? "" : SLOT_MARGIN[slot];
}

export function TitleBar(): m.Component<TitleBarAttrs> {
  return {
    view(vnode) {
      const {
        title,
        app,
        state,
        isFocused,
        isMenuOpen,
        hasAppChat,
        share,
        sizeMenuTrigger,
        onControl,
        onDoubleClick,
        chrome,
      } = vnode.attrs;
      const isMaximized = state === "MAXIMIZED";
      const settings = app?.window ?? STANDARD_WINDOW_SETTINGS;
      const isCompact = settings.title_bar === "compact";
      const isPreview = settings.title_bar === "preview";
      const isTitleCentered = !isCompact && chrome.title_align === "center";
      const hasIconSlot = chrome.leading.includes("icon") || chrome.trailing.includes("icon");
      // Where the bar draws an icon, a preview's kind moves in front of the outline and the title keeps the name.
      const previewTitle = isPreview && hasIconSlot ? previewTitleParts(title) : null;
      const shownTitle = previewTitle?.name ?? title;
      const shareLook: ShareLook =
        share === undefined || isCompact
          ? "hidden"
          : shareLookOf({ ...share, title, isTitleCentered, hasCenteredIcon: isTitleCentered && hasIconSlot });

      // The two title actions belong to the window you are in. An unfocused bar drops them rather than fading
      // them -- a greyed pair of buttons is still two things to look at -- and they come back with the click that
      // focuses the window. A centred title is laid over the middle of the bar instead, below. A slot not drawn
      // leaves no gap: the first one drawn in its run takes no margin. It still holds its place in the bar's
      // children, so focusing a window with a press on one of its controls does not shift the controls under the
      // pointer before the release.
      function isSlotShown(name: ChromeSlot): boolean {
        if (isCompact && !COMPACT_SLOTS.has(name)) return false;
        switch (name) {
          case "icon":
          case "title":
            return !isTitleCentered;
          case "refresh":
          case "menu":
            return isFocused;
          case "maximize":
            return settings.can_maximize || state !== "NORMAL";
          case "minimize":
          case "close":
            return true;
        }
      }

      // A preview frame stands for an app that is not the app yet (a sketch of one, or a change to it), so it wears an
      // outline of where the app's icon goes rather than the icon.
      function iconMarkup(size: number): string {
        return isPreview ? previewOutlineGlyph(size) : appGlyph(app, size);
      }

      function slotRun(names: readonly ChromeSlot[]): m.Children[] {
        const firstShown = names.find(isSlotShown);
        return names.map((name) => (isSlotShown(name) ? slot(name, name === firstShown) : null));
      }

      function slot(name: ChromeSlot, isFirst: boolean): m.Children {
        const margin = slotMargin(name, isFirst);
        switch (name) {
          case "icon": {
            // The app's icon paints itself (`docs/system/app-icons.md`), and so does the monogram an app with no
            // icon wears, so unlike every other glyph in the bar it cannot take the bar's colour: an unfocused
            // window dims it by hand instead, as it dims the title.
            const kind = previewKindSpan(margin);
            return [
              kind,
              m(
                "span",
                {
                  ...partAttrs("window-icon"),
                  class: `flex shrink-0 items-center ${kind === null ? margin : ""} ${isFocused ? "" : "opacity-dimmed"}`,
                },
                m.trust(iconMarkup(isCompact ? COMPACT_APP_GLYPH_SIZE : APP_GLYPH_SIZE)),
              ),
            ];
          }
          case "title":
            return titleSpan(margin);
          case "refresh": {
            const refresh = control(
              "refresh",
              "Refresh",
              icon("refresh", { size: TITLE_ACTION_GLYPH_SIZE }),
              false,
              onControl,
              {
                extra: margin,
              },
            );
            // The balloon follows Refresh wherever the theme puts it (the multiplayer spec, section 9.1), and Share
            // follows the balloon.
            return [
              refresh,
              hasAppChat
                ? control("app-chat", APP_CHAT_LABEL, glyph("balloon", TITLE_ACTION_GLYPH_SIZE), false, onControl, {
                    extra: "ml-0.5",
                  })
                : null,
              shareLook === "hidden"
                ? null
                : control(
                    "share",
                    app === undefined ? SHARE_LABEL : `${SHARE_LABEL} ${app.display_name}`,
                    shareIcon(TITLE_ACTION_GLYPH_SIZE),
                    false,
                    onControl,
                    shareLook === "labelled"
                      ? { extra: "ml-0.5 window-share--labelled", text: SHARE_LABEL }
                      : { extra: "ml-0.5" },
                  ),
            ];
          }
          case "menu":
            return control("menu", "Window menu", glyph("kebab", TITLE_ACTION_GLYPH_SIZE), isMenuOpen, onControl, {
              extra: margin,
            });
          case "minimize":
            return control("minimize", "Minimize", glyph("minimize", CONTROL_GLYPH_SIZE), false, onControl, {
              extra: margin,
            });
          case "maximize":
            if (!settings.can_maximize) {
              return control("restore", "Restore", glyph("restore", CONTROL_GLYPH_SIZE), false, onControl, {
                extra: margin,
              });
            }
            // Maximized, the slot cycles on: Fullscreen fills the whole viewport, Restore brings the frame back.
            return isMaximized
              ? [
                  control("fullscreen", "Fullscreen", glyph("fullscreen", CONTROL_GLYPH_SIZE), false, onControl, {
                    extra: margin,
                  }),
                  control("restore", "Restore", glyph("restore", CONTROL_GLYPH_SIZE), false, onControl, {
                    hover: sizeMenuTrigger,
                  }),
                ]
              : control("maximize", "Maximize", glyph("maximize", CONTROL_GLYPH_SIZE), false, onControl, {
                  extra: margin,
                  hover: sizeMenuTrigger,
                });
          case "close":
            return control("close", "Close", icon("close", { size: CONTROL_GLYPH_SIZE }), false, onControl, {
              extra: margin,
            });
        }
      }

      // The control type, in the bar's colour: the bar's surface says which window you are in. Dimmed while the
      // window is not focused, so the name of a background window reads as a label rather than as something to act on.
      // The compact bar's title is a panel's heading and is never dimmed: the bar's own text colour says whether the
      // window is focused.
      function titleSpan(margin: string): m.Vnode {
        return m(
          "span",
          {
            ...partAttrs("window-title"),
            class:
              `window-title ${margin} min-w-0 truncate type-control ` +
              (isFocused || isCompact ? "" : "opacity-dimmed"),
          },
          shownTitle,
        );
      }

      /** A preview's kind ("Sketch:"), in front of its outline; null for any other bar. It is a piece of the title,
       *  so it is the title's part too, and a theme that styles the title sets both halves alike. */
      function previewKindSpan(margin: string): m.Vnode | null {
        if (previewTitle?.kind == null) return null;
        return m(
          "span",
          {
            ...partAttrs("window-title"),
            "data-preview-kind": "",
            class: `${margin} mr-1.5 shrink-0 whitespace-nowrap type-control ${isFocused ? "" : "opacity-dimmed"}`,
          },
          previewTitle.kind,
        );
      }

      /** The centred icon and title (the multiplayer spec, section 9.1): laid over the middle of the bar, the icon
       *  only when the theme names its slot, which the runs then leave out. */
      function centeredGroup(): m.Vnode {
        // With no icon slot the title part itself is the positioned element, as it was before the group: a theme
        // styles the part as the one centred patch over the bar (mac-classic's white patch over the stripes).
        if (!hasIconSlot) {
          return m(
            "span",
            {
              ...partAttrs("window-title"),
              class:
                "window-title pointer-events-none absolute left-1/2 max-w-[60%] min-w-0 -translate-x-1/2 truncate " +
                "type-control " +
                (isFocused ? "" : "opacity-dimmed"),
            },
            title,
          );
        }
        return m(
          "span",
          { class: "pointer-events-none absolute left-1/2 flex max-w-[60%] min-w-0 -translate-x-1/2 items-center" },
          [
            previewKindSpan(""),
            m(
              "span",
              {
                ...partAttrs("window-icon"),
                class: `flex shrink-0 items-center ${isFocused ? "" : "opacity-dimmed"}`,
              },
              m.trust(iconMarkup(APP_GLYPH_SIZE)),
            ),
            m(
              "span",
              {
                ...partAttrs("window-title"),
                class: "window-title ml-1.5 min-w-0 truncate type-control " + (isFocused ? "" : "opacity-dimmed"),
              },
              shownTitle,
            ),
          ],
        );
      }

      return m(
        "div",
        {
          "data-drag-handle": "",
          ...partAttrs("title-bar"),
          "data-focused": isFocused ? "true" : "false",
          class:
            "title-bar pointer-events-auto relative flex h-(--desk-title-bar-height) shrink-0 items-center " +
            "touch-none select-none " +
            // The open hand says the bar is the handle. The controls carry their own cursor.
            "cursor-grab " +
            (isCompact
              ? `pr-1.5 pl-2.5 bg-surface ${isFocused ? "text-content" : "text-content-subtle"}`
              : isPreview
                ? "px-(--desk-window-control-inset) bg-surface-warning text-content-on-warning"
                : "border-b border-border px-(--desk-window-control-inset) " +
                  (isFocused
                    ? "bg-(--desk-title-bar-surface) text-content"
                    : "bg-surface-sunken text-content-subtle")),
          ondblclick: settings.can_maximize
            ? (event: MouseEvent) => {
                if ((event.target as Element).closest("[data-window-control]") !== null) return;
                onDoubleClick();
              }
            : undefined,
        },
        [
          ...slotRun(chrome.leading),
          m("span", { class: "flex-1" }),
          ...slotRun(chrome.trailing),
          isTitleCentered ? centeredGroup() : null,
        ],
      );
    },
  };
}

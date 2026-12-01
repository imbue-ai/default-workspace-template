/**
 * The Components group: every shared control of the library in its variants and states, rendered by the library
 * itself, so what shows here is what every app draws. The interactive ones work; their state lives in
 * ``ComponentDemos``.
 */

import m from "mithril";

import { DestroyConfirmDialog } from "@imbue/workspace-ui/src/DestroyConfirmDialog";
import { activityDotClass } from "@imbue/workspace-ui/src/components/activityDot";
import { badgeClass, type BadgeTone } from "@imbue/workspace-ui/src/components/Badge";
import { Button, type ButtonVariant } from "@imbue/workspace-ui/src/components/Button";
import { cardClass } from "@imbue/workspace-ui/src/components/Card";
import { Checkbox } from "@imbue/workspace-ui/src/components/Checkbox";
import { showCoachMark } from "@imbue/workspace-ui/src/components/CoachMark";
import { Dropdown } from "@imbue/workspace-ui/src/components/dropdown";
import { hoverTooltipAttrs } from "@imbue/workspace-ui/src/components/hoverTooltip";
import { icon, spinnerIcon } from "@imbue/workspace-ui/src/components/icons";
import { inputClass } from "@imbue/workspace-ui/src/components/Input";
import { createMenu, type Menu, type MenuRow } from "@imbue/workspace-ui/src/components/menu";
import { MODAL_LABEL_CLASS, MODAL_MESSAGE_CLASS, Modal } from "@imbue/workspace-ui/src/components/Modal";
import { makeNoticeDialog } from "@imbue/workspace-ui/src/components/NoticeDialog";
import { bannerClass, toastClass, type NoticeTone } from "@imbue/workspace-ui/src/components/notice";
import {
  CRUMB_LINK_CLASS,
  EMPTY_NOTE_CLASS,
  emptyState,
  LINK_CLASS,
  LIST_ROW_CLASS,
  PAGE_COLUMN_CLASS,
  pageHeader,
  SECTION_HEADING_CLASS,
  statTile,
  TOOLBAR_CLASS,
} from "@imbue/workspace-ui/src/components/page";
import { SegmentedControl } from "@imbue/workspace-ui/src/components/segmentedControl";
import { Switch } from "@imbue/workspace-ui/src/components/Switch";
import { Toasts } from "@imbue/workspace-ui/src/components/toasts";
import { ToastQueue } from "@imbue/workspace-ui/src/models/toasts";
import { BADGE_PART, FIELD_PART, LIST_ROW_PART, TILE_PART } from "@imbue/workspace-ui/src/themes/parts";

import { caption, code, demoRow, type CatalogGroup, type CatalogSection } from "./catalog";

export const BUTTON_VARIANTS: readonly ButtonVariant[] = [
  "primary",
  "secondary",
  "ghost",
  "accent",
  "destructive",
  "ghost-destructive",
  "inverse",
  "ghost-inverse",
];

export const BADGE_TONES: readonly BadgeTone[] = ["neutral", "success", "warning", "danger"];

export const NOTICE_TONES: readonly NoticeTone[] = ["neutral", "success", "warning", "danger"];

const BANNER_TEXT: Record<NoticeTone, string> = {
  neutral: "This chat is read-only.",
  success: "Your workspace is backed up.",
  warning: "The workspace is running low on memory.",
  danger: "Couldn't hand the chat over. It stays here.",
};

type Density = "comfortable" | "compact" | "dense";
type ViewMode = "grid" | "list" | "columns";
type Provider = "claude" | "openrouter" | "local";
type OpenDialog = "modal" | "notice" | "destroy" | null;

const PROVIDERS = [
  { value: "claude" as const, label: "Claude", detail: "anthropic" },
  { value: "openrouter" as const, label: "OpenRouter", detail: "openrouter/qwen" },
  { value: "local" as const, label: "This computer" },
];

/** The demos' state: what each interactive control has picked, and which dialog is up. */
export class ComponentDemos {
  isToggleOn = true;
  density: Density = "comfortable";
  viewMode: ViewMode = "grid";
  provider: Provider | null = null;
  model = "claude-sonnet";
  showHidden = false;
  showPreview = true;
  isChecked = true;
  isSwitchOn = true;
  lastMenuPick = "nothing yet";
  openDialog: OpenDialog = null;
  readonly toasts = new ToastQueue(() => m.redraw());
  readonly menu: Menu = createMenu({ placement: "below", minWidth: 220, extraClass: "catalog-menu" });
  readonly noticeDialog = makeNoticeDialog();

  dispose(): void {
    this.menu.dispose();
  }

  menuRows(): readonly MenuRow[] {
    const pick = (label: string) => (): void => {
      this.lastMenuPick = label;
    };
    const models = ["claude-opus", "claude-sonnet", "claude-haiku"];
    return [
      {
        kind: "header",
        key: "subject",
        render: () =>
          m("div", { class: "flex items-center gap-2.5 px-3 py-2" }, [
            m(
              "span",
              {
                class:
                  "flex size-control-sm shrink-0 items-center justify-center rounded-full bg-neutral-subtle-surface " +
                  "type-caption font-medium text-neutral-subtle-content",
              },
              "QR",
            ),
            m("div", { class: "min-w-0" }, [
              m("div", { class: "type-title text-content" }, "Quarterly report"),
              m("div", { class: "type-caption text-content-secondary" }, "A project, made 2 days ago"),
            ]),
          ]),
      },
      { kind: "divider" },
      { kind: "action", key: "rename", label: "Rename", icon: "edit", onSelect: pick("Rename") },
      { kind: "action", key: "duplicate", label: "Duplicate", icon: "copy", onSelect: pick("Duplicate") },
      {
        kind: "submenu",
        key: "model",
        label: "Model",
        value: this.model,
        rows: () =>
          models.map((name) => ({
            kind: "action" as const,
            key: name,
            label: name,
            trailing: name === this.model ? m.trust(icon("check", { size: 14 })) : null,
            onSelect: () => {
              this.model = name;
              this.lastMenuPick = `Model: ${name}`;
            },
          })),
      },
      { kind: "value", key: "created", label: "Created", value: "2 days ago" },
      { kind: "divider" },
      { kind: "section", label: "View" },
      {
        kind: "check",
        key: "hidden",
        label: "Show hidden files",
        isChecked: this.showHidden,
        onToggle: () => (this.showHidden = !this.showHidden),
      },
      {
        kind: "check",
        key: "preview",
        label: "Show preview",
        isChecked: this.showPreview,
        onToggle: () => (this.showPreview = !this.showPreview),
      },
      { kind: "divider" },
      {
        kind: "action",
        key: "archive",
        label: "Archive",
        icon: "box",
        isDisabled: true,
        tooltip: "A disabled row keeps its tooltip, to say why",
        onSelect: pick("Archive"),
      },
      { kind: "action", key: "new", label: "New project", icon: "plus", tone: "quiet", onSelect: pick("New project") },
      { kind: "action", key: "delete", label: "Delete", icon: "trash", tone: "danger", onSelect: pick("Delete") },
    ];
  }
}

function buttonsSection(demos: ComponentDemos): CatalogSection {
  return {
    id: "buttons",
    toc: "Buttons",
    title: "Buttons",
    desc: [
      code("m(Button, { variant, sm, xs, icon, round, selected, pressed, readonly, block })"),
      " renders a real button: 34 tall (small 28, the smallest icon-only 20), control text, radius lg. A dialog's " +
        "confirming action is primary, a lone dismiss stays secondary, a destructive confirm is destructive. The " +
        "accent fills one button, the chat's send. Hover and press any of them: each moves along its own colour.",
    ],
    body: () => [
      demoRow(
        "Variants",
        BUTTON_VARIANTS.filter((variant) => variant !== "ghost-inverse").map((variant) =>
          m(Button, { variant, id: `button-${variant}` }, variant),
        ),
      ),
      demoRow(
        "On a dark surface",
        m("div", { class: "flex items-center gap-2 rounded-lg bg-inverse-surface p-3" }, [
          m(Button, { variant: "ghost-inverse", id: "button-ghost-inverse" }, "ghost-inverse"),
          m(
            Button,
            { variant: "ghost-inverse", icon: true, "aria-label": "Close" },
            m.trust(icon("close", { size: 16 })),
          ),
        ]),
      ),
      demoRow("Sizes", [
        m(Button, { variant: "primary" }, "Default (34px)"),
        m(Button, { variant: "primary", sm: true }, "Small (28px)"),
        m(Button, { icon: true, "aria-label": "Settings" }, m.trust(icon("settings", { size: 16 }))),
        m(Button, { icon: true, sm: true, "aria-label": "Refresh" }, m.trust(icon("refresh", { size: 14 }))),
        m(
          Button,
          { variant: "ghost", icon: true, xs: true, "aria-label": "Close" },
          m.trust(icon("close", { size: 12 })),
        ),
        m(Button, { round: true }, "Round"),
        m(
          Button,
          { variant: "accent", icon: true, round: true, "aria-label": "Send" },
          m.trust(icon("send", { size: 16 })),
        ),
      ]),
      demoRow("With a glyph", [
        m(Button, { variant: "primary" }, [m.trust(icon("plus", { size: 14 })), "New chat"]),
        m(Button, {}, [m.trust(icon("download", { size: 14 })), "Download"]),
        m(Button, { variant: "ghost" }, [m.trust(icon("external-link", { size: 14 })), "Open"]),
      ]),
      demoRow("States", [
        m(
          Button,
          {
            id: "button-toggle",
            variant: "ghost",
            icon: true,
            selected: demos.isToggleOn,
            "aria-pressed": demos.isToggleOn ? "true" : "false",
            "aria-label": "Toggle",
            onclick: () => (demos.isToggleOn = !demos.isToggleOn),
            ...hoverTooltipAttrs(demos.isToggleOn ? "Selected (click to turn off)" : "Off (click to turn on)"),
          },
          m.trust(icon("zap", { size: 16 })),
        ),
        m(Button, { selected: true }, "Selected"),
        m(
          Button,
          {
            id: "button-pressed",
            variant: "ghost",
            icon: true,
            pressed: true,
            "aria-label": "Listening",
            ...hoverTooltipAttrs("Pressed: held down while it is on, in the neutral rather than the primary"),
          },
          m.trust(icon("mic", { size: 16 })),
        ),
        m(Button, { variant: "primary", disabled: true }, "Disabled"),
        m(
          Button,
          { variant: "primary", readonly: true, ...hoverTooltipAttrs("Read-only keeps its look and explains itself") },
          "Read-only",
        ),
      ]),
      demoRow("Busy", [
        m(Button, { variant: "primary", disabled: true }, [
          m("span", { class: "spinner spinner--sm spinner--current" }),
          "Saving...",
        ]),
      ]),
      demoRow(
        "Block",
        m("div", { class: "w-full max-w-[360px]" }, m(Button, { variant: "primary", block: true }, "Full width")),
      ),
    ],
  };
}

function field(label: string, control: m.Children, helper: string | null = null): m.Vnode {
  return m("label", { class: "block" }, [
    m("span", { class: MODAL_LABEL_CLASS }, label),
    control,
    helper === null ? null : m("span", { class: "mt-1 block type-caption text-content-secondary" }, helper),
  ]);
}

function fieldsSection(demos: ComponentDemos): CatalogSection {
  return {
    id: "fields",
    toc: "Text fields",
    title: "Text fields",
    desc: [
      code("inputClass({ mono, multiline, withAction })"),
      " styles an input or a textarea: 34 tall, body text, radius lg, the edge darkening on hover. Focus takes the " +
        "edge; an invalid field's edge and ring are the danger colour. Mono is for a literal value: a key, a path, an " +
        "id.",
    ],
    body: () =>
      m("div", { class: "grid max-w-[480px] gap-4" }, [
        field(
          "Text input",
          m("input", { ...FIELD_PART, id: "field-text", class: inputClass(), placeholder: "you@example.com" }),
          "Helper text sits under the field, in caption text.",
        ),
        field(
          "Mono",
          m("input", {
            ...FIELD_PART,
            id: "field-mono",
            class: inputClass({ mono: true }),
            value: "sk-ant-0123456789",
          }),
        ),
        field(
          "With an inline action",
          m("div", { class: "relative" }, [
            m("input", {
              ...FIELD_PART,
              id: "field-action",
              class: inputClass({ withAction: true, mono: true }),
              value: "https://share.example.com/w/abc",
              readonly: true,
            }),
            m(
              "div",
              { class: "absolute inset-y-0 right-1 flex items-center" },
              m(
                Button,
                { sm: true, variant: "ghost", onclick: () => demos.toasts.show("An inline action ran") },
                "Copy",
              ),
            ),
          ]),
        ),
        field(
          "Invalid",
          m("input", {
            ...FIELD_PART,
            id: "field-invalid",
            class: inputClass(),
            value: "not an address",
            "aria-invalid": "true",
          }),
          "Enter an email address, like you@example.com.",
        ),
        field(
          "Disabled",
          m("input", {
            ...FIELD_PART,
            id: "field-disabled",
            class: inputClass(),
            value: "Not editable",
            disabled: true,
          }),
        ),
        field(
          "Multiline",
          m(
            "textarea",
            {
              ...FIELD_PART,
              id: "field-textarea",
              class: inputClass({ multiline: true, extra: "resize-y" }),
              rows: 3,
            },
            "Some text that runs over more than one line grows the field with its rows.",
          ),
        ),
      ]),
  };
}

function choicesSection(demos: ComponentDemos): CatalogSection {
  return {
    id: "choices",
    toc: "Checkbox & switch",
    title: "Checkbox and switch",
    desc: [
      "A ",
      code("Checkbox"),
      " is a choice the user submits (a form, a menu's check rows); a ",
      code("Switch"),
      " is an on/off that takes effect at once (a setting). Both are real controls, drawn over: they key and read " +
        "like the browser's own.",
    ],
    body: () => [
      demoRow("Checkbox", [
        m("label", { class: "flex items-center gap-2 type-body text-content" }, [
          m(Checkbox, {
            id: "checkbox-demo",
            checked: demos.isChecked,
            onchange: () => (demos.isChecked = !demos.isChecked),
          }),
          "Include hidden files",
        ]),
        m("label", { class: "flex items-center gap-2 type-body text-content" }, [
          m(Checkbox, { checked: false, onchange: () => undefined }),
          "Not ticked",
        ]),
        m("label", { class: "flex items-center gap-2 type-body text-content-secondary" }, [
          m(Checkbox, { checked: true, disabled: true, onchange: () => undefined }),
          "Disabled",
        ]),
      ]),
      demoRow("Switch", [
        m("label", { class: "flex items-center gap-2 type-body text-content" }, [
          m(Switch, {
            id: "switch-demo",
            checked: demos.isSwitchOn,
            onchange: (checked: boolean) => (demos.isSwitchOn = checked),
            "aria-label": "Show previews",
          }),
          "Show previews",
        ]),
        m("label", { class: "flex items-center gap-2 type-body text-content-secondary" }, [
          m(Switch, { checked: false, disabled: true, onchange: () => undefined, "aria-label": "Disabled" }),
          "Disabled",
        ]),
      ]),
    ],
  };
}

function pickersSection(demos: ComponentDemos): CatalogSection {
  return {
    id: "pickers",
    toc: "Dropdown & segments",
    title: "Dropdown and segmented control",
    desc: [
      "A dropdown is a form control: picking an option only selects it, never runs an action. Its trigger is a field " +
        "(34 tall), its options are rows (32). A segmented control picks one of a few choices side by side, by label " +
        "or by glyph, in control text.",
    ],
    body: () => [
      demoRow(
        "Dropdown",
        m("div", { id: "demo-dropdown", class: "w-64" }, [
          m(Dropdown<Provider>, {
            options: PROVIDERS,
            value: demos.provider,
            placeholder: "Choose a provider",
            "aria-label": "Provider",
            onSelect: (value) => (demos.provider = value),
          }),
        ]),
      ),
      demoRow("Segmented, by label", [
        m(SegmentedControl<Density>, {
          label: "Density",
          value: demos.density,
          onSelect: (value) => (demos.density = value),
          segments: [
            { value: "comfortable", label: "Comfortable" },
            { value: "compact", label: "Compact" },
            { value: "dense", label: "Dense" },
          ],
        }),
      ]),
      demoRow("Segmented, by glyph", [
        m(SegmentedControl<ViewMode>, {
          label: "View",
          value: demos.viewMode,
          onSelect: (value) => (demos.viewMode = value),
          segments: [
            { value: "grid", label: "Grid", icon: "layout-grid" },
            { value: "list", label: "List", icon: "list" },
            { value: "columns", label: "Columns", icon: "columns" },
          ],
        }),
      ]),
    ],
  };
}

function menuSection(demos: ComponentDemos): CatalogSection {
  return {
    id: "menu",
    toc: "Menu",
    title: "Menu",
    desc: [
      "Every menu is the shared ",
      code("createMenu"),
      ": it opens on a click and closes on a press outside or Escape. A row may open one submenu, on hover; there is " +
        "no third level, and a dropdown is not a menu. Rows are 32 tall in body text: a header (the menu's subject), " +
        "actions (default, quiet, danger, disabled), a submenu stating its value, a value row, a section label, check " +
        "rows, and dividers.",
    ],
    body: () =>
      m("div", { class: "flex items-center gap-4" }, [
        m(Button, { id: "demo-menu-trigger", ...demos.menu.triggerAttrs() }, [
          "Open the menu",
          m.trust(icon("chevron-down", { size: 14 })),
        ]),
        m("span", { class: "type-caption text-content-secondary" }, ["Last pick: ", m("strong", demos.lastMenuPick)]),
        demos.menu.view(demos.menuRows()),
      ]),
  };
}

function tooltipsSection(): CatalogSection {
  return {
    id: "tooltips",
    toc: "Tooltips",
    title: "Hover tooltips",
    desc: [
      "Spread ",
      code("hoverTooltipAttrs(text, placement)"),
      " in place of a native title: caption text on the inverse surface, radius xs. Centred below by default; above " +
        "where below has no room; right only for the rail. A ",
      code("detail"),
      " option adds a quieter second line under the text, cut to two lines.",
    ],
    body: () =>
      m("div", { class: "flex flex-wrap items-center gap-3" }, [
        m(Button, { ...hoverTooltipAttrs("Centred below") }, "Below"),
        m(Button, { ...hoverTooltipAttrs("Above the control", "above") }, "Above"),
        m(Button, { ...hoverTooltipAttrs("To the right", "right") }, "Right"),
        m(
          Button,
          {
            ...hoverTooltipAttrs(
              "A narrower bubble for a sentence or two of explanation, which reads better wrapped than in one long line.",
              "below",
              { maxWidth: 240 },
            ),
          },
          "Long text",
        ),
        m(
          Button,
          {
            id: "tooltip-with-detail",
            ...hoverTooltipAttrs("Open in Files", "below", { detail: "data/reports/q4-summary.md" }),
          },
          "With a detail line",
        ),
      ]),
  };
}

function coachMarksSection(): CatalogSection {
  return {
    id: "coach-marks",
    toc: "Coach marks",
    title: "Coach marks",
    desc: [
      code("showCoachMark({ anchor, text })"),
      ' points a bubble with an arrow and a "Got it" button at one control, the first time the user is led to it. It ' +
        'sits below, above, right or left of the control, whichever has room, and goes on "Got it", on a click of the ' +
        "control, or when the control leaves the page. One is up at a time.",
    ],
    body: () =>
      m("div", { class: "flex flex-wrap items-center gap-3" }, [
        m(
          Button,
          {
            id: "show-coach-mark",
            onclick: () => {
              const anchor = document.getElementById("coach-mark-anchor");
              if (anchor !== null) showCoachMark({ anchor, text: "Click this button to send your message" });
            },
          },
          "Show a coach mark",
        ),
        m(Button, { id: "coach-mark-anchor", variant: "primary" }, "The control it points at"),
      ]),
  };
}

function badgesSection(): CatalogSection {
  return {
    id: "badges",
    toc: "Badges",
    title: "Badges",
    desc: [
      code("badgeClass(tone, { mono })"),
      " on a span: a small label chip, caption text at 12/14, radius sm, on its tone's subtle pair with no edge. " +
        "Mono for an id-like label.",
    ],
    body: () => [
      demoRow(
        "Tones",
        BADGE_TONES.map((tone) => m("span", { ...BADGE_PART, id: `badge-${tone}`, class: badgeClass(tone) }, tone)),
      ),
      demoRow("Mono, for an id", [
        m("span", { ...BADGE_PART, class: badgeClass("neutral", { mono: true }) }, "claude-sonnet-5-5"),
      ]),
      demoRow("With a glyph", [
        m("span", { ...BADGE_PART, class: badgeClass("success") }, [
          m.trust(icon("check", { size: 12 })),
          "Connected",
        ]),
        m("span", { ...BADGE_PART, class: badgeClass("danger") }, [m.trust(icon("alert", { size: 12 })), "Failing"]),
      ]),
    ],
  };
}

function noticesSection(demos: ComponentDemos): CatalogSection {
  return {
    id: "notices",
    toc: "Banners & toasts",
    title: "Banners, toasts, activity dots and spinners",
    desc: [
      "A banner and a toast are one component (",
      code("notice.ts"),
      "): body text, radius lg, 12 at the sides. ",
      code("bannerClass(marker, tone)"),
      " sits in the page on its tone's subtle pair, with no edge and no shadow; ",
      code("toastClass(marker)"),
      " floats on the inverse surface (",
      code("Toasts"),
      " stacks them). ",
      code("activityDotClass"),
      " is the pulsing working dot; ",
      code(".spinner"),
      " the one ring spinner.",
    ],
    body: () => [
      demoRow(
        "Banners",
        m(
          "div",
          { class: "flex w-full max-w-[560px] flex-col gap-2" },
          NOTICE_TONES.map((tone) =>
            m("div", { id: `banner-${tone}`, class: `${bannerClass("demo-banner", tone)} justify-between` }, [
              m("span", BANNER_TEXT[tone]),
              tone === "warning" ? m(Button, { sm: true }, "See what is using it") : null,
            ]),
          ),
        ),
      ),
      demoRow("A toast", [
        m("div", { id: "toast-static", class: `${toastClass("demo-toast")} max-w-[480px]` }, [
          m("span", { class: "min-w-0 flex-1" }, "Couldn't save the file: the disk is full."),
          m(
            Button,
            { variant: "ghost-inverse", icon: true, xs: true, "aria-label": "Dismiss" },
            m.trust(icon("close", { size: 12 })),
          ),
        ]),
        m(
          Button,
          { id: "show-toast", onclick: () => demos.toasts.show("Couldn't save the file: the disk is full.") },
          "Show a real one",
        ),
      ]),
      demoRow("Activity dots", [
        m("span", { class: "flex items-center gap-2 type-body text-content-secondary" }, [
          m("span", { class: activityDotClass("size-2") }),
          "Working",
        ]),
        m("span", { class: "flex items-center gap-2 type-body text-content-secondary" }, [
          m("span", { class: activityDotClass("size-2", "warning") }),
          "Waiting to come up",
        ]),
      ]),
      demoRow("Spinners", [
        m("span", { class: "spinner" }),
        m("span", { class: "spinner spinner--sm" }),
        m("span", { class: "text-primary-surface" }, m.trust(spinnerIcon(20))),
        m(
          "span",
          { class: "flex items-center gap-2 rounded-lg bg-inverse-surface px-3 py-2 type-body text-inverse-content" },
          [m("span", { class: "spinner spinner--sm spinner--current" }), "On a coloured surface"],
        ),
      ]),
    ],
  };
}

function cardsSection(): CatalogSection {
  return {
    id: "cards",
    toc: "Cards",
    title: "Cards",
    desc: [
      code("cardClass({ interactive })"),
      ": a raised surface with the default edge and the xl radius, for a tile that opens something, a group of " +
        "settings, a person. An interactive card takes the neutral hover and pressed fills and the raised shadow; " +
        "its title is the title role.",
    ],
    body: () =>
      m("div", { class: "grid max-w-[640px] grid-cols-2 gap-4" }, [
        m("div", { id: "card-static", class: cardClass({ extra: "flex flex-col gap-1 p-4" }) }, [
          m("h4", { class: "type-title text-content" }, "Backups"),
          m("p", { class: "type-body text-content-secondary" }, "Every file in the workspace, kept for 30 days."),
        ]),
        m(
          "button",
          {
            ...TILE_PART,
            type: "button",
            id: "card-interactive",
            class: cardClass({ interactive: true, extra: "flex flex-col gap-1 p-4" }),
          },
          [
            m("span", { class: "type-title text-content" }, "Weekly report"),
            m(
              "span",
              { class: "type-body text-content-secondary" },
              "A tile that opens something. Hover and press it.",
            ),
          ],
        ),
      ]),
  };
}

function overlaysSection(demos: ComponentDemos): CatalogSection {
  return {
    id: "dialogs",
    toc: "Dialogs",
    title: "Dialogs",
    desc: [
      "The shared ",
      code("Modal"),
      " shell (the scrim, a centred card on the overlay surface, a heading and its actions), the ",
      code("NoticeDialog"),
      " every notice uses, and the confirm dialog for an irreversible verb.",
    ],
    body: () => [
      m("div", { class: "flex flex-wrap gap-3" }, [
        m(Button, { id: "open-modal", onclick: () => (demos.openDialog = "modal") }, "Open a modal"),
        m(Button, { id: "open-notice", onclick: () => (demos.openDialog = "notice") }, "Open a notice"),
        m(
          Button,
          { id: "open-destroy", variant: "ghost-destructive", onclick: () => (demos.openDialog = "destroy") },
          "Open a delete confirmation",
        ),
      ]),
      demos.openDialog === "modal"
        ? m(
            Modal,
            {
              title: "Rename project",
              onDismiss: () => (demos.openDialog = null),
              onEscape: () => (demos.openDialog = null),
              actions: [
                m(Button, { onclick: () => (demos.openDialog = null) }, "Cancel"),
                m(Button, { variant: "primary", onclick: () => (demos.openDialog = null) }, "Rename"),
              ],
            },
            [
              m("p", { class: MODAL_MESSAGE_CLASS }, "A modal: the scrim, a centred card, a title and actions."),
              m("label", { class: "mb-4 block" }, [
                m("span", { class: MODAL_LABEL_CLASS }, "Name"),
                m("input", { ...FIELD_PART, class: inputClass(), value: "Quarterly report" }),
              ]),
            ],
          )
        : null,
      demos.openDialog === "notice"
        ? m(demos.noticeDialog, {
            title: "Couldn't send the message",
            body: ["The chat app didn't answer.", "Your message is still in the composer."],
            dismissLabel: "Cancel",
            actions: [{ label: "Try again", run: () => (demos.openDialog = null) }],
            onDismiss: () => (demos.openDialog = null),
          })
        : null,
      demos.openDialog === "destroy"
        ? m(DestroyConfirmDialog, {
            agentName: "Quarterly report",
            onConfirm: () => (demos.openDialog = null),
            onCancel: () => (demos.openDialog = null),
          })
        : null,
      m(Toasts, {
        toasts: demos.toasts.current(),
        placementClass: "fixed bottom-6",
        onDismiss: (id) => demos.toasts.dismiss(id),
      }),
    ],
  };
}

function pagePatternsSection(demos: ComponentDemos): CatalogSection {
  const rows = ["Morning summary", "Weekly backup check", "Inbox triage"];
  return {
    id: "page-patterns",
    toc: "Page patterns",
    title: "Page patterns",
    desc: [
      "The pieces a page of an app is made of (",
      code("page.ts"),
      "): the page column (",
      code("PAGE_COLUMN_CLASS"),
      ") and its ",
      code("pageHeader"),
      ", a toolbar, a section heading, list rows, links in the text and in a breadcrumb, stat tiles, and what a page " +
        "or a section says when it has nothing to show. This frame is one such page.",
    ],
    body: () =>
      m(
        "div",
        { id: "page-pattern-frame", class: "overflow-hidden rounded-xl border border-default bg-surface-page" },
        [
          m("div", { id: "pattern-toolbar", class: `${TOOLBAR_CLASS} border-b border-subtle` }, [
            m(Button, { variant: "ghost", sm: true }, [m.trust(icon("plus", { size: 14 })), "New routine"]),
            m(Button, { variant: "ghost", sm: true }, [m.trust(icon("refresh", { size: 14 })), "Refresh"]),
          ]),
          m("div", { class: `${PAGE_COLUMN_CLASS} gap-6` }, [
            m("nav", { id: "pattern-crumbs", class: "flex items-center gap-1.5 type-body text-content-faint" }, [
              m("a", { href: "#page-patterns", class: CRUMB_LINK_CLASS }, "Routines"),
              "/",
              m("span", { class: "text-content" }, "Morning summary"),
            ]),
            m("div", { id: "pattern-header" }, pageHeader("Routines", "Everything that runs on a schedule.")),
            m("div", { id: "pattern-stats", class: "flex gap-10" }, [
              statTile(12, "routines", false),
              statTile(2, "failing", true),
              statTile("3m", "since the last run", false),
            ]),
            m("section", { class: "flex flex-col gap-2" }, [
              m("h2", { id: "pattern-section-heading", class: SECTION_HEADING_CLASS }, "This week"),
              m(
                "div",
                { class: "flex flex-col" },
                rows.map((label, index) =>
                  m(
                    "a",
                    {
                      ...LIST_ROW_PART,
                      href: "#page-patterns",
                      class: `pattern-list-row flex items-center justify-between px-3 py-2 ${LIST_ROW_CLASS}`,
                      onclick: (event: MouseEvent) => event.preventDefault(),
                    },
                    [
                      m("span", { class: "type-body text-content" }, label),
                      m("span", { class: "type-caption text-content-secondary" }, `${index + 1}h ago`),
                    ],
                  ),
                ),
              ),
              m("p", { class: "type-body text-content-secondary" }, [
                "A link in the text: ",
                m("a", { id: "pattern-link", href: "#page-patterns", class: LINK_CLASS }, "see every run"),
                ".",
              ]),
            ]),
            m("section", { class: "flex flex-col gap-2" }, [
              m("h2", { class: SECTION_HEADING_CLASS }, "Paused"),
              m("p", { id: "pattern-empty-note", class: EMPTY_NOTE_CLASS }, "Nothing is paused."),
            ]),
            emptyState(
              "pattern-empty-state rounded-xl bg-surface-sunken py-10",
              "No runs yet",
              "A routine's runs show here once it has run.",
              { label: "Run it now", onclick: () => demos.toasts.show("An empty state's way out ran") },
            ),
          ]),
        ],
      ),
  };
}

function surfacesSection(): CatalogSection {
  return {
    id: "surfaces",
    toc: "Surfaces",
    title: "Surfaces in use",
    desc: [
      "How the surface roles stack: the page, a sunken sidebar beside it, a raised card on the page, and an overlay " +
        "above it all. Hover and pressed are the neutral's computed states, opaque in its hue.",
    ],
    body: () =>
      m("div", { class: "flex h-64 overflow-hidden rounded-xl border border-default" }, [
        m("div", { id: "surface-sidebar", class: "flex w-52 flex-col gap-0.5 bg-surface-sunken p-2" }, [
          m("div", { class: `px-2 py-1.5 type-body text-content ${LIST_ROW_CLASS}`, tabindex: 0 }, "A row (hover me)"),
          m("div", { class: "rounded-md bg-neutral-pressed px-2 py-1.5 type-body text-content" }, "The current row"),
          m(
            "div",
            { class: `px-2 py-1.5 type-body text-content-secondary ${LIST_ROW_CLASS}`, tabindex: 0 },
            "Another row",
          ),
          caption("bg-surface-sunken", "mt-auto"),
        ]),
        m("div", { id: "surface-page", class: "relative flex flex-1 flex-col gap-3 bg-surface-page p-4" }, [
          m("div", { class: cardClass({ extra: "max-w-64 p-4 shadow-raised" }) }, [
            m("p", { class: "type-title text-content" }, "A card"),
            m("p", { class: "type-caption text-content-secondary" }, "bg-surface-raised, border-default"),
          ]),
          m(
            "div",
            {
              class:
                "absolute top-6 right-6 flex w-48 flex-col gap-1 rounded-xl bg-surface-overlay p-3 shadow-overlay",
            },
            [
              m("p", { class: "type-title text-content" }, "An overlay"),
              m("p", { class: "type-caption text-content-secondary" }, "bg-surface-overlay, shadow-overlay"),
            ],
          ),
          m(
            "div",
            { class: "rounded-md bg-surface-sunken p-3 type-caption type-literal text-content" },
            "const sunken = true;",
          ),
          caption("bg-surface-page", "mt-auto"),
        ]),
      ]),
  };
}

export function componentsGroup(demos: ComponentDemos): CatalogGroup {
  return {
    id: "components",
    label: "Components",
    description:
      "The shared controls built from those tokens, drawn by the library itself; the interactive ones work.",
    sections: [
      buttonsSection(demos),
      fieldsSection(demos),
      choicesSection(demos),
      pickersSection(demos),
      menuSection(demos),
      tooltipsSection(),
      coachMarksSection(),
      badgesSection(),
      noticesSection(demos),
      cardsSection(),
      overlaysSection(demos),
      pagePatternsSection(demos),
      surfacesSection(),
    ],
  };
}

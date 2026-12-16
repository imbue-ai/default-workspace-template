/**
 * The Components group: every shared control of the library in its variants and states, rendered by the library
 * itself, so what shows here is what every app draws. The interactive ones work; their state lives in
 * ``ComponentDemos``.
 */

import m from "mithril";

import { DestroyConfirmDialog } from "@imbue/workspace-ui/src/DestroyConfirmDialog";
import { activityDotClass, statusDotClass } from "@imbue/workspace-ui/src/components/activityDot";
import { Avatar } from "@imbue/workspace-ui/src/components/Avatar";
import { badgeClass, countPillClass, type BadgeTone } from "@imbue/workspace-ui/src/components/Badge";
import { breadcrumb } from "@imbue/workspace-ui/src/components/breadcrumb";
import { Button, type ButtonVariant } from "@imbue/workspace-ui/src/components/Button";
import { cardClass, tileClass } from "@imbue/workspace-ui/src/components/Card";
import { Checkbox } from "@imbue/workspace-ui/src/components/Checkbox";
import { showCoachMark } from "@imbue/workspace-ui/src/components/CoachMark";
import { DISCLOSURE_TRIGGER_CLASS, disclosureChevron } from "@imbue/workspace-ui/src/components/disclosure";
import { Dropdown } from "@imbue/workspace-ui/src/components/dropdown";
import { FailureState } from "@imbue/workspace-ui/src/components/FailureButtons";
import { hoverTooltipAttrs, TOOLTIP_CLASS } from "@imbue/workspace-ui/src/components/hoverTooltip";
import { icon, spinnerIcon } from "@imbue/workspace-ui/src/components/icons";
import {
  BARE_INPUT_CLASS,
  FIELD_ERROR_CLASS,
  FIELD_HELP_CLASS,
  fieldShellClass,
  inputClass,
} from "@imbue/workspace-ui/src/components/Input";
import { createMenu, menuRowClass, type Menu, type MenuRow } from "@imbue/workspace-ui/src/components/menu";
import { meter } from "@imbue/workspace-ui/src/components/meter";
import { MODAL_LABEL_CLASS, MODAL_MESSAGE_CLASS, Modal } from "@imbue/workspace-ui/src/components/Modal";
import { makeNoticeDialog } from "@imbue/workspace-ui/src/components/NoticeDialog";
import { bannerClass, type NoticeTone } from "@imbue/workspace-ui/src/components/notice";
import {
  CRUMB_LINK_CLASS,
  EMPTY_NOTE_CLASS,
  emptyState,
  LINK_CLASS,
  LIST_ROW_CLASS,
  listRowClass,
  PAGE_COLUMN_CLASS,
  pageHeader,
  SECTION_HEADING_CLASS,
  statTile,
  TOOLBAR_CLASS,
} from "@imbue/workspace-ui/src/components/page";
import {
  popoverArrowClass,
  popoverArrowStyle,
  popoverCardClass,
  type PopoverSide,
} from "@imbue/workspace-ui/src/components/popover";
import { ResizeHandle } from "@imbue/workspace-ui/src/components/ResizeHandle";
import { SegmentedControl } from "@imbue/workspace-ui/src/components/segmentedControl";
import { Switch } from "@imbue/workspace-ui/src/components/Switch";
import { Toasts, askAgentFromToasts } from "@imbue/workspace-ui/src/components/toasts";
import { ToastQueue, type Toast } from "@imbue/workspace-ui/src/models/toasts";
import type { ShellConnection, StartOutcome } from "@imbue/workspace-ui/src/app_contract";
import { BADGE_PART, FIELD_PART, LIST_ROW_PART, TILE_PART } from "@imbue/workspace-ui/src/themes/parts";

import { caption, code, demoRow, type CatalogGroup, type CatalogSection } from "./catalog";

export const BUTTON_VARIANTS: readonly ButtonVariant[] = [
  "primary",
  "secondary",
  "ghost",
  "destructive",
  "ghost-destructive",
  "inverse",
  "primary-inverse",
  "secondary-inverse",
  "ghost-inverse",
  "quiet",
];

/** The variants drawn for a dark surface, shown on one. */
const ON_DARK_VARIANTS: ReadonlySet<ButtonVariant> = new Set([
  "primary-inverse",
  "secondary-inverse",
  "ghost-inverse",
]);

export const BADGE_TONES: readonly BadgeTone[] = ["neutral", "success", "warning", "danger"];

export const NOTICE_TONES: readonly NoticeTone[] = ["neutral", "neutral-bold", "success", "warning", "danger"];

const BANNER_TEXT: Record<NoticeTone, string> = {
  neutral: "This chat is read-only.",
  "neutral-bold": "You are viewing another desktop.",
  success: "Your workspace is backed up.",
  warning: "The workspace is running low on memory.",
  danger: "Couldn't hand the chat over. It stays here.",
};

type Density = "comfortable" | "compact" | "dense";
type ViewMode = "grid" | "list" | "columns";
type Provider = "claude" | "openrouter" | "local";
type OpenDialog = "modal" | "notice" | "destroy" | null;
type Effort = "low" | "medium" | "high" | "max";

const DEMO_PANE_WIDTH = 160;
const DEMO_PEOPLE = [
  { name: "Ada Lovelace", color: "var(--color-accent-9)" },
  { name: "Grace Hopper", color: "var(--color-warning-9)" },
  { name: "Lin", color: "var(--color-success-9)" },
];
const DEMO_ROWS = ["Inbox", "Drafts", "Archive"];
const DEMO_TILES = ["Dawn", "Slate", "Moss"];
const POPOVER_SIDES: readonly PopoverSide[] = ["below", "above", "right", "left"];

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
  effort: Effort = "medium";
  tile = "Slate";
  currentRow = "Inbox";
  isDisclosureOpen = false;
  paneWidth = DEMO_PANE_WIDTH;
  lastMenuPick = "nothing yet";
  openDialog: OpenDialog = null;
  readonly toasts = new ToastQueue(() => m.redraw());
  /** A lasting toast with its buttons, shown in place on the page and over a dark cover. */
  readonly sampleToasts: readonly Toast[] = sampleLastingToasts();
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
          m("div", { class: "flex items-center gap-2.5" }, [
            m(
              "span",
              {
                class:
                  "flex size-control-sm shrink-0 items-center justify-center rounded-full bg-surface-neutral " +
                  "type-caption font-medium text-content-on-neutral",
              },
              "QR",
            ),
            m("div", { class: "min-w-0" }, [
              m("div", { class: "type-title text-content" }, "Quarterly report"),
              m("div", { class: "type-caption text-content-subtle" }, "A project, made 2 days ago"),
            ]),
          ]),
      },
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
            trailing: name === this.model ? m.trust(icon("check", { size: 16 })) : null,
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
      code(
        "m(Button, { variant, sm, xs, touch, icon, iconStart, iconEnd, round, selected, pressed, readonly, block })",
      ),
      " renders a real button: 34 tall (small 28, the smallest icon-only 20, 44 with touch), control text, radius lg. A dialog's " +
        "confirming action is primary, a lone dismiss stays secondary, a destructive confirm is destructive. Hover and press any of them: each moves along its own color.",
    ],
    body: () => [
      demoRow(
        "Variants",
        BUTTON_VARIANTS.filter((variant) => !ON_DARK_VARIANTS.has(variant)).map((variant) =>
          m(Button, { variant, id: `button-${variant}` }, variant),
        ),
      ),
      demoRow(
        "On a dark surface",
        m("div", { class: "flex items-center gap-2 rounded-lg bg-surface-inverse p-3" }, [
          m(Button, { variant: "primary-inverse", id: "button-primary-inverse" }, "primary-inverse"),
          m(Button, { variant: "secondary-inverse", id: "button-secondary-inverse" }, "secondary-inverse"),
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
        m(Button, { icon: true, sm: true, "aria-label": "Refresh" }, m.trust(icon("refresh", { size: 16 }))),
        m(
          Button,
          { variant: "ghost", icon: true, xs: true, "aria-label": "Close" },
          m.trust(icon("close", { size: 16 })),
        ),
        m(Button, { round: true }, "Round"),
        m(
          Button,
          { variant: "primary", icon: true, round: true, "aria-label": "Send" },
          m.trust(icon("send", { size: 16 })),
        ),
      ]),
      demoRow("Touch (44px)", [
        m(Button, { id: "button-touch", touch: true }, "Touch"),
        m(
          Button,
          { id: "button-touch-icon", variant: "ghost", touch: true, icon: true, "aria-label": "Menu" },
          m.trust(icon("list", { size: 20 })),
        ),
      ]),
      demoRow('Touch only in a touch layout (touch: "auto"), and a bin that turns danger on hover', [
        m(
          Button,
          { id: "button-touch-auto", variant: "ghost", sm: true, icon: true, touch: "auto", "aria-label": "More" },
          m.trust(icon("list", { size: 16 })),
        ),
        m(
          Button,
          {
            id: "button-hover-danger",
            variant: "ghost",
            xs: true,
            icon: true,
            hoverTone: "danger",
            "aria-label": "Delete",
          },
          m.trust(icon("trash", { size: 14 })),
        ),
      ]),
      demoRow(
        "Quiet, in a line of text",
        m("p", { class: "type-caption text-content-subtle" }, [
          "Thought for 12 seconds. ",
          m(Button, { variant: "quiet", id: "button-quiet-inline" }, "Show thinking"),
        ]),
      ),
      demoRow("With a glyph", [
        m(Button, { variant: "primary", iconStart: "plus" }, "New chat"),
        m(Button, { iconStart: "download" }, "Download"),
        m(Button, { variant: "ghost", iconEnd: "external-link" }, "Open"),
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
        m(Button, { variant: "primary", disabled: true }, [m("span", { class: "spinner spinner--sm" }), "Saving..."]),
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
    helper === null ? null : m("span", { class: "mt-1 block type-caption text-content-subtle" }, helper),
  ]);
}

function fieldsSection(demos: ComponentDemos): CatalogSection {
  return {
    id: "fields",
    toc: "Text fields",
    title: "Text fields",
    desc: [
      code("inputClass({ mono, multiline, withAction, inline, compact, fit })"),
      " styles an input or a textarea: 34 tall, body text, radius lg, the edge darkening on hover. Focus takes the " +
        "edge; an invalid field's edge and ring are the danger color. Mono is for a literal value: a key, a path, an " +
        "id.",
    ],
    body: () => [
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
      demoRow("A field that holds more", [
        m("label", { id: "field-shell", class: fieldShellClass({ extra: "w-64" }) }, [
          m("span", { class: "inline-flex shrink-0 text-content-subtlest" }, m.trust(icon("search", { size: 16 }))),
          m("input", { class: BARE_INPUT_CLASS, placeholder: "Search apps", "aria-label": "Search apps" }),
        ]),
        m("label", { class: fieldShellClass({ invalid: true, extra: "w-64" }) }, [
          m("input", { class: BARE_INPUT_CLASS, value: "not a url", "aria-label": "Address", "aria-invalid": "true" }),
        ]),
      ]),
      demoRow("At touch height, and growing with its lines", [
        m("label", { id: "field-shell-touch", class: fieldShellClass({ touch: true, extra: "w-64" }) }, [
          m("span", { class: "inline-flex shrink-0 text-content-subtlest" }, m.trust(icon("search", { size: 16 }))),
          m("input", { class: BARE_INPUT_CLASS, placeholder: "Search windows", "aria-label": "Search windows" }),
        ]),
        m("label", { id: "field-shell-multiline", class: fieldShellClass({ multiline: true, extra: "w-64" }) }, [
          m(
            "textarea",
            { class: `${BARE_INPUT_CLASS} resize-none py-0.5`, rows: 2, "aria-label": "Message" },
            "A message that runs to a second line keeps its button on the bottom line.",
          ),
          m(
            Button,
            { variant: "primary", sm: true, icon: true, round: true, "aria-label": "Send" },
            m.trust(icon("send", { size: 16 })),
          ),
        ]),
      ]),
      demoRow(
        "Renamed in its row",
        m("div", { class: "flex h-control-row w-64 items-center gap-2 rounded-md bg-surface-selected px-2" }, [
          m("span", { class: "inline-flex shrink-0 text-content-subtle" }, m.trust(icon("file", { size: 16 }))),
          m("input", {
            id: "field-inline",
            class: inputClass({ inline: true }),
            value: "Quarterly report",
            "aria-label": "Name",
          }),
        ]),
      ),
      demoRow(
        "Renamed small, at a width of its own",
        m("input", {
          id: "field-inline-compact",
          class: inputClass({ inline: true, compact: true, fit: true, extra: "w-36 text-center" }),
          value: "Desktop 2",
          "aria-label": "Desktop name",
        }),
      ),
      demoRow("Lines under a field", [
        m("div", { class: "w-64" }, [
          m("input", { class: inputClass(), placeholder: "you@example.com", "aria-label": "Email" }),
          m("p", { id: "field-help", class: FIELD_HELP_CLASS }, "We only use it to send the invite."),
        ]),
        m("div", { class: "w-64" }, [
          m("input", { class: inputClass(), value: "pat@", "aria-invalid": "true", "aria-label": "Email" }),
          m("p", { id: "field-error", class: FIELD_ERROR_CLASS }, "Enter a whole email address."),
        ]),
      ]),
    ],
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
        m("label", { class: "flex items-center gap-2 type-body text-content-subtle" }, [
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
        m("label", { class: "flex items-center gap-2 type-body text-content-subtle" }, [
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
      demoRow(
        "Small, named by a label",
        m("div", { class: "flex items-center gap-2" }, [
          m("span", { id: "demo-dropdown-label", class: "type-caption text-content-subtle" }, "Provider"),
          m("div", { id: "demo-dropdown-sm" }, [
            m(Dropdown<Provider>, {
              options: PROVIDERS,
              value: demos.provider,
              placeholder: "Choose",
              labelledBy: "demo-dropdown-label",
              sm: true,
              width: "w-44",
              onSelect: (value) => (demos.provider = value),
            }),
          ]),
        ]),
      ),
      demoRow(
        "Segmented, stretched at touch size (phone layouts only)",
        m("div", { id: "demo-segments-stretch", class: "w-full max-w-[360px]" }, [
          m(SegmentedControl<Effort>, {
            label: "Effort",
            value: demos.effort,
            onSelect: (value) => (demos.effort = value),
            stretch: true,
            size: "lg",
            segments: [
              { value: "low", label: "Low" },
              { value: "medium", label: "Medium" },
              { value: "high", label: "High" },
              { value: "max", label: "Max", disabled: true },
            ],
          }),
        ]),
      ),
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
        m(Button, { id: "demo-menu-trigger", iconEnd: "chevron-down", ...demos.menu.triggerAttrs() }, "Open the menu"),
        m("span", { class: "type-caption text-content-subtle" }, ["Last pick: ", m("strong", demos.lastMenuPick)]),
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
      " in place of a native title: caption text on the inverse surface, radius md. Centred below by default; above " +
        "where below has no room; right only for the rail. A ",
      code("detail"),
      " option adds a quieter second line under the text, cut to two lines. ",
      code('tone: "danger"'),
      " gives it the danger banner's colours, for one that explains a failure or why something cannot be used. ",
      code('wrap: "nowrap"'),
      " keeps it on one line at any width, for a short readout; ",
      code("tooltipClass(wrap)"),
      " is the skin alone, for a copy that places itself (a chart's readout).",
    ],
    body: () =>
      m("div", { class: "flex flex-wrap items-center gap-3" }, [
        m("span", { id: "tooltip-still", class: `${TOOLTIP_CLASS} inline-flex` }, "A still copy: TOOLTIP_CLASS"),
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
          { ...hoverTooltipAttrs("CPU 42% at 14:02, one line at any width", "below", { wrap: "nowrap" }) },
          "One line",
        ),
        m(
          Button,
          {
            id: "tooltip-with-detail",
            ...hoverTooltipAttrs("Open in Files", "below", { detail: "data/reports/q4-summary.md" }),
          },
          "With a detail line",
        ),
        m(
          Button,
          {
            id: "tooltip-danger",
            ...hoverTooltipAttrs("holiday-photos.zip", "below", {
              tone: "danger",
              detail: "There is not enough space left in this workspace.",
            }),
          },
          "Error",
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
      " on a span: a small label chip, caption text at 13/16, radius sm, on its tone's subtle pair with no edge. " +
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
      demoRow("A count on its own: countPillClass({ tone, size })", [
        m("span", { id: "count-pill", class: countPillClass() }, "3"),
        m("span", { class: countPillClass({ tone: "primary" }) }, "12"),
        m("span", { class: countPillClass({ tone: "warning" }) }, "+2"),
        m("span", { class: countPillClass({ tone: "neutral", size: "md" }) }, "4"),
        m("span", { class: countPillClass({ tone: "danger", size: "md" }) }, "128"),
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
      "A toast is a banner that floats (",
      code("notice.ts"),
      "): body text, radius lg, 12 at the sides. ",
      code("bannerClass(marker, tone)"),
      " sits in the page on its tone's pair, with no edge and no shadow; ",
      code('bannerClass(marker, "neutral-bold", { floating: true })'),
      " floats on the inverse surface with a hairline edge, so it stands off a dark cover too (",
      code("Toasts"),
      " stacks them). A toast's first button is ",
      code("primary-inverse"),
      " and the rest ",
      code("secondary-inverse"),
      ": the workspace color may not read on it. ",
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
        m(
          "div",
          {
            id: "toast-static",
            class: `${bannerClass("demo-toast", "neutral-bold", { floating: true })} max-w-[480px]`,
          },
          [
            m("span", { class: "min-w-0 flex-1" }, "Couldn't save the file: the disk is full."),
            m(
              Button,
              { variant: "ghost-inverse", icon: true, xs: true, "aria-label": "Dismiss" },
              m.trust(icon("close", { size: 12 })),
            ),
          ],
        ),
        m(
          Button,
          { id: "show-toast", onclick: () => demos.toasts.show("Couldn't save the file: the disk is full.") },
          "Show a real one",
        ),
        m(
          Button,
          {
            id: "show-lasting-toast",
            onclick: () =>
              demos.toasts.show("Couldn't load the routines.", {
                isLasting: true,
                details: "HTTP 503: the routines app is not running",
                actions: [{ label: "Try again", run: () => void demos.toasts.show("Loaded the routines.") }],
              }),
          },
          "Show a lasting one",
        ),
      ]),
      demoRow("Toasts with buttons", [
        m(
          "div",
          {
            id: "toast-on-page",
            class: "isolate flex w-full max-w-[560px] rounded-xl border border-border bg-surface py-6",
          },
          sampleToastStack(demos),
        ),
        m(
          "div",
          { id: "toast-on-dark", class: "isolate flex w-full max-w-[560px] rounded-xl bg-surface-inverse py-6" },
          sampleToastStack(demos),
        ),
      ]),
      demoRow("Activity dots", [
        m("span", { class: "flex items-center gap-2 type-body text-content-subtle" }, [
          m("span", { class: activityDotClass("size-2") }),
          "Working",
        ]),
        m("span", { class: "flex items-center gap-2 type-body text-content-subtle" }, [
          m("span", { class: activityDotClass("size-2", "warning") }),
          "Waiting to come up",
        ]),
      ]),
      demoRow("Spinners", [
        m("span", { class: "spinner" }),
        m("span", { class: "spinner spinner--sm" }),
        m.trust(spinnerIcon(20)),
        m(
          "span",
          { class: "flex items-center gap-2 rounded-lg bg-surface-inverse px-3 py-2 type-body text-content-inverse" },
          [m("span", { class: "spinner spinner--sm" }), "On a colored surface"],
        ),
      ]),
      demoRow(
        "A banner of several lines",
        m(
          "div",
          { id: "banner-block", class: `${bannerClass("demo-banner", "warning", { block: true })} max-w-[480px]` },
          [
            m("p", { class: "type-title" }, "This chat was interrupted."),
            m("p", {}, "The agent stopped before it finished. What it had written so far is kept above."),
          ],
        ),
      ),
    ],
  };
}

function cardsSection(demos: ComponentDemos): CatalogSection {
  return {
    id: "cards",
    toc: "Cards",
    title: "Cards",
    desc: [
      code("cardClass({ interactive })"),
      " and ",
      code("tileClass({ selected, dashed, disabled })"),
      ": a raised surface with the default edge and the xl radius, for a tile that opens something, a group of " +
        "settings, a person. An interactive card takes the neutral hover and pressed fills, and no shadow; " +
        "its title is the title role. A tile is one of a set to pick from: the chosen one wears the selected edge and a " +
        "ring of it, and a dashed one adds to the set.",
    ],
    body: () => [
      m("div", { class: "grid max-w-[640px] grid-cols-2 gap-4" }, [
        m("div", { id: "card-static", class: cardClass({ extra: "flex flex-col gap-1 p-4" }) }, [
          m("h4", { class: "type-title text-content" }, "Backups"),
          m("p", { class: "type-body text-content-subtle" }, "Every file in the workspace, kept for 30 days."),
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
            m("span", { class: "type-body text-content-subtle" }, "A tile that opens something. Hover and press it."),
          ],
        ),
      ]),
      demoRow("Tiles to pick from", [
        ...DEMO_TILES.map((name) =>
          m(
            "button",
            {
              ...TILE_PART,
              type: "button",
              "data-tile": name,
              "aria-pressed": demos.tile === name ? "true" : "false",
              class: tileClass({ selected: demos.tile === name, extra: "flex h-20 w-28 items-end p-2 type-caption" }),
              onclick: () => (demos.tile = name),
            },
            name,
          ),
        ),
        m(
          "button",
          {
            type: "button",
            class: tileClass({ disabled: true, extra: "flex h-20 w-28 items-end p-2 type-caption" }),
            disabled: true,
          },
          "Locked",
        ),
        m(
          "button",
          {
            type: "button",
            id: "tile-dashed",
            class: tileClass({
              dashed: true,
              extra: "flex h-20 w-28 items-center justify-center text-content-subtle",
            }),
            "aria-label": "Add your own",
          },
          m.trust(icon("plus", { size: 20 })),
        ),
      ]),
    ],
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
      // Before the dialogs, as the shell mounts its toasts: a toast must still paint over an open dialog.
      m(Toasts, {
        toasts: demos.toasts.current(),
        placementClass: "page-toasts fixed bottom-6",
        onDismiss: (id) => demos.toasts.dismiss(id),
        closesPlainToasts: true,
      }),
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
            details: "HTTP 504: the chat app took too long to answer",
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
    ],
  };
}

/** The lasting toast the toast demos show in place: a failure that owes help, with its retry. */
function sampleLastingToasts(): readonly Toast[] {
  const queue = new ToastQueue(() => undefined);
  queue.show("The routines couldn't load.", {
    isLasting: true,
    details: "HTTP 503\nthe routines app is not running",
    isHelpOwed: true,
    actions: [{ label: "Try again", run: () => undefined }],
  });
  return queue.current();
}

/** The sample toast as a page stacks it, its ask going to the demo shell; it stays up whatever is pressed. Its frame
 *  isolates it, so the stack's toast layer stays inside the frame rather than over the page's dialogs. */
function sampleToastStack(demos: ComponentDemos): m.Children {
  return m(Toasts, {
    toasts: demos.sampleToasts,
    placementClass: "relative",
    onDismiss: () => undefined,
    onAskAgent: askAgentFromToasts(demoShell(demos)),
  });
}

/** A stand-in for a framed page's connection to the shell, so the failure state shows its remedies here: an ask
 *  that takes a moment, and a bug report, each saying it ran. */
function demoShell(
  demos: ComponentDemos,
): Pick<ShellConnection, "hasShell" | "askAgent" | "canReportBug" | "reportBug"> {
  return {
    hasShell: () => true,
    askAgent: () =>
      new Promise<StartOutcome>((resolve) =>
        setTimeout(() => {
          demos.toasts.show("The ask went to an agent");
          resolve({ isOpened: true });
        }, 1000),
      ),
    canReportBug: () => true,
    reportBug: () => void demos.toasts.show("Report a bug ran"),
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
      ", a toolbar, a section heading, list rows, links in the text and in a breadcrumb, stat tiles, what a page " +
        "or a section says when it has nothing to show, and what it shows when what it was to show could not load (",
      code("FailureState"),
      ": one sentence, See details, the way out, and the remedies; ",
      code("inline"),
      " inside a section, wrapping its buttons in a narrow sidebar, ",
      code("onInverse"),
      " on a dark cover). Its first button is primary and the rest secondary: the way out leads, else the remedy " +
        "does, and on a dark cover they take the dark surface's pair. This frame is one such page.",
    ],
    body: () =>
      m("div", { id: "page-pattern-frame", class: "overflow-hidden rounded-xl border border-border bg-surface" }, [
        m("div", { id: "pattern-toolbar", class: `${TOOLBAR_CLASS} border-b border-border-subtle` }, [
          m(Button, { variant: "ghost", sm: true, iconStart: "plus" }, "New routine"),
          m(Button, { variant: "ghost", sm: true, iconStart: "refresh" }, "Refresh"),
        ]),
        m("div", { class: `${PAGE_COLUMN_CLASS} gap-6` }, [
          m("nav", { id: "pattern-crumbs", class: "flex items-center gap-1.5 type-body text-content-subtlest" }, [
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
                    m("span", { class: "type-caption text-content-subtle" }, `${index + 1}h ago`),
                  ],
                ),
              ),
            ),
            m("p", { class: "type-body text-content-subtle" }, [
              "A link in the text: ",
              m("a", { id: "pattern-link", href: "#page-patterns", class: LINK_CLASS }, "see every run"),
              ".",
            ]),
          ]),
          m("section", { class: "flex flex-col gap-2" }, [
            m("h2", { class: SECTION_HEADING_CLASS }, "Paused"),
            m("p", { id: "pattern-empty-note", class: EMPTY_NOTE_CLASS }, "Nothing is paused."),
          ]),
          m("section", { class: "flex flex-col gap-2" }, [
            m("h2", { class: SECTION_HEADING_CLASS }, "Shared with you"),
            m(FailureState, {
              connection: demoShell(demos),
              failure: {
                message: "The shared routines couldn't load.",
                details: "HTTP 500\nthe share list is unreadable",
                isHelpOwed: true,
              },
              isAgentWithheld: true,
              inline: true,
              action: { label: "Try again", onclick: () => demos.toasts.show("The failure state's way out ran") },
              extra: "pattern-failure-inline",
            }),
          ]),
          m(
            "aside",
            { class: "pattern-failure-sidebar flex w-[208px] flex-col gap-2 border-r border-border-subtle pr-3" },
            [
              m("h2", { class: SECTION_HEADING_CLASS }, "Shares"),
              m(FailureState, {
                connection: demoShell(demos),
                failure: {
                  message: "The shares couldn't load.",
                  details: "HTTP 500\nshares.json: unexpected end of input",
                  isHelpOwed: true,
                },
                inline: true,
                action: { label: "Try again", onclick: () => demos.toasts.show("The failure state's way out ran") },
                extra: "pattern-failure-narrow",
              }),
            ],
          ),
          emptyState(
            "pattern-empty-state rounded-xl bg-surface-sunken py-10",
            "No runs yet",
            "A routine's runs show here once it has run.",
            { label: "Run it now", onclick: () => demos.toasts.show("An empty state's way out ran") },
          ),
          m(FailureState, {
            connection: demoShell(demos),
            failure: {
              message: "The runs couldn't load.",
              details: "HTTP 500\nruns.json: unexpected end of input",
              isHelpOwed: true,
            },
            action: { label: "Try again", onclick: () => demos.toasts.show("The failure state's way out ran") },
            extra: "pattern-failure-state py-10",
          }),
          m(FailureState, {
            connection: demoShell(demos),
            failure: {
              message: "The screen couldn't start.",
              details: "HTTP 503\nthe display server is not running",
              isHelpOwed: true,
            },
            action: { label: "Start", onclick: () => demos.toasts.show("The failure state's way out ran") },
            onInverse: true,
            extra: "pattern-failure-inverse rounded-xl bg-surface-inverse py-10",
          }),
          m("div", { class: "flex rounded-xl bg-surface-inverse p-4" }, [
            m(FailureState, {
              connection: demoShell(demos),
              failure: {
                message: "The display settings couldn't load.",
                details: "HTTP 500\nxrandr: can't open display",
                isHelpOwed: true,
              },
              inline: true,
              onInverse: true,
              extra: "pattern-failure-inverse-inline",
            }),
          ]),
        ]),
      ]),
  };
}

function surfacesSection(): CatalogSection {
  return {
    id: "surfaces",
    toc: "Surfaces",
    title: "Surfaces in use",
    desc: [
      "How the surface roles stack: a sidebar on the page itself, set off by a subtle border, its current row in the " +
        "selected fill; a raised card on the page; sunken code; and an overlay above it all. Hover and pressed are the " +
        "neutral's computed states, opaque in its hue.",
    ],
    body: () =>
      m("div", { class: "flex h-64 overflow-hidden rounded-xl border border-border" }, [
        m(
          "div",
          { id: "surface-sidebar", class: "flex w-52 flex-col gap-0.5 border-r border-border bg-surface p-2" },
          [
            m(
              "div",
              { class: `px-2 py-1.5 type-body text-content ${LIST_ROW_CLASS}`, tabindex: 0 },
              "A row (hover me)",
            ),
            m(
              "div",
              { class: "rounded-md bg-surface-selected px-2 py-1.5 type-body text-content" },
              "The current row",
            ),
            m(
              "div",
              { class: `px-2 py-1.5 type-body text-content-subtle ${LIST_ROW_CLASS}`, tabindex: 0 },
              "Another row",
            ),
            caption("bg-surface, border-border-subtle", "mt-auto"),
          ],
        ),
        m("div", { id: "surface-page", class: "relative flex flex-1 flex-col gap-3 bg-surface p-4" }, [
          m("div", { class: cardClass({ extra: "max-w-64 p-4" }) }, [
            m("p", { class: "type-title text-content" }, "A card"),
            m("p", { class: "type-caption text-content-subtle" }, "bg-surface-raised, border-border"),
          ]),
          m(
            "div",
            {
              class:
                "absolute top-6 right-6 flex w-48 flex-col gap-1 rounded-xl bg-surface-overlay p-3 shadow-overlay",
            },
            [
              m("p", { class: "type-title text-content" }, "An overlay"),
              m("p", { class: "type-caption text-content-subtle" }, "bg-surface-overlay, shadow-overlay"),
            ],
          ),
          m(
            "div",
            { class: "rounded-md bg-surface-sunken p-3 type-caption type-literal text-content" },
            "const sunken = true;",
          ),
          caption("bg-surface", "mt-auto"),
        ]),
      ]),
  };
}

function peopleSection(): CatalogSection {
  return {
    id: "avatars",
    toc: "Avatars, dots & meters",
    title: "Avatars, status dots and meters",
    desc: [
      code("m(Avatar, { name, pictureUrl, color, size, shape, variant, glyph, tooltip })"),
      " draws a person the same everywhere: their picture, or up to two initials on their own color. ",
      code("statusDotClass(tone, { size, dashed })"),
      " is a still dot for a state that holds; the pulsing one is ",
      code("activityDotClass"),
      ". ",
      code("meter({ value, tone, fill, size, label, overflowVisible })"),
      " shows how full something is.",
    ],
    body: () => [
      demoRow("Avatars", [
        ...DEMO_PEOPLE.map((person) => m(Avatar, { ...person, size: 32, tooltip: true, "data-demo-avatar": "" })),
        m(Avatar, { name: "No color", size: 32, tooltip: true }),
        m(Avatar, { name: "Build Agent", size: 32, shape: "squircle", tooltip: true }),
        m(Avatar, { name: "Owner", size: 32, glyph: "user", tooltip: true }),
        m(Avatar, { name: "pat@example.com", size: 32, variant: "invited", tooltip: true }),
      ]),
      demoRow("Sizes", [
        m(Avatar, { ...DEMO_PEOPLE[0], size: 16 }),
        m(Avatar, { ...DEMO_PEOPLE[0], size: 20 }),
        m(Avatar, { ...DEMO_PEOPLE[0], size: 24 }),
        m(Avatar, { ...DEMO_PEOPLE[0], size: 32 }),
        m(Avatar, { ...DEMO_PEOPLE[0], size: 40 }),
      ]),
      demoRow(
        "Status dots",
        m("div", { id: "demo-status-dots", class: "flex items-center gap-4 type-caption text-content-subtle" }, [
          ...(["primary", "success", "warning", "danger", "neutral"] as const).map((tone) =>
            m("span", { class: "flex items-center gap-1.5" }, [m("span", { class: statusDotClass(tone) }), tone]),
          ),
          m("span", { class: "flex items-center gap-1.5" }, [
            m("span", { class: statusDotClass("neutral", { dashed: true }) }),
            "dashed",
          ]),
          m("span", { class: "flex items-center gap-1.5" }, [
            m("span", { class: statusDotClass("success", { size: "sm" }) }),
            "small",
          ]),
          m("span", { class: "flex items-center gap-1.5" }, [
            m("span", { class: activityDotClass("size-2") }),
            "working",
          ]),
        ]),
      ),
      demoRow(
        "Meters",
        m("div", { id: "demo-meters", class: "flex w-64 flex-col gap-3" }, [
          meter({ value: 0.35, label: "Disk" }),
          meter({ value: 0.72, tone: "warning", label: "Memory" }),
          meter({ value: 0.96, tone: "danger", size: "md", label: "Processor" }),
          meter({ value: null, label: "Not known yet" }),
          meter({
            value: 0.6,
            size: "md",
            label: "Memory, with its guard mark",
            fill: "bg-surface-inverse",
            overflowVisible: true,
            children: m("span", { class: "absolute -inset-y-1 left-[80%] w-0.5 rounded-full bg-surface-danger-bold" }),
          }),
        ]),
      ),
    ],
  };
}

function structureSection(demos: ComponentDemos): CatalogSection {
  return {
    id: "structure",
    toc: "Rows, crumbs & popovers",
    title: "Rows, breadcrumbs, disclosures and popovers",
    desc: [
      code("listRowClass({ current })"),
      " and ",
      code("menuRowClass({ selected, multiline, tall })"),
      " hold the selected fill on the row for what is on screen. ",
      code("breadcrumb(crumbs)"),
      " is the trail to the page, ",
      code("disclosureChevron(expanded)"),
      " with ",
      code("DISCLOSURE_TRIGGER_CLASS"),
      " opens what is under a row, ",
      code("m(ResizeHandle, { edge, width, min, max, onResize })"),
      " is the dragged edge of a sidebar, and ",
      code("popoverCardClass({ radius, edge })"),
      " with ",
      code("popoverArrowClass(side)"),
      " is the floating card that points at something.",
    ],
    body: () => [
      demoRow(
        "List rows",
        m(
          "div",
          { id: "demo-list-rows", class: "flex w-56 flex-col gap-0.5" },
          DEMO_ROWS.map((name) =>
            m(
              "button",
              {
                ...LIST_ROW_PART,
                type: "button",
                "aria-current": demos.currentRow === name ? "true" : undefined,
                class: listRowClass({
                  current: demos.currentRow === name,
                  extra: "flex h-control-row items-center px-2 text-left type-body",
                }),
                onclick: () => (demos.currentRow = name),
              },
              name,
            ),
          ),
        ),
      ),
      demoRow(
        "Menu rows",
        m("div", { id: "demo-menu-rows", class: "flex w-64 flex-col rounded-xl border border-border py-1" }, [
          m("button", { type: "button", class: menuRowClass() }, "A row"),
          m("button", { type: "button", class: menuRowClass({ selected: true }) }, "The chosen row"),
          m("button", { type: "button", class: menuRowClass({ multiline: true }) }, [
            m("span", { class: "type-body text-content" }, "Disk"),
            m("span", { class: "type-caption text-content-subtle" }, "A row of two lines: 41 GB of 64 GB used"),
          ]),
          m("button", { type: "button", class: menuRowClass({ tall: true, selected: true }) }, [
            m("span", { class: "flex min-w-0 flex-1 flex-col" }, [
              m("span", { class: "type-body text-content" }, "Fast mode"),
              m("span", { class: "type-caption text-content-subtle" }, "A tall row keeps its tick beside the lines"),
            ]),
            m("span", { class: "inline-flex shrink-0 text-content" }, m.trust(icon("check", { size: 16 }))),
          ]),
        ]),
      ),
      demoRow(
        "Breadcrumb",
        m(
          "div",
          { id: "demo-breadcrumb" },
          breadcrumb([
            { label: "Routines", href: "#structure" },
            { label: "Morning summary", href: "#structure" },
            { label: "Run on Tuesday" },
          ]),
        ),
      ),
      demoRow(
        "Breadcrumb as the way back alone (trail), over the page's own title",
        m("div", { id: "demo-breadcrumb-trail" }, [
          breadcrumb(
            [
              { label: "Routines", href: "#structure" },
              { label: "Morning summary", href: "#structure" },
            ],
            { trail: true, navExtra: "-ml-1.5" },
          ),
          m("h3", { class: "type-heading text-content" }, "Run on Tuesday"),
        ]),
      ),
      demoRow(
        "Disclosure",
        m("div", { class: "w-64" }, [
          m(
            "button",
            {
              type: "button",
              id: "demo-disclosure",
              class: `${DISCLOSURE_TRIGGER_CLASS} h-control-sm px-1 type-caption`,
              "aria-expanded": demos.isDisclosureOpen ? "true" : "false",
              onclick: () => (demos.isDisclosureOpen = !demos.isDisclosureOpen),
            },
            [disclosureChevron(demos.isDisclosureOpen), "Ran 3 commands"],
          ),
          demos.isDisclosureOpen
            ? m("p", { class: "type-caption px-1 pt-1 text-content-subtle" }, "git status, npm test, npm run build")
            : null,
        ]),
      ),
      demoRow(
        'Disclosure the page opens itself: disclosureChevron("auto")',
        m("details", { id: "demo-disclosure-auto", class: "w-64" }, [
          m("summary", { class: `${DISCLOSURE_TRIGGER_CLASS} h-control-sm list-none px-1 type-caption` }, [
            disclosureChevron("auto"),
            "Thought for 12 seconds",
          ]),
          m("p", { class: "type-caption px-1 pt-1 text-content-subtle" }, "No redraw turned that chevron."),
        ]),
      ),
      demoRow(
        "Resize handle",
        m("div", { class: "flex h-24 w-full max-w-[480px] overflow-hidden rounded-lg border border-border" }, [
          m(
            "div",
            {
              id: "demo-resize-pane",
              class: "relative shrink-0 border-r border-border bg-surface p-2 type-caption text-content-subtle",
              style: { width: `${demos.paneWidth}px` },
            },
            [
              `${demos.paneWidth}px. Drag the edge, or double-click it.`,
              m(ResizeHandle, {
                edge: "right",
                width: demos.paneWidth,
                min: 120,
                max: 320,
                label: "Resize the demo sidebar",
                onResize: (width) => (demos.paneWidth = width),
                onReset: () => (demos.paneWidth = DEMO_PANE_WIDTH),
              }),
            ],
          ),
          m("div", { class: "min-w-0 flex-1 bg-surface-sunken" }),
        ]),
      ),
      demoRow(
        "Popover card",
        m(
          "div",
          { id: "demo-popovers", class: "flex flex-wrap gap-6 p-2" },
          POPOVER_SIDES.map((side) =>
            m(
              "div",
              { class: popoverCardClass("relative px-3 py-2 type-caption text-content"), "data-popover": side },
              [
                m("span", {
                  class: popoverArrowClass(side),
                  style: popoverArrowStyle(side, 18),
                  "aria-hidden": "true",
                }),
                `Sits ${side}`,
              ],
            ),
          ),
        ),
      ),
      demoRow(
        "With the selected edge and a corner of its own",
        m(
          "div",
          {
            id: "demo-popover-selected",
            class: popoverCardClass({
              edge: "selected",
              radius: "rounded-lg",
              extra: "relative mb-2 px-3 py-2 type-caption text-content",
            }),
          },
          [
            m("span", {
              class: popoverArrowClass("above", { edge: "selected" }),
              style: popoverArrowStyle("above", 18, "selected"),
              "aria-hidden": "true",
            }),
            "A bubble that mentions you",
          ],
        ),
      ),
    ],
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
      cardsSection(demos),
      peopleSection(),
      structureSection(demos),
      overlaysSection(demos),
      pagePatternsSection(demos),
      surfacesSection(),
    ],
  };
}

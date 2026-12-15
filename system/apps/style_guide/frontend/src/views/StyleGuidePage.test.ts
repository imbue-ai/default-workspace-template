// @vitest-environment jsdom
import "@imbue/workspace-ui/src/testing/dom";
import { mountView, unmountViews } from "@imbue/workspace-ui/src/testing/mount";
import m from "mithril";
import { afterEach, describe, expect, it } from "vitest";

import { ICON_NAMES } from "@imbue/workspace-ui/src/components/icons";
import { PARTS } from "@imbue/workspace-ui/src/themes/parts";

import { ColorPreview, KEY_PROPERTIES } from "../models/colorPreview";
import { readDesignTokens, roleName } from "../models/tokens";
import { TOKENS_CSS as tokensCss } from "../testing/tokensCss";
import { BADGE_TONES, BUTTON_VARIANTS, NOTICE_TONES } from "./components";
import { TYPE_ROLES } from "./foundations";
import { StyleGuidePage, tocLink } from "./StyleGuidePage";
import { PART_SECTIONS } from "./theming";

afterEach(() => {
  unmountViews();
  for (const property of KEY_PROPERTIES) document.documentElement.style.removeProperty(property);
});

const tokens = readDesignTokens(tokensCss);

function mountPage(preview: ColorPreview = new ColorPreview()): HTMLElement {
  return mountView(() => m(StyleGuidePage, { tokens, preview }));
}

function click(element: Element | null): void {
  if (element === null) throw new Error("nothing to click");
  element.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
  m.redraw.sync();
}

function typeInto(element: Element | null, value: string): void {
  if (!(element instanceof HTMLInputElement)) throw new Error("nothing to type into");
  element.value = value;
  element.dispatchEvent(new Event("input", { bubbles: true }));
  m.redraw.sync();
}

const RADIUS_LG = /--radius-lg:\s*([^;]+);/.exec(tokensCss)?.[1]?.trim() ?? "";

describe("StyleGuidePage", () => {
  it("draws a current contents entry in the selected fill with full text, in place of its resting color", () => {
    const current = tocLink("colors", "Colors", "type-title", "text-content-subtlest", true);
    const resting = tocLink("colors", "Colors", "type-title", "text-content-subtlest", false);
    const classes = (vnode: m.Vnode): string[] =>
      String(
        (vnode.attrs as { className?: string; class?: string }).className ?? (vnode.attrs as { class?: string }).class,
      ).split(/\s+/);
    expect(classes(current)).toEqual(expect.arrayContaining(["bg-surface-selected", "text-content"]));
    expect(classes(current)).not.toContain("text-content-subtlest");
    expect(classes(current).some((name) => name.startsWith("hover:"))).toBe(false);
    expect(classes(resting)).toContain("text-content-subtlest");
    expect(classes(resting)).not.toContain("bg-surface-selected");
  });

  it("lists every section in the contents, each linking to a section that exists", () => {
    const root = mountPage();
    const targets = Array.from(
      root.querySelectorAll<HTMLElement>("[data-toc-target]"),
      (link) => link.dataset.tocTarget,
    );
    for (const id of ["colors", "color-families", "color-states", "sizes", "focus", "states", "buttons", "cards"]) {
      expect(targets, id).toContain(id);
    }
    expect(targets).toContain("page-patterns");
    for (const target of targets) expect(root.querySelector(`#${target}`), target).not.toBeNull();
  });

  it("draws every color role once by name, each content color written on the surface it goes on", () => {
    const root = mountPage();
    const colors = tokens.colorGroups.flatMap((group) => group.colors);
    expect(root.querySelectorAll(".color-swatch")).toHaveLength(colors.length);
    for (const color of colors)
      expect(root.querySelector(`#color-${roleName(color.name)}`), color.name).not.toBeNull();
    const primary = root.querySelector<HTMLElement>("#color-surface-primary-bold [data-color-sample]");
    expect(primary?.style.backgroundColor).toBe("var(--color-surface-primary-bold)");
    expect(root.querySelector("#color-surface-primary-bold")?.textContent).toContain("bg-surface-primary-bold");
    expect(root.querySelector("#color-surface-primary-bold")?.textContent).toContain("--color-surface-primary-bold");
    // Every surface the content colors sit on, by what is written on it.
    const written = (surface: string): string[] =>
      Array.from(root.querySelectorAll<HTMLElement>(`[data-on-surface="${surface}"] [data-color-sample]`)).map(
        (entry) => entry.style.color,
      );
    expect(written("surface-primary-bold")).toEqual(["var(--color-content-on-primary)"]);
    expect(written("surface-inverse")).toEqual([
      "var(--color-content-inverse)",
      "var(--color-content-inverse-subtle)",
    ]);
    expect(written("surface-danger")).toEqual(["var(--color-content-on-danger)"]);
    expect(written("surface-danger-bold")).toEqual(["var(--color-content-inverse)"]);
    expect(written("surface-accent")).toEqual(["var(--color-content-on-accent)"]);
    expect(written("surface-raised")).toEqual([
      "var(--color-content)",
      "var(--color-content-subtle)",
      "var(--color-content-subtlest)",
    ]);
    // Colored text on the page sits on the base surface, under its role.
    const danger = root.querySelector('[data-color-group="Danger"]');
    expect(danger?.querySelector('[data-on-surface="surface"] #color-content-danger')).not.toBeNull();
    expect(root.querySelector<HTMLElement>("[data-on-surface='surface-primary-bold']")?.style.backgroundColor).toBe(
      "var(--color-surface-primary-bold)",
    );
    expect(root.querySelector("#color-content-subtlest")?.textContent).toContain("text-content-subtlest");
    expect(root.querySelector("#color-border-focused")?.textContent).toContain("outline-border-focused");
    expect(root.querySelector<HTMLElement>("#color-border-strong [data-color-sample]")?.style.boxShadow).toContain(
      "var(--color-border-strong)",
    );
    expect(root.querySelector("#color-border-strong")?.textContent).toContain("border-border-strong");
  });

  it("draws every step of every color family and both computed states of every family", () => {
    const root = mountPage();
    for (const family of tokens.families) {
      for (const step of family.steps) {
        expect(root.querySelector<HTMLElement>(`#step-${step.name}`)?.style.backgroundColor, step.name).toBe(
          `var(--${step.name})`,
        );
      }
    }
    expect(root.querySelectorAll("[data-color-step]")).toHaveLength(tokens.families.length * 12);
    expect(root.querySelector<HTMLElement>("#family-primary [data-color-key]")?.style.backgroundColor).toBe(
      "var(--color-key-primary)",
    );
    expect(tokens.states.length).toBeGreaterThanOrEqual(14);
    for (const token of tokens.states) {
      expect(
        root.querySelector<HTMLElement>(`#state-${token.family}-${token.state}`)?.style.backgroundColor,
        token.name,
      ).toBe(`var(--${token.name})`);
    }
    expect(root.querySelector<HTMLElement>("#state-neutral-rest")?.style.backgroundColor).toBe("var(--color-surface)");
    expect(root.querySelector<HTMLElement>("#state-primary-rest")?.style.backgroundColor).toBe(
      "var(--color-surface-primary-bold)",
    );
    expect(root.querySelector<HTMLElement>("#state-danger-rest")?.style.backgroundColor).toBe(
      "var(--color-surface-danger-bold)",
    );
    expect(root.querySelector<HTMLElement>("#state-inverse-rest")?.style.backgroundColor).toBe(
      "var(--color-surface-inverse)",
    );
  });

  it("lists the type roles and literal with their specs, and no copy of the old system", () => {
    const root = mountPage();
    expect(TYPE_ROLES.map((role) => [role.utility, role.spec])).toEqual([
      ["type-display", "24/29 bold"],
      ["type-heading", "20/24 bold"],
      ["type-title", "14.5/17 bold"],
      ["type-label", "14.5/17 medium"],
      ["type-body", "14.5/20 regular"],
      ["type-control", "mono 14/17 medium"],
      ["type-caption", "13/18 regular"],
      ["type-caption-tight", "13/16 regular"],
      ["type-micro", "11/13 regular"],
    ]);
    for (const role of TYPE_ROLES) {
      const sample = root.querySelector(`#role-${role.utility}`);
      expect(sample?.querySelector(`.${role.utility}`), role.utility).not.toBeNull();
      expect(sample?.textContent).toContain(role.spec);
    }
    expect(root.querySelector("#role-type-literal .type-literal")?.textContent).toBe("data/reports/q4.md");
    const text = root.textContent ?? "";
    for (const stale of [
      "--c-",
      "--font-size-",
      "--leading-",
      "semibold",
      "overline",
      "all caps",
      "base.css groups",
    ]) {
      expect(text, stale).not.toContain(stale);
    }
  });

  it("draws every scale token from tokens.css, each through its own variable", () => {
    const root = mountPage();
    for (const section of tokens.sections) {
      for (const token of section.tokens) expect(root.textContent, token.name).toContain(`--${token.name}`);
    }
    expect(root.querySelector<HTMLElement>("#token-radius-lg div")?.style.borderRadius).toBe("var(--radius-lg)");
    expect(root.querySelector<HTMLElement>("#token-icon-lg div")?.style.width).toBe("var(--icon-lg)");
    expect(root.querySelector<HTMLElement>("#token-text-body span")?.style.lineHeight).toBe(
      "var(--text-body--line-height)",
    );
    expect(root.querySelector<HTMLElement>("#token-control-md div")?.style.height).toBe("var(--control-md)");
    expect(root.querySelector<HTMLElement>("#token-opacity-disabled div")?.style.opacity).toBe(
      "var(--opacity-disabled)",
    );
    expect(root.querySelector("#sizes")?.textContent).toContain("min-h-control-touch");
    expect(root.querySelector("#other-tokens")).toBeNull();
  });

  it("shows the three focus placements, each drawn always beside the real one", () => {
    const root = mountPage();
    for (const utility of ["focus-ring-edge", "focus-ring-gap", "focus-ring-inside"]) {
      const pair = root.querySelectorAll(`#focus-${utility} > *`);
      expect(pair, utility).toHaveLength(2);
      expect(pair[0].className).toContain("outline-border-focused");
      expect(pair[1].className).toContain(utility);
      expect(pair[1].className).not.toContain("outline-border-focused");
    }
    expect(root.querySelector("#focus-invalid")?.getAttribute("aria-invalid")).toBe("true");
  });

  it("tries a picked color on the whole page and goes back to the workspace's own on reset", () => {
    const root = mountPage();
    const html = document.documentElement;
    expect(root.querySelector("#color-picker-reset")?.hasAttribute("disabled")).toBe(true);

    // A dark blue, whose white text reads as it is: the recipe keeps it.
    typeInto(root.querySelector("#color-picker-hex"), "#1F3A6B");
    expect(html.style.getPropertyValue("--color-key-primary")).toBe("#1f3a6b");
    for (const property of KEY_PROPERTIES) expect(html.style.getPropertyValue(property), property).not.toBe("");
    expect(root.querySelector("#color-picker-status")?.textContent).toContain("Trying #1f3a6b");
    expect(root.querySelector("#color-picker-reset")?.hasAttribute("disabled")).toBe(false);

    click(root.querySelector("#color-picker-reset"));
    for (const property of KEY_PROPERTIES) expect(html.style.getPropertyValue(property), property).toBe("");
    expect(root.querySelector("#color-picker-status")?.textContent).toContain("workspace's own color");
    expect(root.querySelector("#color-picker-reset")?.hasAttribute("disabled")).toBe(true);
  });

  it("says where the recipe moved a pick so its text reads, and ignores a half-typed hex", () => {
    const root = mountPage();
    // A mid-light color: neither white nor black text reads on it until it moves.
    typeInto(root.querySelector("#color-picker-swatch"), "#4fa2c0");
    const status = root.querySelector("#color-picker-status")?.textContent ?? "";
    const moved = /^Moved to (#[0-9a-f]{6}) so its text reads\.$/.exec(status);
    expect(moved, status).not.toBeNull();
    expect(document.documentElement.style.getPropertyValue("--color-key-primary")).toBe(moved?.[1]);
    expect(moved?.[1]).not.toBe("#4fa2c0");

    typeInto(root.querySelector("#color-picker-hex"), "#12");
    expect(root.querySelector("#color-picker-hex")?.getAttribute("aria-invalid")).toBe("true");
    expect(document.documentElement.style.getPropertyValue("--color-key-primary")).toBe(moved?.[1]);
  });

  it("draws every icon, every button variant, badge tone and banner tone, a toast and every kind of field", () => {
    const root = mountPage();
    for (const name of ICON_NAMES) expect(root.querySelector(`#icon-${name} svg`), name).not.toBeNull();
    expect(BUTTON_VARIANTS).toHaveLength(10);
    for (const variant of BUTTON_VARIANTS)
      expect(root.querySelector(`#button-${variant}.btn--${variant}`), variant).not.toBeNull();
    for (const tone of BADGE_TONES) expect(root.querySelector(`#badge-${tone}.badge`)).not.toBeNull();
    for (const tone of NOTICE_TONES) expect(root.querySelector(`#banner-${tone}.demo-banner`), tone).not.toBeNull();
    expect(root.querySelector("#toast-static.demo-toast")).not.toBeNull();
    expect(root.querySelector("#field-invalid")?.getAttribute("aria-invalid")).toBe("true");
    expect(root.querySelector("#field-textarea")?.tagName).toBe("TEXTAREA");
    expect(root.querySelector("#button-pressed")?.className).toContain("bg-neutral-pressed");
  });

  it("draws the avatars, dots, meters, tiles and the pieces a page is laid out with", () => {
    const root = mountPage();
    expect(root.querySelector("#button-touch")?.className).toContain("h-control-touch");
    expect(root.querySelector("#field-shell input")).not.toBeNull();
    expect(root.querySelector("#field-inline")?.className).toContain("rounded-sm");
    expect(root.querySelectorAll("[data-demo-avatar]")).toHaveLength(3);
    expect(root.querySelector('[data-avatar="invited"]')).not.toBeNull();
    expect(root.querySelectorAll("#demo-status-dots .status-dot")).toHaveLength(7);
    expect(root.querySelectorAll('#demo-meters [role="meter"]')).toHaveLength(5);
    expect(root.querySelector("#demo-meters .overflow-visible [data-meter-fill]")).not.toBeNull();
    expect(root.querySelector("#demo-breadcrumb-trail [aria-current]")).toBeNull();
    expect(root.querySelector('#demo-disclosure-auto [data-disclosure-chevron="auto"]')).not.toBeNull();
    expect(root.querySelector("#count-pill")?.classList.contains("rounded-full")).toBe(true);
    expect(root.querySelector("#demo-popover-selected")?.classList.contains("border-border-selected")).toBe(true);
    expect(root.querySelector('#demo-breadcrumb [aria-current="page"]')?.textContent).toBe("Run on Tuesday");
    expect(root.querySelectorAll("#demo-popovers [data-popover]")).toHaveLength(4);
    expect(root.querySelector('#demo-resize-pane [role="separator"]')).not.toBeNull();
    expect(root.querySelector("#banner-block")?.className).not.toContain("items-center");
  });

  it("picks a tile, moves the current row and opens the disclosure", () => {
    const root = mountPage();
    root.querySelector<HTMLElement>('[data-tile="Moss"]')?.click();
    m.redraw.sync();
    expect(root.querySelector('[data-tile="Moss"]')?.className).toContain("ring-border-selected");
    expect(root.querySelector('[data-tile="Slate"]')?.className).not.toContain("ring-border-selected");

    const rows = root.querySelectorAll<HTMLElement>("#demo-list-rows button");
    rows[2].click();
    m.redraw.sync();
    expect(root.querySelector('#demo-list-rows [aria-current="true"]')?.textContent).toBe("Archive");

    root.querySelector<HTMLElement>("#demo-disclosure")?.click();
    m.redraw.sync();
    expect(root.querySelector("#demo-disclosure")?.getAttribute("aria-expanded")).toBe("true");
    expect(root.querySelector("#demo-disclosure [data-disclosure-chevron]")?.className).toContain("rotate-90");
  });

  it("ticks the checkbox and flips the switch", () => {
    const root = mountPage();
    const checkbox = root.querySelector<HTMLInputElement>("#checkbox-demo");
    expect(checkbox?.checked).toBe(true);
    checkbox?.dispatchEvent(new Event("change", { bubbles: true }));
    m.redraw.sync();
    expect(root.querySelector<HTMLInputElement>("#checkbox-demo")?.checked).toBe(false);
    expect(root.querySelector("#switch-demo")?.getAttribute("aria-checked")).toBe("true");
    click(root.querySelector("#switch-demo"));
    expect(root.querySelector("#switch-demo")?.getAttribute("aria-checked")).toBe("false");
  });

  it("draws the cards and the page patterns from the shared library", () => {
    const root = mountPage();
    expect(root.querySelector("#card-static.card")).not.toBeNull();
    expect(root.querySelector("#card-interactive.card")?.className).not.toContain("shadow-raised");
    expect(root.querySelector("#pattern-header h1.type-display")?.textContent).toBe("Routines");
    expect(root.querySelector("#pattern-section-heading")?.className).toContain("type-label");
    expect(root.querySelectorAll(".pattern-list-row")).toHaveLength(3);
    expect(root.querySelector("#pattern-link")?.className).toContain("text-content-accent");
    expect(root.querySelector("#pattern-stats")?.textContent).toContain("failing");
    expect(root.querySelector(".pattern-empty-state")?.textContent).toContain("No runs yet");
    expect(root.querySelector("#pattern-empty-note")?.textContent).toBe("Nothing is paused.");
  });

  it("shows the failure state page-sized with its ask, and inline with Report a bug where no agent is asked", () => {
    const root = mountPage();
    const buttonsOf = (selector: string): string[] =>
      Array.from(root.querySelectorAll(`${selector} button`)).map((button) => button.textContent ?? "");
    expect(buttonsOf(".pattern-failure-state")).toEqual(["Try again", "Ask an agent to fix this"]);
    expect(buttonsOf(".pattern-failure-inline")).toEqual(["Try again", "Report a bug"]);
    expect(buttonsOf(".pattern-failure-inverse")).toEqual(["Start", "Ask an agent to fix this"]);
    const variantsOf = (selector: string): string[] =>
      Array.from(root.querySelectorAll(`${selector} button`)).map(
        (button) => button.getAttribute("data-variant") ?? "",
      );
    expect(variantsOf(".pattern-failure-state")).toEqual(["primary", "secondary"]);
    expect(variantsOf(".pattern-failure-inverse")).toEqual(["primary-inverse", "secondary-inverse"]);
    expect(variantsOf(".pattern-failure-inverse-inline")).toEqual(["primary-inverse"]);
    click(root.querySelector(".pattern-failure-inline .report-bug"));
    expect(document.querySelector(".page-toasts [data-toast]")?.textContent).toContain("Report a bug ran");
  });

  it("opens the menu from its trigger, with its header, a section label and a submenu row stating its value", () => {
    const root = mountPage();
    click(root.querySelector("#demo-menu-trigger"));
    const menu = document.querySelector('[data-menu-part="menu"]');
    expect(menu).not.toBeNull();
    expect(menu?.querySelector('[data-menu-row="model"]')?.textContent).toContain("claude-sonnet");
    expect(menu?.querySelector('[data-menu-row="delete"]')).not.toBeNull();
    expect(menu?.textContent).toContain("Quarterly report");
    expect(menu?.textContent).toContain("View");
  });

  it("opens each dialog and closes it again from its own button", () => {
    const root = mountPage();
    click(root.querySelector("#open-destroy"));
    expect(document.querySelector(".modal-card")?.textContent).toContain("Quarterly report");
    click(document.querySelector(".destroy-dialog-btn-cancel"));
    expect(document.querySelector(".modal-card")).toBeNull();

    click(root.querySelector("#open-modal"));
    expect(document.querySelector(".modal-title")?.textContent).toBe("Rename project");
  });

  it("shows a toast on request, which its close button takes away", () => {
    const root = mountPage();
    click(root.querySelector("#show-toast"));
    expect(document.querySelector(".page-toasts [data-toast]")?.textContent).toContain("the disk is full");
    click(document.querySelector(".page-toasts [data-toast] [data-toast-dismiss]"));
    expect(document.querySelector(".page-toasts [data-toast]")).toBeNull();
  });

  it("shows a lasting toast with its details, which its Try again takes away", () => {
    const root = mountPage();
    click(root.querySelector("#show-lasting-toast"));
    const lasting = document.querySelector(".page-toasts .toast--lasting");
    expect(lasting?.querySelector(".see-details-text")?.textContent).toContain("HTTP 503");
    const retry = Array.from(lasting?.querySelectorAll(".toast-action") ?? []).find(
      (button) => button.textContent === "Try again",
    );
    click(retry ?? null);
    expect(document.querySelector(".page-toasts .toast--lasting")).toBeNull();
    expect(document.querySelector(".page-toasts [data-toast]")?.textContent).toContain("Loaded the routines.");
  });

  it("shows a toast with its buttons in place, on the page and over a dark cover, its first button leading", () => {
    const root = mountPage();
    for (const place of ["#toast-on-page", "#toast-on-dark"]) {
      const buttons = Array.from(root.querySelectorAll(`${place} .toast-action`));
      expect(
        buttons.map((button) => [button.textContent, button.getAttribute("data-variant")]),
        place,
      ).toEqual([
        ["Try again", "primary-inverse"],
        ["Ask an agent to fix this", "secondary-inverse"],
      ]);
    }
  });

  it("shows the notice's details behind See details", () => {
    const root = mountPage();
    click(root.querySelector("#open-notice"));
    expect(document.querySelector(".notice-details .see-details-text")?.textContent).toContain("HTTP 504");
  });

  it("moves the segmented control's choice on a click", () => {
    const root = mountPage();
    click(root.querySelector('[data-segment="list"]'));
    expect(root.querySelector('[data-segment="list"]')?.getAttribute("aria-checked")).toBe("true");
    expect(root.querySelector('[data-segment="grid"]')?.getAttribute("aria-checked")).toBe("false");
  });

  it("lists every theme part, linking each the catalog shows to a section that exists", () => {
    const root = mountPage();
    for (const part of PARTS) expect(root.querySelector(`#part-${part}`), part).not.toBeNull();
    for (const section of Object.values(PART_SECTIONS))
      expect(root.querySelector(`#${section}`), section).not.toBeNull();
  });

  it("marks the controls it draws as the parts a theme styles them by", () => {
    const root = mountPage();
    for (const part of ["button", "field", "select", "badge", "checkbox", "switch", "tile", "list-row"]) {
      expect(
        root.querySelector(`#${PART_SECTIONS[part as keyof typeof PART_SECTIONS]} [data-part="${part}"]`),
        part,
      ).not.toBeNull();
    }
    click(root.querySelector("#open-modal"));
    for (const part of ["dialog", "dialog-header", "dialog-title", "dialog-actions"])
      expect(document.querySelector(`[data-part="${part}"]`), part).not.toBeNull();
  });

  it("names the theme the page wears, standard when none is marked", () => {
    expect(mountPage().querySelector("#worn-theme")?.textContent).toContain("standard");
    unmountViews();
    document.documentElement.setAttribute("data-ui-theme", "windows-2000");
    try {
      expect(mountPage().querySelector("#worn-theme")?.textContent).toContain("windows-2000");
    } finally {
      document.documentElement.removeAttribute("data-ui-theme");
    }
  });

  it("shows a value a theme changed beside the standard one, struck through, and strikes nothing unthemed", () => {
    expect(mountPage().querySelectorAll(".line-through")).toHaveLength(0);
    unmountViews();
    const theme = document.createElement("style");
    theme.setAttribute("data-workspace-theme", "");
    theme.textContent = ":root { --radius-lg: 3px; }";
    document.head.appendChild(theme);
    try {
      const root = mountPage();
      const struck = root.querySelectorAll(".line-through");
      expect(struck).toHaveLength(1);
      expect(struck[0].textContent).toBe(RADIUS_LG);
      expect(struck[0].parentElement?.textContent).toContain("3px");
    } finally {
      theme.remove();
    }
  });

  it("shows a tooltip with a quieter second line", () => {
    const button = mountPage().querySelector("#tooltip-with-detail");
    expect(button?.getAttribute("data-hover-tooltip-detail")).toBe("data/reports/q4-summary.md");
  });

  it("points a coach mark at its control on request, which goes when the control is clicked", () => {
    const root = mountPage();
    click(root.querySelector("#show-coach-mark"));
    const bubble = document.querySelector(".coach-mark");
    expect(bubble?.querySelector(".coach-mark-text")?.textContent).toBe("Click this button to send your message");
    expect(bubble?.querySelector(".coach-mark-dismiss")?.textContent).toBe("Got it");

    click(root.querySelector("#coach-mark-anchor"));
    expect(document.querySelector(".coach-mark")).toBeNull();
  });

  it("frames the plain page kit sample, taking the page's theme, and names sections by their contents label", () => {
    const root = mountPage();
    const frameElement = root.querySelector("#page-kit-frame");
    expect(frameElement?.getAttribute("src")).toBe("/page-kit-sample");
    expect(frameElement?.hasAttribute("data-theme-relay")).toBe(true);
    expect(root.querySelector('#theme-parts [data-part-section="buttons"]')?.textContent).toBe("Shown under Buttons");
    expect(root.querySelector('#theme-parts [data-part-section="page-patterns"]')?.textContent).toBe(
      "Shown under Page patterns",
    );
    expect(root.querySelector("#theme-tokens")?.textContent).toContain("workspace_color = true");
    expect(root.querySelector("#page-kit")?.textContent).toContain("ghost-inverse");
  });
});

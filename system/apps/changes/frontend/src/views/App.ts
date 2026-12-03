/**
 * The Changes page (the Changes spec, section 0): the app list on the left, grouped Apps / Skills / Studio and
 * alphabetical within a group, with a red badge counting what is new since the viewer last looked; the chosen app's
 * changes on the right, newest first by day, filtered by "Since" and "asked for by"; behind-the-scenes changes
 * folded under a footer; Edit (owner only) and Chat about this (a stub) on hover.
 */

import m from "mithril";

import { Button } from "@imbue/workspace-ui/src/components/Button";
import { Modal, MODAL_LABEL_CLASS } from "@imbue/workspace-ui/src/components/Modal";
import { inputClass } from "@imbue/workspace-ui/src/components/Input";
import { HttpError } from "@imbue/workspace-ui/src/models/http";

import {
  fetchCommit,
  fetchListing,
  markSeen,
  markSeenOnClose,
  saveEdit,
  type AppRow,
  type ChangeRow,
  type ChangesListing,
  type CommitDetail,
} from "../models/api";

export const GROUPS = ["Apps", "Skills", "Studio"] as const;
export type Since = "visit" | "today" | "week" | "month" | "all";
const DAY_SECONDS = 86400;
const FIRST_VISIT_DAYS = 7;

const SINCE_OPTIONS: [Since, string][] = [
  ["visit", "you last looked"],
  ["today", "today"],
  ["week", "the last 7 days"],
  ["month", "the last 30 days"],
  ["all", "the beginning"],
];
const SINCE_HEAD: Record<Since, string> = {
  visit: "since you last looked",
  today: "today",
  week: "in the last 7 days",
  month: "in the last 30 days",
  all: "in total",
};
const SINCE_EMPTY: Record<Since, string> = {
  visit: "since you last looked",
  today: "today",
  week: "in the last 7 days",
  month: "in the last 30 days",
  all: "yet",
};

interface EditState {
  row: ChangeRow;
  text: string;
  show: boolean;
  detail: CommitDetail | null;
  error: string;
  isSaving: boolean;
}

const startOfDay = (seconds: number): number => {
  const d = new Date(seconds * 1000);
  return new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime() / 1000;
};

export function initials(name: string): string {
  const words = name.split(/\s+/).filter((w) => w !== "");
  if (words.length >= 2) return (words[0][0] + words[1][0]).toUpperCase();
  return name.slice(0, 2).replace(/^./, (c) => c.toUpperCase());
}

export class ChangesModel {
  listing: ChangesListing | null = null;
  error = "";
  scope = "";
  since: Since = "week";
  who = "";
  showHidden = false;
  edit: EditState | null = null;
  toast = "";
  private toastTimer: number | undefined;

  constructor(private readonly redraw: () => void) {}

  async load(): Promise<void> {
    try {
      const listing = await fetchListing();
      // Newest first by time; the history's order breaks ties.
      listing.changes = listing.changes
        .map((row, index) => ({ row, index }))
        .sort((p, q) => q.row.at - p.row.at || p.index - q.index)
        .map(({ row }) => row);
      this.listing = listing;
      this.error = "";
      if (this.scope === "" || !this.listing.apps.some((a) => a.app_id === this.scope)) {
        // Opens on the most recently changed app.
        const newest = [...this.listing.apps].sort((p, q) => q.newest_at - p.newest_at)[0];
        this.scope = newest?.app_id ?? "";
      }
    } catch (e) {
      this.error = e instanceof Error ? e.message : String(e);
    }
    this.redraw();
  }

  get apps(): AppRow[] {
    return this.listing?.apps ?? [];
  }

  app(appId: string): AppRow | undefined {
    return this.apps.find((a) => a.app_id === appId);
  }

  rowsOf(appId: string): ChangeRow[] {
    return (this.listing?.changes ?? []).filter((c) => c.app_id === appId);
  }

  /** Whether a change is new for the viewer: shown, and newer than the app's seen marker. A marker whose change is
   * still listed compares by position (the change's id); one whose change is gone, by its stored time. With no
   * marker yet, only the last 7 days count. */
  isNew(row: ChangeRow): boolean {
    if (row.is_hidden || this.listing === null) return false;
    const marker = this.listing.seen[row.app_id];
    if (marker === undefined) return row.at >= this.listing.now - FIRST_VISIT_DAYS * DAY_SECONDS;
    const rows = this.rowsOf(row.app_id);
    const markerIndex = rows.findIndex((c) => c.commit === marker.commit);
    if (markerIndex >= 0) return rows.indexOf(row) < markerIndex;
    return row.at > marker.at;
  }

  newCount(appId: string): number {
    return this.rowsOf(appId).filter((c) => this.isNew(c)).length;
  }

  private sinceCutoff(): number {
    const now = this.listing?.now ?? Date.now() / 1000;
    const today = startOfDay(now);
    switch (this.since) {
      case "today":
        return today;
      case "week":
        return today - 6 * DAY_SECONDS;
      case "month":
        return today - 29 * DAY_SECONDS;
      default:
        return 0;
    }
  }

  /** The current app's changes that pass both filters, hidden ones included. */
  inScope(): ChangeRow[] {
    const cutoff = this.sinceCutoff();
    return this.rowsOf(this.scope).filter((c) => {
      if (this.who !== "" && c.asker.key !== this.who) return false;
      if (this.since === "visit") return c.is_hidden ? this.isAfterMarker(c) : this.isNew(c);
      return c.at >= cutoff;
    });
  }

  private isAfterMarker(row: ChangeRow): boolean {
    const marker = this.listing?.seen[row.app_id];
    if (marker === undefined) return row.at >= (this.listing?.now ?? 0) - FIRST_VISIT_DAYS * DAY_SECONDS;
    return row.at > marker.at;
  }

  askers(): { key: string; label: string }[] {
    const byKey = new Map<string, string>();
    for (const row of this.listing?.changes ?? []) byKey.set(row.asker.key, row.asker.label);
    return [...byKey].map(([key, label]) => ({ key, label }));
  }

  /** Leaving an app moves its marker to its newest change; the red dots stay while you're reading it. */
  switchTo(appId: string): void {
    if (appId === this.scope) return;
    const left = this.scope;
    this.scope = appId;
    this.showHidden = false;
    if (left !== "") this.leave(left);
  }

  private leave(appId: string): void {
    const newest = this.rowsOf(appId).find((c) => !c.is_hidden);
    if (newest === undefined || this.listing === null) return;
    this.listing.seen[appId] = { commit: newest.commit, at: newest.at };
    void markSeen(appId).catch(() => undefined);
  }

  leaveOnClose(): void {
    if (this.scope !== "") markSeenOnClose(this.scope);
  }

  showToast(message: string): void {
    this.toast = message;
    window.clearTimeout(this.toastTimer);
    this.toastTimer = window.setTimeout(() => {
      this.toast = "";
      this.redraw();
    }, 3500);
  }

  async openEdit(row: ChangeRow): Promise<void> {
    this.edit = { row, text: row.sentence, show: !row.is_hidden, detail: null, error: "", isSaving: false };
    this.redraw();
    try {
      const detail = await fetchCommit(row.commit);
      if (this.edit !== null && this.edit.row === row) this.edit.detail = detail;
    } catch (e) {
      if (this.edit !== null) this.edit.error = e instanceof Error ? e.message : String(e);
    }
    this.redraw();
  }

  async saveEdit(): Promise<void> {
    const edit = this.edit;
    if (edit === null) return;
    const text = edit.text.trim();
    if (edit.show && text === "") {
      edit.error = "Write a sentence first, so people know what changed.";
      return;
    }
    edit.isSaving = true;
    try {
      await saveEdit(edit.row.commit, edit.row.app_id, text, edit.show);
    } catch (e) {
      edit.isSaving = false;
      edit.error = e instanceof HttpError ? e.message : String(e);
      this.redraw();
      return;
    }
    const wasHidden = edit.row.is_hidden;
    this.edit = null;
    this.showToast(
      !edit.show && !wasHidden
        ? "Hidden. It no longer shows in Changes for anyone."
        : edit.show && wasHidden
          ? "Saved. It now shows in Changes for everyone."
          : "Saved. Everyone now sees your wording.",
    );
    await this.load();
  }
}

function dayLabel(seconds: number, now: number): string {
  const diff = Math.round((startOfDay(now) - startOfDay(seconds)) / DAY_SECONDS);
  if (diff === 0) return "Today";
  if (diff === 1) return "Yesterday";
  return new Date(seconds * 1000).toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" });
}

const timeLabel = (seconds: number): string =>
  new Date(seconds * 1000).toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });

function appIcon(app: AppRow, size: "sm" | "lg"): m.Vnode {
  const box = size === "sm" ? "h-6 w-6 rounded-md text-[11px]" : "h-9 w-9 rounded-lg text-[13px]";
  if (app.has_icon) {
    return m("img", {
      class: `${box} shrink-0 object-cover`,
      src: `api/icons/${encodeURIComponent(app.app_id)}`,
      alt: "",
    });
  }
  // No icon of its own: its initials on a colour picked from its id, so each app keeps the same colour.
  const hue = hueOf(app.app_id);
  return m(
    "span",
    {
      class: `${box} inline-grid shrink-0 place-items-center font-semibold`,
      style: { background: `hsl(${hue} 60% 90%)`, color: `hsl(${hue} 45% 30%)` },
    },
    initials(app.name),
  );
}

const ICON_HUES = [8, 28, 45, 95, 145, 175, 200, 225, 260, 290, 320, 345];

function hueOf(appId: string): number {
  let hash = 0;
  for (const ch of appId) hash = (hash * 31 + ch.charCodeAt(0)) >>> 0;
  return ICON_HUES[hash % ICON_HUES.length];
}

function sidebar(model: ChangesModel): m.Vnode {
  return m(
    "nav",
    {
      class: "flex w-[230px] shrink-0 flex-col gap-0.5 overflow-y-auto border-r border-default bg-surface px-2 py-3",
      "aria-label": "Apps, skills and Studio",
      "data-app-list": "",
    },
    GROUPS.map((group) => {
      // Alphabetical, never by recency, so each app stays where the hand expects it.
      const apps = model.apps
        .filter((a) => a.group === group)
        .sort((p, q) => p.name.localeCompare(q.name, undefined, { sensitivity: "base" }));
      if (apps.length === 0) return null;
      return [
        m("div", { class: "type-tag mt-3 mb-1 px-2 uppercase tracking-wide text-faint first:mt-0" }, group),
        apps.map((app) => {
          const count = model.newCount(app.app_id);
          const isCurrent = app.app_id === model.scope;
          return m(
            "button",
            {
              type: "button",
              class:
                "flex w-full cursor-pointer items-center gap-2 rounded-md border-0 px-2 py-1.5 text-left " +
                (isCurrent ? "bg-fill-active text-primary" : "bg-transparent text-secondary hover:bg-fill-hover"),
              "aria-pressed": String(isCurrent),
              "data-scope": app.app_id,
              onclick: () => model.switchTo(app.app_id),
            },
            [
              appIcon(app, "sm"),
              m(
                "span",
                { class: `type-body min-w-0 flex-1 truncate ${app.is_removed ? "italic" : ""}` },
                app.is_removed ? `${app.name} (removed)` : app.name,
              ),
              count > 0
                ? m(
                    "span",
                    {
                      class:
                        "min-w-[18px] rounded-full bg-danger px-1.5 text-center text-[11px] leading-[18px] font-semibold text-white",
                      title: `${count} new since you last looked`,
                      "data-badge": "",
                    },
                    String(count),
                  )
                : null,
            ],
          );
        }),
      ];
    }),
  );
}

function select(label: string, value: string, options: [string, string][], onchange: (v: string) => void, data: string) {
  return m("label", { class: "type-body flex items-center gap-1.5 whitespace-nowrap text-secondary" }, [
    label,
    // The browser's own arrow sits at an uneven inset; draw one with the same inset as the text instead.
    m("span", { class: "relative inline-block" }, [
      m(
        "select",
        {
          class: inputClass({ extra: "w-auto cursor-pointer appearance-none py-1 pr-8" }),
          value,
          [data]: "",
          onchange: (e: Event) => onchange((e.target as HTMLSelectElement).value),
        },
        options.map(([v, text]) => m("option", { value: v, selected: v === value }, text)),
      ),
      m.trust(
        '<svg class="pointer-events-none absolute top-1/2 right-3 -translate-y-1/2 text-secondary" width="10" height="6" viewBox="0 0 10 6" aria-hidden="true"><path d="M1 1l4 4 4-4" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></svg>',
      ),
    ]),
  ]);
}

function changeRow(model: ChangesModel, row: ChangeRow): m.Vnode {
  const isOwner = model.listing?.viewer.is_owner ?? false;
  const isNew = model.isNew(row);
  const linkClass = "cursor-pointer border-0 bg-transparent p-0 text-accent hover:underline type-helper";
  const actions: m.Children[] = [];
  if (isOwner) {
    actions.push(
      m("button", { type: "button", class: linkClass, "data-edit": row.change_id, onclick: () => void model.openEdit(row) }, row.is_hidden ? "Show and describe" : "Edit"),
    );
  }
  if (!row.is_hidden) {
    actions.push(
      m(
        "button",
        {
          type: "button",
          class: linkClass,
          "data-chat": row.change_id,
          onclick: () =>
            model.showToast(
              `This will open a new chat that picks up the conversation behind this ${model.app(row.app_id)?.name ?? ""} change.`,
            ),
        },
        "Chat about this",
      ),
    );
  }
  return m(
    "article",
    {
      class: `change-row rounded-lg border border-default bg-surface px-3.5 py-3 ${row.is_hidden ? "opacity-75" : ""}`,
      "data-change": row.change_id,
      "data-hidden": row.is_hidden ? "" : undefined,
    },
    [
      m("div", { class: `type-body ${row.is_hidden ? "text-secondary" : "text-primary"}` }, [
        isNew
          ? m("span", {
              class: "mr-1.5 inline-block h-2 w-2 rounded-full bg-danger align-[1px]",
              title: "New since you last looked",
              "data-new-dot": "",
            })
          : null,
        row.text,
      ]),
      m("div", { class: "type-helper mt-1 text-faint" }, [
        `${timeLabel(row.at)} · asked for by ${row.asker.label}`,
        row.is_hidden ? m("span", " · Hidden from the list") : null,
        row.is_edited ? m("span", ` · edited by ${isOwner ? "you" : "the owner"}`) : null,
        actions.length > 0
          ? m(
              "span",
              { class: "change-actions" },
              actions.flatMap((a) => [" · ", a]),
            )
          : null,
      ]),
    ],
  );
}

function feed(model: ChangesModel): m.Children {
  const app = model.app(model.scope);
  if (app === undefined) {
    return m("div", { class: "py-16 text-center text-secondary", "data-empty": "" }, [
      m("b", { class: "type-heading mb-1 block text-primary" }, "No changes yet"),
      "Changes your agents make to your apps and skills will show up here.",
    ]);
  }
  const scoped = model.inScope();
  const items = scoped.filter((c) => !c.is_hidden || model.showHidden);
  const hiddenCount = scoped.filter((c) => c.is_hidden).length;
  const shownCount = scoped.length - hiddenCount;
  const now = model.listing?.now ?? 0;
  const body: m.Children[] = [];
  if (items.length === 0) {
    body.push(
      m("div", { class: "py-16 text-center text-secondary", "data-empty": "" }, [
        m("b", { class: "type-heading mb-1 block text-primary" }, "Nothing new"),
        `Nothing has changed in ${app.name} ${SINCE_EMPTY[model.since]}.`,
      ]),
    );
  }
  let lastDay: number | null = null;
  for (const row of items) {
    const day = startOfDay(row.at);
    if (day !== lastDay) {
      body.push(
        m("div", { class: "type-tag mt-5 mb-2 uppercase tracking-wide text-faint" }, dayLabel(row.at, now)),
      );
      lastDay = day;
    }
    body.push(m("div", { class: "mb-2" }, changeRow(model, row)));
  }
  if (hiddenCount > 0) {
    const noun = `behind-the-scenes change${hiddenCount > 1 ? "s" : ""}`;
    body.push(
      m("div", { class: "type-helper mt-4 text-center text-faint", "data-hidden-footer": "" }, [
        model.showHidden ? `Showing ${hiddenCount} ${noun}` : `${hiddenCount} ${noun} not shown`,
        " · ",
        m(
          "button",
          {
            type: "button",
            class: "cursor-pointer border-0 bg-transparent p-0 text-accent hover:underline",
            "data-toggle-hidden": "",
            onclick: () => (model.showHidden = !model.showHidden),
          },
          model.showHidden ? "Hide them" : "Show them",
        ),
      ]),
    );
  }
  return [
    m("header", { class: "flex items-center gap-3 border-b border-default bg-canvas px-6 py-3.5", "data-app-head": "" }, [
      appIcon(app, "lg"),
      m("div", [
        m("h1", { class: "type-heading m-0 text-primary" }, app.is_removed ? `${app.name} (removed)` : app.name),
        m(
          "div",
          { class: "type-helper text-faint" },
          `${shownCount} change${shownCount === 1 ? "" : "s"} ${SINCE_HEAD[model.since]}`,
        ),
      ]),
    ]),
    m("main", { class: "mx-auto w-full max-w-[860px] px-6 pt-1 pb-10" }, [
      m("div", { class: "flex flex-wrap items-center gap-4 pt-4" }, [
        select("Since", model.since, SINCE_OPTIONS, (v) => (model.since = v as Since), "data-since"),
        select(
          "asked for by",
          model.who,
          [["", "anyone"], ...model.askers().map((a): [string, string] => [a.key, a.label])],
          (v) => (model.who = v),
          "data-who",
        ),
      ]),
      ...body,
    ]),
  ];
}

function editDialog(model: ChangesModel): m.Children {
  const edit = model.edit;
  if (edit === null) return null;
  const appName = model.app(edit.row.app_id)?.name ?? "";
  const close = (): void => {
    model.edit = null;
  };
  return m(
    Modal,
    {
      onDismiss: close,
      onEscape: close,
      width: 520,
      title: "Edit this change",
      card: { "data-edit-dialog": "" },
      actions: [
        m(Button, { variant: "secondary", onclick: close }, "Cancel"),
        m(Button, { variant: "primary", disabled: edit.isSaving, onclick: () => void model.saveEdit(), "data-edit-save": "" }, "Save"),
      ],
    },
    [
      m("div", { class: MODAL_LABEL_CLASS }, "Made from"),
      edit.detail === null
        ? m("div", { class: "type-helper mb-3 text-faint" }, "Loading...")
        : m("div", { class: "mb-3", "data-commit-message": "" }, [
            m(
              "pre",
              {
                class:
                  "type-helper m-0 max-h-[160px] overflow-auto rounded-md border border-subtle bg-fill-hover p-2 font-mono whitespace-pre-wrap text-secondary",
              },
              edit.detail.message,
            ),
            m("div", { class: "type-helper mt-1 font-mono text-faint" }, edit.detail.short_commit),
          ]),
      m("label", { class: MODAL_LABEL_CLASS, for: "edit-text" }, "What changed, in plain words"),
      m("textarea", {
        id: "edit-text",
        rows: 3,
        class: inputClass(),
        placeholder: `Describe what someone using ${appName} will notice`,
        value: edit.text,
        "data-edit-text": "",
        oncreate: (vnode: m.VnodeDOM) => (vnode.dom as HTMLTextAreaElement).focus(),
        oninput: (e: Event) => (edit.text = (e.target as HTMLTextAreaElement).value),
      }),
      m("label", { class: "type-body mt-3 flex items-center gap-2 text-primary" }, [
        m("input", {
          type: "checkbox",
          checked: edit.show,
          "data-edit-show": "",
          onchange: (e: Event) => (edit.show = (e.target as HTMLInputElement).checked),
        }),
        "Show this change in Changes",
      ]),
      m("div", { class: "type-helper mt-1 mb-4 text-faint" }, "Everyone who looks at Changes sees your wording."),
      edit.error === "" ? null : m("div", { class: "type-helper mb-3 text-danger", "data-edit-error": "" }, edit.error),
    ],
  );
}

export const App: m.Component<{ model: ChangesModel }> = {
  view({ attrs: { model } }) {
    if (model.listing === null) {
      return m(
        "div",
        { class: "p-8 text-secondary" },
        model.error === "" ? "Loading..." : `Changes could not be read: ${model.error}`,
      );
    }
    return m("div", { class: "flex h-screen bg-canvas" }, [
      sidebar(model),
      m("div", { class: "flex min-w-0 flex-1 flex-col overflow-y-auto" }, feed(model)),
      editDialog(model),
      model.toast === ""
        ? null
        : m(
            "div",
            {
              role: "status",
              class:
                "fixed inset-x-0 bottom-6 z-(--z-overlay) mx-auto w-fit max-w-[480px] rounded-[20px] bg-inverse px-4 py-2.5 text-on-accent shadow-overlay",
              "data-toast": "",
            },
            model.toast,
          ),
    ]);
  },
};

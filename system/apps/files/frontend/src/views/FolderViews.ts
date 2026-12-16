/**
 * The three ways a folder is laid out: icons in a grid, a list with sortable columns, and columns that open to the
 * right as folders are chosen, ending in a preview of the file chosen.
 */

import m from "mithril";

import { hoverTooltipAttrs } from "@imbue/workspace-ui/src/components/hoverTooltip";
import { alertDotIcon, icon } from "@imbue/workspace-ui/src/components/icons";
import { FailureState } from "@imbue/workspace-ui/src/components/FailureButtons";

import { shareBadgeOf, shareRootAt, syncNoticeOf } from "../models/connections";
import type { Entry } from "../models/server";
import { formatModified, formatSize } from "../models/format";
import { kindLabelOf } from "../models/fileKinds";
import type { FolderState } from "../models/FilesModel";
import type { SortKey } from "../models/preferences";
import { isWithin, parentOf } from "../models/paths";
import { DROP_FOLDER_ATTR, EntryMenuButton, FOLDER_SURFACE_ATTR, RenameField, entryAttrs } from "./entries";
import { FileIcon, type IconBadge } from "./FileIcon";
import type { FilesController } from "./FilesController";
import { emptyState } from "@imbue/workspace-ui/src/components/page";
import { PreviewPane } from "./PreviewPane";

interface ViewAttrs {
  app: FilesController;
  entries: readonly Entry[];
}

/** The badge of a shared folder's or file's own entry, so it reads as linked or synced wherever it is listed. */
function shareBadgeFor(app: FilesController, entry: Entry): IconBadge | undefined {
  const share = shareRootAt(app.model.connections, entry.path);
  return share === undefined ? undefined : shareBadgeOf(share);
}

function stateClass(app: FilesController, entry: Entry): string {
  const model = app.model;
  if (model.dropTarget === entry.path) return "bg-surface-selected outline-2 -outline-offset-2 outline-border-focused";
  if (model.isSelected(entry.path)) return "bg-surface-selected";
  return "hover:bg-neutral-hover active:bg-neutral-pressed";
}

/** What every entry wears, whichever view it is in: the row radius, and its colour changes timed alike. */
const ENTRY_CLASS = "cursor-default rounded-md transition-colors duration-base ease-out";

/** An entry's icon in a list row or a column: the largest step of the icon scale. */
const ROW_ICON_SIZE = 20;

function sizeText(entry: Entry): string {
  if (entry.isFolder) return entry.size === 1 ? "1 item" : `${entry.size} items`;
  return formatSize(entry.size);
}

// Icons

export const IconView: m.Component<ViewAttrs> = {
  view({ attrs: { app, entries } }) {
    return m(
      "div.files-icon-view",
      {
        role: "listbox",
        "aria-multiselectable": "true",
        class: "grid grid-cols-[repeat(auto-fill,minmax(108px,1fr))] content-start gap-1 p-3",
      },
      entries.map((entry) => {
        const isRenaming = app.model.rename?.path === entry.path;
        return m(
          "div.files-tile",
          {
            key: entry.path,
            class: `relative flex flex-col items-center gap-1.5 px-1.5 pt-2 pb-1.5 ${ENTRY_CLASS} ${stateClass(app, entry)}`,
            // An attribute and nothing more: one listener on the document serves every tile, however many.
            ...hoverTooltipAttrs(entry.name),
            ...entryAttrs(app, entry, entries, "icons"),
          },
          [
            m(
              "div",
              { class: "flex h-16 w-16 items-center justify-center" },
              m(FileIcon, { entry, size: 64, thumbnail: true, shareBadge: shareBadgeFor(app, entry) }),
            ),
            isRenaming
              ? m(RenameField, {
                  app,
                  multiline: true,
                  extraClass: "resize-none text-center type-body",
                })
              : m(
                  "div.files-name",
                  {
                    class: "line-clamp-2 w-full text-center type-body break-words text-content",
                  },
                  entry.name,
                ),
            app.isNarrow
              ? m("div", { class: "absolute top-0.5 right-0.5" }, m(EntryMenuButton, { app, entry }))
              : null,
          ],
        );
      }),
    );
  },
};

// List

const LIST_COLUMNS = "grid-cols-[minmax(180px,1fr)_minmax(150px,190px)_88px_minmax(110px,160px)]";

const HEADERS: readonly { key: SortKey; label: string; extra: string }[] = [
  // Past the row's icon and the gap after it, so the heading sits over the names.
  { key: "name", label: "Name", extra: "pl-7" },
  { key: "modified", label: "Date Modified", extra: "" },
  { key: "size", label: "Size", extra: "justify-end" },
  { key: "kind", label: "Kind", extra: "" },
];

function ListHeader(): m.Component<{ app: FilesController }> {
  return {
    view({ attrs: { app } }) {
      const sort = app.model.preferences.sort;
      return m(
        "div.files-list-header",
        {
          role: "row",
          class: `sticky top-0 z-content mx-2 grid ${LIST_COLUMNS} gap-3 border-b border-border-subtle bg-surface px-3`,
        },
        HEADERS.map((header) =>
          m(
            "button.files-sort",
            {
              type: "button",
              "data-sort": header.key,
              "aria-sort": sort.key === header.key ? (sort.descending ? "descending" : "ascending") : "none",
              class: `flex h-7 min-w-0 cursor-pointer items-center gap-1 type-caption transition-colors duration-base ease-out focus-ring-inside ${sort.key === header.key ? "text-content" : "text-content-subtle hover:text-content"} ${header.extra}`,
              onclick: () => app.model.sortBy(header.key),
            },
            [
              m("span", { class: "truncate" }, header.label),
              sort.key === header.key
                ? m.trust(icon("chevron-down", { size: 12, className: sort.descending ? "" : "rotate-180" }))
                : null,
            ],
          ),
        ),
      );
    },
  };
}

export const ListView: m.Component<ViewAttrs> = {
  view({ attrs: { app, entries } }) {
    const now = new Date();
    if (app.isNarrow) {
      return m(
        "div.files-list-view",
        { role: "listbox", class: "py-1" },
        entries.map((entry) => {
          const isRenaming = app.model.rename?.path === entry.path;
          return m(
            "div.files-row",
            {
              key: entry.path,
              class: `mx-2 flex h-14 items-center gap-3 px-2 ${ENTRY_CLASS} ${stateClass(app, entry)}`,
              ...entryAttrs(app, entry, entries, "list"),
            },
            [
              m(FileIcon, { entry, size: 32, shareBadge: shareBadgeFor(app, entry) }),
              m("div", { class: "min-w-0 flex-1" }, [
                isRenaming
                  ? m(RenameField, { app, extraClass: "type-body" })
                  : m("div.files-name", { class: "truncate type-body text-content" }, entry.name),
                m(
                  "div",
                  { class: "truncate type-caption text-content-subtlest" },
                  [formatModified(entry.mtime, now), sizeText(entry)].filter((part) => part !== "").join(" · "),
                ),
              ]),
              m(EntryMenuButton, { app, entry }),
            ],
          );
        }),
      );
    }
    return m("div.files-list-view", { role: "listbox", "aria-multiselectable": "true", class: "pb-2" }, [
      m(ListHeader, { app }),
      m(
        "div",
        { class: "pt-1" },
        entries.map((entry) => {
          const isRenaming = app.model.rename?.path === entry.path;
          return m(
            "div.files-row",
            {
              key: entry.path,
              class: `mx-2 grid ${LIST_COLUMNS} h-7 items-center gap-3 px-3 type-body ${ENTRY_CLASS} ${stateClass(app, entry)}`,
              ...entryAttrs(app, entry, entries, "list"),
            },
            [
              m("div", { class: "flex min-w-0 items-center gap-2" }, [
                m(FileIcon, { entry, size: ROW_ICON_SIZE, shareBadge: shareBadgeFor(app, entry) }),
                isRenaming
                  ? m(RenameField, { app, extraClass: "h-6" })
                  : m("span.files-name", { class: "truncate text-content" }, entry.name),
              ]),
              m("div", { class: "truncate text-content-subtle" }, formatModified(entry.mtime, now)),
              m(
                "div",
                { class: "truncate text-right text-content-subtle" },
                entry.isFolder ? "--" : formatSize(entry.size),
              ),
              m("div", { class: "truncate text-content-subtle" }, kindLabelOf(entry.name, entry.isFolder)),
            ],
          );
        }),
      ),
    ]);
  },
};

// Columns

function columnBody(
  app: FilesController,
  folder: string,
  state: FolderState | undefined,
  entries: readonly Entry[],
): m.Children {
  if (state === undefined || (state.status === "loading" && entries.length === 0)) {
    return m("div", { class: "flex justify-center py-6" }, m("div.spinner"));
  }
  if (state.status === "error" && state.error !== null && entries.length === 0) {
    return m(FailureState, {
      connection: app.failureHost,
      failure: state.error,
      action: { label: "Try again", onclick: () => void app.model.load(folder) },
      inline: true,
      extra: "files-column-failure px-3 py-4",
    });
  }
  if (entries.length === 0) {
    const notice = syncNoticeOf(app.model.connections, folder);
    if (notice !== null) {
      return m(
        "div.files-sync-notice",
        { role: "status", class: "flex flex-col gap-1 px-3 py-4 text-center type-caption" },
        [
          notice.tone === "warning"
            ? m.trust(alertDotIcon(16, "mx-auto text-content-warning"))
            : m("span.spinner.spinner--sm", { class: "mx-auto" }),
          m("div", { class: "type-label text-content" }, notice.title),
          m("div", { class: "text-content-subtle" }, notice.detail),
        ],
      );
    }
    return emptyState("px-3 py-4", "Empty");
  }
  const model = app.model;
  return entries.map((entry) => {
    const isRenaming = model.rename?.path === entry.path;
    // A folder the columns run through, rather than the one chosen last.
    const isOnPath = entry.isFolder && isWithin(model.folder, entry.path) && !model.isSelected(entry.path);
    const highlight =
      model.dropTarget === entry.path
        ? "bg-surface-selected outline-2 -outline-offset-2 outline-border-focused"
        : model.isSelected(entry.path)
          ? "bg-surface-selected"
          : isOnPath
            ? "bg-neutral-pressed"
            : "hover:bg-neutral-hover active:bg-neutral-pressed";
    return m(
      "div.files-row",
      {
        key: entry.path,
        class: `mx-1 flex h-7 shrink-0 items-center gap-2 px-2 type-body ${ENTRY_CLASS} ${highlight}`,
        ...entryAttrs(app, entry, entries, "column"),
      },
      [
        m(FileIcon, { entry, size: ROW_ICON_SIZE, shareBadge: shareBadgeFor(app, entry) }),
        isRenaming
          ? m(RenameField, { app, extraClass: "h-6" })
          : m("span.files-name", { class: "min-w-0 flex-1 truncate text-content" }, entry.name),
        entry.isFolder
          ? m.trust(icon("chevron-right", { size: 16, className: "shrink-0 text-content-subtlest" }))
          : null,
      ],
    );
  });
}

export function ColumnView(): m.Component<{ app: FilesController }> {
  let shownColumns = 0;
  const revealLast = (dom: Element, count: number): void => {
    if (count === shownColumns) return;
    shownColumns = count;
    dom.scrollTo({ left: dom.scrollWidth, behavior: "smooth" });
  };
  return {
    oncreate({ dom, attrs }) {
      revealLast(dom, attrs.app.model.columnFolders().length);
    },
    onupdate({ dom, attrs }) {
      const model = attrs.app.model;
      const selected = model.selectedEntries();
      revealLast(dom, model.columnFolders().length + (selected.length === 1 && !selected[0].isFolder ? 1 : 0));
    },
    view({ attrs: { app } }) {
      const model = app.model;
      const folders = model.columnFolders();
      const selected = model.selectedEntries();
      const previewed = selected.length === 1 && !selected[0].isFolder ? selected[0] : null;
      return m("div.files-column-view", { class: "flex h-full min-h-0 overflow-x-auto" }, [
        ...folders.map((folder) =>
          m(
            "div.files-column",
            {
              key: folder,
              role: "listbox",
              [FOLDER_SURFACE_ATTR]: folder,
              [DROP_FOLDER_ATTR]: folder,
              class: `flex w-[240px] shrink-0 flex-col gap-0.5 overflow-y-auto border-r border-border-subtle py-1 ${model.dropTarget === folder ? "bg-surface-selected" : ""}`,
              onclick: () => {
                if (model.folder !== folder || model.selection.length > 0) {
                  model.navigate(folder, { history: "replace" });
                }
              },
            },
            columnBody(app, folder, model.folderState(folder), model.visibleEntries(folder)),
          ),
        ),
        ...(previewed === null || parentOf(previewed.path) !== model.folder
          ? []
          : [
              m(
                "div.files-column",
                { key: `preview:${previewed.path}`, class: "w-[300px] shrink-0 overflow-y-auto" },
                m(PreviewPane, { app, entry: previewed }),
              ),
            ]),
      ]);
    },
  };
}

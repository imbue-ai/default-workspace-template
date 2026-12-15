/**
 * A Files window on a folder: the shortcuts and connected folders down the side (a resizable sidebar, floated over the
 * folder on a small screen), the toolbar (where you are, how the folder is laid out, and what can be added to it), and
 * the folder itself. Files dropped anywhere on it go
 * into the folder under the pointer; entries dragged onto a folder move into it.
 */

import m from "mithril";

import { failureButtonVariant } from "@imbue/workspace-ui/src/app_contract";
import { badgeClass } from "@imbue/workspace-ui/src/components/Badge";
import { Button } from "@imbue/workspace-ui/src/components/Button";
import { FailureRemedies, FailureState } from "@imbue/workspace-ui/src/components/FailureButtons";
import { hoverTooltipAttrs } from "@imbue/workspace-ui/src/components/hoverTooltip";
import { alertDotIcon, icon, type IconName } from "@imbue/workspace-ui/src/components/icons";
import { createMenu, type Menu, type MenuRow } from "@imbue/workspace-ui/src/components/menu";
import { bannerClass } from "@imbue/workspace-ui/src/components/notice";
import { SeeDetails } from "@imbue/workspace-ui/src/components/SeeDetails";
import { SegmentedControl } from "@imbue/workspace-ui/src/components/segmentedControl";
import { Toasts, askAgentFromToasts } from "@imbue/workspace-ui/src/components/toasts";

import { formatItemCount, formatSize } from "../models/format";
import { DEFAULT_PREFERENCES, MAX_SIDEBAR_WIDTH, MIN_SIDEBAR_WIDTH } from "../models/preferences";
import type { Shortcut } from "../models/FilesModel";
import {
  describeShare,
  deviceNameOf,
  labelOf,
  shareAt,
  shareBadgeOf,
  type ShareBadge,
  syncNoticeOf,
  syncStatusOf,
  type SyncNotice,
  targetOf,
  type Connections,
  type Share,
  type ShareTooltip,
} from "../models/connections";
import type { SortKey, ViewMode } from "../models/preferences";
import { folderPathOf, isWithin, segmentsOf } from "../models/paths";
import { groupAsk } from "../models/failures";
import { isFileDrag, sourcesFromDrop, type UploadItem } from "../models/uploads";
import { DROP_FOLDER_ATTR, ENTRY_DRAG_TYPE, FOLDER_SURFACE_ATTR } from "./entries";
import { menuRowsOf, type FilesController } from "./FilesController";
import { cornerBadge, fileIconSvg } from "./FileIcon";
import { ColumnView, IconView, ListView } from "./FolderViews";
import { iconButton } from "./iconButton";
import { handleKeydown } from "./keyboard";
import { emptyState, listRowClass, TOOLBAR_CLASS } from "@imbue/workspace-ui/src/components/page";
import { breadcrumb } from "@imbue/workspace-ui/src/components/breadcrumb";
import { meter } from "@imbue/workspace-ui/src/components/meter";
import { popoverCardClass } from "@imbue/workspace-ui/src/components/popover";
import { ResizeHandle } from "@imbue/workspace-ui/src/components/ResizeHandle";

const SHORTCUT_ICONS: Record<string, IconName> = {
  workspace: "house",
  uploads: "inbox",
};

const VIEW_MODES: readonly { mode: ViewMode; label: string; icon: IconName }[] = [
  { mode: "icons", label: "Icons", icon: "layout-grid" },
  { mode: "list", label: "List", icon: "list" },
  { mode: "columns", label: "Columns", icon: "columns" },
];

const SORT_LABELS: Record<SortKey, string> = {
  name: "Name",
  modified: "Date Modified",
  size: "Size",
  kind: "Kind",
};

// Sidebar

/** A row down the side: a place to go, read as body text, on the row height and radius every list here shares. */
const SIDEBAR_ROW_LAYOUT = "flex h-control-row w-full shrink-0 items-center gap-2 px-2 text-left type-body";

const CONNECTED_INFO =
  "Files and folders shared from your computers. A synced one has a copy here; the rest open live from your computer while it's awake.";
const NOTHING_CONNECTED = "Nothing yet. Share a file or folder from Imbue Studio on your computer.";

interface SidebarRow {
  key: string;
  label: string;
  path: string;
  icon: IconName;
  /** A small glyph in the icon's corner: how a shared item reaches the workspace. */
  iconBadge?: ShareBadge;
  tooltip?: ShareTooltip;
  /** Marks after the label, shown only when there is something to say: read-only, stuck. */
  badges?: m.Children;
  /** Greyed out, icon and all: its computer is not answering. */
  isFaint?: boolean;
  /** A shared file opens its page and takes no drops; every other row is a folder. */
  isFile?: boolean;
  onOpen?: () => void;
}

function sidebarRow(app: FilesController, row: SidebarRow, isCurrent: boolean): m.Vnode {
  const model = app.model;
  return m(
    "button.files-sidebar-row",
    {
      key: row.key,
      type: "button",
      "data-sidebar-row": row.key,
      [DROP_FOLDER_ATTR]: row.isFile === true ? undefined : row.path,
      "aria-current": isCurrent ? "true" : undefined,
      ...(row.tooltip === undefined
        ? {}
        : hoverTooltipAttrs(row.tooltip.text, "right", { maxWidth: 260, detail: row.tooltip.detail })),
      class:
        model.dropTarget === row.path
          ? listRowClass({
              current: true,
              extra: `${SIDEBAR_ROW_LAYOUT} outline-2 -outline-offset-2 outline-border-focused`,
            })
          : isCurrent
            ? listRowClass({ current: true, extra: SIDEBAR_ROW_LAYOUT })
            : listRowClass({
                extra: `${SIDEBAR_ROW_LAYOUT} ${
                  row.isFaint === true
                    ? "text-content-subtlest hover:text-content-subtle"
                    : "text-content-subtle hover:text-content"
                }`,
              }),
      onclick: () => {
        if (row.onOpen !== undefined) row.onOpen();
        else model.navigate(row.path, { startColumns: true });
        app.isSidebarOpen = false;
      },
    },
    [
      row.iconBadge === undefined
        ? sidebarGlyph(row.icon)
        : sharedItemIcon(row.label, row.icon === "folder", row.iconBadge, row.isFaint === true),
      m("span.files-sidebar-label", { class: "min-w-0 flex-1 truncate" }, row.label),
      row.badges ?? null,
    ],
  );
}

/** A sidebar row's interface icon, centred in the width a shared item's picture takes, so every row's label starts
 *  at the same place. */
function sidebarGlyph(name: IconName): m.Vnode {
  return m(
    "span",
    { class: "flex size-icon-lg shrink-0 items-center justify-center" },
    m.trust(icon(name, { size: 16 })),
  );
}

/** A shared item drawn as the folder views draw it, with their small disc over its corner saying how it reaches the
 *  workspace. */
function sharedItemIcon(name: string, isFolder: boolean, badge: ShareBadge, isFaint: boolean): m.Vnode {
  return m(
    "span.files-share-icon",
    {
      "data-share-badge": badge,
      class: `relative flex shrink-0 ${isFaint ? "opacity-dimmed" : ""}`,
    },
    [m.trust(fileIconSvg(name, isFolder, 20)), cornerBadge(badge, 20)],
  );
}

function mark(kind: string, label: string, body: m.Children, extra: string): m.Vnode {
  return m("span.files-share-mark", { "data-mark": kind, "aria-label": label, class: `shrink-0 ${extra}` }, body);
}

/** A filled disc with an exclamation: the share's sync stopped and needs a look. */
function failedMark(): m.Vnode {
  return mark("failed", "Sync stopped", m.trust(alertDotIcon(12)), "flex text-content-warning");
}

function readOnlyMark(): m.Vnode {
  return mark("read-only", "Read-only", "Read-only", badgeClass("neutral"));
}

function shareRow(app: FilesController, connections: Connections, share: Share): SidebarRow {
  const target = targetOf(share);
  const status = syncStatusOf(share);
  return {
    key: `share:${share.device}:${share.path}`,
    label: labelOf(share),
    path: target,
    icon: share.kind === "file" ? "page" : "folder",
    iconBadge: shareBadgeOf(share),
    tooltip: describeShare(share, deviceNameOf(connections, share.device)),
    isFaint: !share.is_reachable || status?.kind === "unknown",
    isFile: share.kind === "file",
    badges: [share.access === "read" ? readOnlyMark() : null, status?.kind === "failed" ? failedMark() : null],
    onOpen: share.kind === "file" ? () => app.openPage(target, "view") : undefined,
  };
}

function sectionHeading(label: string, extra: m.Children = null): m.Vnode {
  return m(
    "div.files-sidebar-heading",
    { class: "flex h-8 shrink-0 items-center gap-1 px-2 pt-3 pb-1 type-title text-content-subtlest" },
    [m("span", { class: "min-w-0 flex-1 truncate" }, label), extra],
  );
}

function Sidebar(): m.Component<{ app: FilesController; floating: boolean }> {
  return {
    view({ attrs: { app, floating } }) {
      const model = app.model;
      const connections = model.connections;
      const shortcutRows: SidebarRow[] = model.shortcuts.map((shortcut: Shortcut) => ({
        key: `shortcut:${shortcut.key}`,
        label: shortcut.label,
        path: shortcut.path,
        icon: SHORTCUT_ICONS[shortcut.key] ?? ("folder" as IconName),
      }));
      const shareRows: SidebarRow[] =
        connections === null ? [] : connections.shares.map((share) => shareRow(app, connections, share));
      // The row the folder is under, the deepest one when rows nest.
      const current = [...shortcutRows, ...shareRows]
        .filter((row) => isWithin(model.folder, row.path))
        .sort((a, b) => b.path.length - a.path.length)[0]?.key;
      let connectedBody: m.Children;
      if (shareRows.length > 0) {
        connectedBody = shareRows.map((row) => sidebarRow(app, row, row.key === current));
      } else {
        // With the manage entry below, an empty list needs no word on how to share.
        const failure = model.connectionsError;
        const empty = connections === null ? "Looking…" : app.opensLocalFiles ? null : NOTHING_CONNECTED;
        connectedBody =
          failure !== null
            ? m(FailureState, {
                connection: app.failureHost,
                failure,
                action: { label: "Try again", onclick: () => void model.loadConnections() },
                inline: true,
                extra: "files-connected-failure px-2 py-1",
              })
            : empty === null
              ? null
              : m("div.files-connected-empty", { class: "px-2 py-1 type-caption text-content-subtlest" }, empty);
      }
      return m(
        "nav.files-sidebar",
        {
          class: `flex shrink-0 flex-col ${
            floating
              ? "fixed inset-y-0 left-0 z-overlay max-w-[85vw] bg-surface-overlay shadow-overlay"
              : "relative border-r border-border bg-surface"
          }`,
          style: `width:${model.preferences.sidebarWidth}px`,
        },
        [
          m("div", { class: "flex min-h-0 flex-1 flex-col gap-0.5 overflow-y-auto px-2 pt-1 pb-3" }, [
            sectionHeading("Shortcuts"),
            shortcutRows.map((row) => sidebarRow(app, row, row.key === current)),
            m("div.files-connected", { class: "flex flex-col gap-0.5" }, [
              sectionHeading("Connected", [
                m(
                  "span.files-connected-info",
                  {
                    tabindex: 0,
                    "aria-label": CONNECTED_INFO,
                    class:
                      "flex shrink-0 cursor-help rounded-full text-content-subtlest hover:text-content-subtle focus-ring-gap",
                    ...hoverTooltipAttrs(CONNECTED_INFO, "right", { maxWidth: 220 }),
                  },
                  m.trust(icon("info", { size: 16 })),
                ),
              ]),
              connectedBody,
              app.opensLocalFiles
                ? m(
                    "button.files-manage-connected",
                    {
                      type: "button",
                      "data-action": "manage-connected",
                      class: listRowClass({
                        extra: `${SIDEBAR_ROW_LAYOUT} text-content-subtlest hover:text-content`,
                      }),
                      onclick: () => {
                        app.isSidebarOpen = false;
                        app.manageConnected();
                      },
                    },
                    [sidebarGlyph("plus"), m("span", { class: "truncate" }, "Manage connected files")],
                  )
                : null,
            ]),
          ]),
          m(ResizeHandle, {
            edge: "right",
            width: model.preferences.sidebarWidth,
            min: MIN_SIDEBAR_WIDTH,
            max: MAX_SIDEBAR_WIDTH,
            onResize: (width) => model.setSidebarWidth(width, false),
            onCommit: (width) => model.setSidebarWidth(width, true),
            onReset: () => model.setSidebarWidth(DEFAULT_PREFERENCES.sidebarWidth, true),
            label: "Resize sidebar",
            extra: "files-sidebar-resize",
          }),
        ],
      );
    },
  };
}

// Toolbar

interface Crumb {
  label: string;
  path: string;
}

/** The path as the bar shows it. Inside a share it starts at the computer's name and the share: above a live one
 *  nothing can be read from here, and above a copy are only the workspace's own folders for it. */
export function crumbsOf(folder: string, connections: Connections | null): Crumb[] {
  const share = shareAt(connections, folder);
  if (share !== undefined && connections !== null) {
    const root = targetOf(share);
    const below = segmentsOf(folder.slice(root.length));
    return [
      { label: deviceNameOf(connections, share.device), path: root },
      { label: labelOf(share), path: root },
      ...below.map((segment, index) => ({ label: segment, path: `${root}${below.slice(0, index + 1).join("/")}/` })),
    ];
  }
  const segments = segmentsOf(folder);
  return [{ label: "Computer", path: "/" }].concat(
    segments.map((segment, index) => ({ label: segment, path: folderPathOf(segments.slice(0, index + 1)) })),
  );
}

function Breadcrumb(): m.Component<{ app: FilesController }> {
  return {
    onupdate({ dom }) {
      dom.scrollLeft = dom.scrollWidth;
    },
    oncreate({ dom }) {
      dom.scrollLeft = dom.scrollWidth;
    },
    view({ attrs: { app } }) {
      const model = app.model;
      const crumbs = crumbsOf(model.folder, model.connections);
      // The list is as wide as its crumbs, so the strip scrolls instead of cutting them short.
      return breadcrumb(
        crumbs.map((crumb) => ({
          label: crumb.label,
          onclick: () => {
            if (crumb.path !== model.folder) model.navigate(crumb.path);
          },
          attrs: {
            "data-crumb": crumb.path,
            [DROP_FOLDER_ATTR]: crumb.path,
            class: model.dropTarget === crumb.path ? "bg-surface-selected text-content" : undefined,
          },
        })),
        {
          label: "Folder path",
          extra: "w-max",
          navExtra: "files-breadcrumb flex-1 overflow-x-auto [scrollbar-width:none]",
        },
      );
    },
  };
}

function Toolbar(): m.Component<{ app: FilesController }> {
  let addMenu: Menu | null = null;
  let optionsMenu: Menu | null = null;
  return {
    oninit() {
      addMenu = createMenu({ placement: "below", align: "end", minWidth: 200, extraClass: "files-add-menu" });
      optionsMenu = createMenu({ placement: "below", align: "end", minWidth: 220, extraClass: "files-options-menu" });
    },
    onremove() {
      addMenu?.dispose();
      optionsMenu?.dispose();
    },
    view({ attrs: { app } }) {
      const model = app.model;
      if (addMenu === null || optionsMenu === null) return null;
      const sort = model.preferences.sort;
      const optionRows: MenuRow[] = [
        {
          kind: "submenu",
          key: "sort",
          label: "Sort by",
          value: `${SORT_LABELS[sort.key]}${sort.descending ? ", descending" : ""}`,
          rows: () => [
            ...(Object.keys(SORT_LABELS) as SortKey[]).map((key) => ({
              kind: "action" as const,
              key: `sort-${key}`,
              label: SORT_LABELS[key],
              trailing: sort.key === key ? m.trust(icon("check", { size: 16 })) : null,
              keepsOpen: true,
              onSelect: () => model.setSort({ key, descending: sort.key === key ? sort.descending : false }),
            })),
            { kind: "divider" as const },
            {
              kind: "check" as const,
              key: "sort-descending",
              label: "Descending",
              isChecked: sort.descending,
              onToggle: () => model.setSort({ ...sort, descending: !sort.descending }),
            },
          ],
        },
        {
          kind: "check",
          key: "show-hidden",
          label: "Show system files",
          isChecked: model.preferences.showHidden,
          onToggle: () => model.toggleHidden(),
        },
      ];
      const modes = VIEW_MODES.filter((view) => app.hasRoomForColumns || view.mode !== "columns");
      const viewSwitch = m(SegmentedControl<ViewMode>, {
        label: "View",
        segments: modes.map((view) => ({
          value: view.mode,
          label: `View as ${view.label}`,
          icon: view.icon,
          attrs: { "data-view-mode": view.mode },
        })),
        value: app.viewMode,
        onSelect: (mode: ViewMode) => model.setViewMode(mode),
      });
      const add = m("div", { class: "flex shrink-0" }, [
        iconButton("Add", "plus", { "data-action": "add", ...addMenu.triggerAttrs() }, { tooltip: false }),
        addMenu.view(menuRowsOf(app.folderActions(model.folder).reverse())),
      ]);
      const options = m("div", { class: "flex shrink-0" }, [
        iconButton(
          "View options",
          "ellipsis",
          { "data-action": "options", ...optionsMenu.triggerAttrs() },
          { tooltip: false },
        ),
        optionsMenu.view(optionRows),
      ]);
      return m("header.files-toolbar", { class: TOOLBAR_CLASS }, [
        app.isNarrow
          ? iconButton("Show sidebar", "panel-left", {
              "data-action": "sidebar",
              onclick: () => (app.isSidebarOpen = true),
            })
          : null,
        m(Breadcrumb, { app }),
        viewSwitch,
        add,
        options,
      ]);
    },
  };
}

// The folder

function FolderBody(): m.Component<{ app: FilesController }> {
  return {
    view({ attrs: { app } }) {
      const model = app.model;
      const mode = app.viewMode;
      if (mode === "columns") return m(ColumnView, { app });
      const state = model.folderState(model.folder);
      const entries = model.visibleEntries(model.folder);
      const notice = syncNoticeOf(model.connections, model.folder);
      let empty: m.Children = null;
      if (state === undefined || (state.status === "loading" && entries.length === 0)) {
        empty = m("div", { class: "flex justify-center pt-16" }, m("div.spinner"));
      } else if (state.status === "error" && state.error !== null && entries.length === 0) {
        empty = m(FailureState, {
          connection: app.failureHost,
          failure: state.error,
          action: { label: "Try again", onclick: () => void model.load(model.folder) },
          extra: "files-listing-failed px-6 pt-20",
        });
      } else if (!state.exists) {
        empty = message("This folder doesn't exist", "It may have been moved or deleted.");
      } else if (notice !== null && entries.length === 0) {
        empty = m("div.files-sync-notice", { role: "status" }, message(notice.title, notice.detail));
      } else if (entries.length === 0) {
        empty = message(
          "This folder is empty",
          app.isNarrow ? "Tap + to put something here." : "Drop files here, or use + to upload or create something.",
        );
      }
      return m("div", { class: "min-h-full" }, [
        notice !== null && !notice.isOnlyWhenEmpty && entries.length > 0 ? syncBanner(notice) : null,
        empty ?? (mode === "icons" ? m(IconView, { app, entries }) : m(ListView, { app, entries })),
      ]);
    },
  };
}

/** A strip above a copy's entries saying its sync stopped. */
export function syncBanner(notice: SyncNotice): m.Vnode {
  return m(
    "div",
    {
      role: "status",
      class: `${bannerClass("files-sync-notice", "warning")} mx-3 mt-3`,
    },
    [
      m.trust(alertDotIcon(16, "shrink-0 text-content-warning")),
      m("div", { class: "min-w-0" }, [
        m("div", { class: "type-label" }, notice.title),
        m("div", { class: "type-caption" }, notice.detail),
      ]),
    ],
  );
}

function message(title: string, detail: string): m.Vnode {
  return emptyState("files-empty px-6 pt-20", title, detail);
}

// The uploads

function UploadPanel(): m.Component<{ app: FilesController }> {
  return {
    view({ attrs: { app } }) {
      const uploads = app.model.uploads;
      if (uploads.items.length === 0) return null;
      const { loaded, total } = uploads.progress;
      const busy = uploads.isBusy;
      const failed = uploads.items.filter((item) => item.status === "failed").length;
      const done = uploads.items.filter((item) => item.status === "done").length;
      // The item under way, counted from the first: the ones already settled, then this one.
      const settled = uploads.items.filter((item) => item.status !== "queued" && item.status !== "uploading").length;
      const summary = busy
        ? `Uploading ${Math.min(settled + 1, uploads.items.length)} of ${uploads.items.length}`
        : failed > 0
          ? `${failed} upload${failed === 1 ? "" : "s"} failed`
          : `Uploaded ${formatItemCount(done)}`;
      const failures = uploads.items.flatMap((item) => (item.failure === null ? [] : [item.failure.failure]));
      const help = busy ? null : groupAsk(summary, failures, app.failureHost);
      return m(
        "section.files-uploads",
        {
          class: popoverCardClass(
            "fixed right-4 bottom-10 z-floating flex w-[320px] max-w-[calc(100vw-var(--spacing)*8)] flex-col overflow-hidden",
          ),
        },
        [
          m("div", { class: "flex items-center gap-2 px-3 pt-2.5 pb-2" }, [
            m("div", { class: "min-w-0 flex-1" }, [
              m("div.files-uploads-summary", { class: "type-label text-content" }, summary),
              m(
                "div",
                { class: "type-caption text-content-subtlest" },
                `${formatSize(loaded)} of ${formatSize(total)}`,
              ),
            ]),
            busy
              ? m(Button, { sm: true, variant: "ghost", onclick: () => uploads.cancelAll() }, "Cancel")
              : m(
                  Button,
                  {
                    sm: true,
                    variant: "ghost",
                    "data-action": "dismiss-uploads",
                    onclick: () => uploads.clearFinished(),
                  },
                  "Done",
                ),
          ]),
          meter({
            value: total === 0 ? 1 : loaded / total,
            tone: failed > 0 && !busy ? "danger" : "primary",
            label: "Upload progress",
            extra: "mx-3 mb-2 shrink-0",
          }),
          m(
            "ul",
            { class: "m-0 max-h-45 list-none overflow-y-auto border-t border-border-subtle p-0 py-1" },
            uploads.items.map((item) => uploadRow(item)),
          ),
          help === null
            ? null
            : m(
                "div.files-uploads-help",
                { class: "flex justify-end border-t border-border-subtle px-3 py-2 empty:hidden" },
                // The panel's only failure button, so its first: primary.
                m(FailureRemedies, {
                  connection: help.host,
                  failure: help.failure,
                  request: help.request,
                  askLabel: help.askLabel,
                  variant: failureButtonVariant(true, false),
                  sm: true,
                }),
              ),
        ],
      );
    },
  };
}

/** One file of the panel: its name and how it is going, and for one that failed the sentence and what the server said
 *  behind "See details", which a keyboard reaches as well as a pointer. */
function uploadRow(item: UploadItem): m.Vnode {
  const failure = item.failure;
  const status =
    item.status === "uploading"
      ? `${Math.round((item.loaded / Math.max(item.file.size, 1)) * 100)}%`
      : item.status === "done"
        ? m.trust(icon("check", { size: 16, className: "text-content-success" }))
        : failure !== null
          ? failure.line
          : item.status === "canceled"
            ? "Canceled"
            : "Waiting";
  return m("li.files-upload", { key: item.id, "data-status": item.status, class: "px-3 py-1 type-caption" }, [
    m("div", { class: "flex items-center gap-2" }, [
      m(
        "span",
        { class: "min-w-0 flex-1 truncate text-content", ...hoverTooltipAttrs(item.name, "above") },
        item.name,
      ),
      m(
        "span",
        {
          class: `shrink-0 ${item.status === "failed" ? "text-content-danger" : "text-content-subtlest"}`,
          ...hoverTooltipAttrs(failure?.failure.message ?? null, "above", { tone: "danger" }),
        },
        status,
      ),
    ]),
    failure === null
      ? null
      : m(SeeDetails, {
          details: [failure.failure.message, failure.failure.details].filter((part) => part !== null).join("\n\n"),
        }),
  ]);
}

// Dragging in

/** The folder a drag over `target` would drop into: a folder under the pointer, else the folder on show. */
function dropFolderAt(app: FilesController, target: EventTarget | null): string {
  const element = target instanceof Element ? target.closest(`[${DROP_FOLDER_ATTR}]`) : null;
  return element?.getAttribute(DROP_FOLDER_ATTR) ?? app.model.folder;
}

function installDropHandling(app: FilesController, root: HTMLElement): () => void {
  const model = app.model;
  const isEntryDrag = (event: DragEvent): boolean =>
    event.dataTransfer !== null && Array.from(event.dataTransfer.types).includes(ENTRY_DRAG_TYPE);
  const setTarget = (folder: string | null): void => {
    if (model.dropTarget === folder) return;
    model.dropTarget = folder;
    m.redraw();
  };
  const onDragOver = (event: DragEvent): void => {
    const fromOutside = isFileDrag(event.dataTransfer);
    if (!fromOutside && !isEntryDrag(event)) return;
    event.preventDefault();
    const folder = dropFolderAt(app, event.target);
    if (event.dataTransfer !== null) event.dataTransfer.dropEffect = fromOutside ? "copy" : "move";
    setTarget(folder);
  };
  const onDragLeave = (event: DragEvent): void => {
    if (event.relatedTarget === null || !root.contains(event.relatedTarget as Node)) {
      setTarget(null);
    }
  };
  const onDrop = (event: DragEvent): void => {
    const transfer = event.dataTransfer;
    if (transfer === null) return;
    const folder = dropFolderAt(app, event.target);
    setTarget(null);
    if (isFileDrag(transfer)) {
      event.preventDefault();
      void sourcesFromDrop(transfer).then((sources) => model.uploadInto(folder, sources));
      return;
    }
    if (isEntryDrag(event)) {
      event.preventDefault();
      const paths = JSON.parse(transfer.getData(ENTRY_DRAG_TYPE)) as string[];
      void model.moveInto(paths, folder);
    }
  };
  const onDragEnd = (): void => setTarget(null);
  root.addEventListener("dragover", onDragOver);
  root.addEventListener("dragleave", onDragLeave);
  root.addEventListener("drop", onDrop);
  root.addEventListener("dragend", onDragEnd);
  return () => {
    root.removeEventListener("dragover", onDragOver);
    root.removeEventListener("dragleave", onDragLeave);
    root.removeEventListener("drop", onDrop);
    root.removeEventListener("dragend", onDragEnd);
  };
}

// The window

export function FilesApp(): m.Component<{ app: FilesController }> {
  let uninstall: (() => void) | null = null;
  let onKeydown: ((event: KeyboardEvent) => void) | null = null;
  return {
    oncreate({ dom, attrs: { app } }) {
      uninstall = installDropHandling(app, dom as HTMLElement);
      onKeydown = (event) => handleKeydown(app, event);
      document.addEventListener("keydown", onKeydown);
    },
    onupdate({ dom, attrs: { app } }) {
      if (!app.revealSelection) return;
      app.revealSelection = false;
      const last = app.model.selection[app.model.selection.length - 1];
      if (last === undefined) return;
      const element = dom.querySelector(`[data-entry-path="${CSS.escape(last)}"]`);
      element?.scrollIntoView({ block: "nearest", inline: "nearest" });
    },
    onremove() {
      uninstall?.();
      if (onKeydown !== null) document.removeEventListener("keydown", onKeydown);
    },
    view({ attrs: { app } }) {
      const model = app.model;
      const fileDropOnFolder = model.dropTarget !== null && model.dropTarget === model.folder;
      return m("div.files-app", { class: "flex h-svh min-h-0 bg-surface text-content" }, [
        app.isNarrow ? null : m(Sidebar, { app, floating: false }),
        m("div", { class: "flex min-w-0 flex-1 flex-col" }, [
          m(Toolbar, { app }),
          m(
            "main.files-folder",
            {
              [FOLDER_SURFACE_ATTR]: model.folder,
              class: `relative min-h-0 flex-1 ${app.viewMode === "columns" ? "overflow-hidden" : "overflow-y-auto"} ${
                fileDropOnFolder
                  ? "bg-surface-selected outline-2 -outline-offset-4 outline-border-focused outline-dashed"
                  : ""
              }`,
              onclick: () => {
                if (model.selection.length > 0) model.clearSelection();
              },
            },
            m(FolderBody, { app }),
          ),
        ]),
        // A small screen keeps the sidebar out of the way and floats it over the folder when asked for.
        app.isNarrow && app.isSidebarOpen
          ? [
              m("div.files-sidebar-scrim", {
                class: "fixed inset-0 z-overlay bg-scrim",
                onclick: () => (app.isSidebarOpen = false),
              }),
              m(Sidebar, { app, floating: true }),
            ]
          : null,
        m(UploadPanel, { app }),
        m(Toasts, {
          toasts: app.model.toasts.current(),
          placementClass: "fixed bottom-10",
          onDismiss: (id: number) => app.model.toasts.dismiss(id),
          closesPlainToasts: true,
          onReportBug: app.reportBugAction(),
          onAskAgent: askAgentFromToasts(app.failureHost),
          onHold: (id: number) => app.model.toasts.hold(id),
        }),
        app.dialogs.view(),
      ]);
    },
  };
}

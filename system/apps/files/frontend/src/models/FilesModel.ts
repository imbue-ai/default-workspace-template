/**
 * Everything a Files window knows: the folder on show and the listings it has fetched, what is selected, how
 * entries are laid out and ordered, the rename being typed, and the history of folders visited. Views read it and
 * call its verbs; it talks to the server through `server` and to its surroundings (the address bar, the shell, the
 * dialogs) through a `FilesHost`.
 */

import { ToastQueue } from "@imbue/workspace-ui/src/models/toasts";

import * as server from "./server";
import type { Entry, Listing } from "./server";
import { kindLabelOf } from "./fileKinds";
import {
  ROOT,
  ancestorsOf,
  childPath,
  invalidNameReason,
  isFolderPath,
  isHiddenName,
  isWithin,
  nameOf,
  parentOf,
  uniqueName,
} from "./paths";
import {
  clampSidebarWidth,
  loadPreferences,
  savePreferences,
  type Preferences,
  type SortOrder,
  type ViewMode,
} from "./preferences";
import { UploadQueue, type UploadSource } from "./uploads";
import { fetchConnections, isLiveShared, targetOf, type Connections } from "./connections";
import { plainFailure, toastFailures, toldFailure, type FailureHost, type FilesFailure } from "./failures";

export const WORKSPACE = "/home/user/workspace/";

export interface Shortcut {
  key: string;
  label: string;
  path: string;
}

/** The sidebar's shortcuts, shown when they exist. */
export const SHORTCUTS: readonly Shortcut[] = [
  { key: "workspace", label: "Workspace", path: WORKSPACE },
  { key: "uploads", label: "Uploads", path: `${WORKSPACE}data/uploads/` },
];

export interface FolderState {
  status: "loading" | "ready" | "error";
  /** False for a folder that is not there. */
  exists: boolean;
  entries: Entry[];
  /** Why the last listing failed; null when it did not. */
  error: FilesFailure | null;
}

export interface RenameState {
  path: string;
  draft: string;
  error: string | null;
  isSaving: boolean;
}

/** What to do about uploads whose names are already taken in the folder they go to. */
export type ConflictChoice = "replace" | "keep-both" | "cancel";

export type HistoryMode = "push" | "replace";

export interface FilesHost extends FailureHost {
  redraw(): void;
  /** Draw before returning, for a change the next keystroke must already find on the page. */
  redrawNow(): void;
  storage: Storage;
  /** The folder on show changed: put it in the address bar (as history entry `index`) and tell the shell. */
  showLocation(folder: string, mode: HistoryMode, index: number): void;
  /** Open a file on its own page. */
  openFile(path: string): void;
  confirmDelete(entries: readonly Entry[]): Promise<boolean>;
  confirmReplace(names: readonly string[]): Promise<ConflictChoice>;
  /** Ask what to call a new folder or file, `suggested` filled in, held to `check`; null when the user backs out. */
  askNewName(suggested: string, isFolder: boolean, check: NameCheck): Promise<string | null>;
}

/** Why a name typed into a name field cannot be used, asked once it is submitted: its sentence under the field, or
 *  null when it can be. */
export type NameCheck = (name: string) => Promise<string | null>;

/** How a click changes the selection: to just this, this added or taken away, or the run from the last click. */
export type SelectHow = "only" | "toggle" | "extend";

const TOAST_MS = 6000;
const REFRESH_DELAY_MS = 300;
const LIVE_MOVE_REFUSAL = "Moving isn't supported on files shared from your computer.";

const collator = new Intl.Collator(undefined, { numeric: true, sensitivity: "base" });

/** Folders first, then by the chosen key, ties by name. */
export function compareEntries(a: Entry, b: Entry, sort: SortOrder): number {
  if (a.isFolder !== b.isFolder) return a.isFolder ? -1 : 1;
  let order = 0;
  switch (sort.key) {
    case "modified":
      order = a.mtime - b.mtime;
      break;
    case "size":
      order = a.size - b.size;
      break;
    case "kind":
      order = collator.compare(kindLabelOf(a.name, a.isFolder), kindLabelOf(b.name, b.isFolder));
      break;
    case "name":
      order = 0;
      break;
  }
  if (order === 0) order = collator.compare(a.name, b.name);
  return sort.descending ? -order : order;
}

/** What a name field says of a name already in use where it would go. */
export function takenSentence(name: string): string {
  return `"${name}" is already taken.`;
}

/** Whether something is already at `target`, as a name field checks before its change is sent: its sentence, or null
 *  when the name is free or the server could not be asked, in which case the change goes ahead and tells its own
 *  failure. */
export async function nameTakenAt(target: string, name: string): Promise<string | null> {
  try {
    return (await server.exists(target)) ? takenSentence(name) : null;
  } catch {
    return null;
  }
}

/** Rename `path` to `target` (named `name`), as a folder's name field and a file's page both do once the name is
 *  checked; what went wrong, or null once it is done. */
export async function renameOnServer(path: string, target: string, name: string): Promise<FilesFailure | null> {
  try {
    await server.movePath(path, target);
    return null;
  } catch (error) {
    const whatFailed = `Couldn't rename "${nameOf(path)}" to "${name}"`;
    const tried = `rename ${path} to ${target}`;
    return toldFailure(error, { whatFailed, operation: "in-place", tried, item: nameOf(path), retry: "redo" });
  }
}

/** Why a download of `path` did not start, as the page tells it; null when the server now answers with it. */
export async function downloadFailure(path: string, isFolder: boolean): Promise<FilesFailure | null> {
  const refusal = await server.downloadRefusal(path, isFolder);
  if (refusal === null) return null;
  const name = nameOf(path);
  return toldFailure(refusal, {
    whatFailed: `Couldn't download "${name}"`,
    operation: "open",
    tried: `download ${path}`,
    item: name,
    retry: "redo",
  });
}

export class FilesModel {
  folder: string;
  readonly folders = new Map<string, FolderState>();
  selection: string[] = [];
  /** Where a shift-click's run starts. */
  anchor: string | null = null;
  preferences: Preferences;
  rename: RenameState | null = null;
  /** The notes a failed operation leaves at the foot of the window. */
  readonly toasts = new ToastQueue(() => this.host.redraw(), TOAST_MS);
  /** The folder a drag is over. */
  dropTarget: string | null = null;
  /** Where the column view starts. It holds while the folder stays under it, so drilling into a folder that is
   *  also a shortcut keeps the columns already open to its left. */
  private columnRoot: string | null = null;
  /** The shortcuts found on this machine. */
  shortcuts: Shortcut[] = [];
  /** What the user has shared from their computers; null until it has been read. */
  connections: Connections | null = null;
  connectionsError: FilesFailure | null = null;
  private connectionsLoad: Promise<void> | null = null;
  historyIndex = 0;
  historyLength = 1;
  readonly uploads: UploadQueue;

  private readonly loads = new Map<string, AbortController>();
  private readonly refreshTimers = new Map<string, number>();
  /** Each fetched folder's stamp as it was just before it was read. */
  private readonly listedStamps = new Map<string, string | null>();

  constructor(
    private readonly host: FilesHost,
    folder: string,
    initial?: Listing,
  ) {
    this.folder = folder;
    this.preferences = loadPreferences(host.storage);
    this.uploads = new UploadQueue({
      redraw: () => host.redraw(),
      onUploaded: (target) => this.scheduleRefresh(target),
    });
    if (initial !== undefined) {
      this.folders.set(folder, { status: "ready", exists: initial.exists, entries: initial.entries, error: null });
      this.listedStamps.set(folder, initial.stamp ?? null);
    }
  }

  /** Fetch what the window needs to draw: the folder (unless it came with the page), its columns, the sidebar. */
  start(): void {
    if (!this.folders.has(this.folder)) void this.load(this.folder);
    this.loadColumns();
    void this.findShortcuts();
    void this.loadConnections();
  }

  // Reading

  get viewMode(): ViewMode {
    return this.preferences.viewMode;
  }

  folderState(folder: string): FolderState | undefined {
    return this.folders.get(folder);
  }

  /** A folder's entries as shown: system files filtered unless asked for, in the chosen order. */
  visibleEntries(folder: string): Entry[] {
    const entries = this.folders.get(folder)?.entries ?? [];
    const shown = this.preferences.showHidden ? [...entries] : entries.filter((entry) => !isHiddenName(entry.name));
    return shown.sort((a, b) => compareEntries(a, b, this.preferences.sort));
  }

  /** The folders the column view lays side by side: from where the columns start down to the folder. */
  columnFolders(): string[] {
    const root =
      this.columnRoot !== null && isWithin(this.folder, this.columnRoot) ? this.columnRoot : this.rootFor(this.folder);
    return ancestorsOf(this.folder).filter((folder) => isWithin(folder, root));
  }

  /** Where columns showing `folder` start afresh: the shortcut or connected folder it is under, else the root. */
  private rootFor(folder: string): string {
    return (
      [...SHORTCUTS.map((shortcut) => shortcut.path), ...this.connectedFolderPaths()]
        .filter((candidate) => isWithin(folder, candidate))
        .sort((a, b) => b.length - a.length)[0] ?? ROOT
    );
  }

  /** Where each shared folder is opened: its synced copy, or its live view. */
  connectedFolderPaths(): string[] {
    return (this.connections?.shares ?? []).filter((share) => share.kind !== "file").map(targetOf);
  }

  /** Keep the columns' start while `folder` is under it; start afresh when it is not, or when asked to. */
  private settleColumnRoot(folder: string, startAfresh: boolean): void {
    if (startAfresh || this.columnRoot === null || !isWithin(folder, this.columnRoot)) {
      this.columnRoot = this.rootFor(folder);
    }
  }

  entryFor(path: string): Entry | undefined {
    const parent = parentOf(path);
    if (parent === null) return undefined;
    return this.folders.get(parent)?.entries.find((entry) => entry.path === path);
  }

  selectedEntries(): Entry[] {
    return this.selection.map((path) => this.entryFor(path)).filter((entry): entry is Entry => entry !== undefined);
  }

  isSelected(path: string): boolean {
    return this.selection.includes(path);
  }

  get canGoBack(): boolean {
    return this.historyIndex > 0;
  }

  get canGoForward(): boolean {
    return this.historyIndex < this.historyLength - 1;
  }

  // Moving around

  /** Show `folder`. `startColumns` begins the column view afresh there, as a jump from the sidebar does. */
  navigate(folder: string, options: { select?: string[]; history?: HistoryMode; startColumns?: boolean } = {}): void {
    const target = isFolderPath(folder) ? folder : `${folder}/`;
    const mode = options.history ?? "push";
    this.settleColumnRoot(this.folder, false);
    this.settleColumnRoot(target, options.startColumns === true);
    this.folder = target;
    this.selection = options.select ?? [];
    this.anchor = this.selection[0] ?? null;
    this.rename = null;
    if (mode === "push") {
      this.historyIndex += 1;
      this.historyLength = this.historyIndex + 1;
    }
    this.host.showLocation(target, mode, this.historyIndex);
    void this.load(target);
    this.loadColumns();
    this.host.redraw();
  }

  /** The browser moved through its history (back, forward) to `folder`. */
  restore(folder: string, index: number): void {
    const target = isFolderPath(folder) ? folder : `${folder}/`;
    this.settleColumnRoot(target, false);
    this.folder = target;
    this.historyIndex = index;
    this.selection = [];
    this.anchor = null;
    this.rename = null;
    void this.load(target);
    this.loadColumns();
    this.host.redraw();
  }

  goUp(): void {
    const parent = parentOf(this.folder);
    if (parent !== null) this.navigate(parent, { select: [this.folder] });
  }

  /** Open an entry: a folder in this window, a file on its own page. */
  open(entry: Entry): void {
    if (entry.isFolder) this.navigate(entry.path);
    else this.host.openFile(entry.path);
  }

  // Selecting

  select(path: string, how: SelectHow, order: readonly Entry[]): void {
    if (this.rename !== null && this.rename.path !== path) this.rename = null;
    if (how === "toggle") {
      this.selection = this.isSelected(path)
        ? this.selection.filter((selected) => selected !== path)
        : [...this.selection, path];
      this.anchor = path;
    } else if (how === "extend" && this.anchor !== null) {
      const paths = order.map((entry) => entry.path);
      const from = paths.indexOf(this.anchor);
      const to = paths.indexOf(path);
      if (from === -1 || to === -1) {
        this.selection = [path];
        this.anchor = path;
      } else {
        this.selection = paths.slice(Math.min(from, to), Math.max(from, to) + 1);
      }
    } else {
      this.selection = [path];
      this.anchor = path;
    }
    this.host.redraw();
  }

  /** A click in the column view: a folder opens as the next column; a file is selected and previewed. */
  selectInColumn(entry: Entry, how: SelectHow): void {
    const parent = parentOf(entry.path) ?? ROOT;
    if (how === "only" && entry.isFolder) {
      this.navigate(entry.path, { select: [entry.path], history: "replace" });
      return;
    }
    if (parent !== this.folder) {
      const order = this.visibleEntries(parent);
      const keep = this.selection.filter((path) => parentOf(path) === parent);
      this.navigate(parent, { select: keep, history: "replace" });
      this.select(entry.path, keep.length === 0 ? "only" : how, order);
      return;
    }
    this.select(entry.path, how, this.visibleEntries(parent));
  }

  selectAll(): void {
    this.selection = this.visibleEntries(this.folder).map((entry) => entry.path);
    this.host.redraw();
  }

  clearSelection(): void {
    this.selection = [];
    this.anchor = null;
    this.host.redraw();
  }

  // How things are shown

  setViewMode(viewMode: ViewMode): void {
    this.updatePreferences({ viewMode });
    if (viewMode === "columns") this.loadColumns();
  }

  setSort(sort: SortOrder): void {
    this.updatePreferences({ sort });
  }

  /** Sort by `key`, or flip the order when it already is. */
  sortBy(key: SortOrder["key"]): void {
    const current = this.preferences.sort;
    this.setSort(current.key === key ? { key, descending: !current.descending } : { key, descending: false });
  }

  /** Resize the sidebar; `persist` false while a drag is under way, true when it lands. */
  setSidebarWidth(width: number, persist: boolean): void {
    const sidebarWidth = clampSidebarWidth(width);
    if (persist) {
      this.updatePreferences({ sidebarWidth });
      return;
    }
    this.preferences = { ...this.preferences, sidebarWidth };
    this.host.redraw();
  }

  toggleHidden(): void {
    const showHidden = !this.preferences.showHidden;
    if (!showHidden) this.selection = this.selection.filter((path) => !isHiddenName(nameOf(path)));
    this.updatePreferences({ showHidden });
  }

  private updatePreferences(change: Partial<Preferences>): void {
    this.preferences = { ...this.preferences, ...change };
    savePreferences(this.host.storage, this.preferences);
    this.host.redraw();
  }

  // Changing things

  startRename(path: string): void {
    if (this.entryFor(path) === undefined || isLiveShared(path)) return;
    this.selection = [path];
    this.anchor = path;
    this.rename = { path, draft: nameOf(path), error: null, isSaving: false };
    // The name field must be there to catch the first letter typed after F2.
    this.host.redrawNow();
  }

  setRenameDraft(draft: string): void {
    if (this.rename === null) return;
    this.rename = { ...this.rename, draft, error: null };
  }

  cancelRename(): void {
    this.rename = null;
    this.host.redraw();
  }

  async commitRename(): Promise<void> {
    const rename = this.rename;
    if (rename === null || rename.isSaving) return;
    const name = rename.draft.trim();
    const entry = this.entryFor(rename.path);
    const parent = parentOf(rename.path);
    if (name === nameOf(rename.path) || entry === undefined || parent === null) {
      this.cancelRename();
      return;
    }
    const target = childPath(parent, name, entry.isFolder);
    const problem = invalidNameReason(name) ?? (this.isNameTaken(parent, name) ? takenSentence(name) : null);
    if (problem !== null) {
      this.rename = { ...rename, error: problem };
      this.host.redraw();
      return;
    }
    this.rename = { ...rename, isSaving: true };
    this.host.redraw();
    // A name taken since the folder was listed is still the field's to say, and the listing was out of date.
    const taken = await nameTakenAt(target, name);
    if (taken !== null) {
      this.rename = { ...rename, isSaving: false, error: taken };
      this.host.redraw();
      await this.load(parent);
      return;
    }
    const failure = await renameOnServer(rename.path, target, name);
    if (failure !== null) {
      // A refused rename is a failed action: the field closes and a toast says why, with its remedies.
      this.rename = null;
      toastFailures(this.toasts, [failure], this.host, () => this.host.redraw());
      this.host.redraw();
      await this.load(parent);
      return;
    }
    this.rename = null;
    this.selection = [target];
    this.anchor = target;
    if (isWithin(this.folder, rename.path)) {
      // The folder on show, or one above it in the columns, was renamed: follow it.
      this.navigate(`${target}${this.folder.slice(rename.path.length)}`, { select: [target], history: "replace" });
    }
    await this.load(parent);
  }

  async deleteEntries(paths: readonly string[]): Promise<void> {
    const entries = paths.map((path) => this.entryFor(path)).filter((entry): entry is Entry => entry !== undefined);
    if (entries.length === 0 || !(await this.host.confirmDelete(entries))) return;
    const failures: FilesFailure[] = [];
    const deleted = new Set<string>();
    for (const entry of entries) {
      try {
        await server.deletePath(entry.path);
        deleted.add(entry.path);
      } catch (error) {
        const whatFailed = `Couldn't delete "${entry.name}"`;
        const tried = `delete ${entry.path}`;
        const failure = toldFailure(error, {
          whatFailed,
          operation: "in-place",
          tried,
          item: entry.name,
          retry: "redo",
        });
        // Already gone is what was asked for.
        if (failure.isGone) deleted.add(entry.path);
        else failures.push(failure);
      }
    }
    this.selection = this.selection.filter((path) => !deleted.has(path));
    const enclosing = [...deleted].find((path) => isWithin(this.folder, path));
    if (enclosing !== undefined) {
      this.navigate(parentOf(enclosing) ?? ROOT, { history: "replace" });
    }
    await Promise.all([...new Set(entries.map((entry) => parentOf(entry.path) ?? ROOT))].map((f) => this.load(f)));
    toastFailures(this.toasts, failures, this.host, () => this.host.redraw());
  }

  /** Make an "untitled folder" in the folder on show and start naming it. */
  async createFolder(): Promise<void> {
    await this.createAndName("untitled folder", true);
  }

  /** Make an empty "untitled.txt" in the folder on show and start naming it. */
  async createFile(): Promise<void> {
    await this.createAndName("untitled.txt", false);
  }

  /** Make the entry and name it in place; in a computer's live share, where nothing can be renamed, the name is asked
   *  for first. */
  private async createAndName(baseName: string, isFolder: boolean): Promise<void> {
    const folder = this.folder;
    const suggested = uniqueName(baseName, (candidate) => this.isNameTaken(folder, candidate));
    const isLive = isLiveShared(folder);
    const name = isLive
      ? await this.host.askNewName(suggested, isFolder, (candidate) =>
          this.isNameTaken(folder, candidate)
            ? Promise.resolve(takenSentence(candidate))
            : nameTakenAt(childPath(folder, candidate, isFolder), candidate),
        )
      : suggested;
    if (name === null) return;
    const path = childPath(folder, name, isFolder);
    const failure = await this.createOnServer(path, name, isFolder);
    if (failure !== null) {
      toastFailures(this.toasts, [failure], this.host, () => this.host.redraw());
      return;
    }
    await this.load(folder);
    if (isLive) {
      this.selection = [path];
      this.anchor = path;
      this.host.redraw();
    } else {
      this.startRename(path);
    }
  }

  /** Make the folder or empty file at `path`; what went wrong, or null once it is there. */
  private async createOnServer(path: string, name: string, isFolder: boolean): Promise<FilesFailure | null> {
    try {
      if (isFolder) await server.createFolder(path);
      else await server.writeFile(path, "");
      return null;
    } catch (error) {
      return toldFailure(error, {
        whatFailed: `Couldn't create "${name}"`,
        operation: "into-folder",
        tried: `create the ${isFolder ? "folder" : "file"} ${path}`,
        item: null,
        retry: "redo",
      });
    }
  }

  /** Move entries into a folder, as a drag onto it asks. One that would land on a name already there stays put, and
   *  nothing moves to or from a computer's live share, whose file server cannot move. */
  async moveInto(paths: readonly string[], folder: string): Promise<void> {
    const moving = paths.filter((path) => parentOf(path) !== folder && !isWithin(folder, path));
    if (moving.length === 0) return;
    const failures: FilesFailure[] = [];
    const moved = new Set<string>();
    for (const path of moving) {
      const failure = await this.moveOnServer(path, folder);
      if (failure === null) moved.add(path);
      else failures.push(failure);
    }
    this.selection = this.selection.filter((path) => !moved.has(path));
    const touched = new Set([folder, ...moving.map((path) => parentOf(path) ?? ROOT)]);
    await Promise.all([...touched].filter((f) => this.folders.has(f)).map((f) => this.load(f)));
    toastFailures(this.toasts, failures, this.host, () => this.host.redraw());
  }

  /** Move `path` into `folder`; what went wrong, or null once it is there. */
  private async moveOnServer(path: string, folder: string): Promise<FilesFailure | null> {
    const tried = `move ${path} into ${folder}`;
    if (isLiveShared(path) || isLiveShared(folder)) return plainFailure(LIVE_MOVE_REFUSAL, tried);
    const target = childPath(folder, nameOf(path), isFolderPath(path));
    try {
      if (await server.exists(target)) {
        return plainFailure(`${nameOf(folder)} already has an item named "${nameOf(path)}".`, tried);
      }
      await server.movePath(path, target);
      return null;
    } catch (error) {
      const whatFailed = `Couldn't move "${nameOf(path)}" into "${nameOf(folder) || folder}"`;
      return toldFailure(error, { whatFailed, operation: "move", tried, item: nameOf(path), retry: "redo" });
    }
  }

  /** Say that a download of `path` did not start. The download's own words for it (`note`) cannot say whether it
   *  owes help or is gone, so the server is asked again: a failure that owes help stays with its remedies, and an item
   *  that is gone is told as that and its folder read again. */
  async tellDownloadFailure(path: string, isFolder: boolean, note: string): Promise<void> {
    const failure = await downloadFailure(path, isFolder);
    if (failure === null) {
      this.toasts.show(note);
      return;
    }
    toastFailures(this.toasts, [failure], this.host, () => this.host.redraw());
    const folder = parentOf(path) ?? ROOT;
    if (failure.isGone && this.folders.has(folder)) await this.load(folder);
  }

  /** Send files into a folder, asking first about names that are already taken there. */
  async uploadInto(folder: string, sources: readonly UploadSource[]): Promise<void> {
    if (sources.length === 0) return;
    if (this.folders.get(folder)?.status !== "ready") await this.load(folder);
    const topNames = [...new Set(sources.map((source) => source.relativePath.split("/")[0]))];
    const taken = topNames.filter((name) => this.isNameTaken(folder, name));
    let renames = new Map<string, string>();
    if (taken.length > 0) {
      const choice = await this.host.confirmReplace(taken);
      if (choice === "cancel") return;
      if (choice === "keep-both") renames = this.freshNames(folder, taken, topNames);
    }
    const placed = sources.map((source) => {
      const [top, ...rest] = source.relativePath.split("/");
      const name = renames.get(top) ?? top;
      return { file: source.file, relativePath: [name, ...rest].join("/") };
    });
    this.uploads.add(folder, placed);
  }

  /** New names for `taken`, clear of what the folder holds and of everything else arriving with them. */
  private freshNames(folder: string, taken: readonly string[], arriving: readonly string[]): Map<string, string> {
    const claimed = new Set(arriving);
    const renames = new Map<string, string>();
    for (const name of taken) {
      const fresh = uniqueName(name, (candidate) => claimed.has(candidate) || this.isNameTaken(folder, candidate));
      claimed.add(fresh);
      renames.set(name, fresh);
    }
    return renames;
  }

  private isNameTaken(folder: string, name: string): boolean {
    return (this.folders.get(folder)?.entries ?? []).some((entry) => entry.name === name);
  }

  // Fetching

  /** Fetch a folder's listing. What was there stays on show while the new one comes. */
  async load(folder: string): Promise<void> {
    this.loads.get(folder)?.abort();
    const request = new AbortController();
    this.loads.set(folder, request);
    const previous = this.folders.get(folder);
    if (previous === undefined) {
      this.folders.set(folder, { status: "loading", exists: true, entries: [], error: null });
    }
    try {
      const listing = await server.listFolder(folder, request.signal);
      this.listedStamps.set(folder, listing.stamp ?? null);
      this.folders.set(folder, { status: "ready", exists: listing.exists, entries: listing.entries, error: null });
    } catch (error) {
      // A newer load of this folder took over; its abort reaches here as a request nothing answered.
      if (request.signal.aborted) return;
      this.folders.set(folder, {
        status: "error",
        exists: previous?.exists ?? true,
        entries: previous?.entries ?? [],
        error: toldFailure(error, {
          whatFailed: "Couldn't open this folder",
          operation: "open",
          tried: `open the folder ${folder}`,
          item: null,
          retry: "button",
        }),
      });
    } finally {
      if (this.loads.get(folder) === request) this.loads.delete(folder);
    }
    this.host.redraw();
  }

  /** Refresh a folder shortly, once however many uploads land in it in the meantime. */
  scheduleRefresh(folder: string): void {
    const pending = this.refreshTimers.get(folder);
    if (pending !== undefined) window.clearTimeout(pending);
    this.refreshTimers.set(
      folder,
      window.setTimeout(() => {
        this.refreshTimers.delete(folder);
        if (this.folders.has(folder)) void this.load(folder);
      }, REFRESH_DELAY_MS),
    );
  }

  /** Fetch again every folder on screen -- the open one, and in the column view each column's -- for what changed
   *  under it: a synced copy filling in, a file added on the computer. One already being fetched is left to finish. */
  reloadShown(): void {
    for (const folder of this.shownFolders()) {
      if (!this.loads.has(folder)) void this.load(folder);
    }
  }

  /** Ask whether anything was added, removed or renamed in a workspace folder on screen since it was fetched, and
   *  fetch again each one where something was: a file a sync brings in shows within a check. A folder live on a
   *  computer is left to `reloadShown`, as asking it is a request to the computer. */
  async reloadChangedShown(): Promise<void> {
    const folders = this.shownFolders().filter((folder) => !isLiveShared(folder));
    if (folders.length === 0) return;
    let stamps: Record<string, string | null>;
    try {
      stamps = await server.folderStamps(folders);
    } catch {
      return;
    }
    for (const folder of folders) {
      const isChanged = (stamps[folder] ?? null) !== (this.listedStamps.get(folder) ?? null);
      if (isChanged && !this.loads.has(folder)) void this.load(folder);
    }
  }

  /** The folders on screen: the open one, and in the column view each column's. */
  private shownFolders(): string[] {
    return this.viewMode === "columns" ? this.columnFolders() : [this.folder];
  }

  /** Fetch every column's folder the column view will draw that has not been fetched. */
  private loadColumns(): void {
    if (this.viewMode !== "columns") return;
    for (const folder of this.columnFolders()) {
      if (!this.folders.has(folder)) void this.load(folder);
    }
  }

  private async findShortcuts(): Promise<void> {
    const found = await Promise.all(
      SHORTCUTS.map(async (shortcut) => {
        try {
          return (await server.listFolder(shortcut.path)).exists;
        } catch {
          return false;
        }
      }),
    );
    this.shortcuts = SHORTCUTS.filter((_, index) => found[index]);
    this.host.redraw();
  }

  /** Read what is shared from the user's computers again; a read already on its way answers a second ask too. */
  loadConnections(): Promise<void> {
    this.connectionsLoad ??= this.readConnections().finally(() => (this.connectionsLoad = null));
    return this.connectionsLoad;
  }

  private async readConnections(): Promise<void> {
    try {
      this.connections = await fetchConnections();
      this.connectionsError = null;
    } catch (error) {
      this.connectionsError = toldFailure(error, {
        whatFailed: "Couldn't read what your computers share",
        operation: "open",
        tried: null,
        item: null,
        retry: "button",
      });
    }
    this.host.redraw();
  }
}

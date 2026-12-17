/**
 * The page's state: which page the path names, what the API answered for it, the re-reads, the add and edit forms,
 * the questions asked before removing a memory or throwing typed text away, and the toasts a failed action is
 * reported with.
 */

import m from "mithril";

import type { ShellConnection, ShownFailure } from "@imbue/workspace-ui/src/app_contract";
import { Button } from "@imbue/workspace-ui/src/components/Button";
import { FailureState } from "@imbue/workspace-ui/src/components/FailureButtons";
import { Modal } from "@imbue/workspace-ui/src/components/Modal";
import { emptyState } from "@imbue/workspace-ui/src/components/page";
import { Toasts } from "@imbue/workspace-ui/src/components/toasts";
import { failureSentence, nonEmptyString } from "@imbue/workspace-ui/src/models/failure";
import { HttpError } from "@imbue/workspace-ui/src/models/http";
import { ToastQueue } from "@imbue/workspace-ui/src/models/toasts";

import {
  addNote,
  fetchChanges,
  fetchListing,
  fetchNote,
  removeNote,
  saveNote,
  undoChange,
  type MemoryChangeListing,
  type MemoryChangeRow,
  type MemoryListing,
  type Note,
  type NoteDraft,
  type NoteRow,
} from "../models/api";
import { notePathOf, pageOf, pathOf, titleOf, type Page } from "../models/routing";
import { ChangesPage, type UndoConflict } from "./ChangesPage";
import { ListPage } from "./ListPage";
import { DiscardDialog, NoteForm, draftOf, type NoteFormState } from "./NoteForm";
import { MissingNote, NotePage } from "./NotePage";
import { RemoveDialog } from "./RemoveDialog";

/** How often a shown page reads its memories again. */
export const REFRESH_MS = 5_000;

/** What every memory route answers anyone but the workspace's owner (``agent_memory.note_routes``). */
export const OWNER_ONLY_SENTENCE = "Only this workspace's owner can see its memories.";

const HTTP_FORBIDDEN = 403;
const HTTP_NOT_FOUND = 404;
const HTTP_CONFLICT = 409;
const HTTP_SERVICE_UNAVAILABLE = 503;

export interface AppHost {
  /** Tell the shell where the page is and what it is called. */
  reportLocation: (path: string, title: string) => void;
  /** Put ``path`` in the address bar in place of the page's own, without loading it (a memory's new id). */
  replacePath: (path: string) => void;
  navigate: (path: string) => void;
  /** Whether the page is on screen, so its re-reads are worth making. */
  isVisible: () => boolean;
}

type Loaded =
  | { kind: "loading" }
  | { kind: "failed"; failure: ShownFailure }
  | { kind: "owner-only" }
  | { kind: "list"; listing: MemoryListing }
  | { kind: "note"; note: Note; row: NoteRow | null; isReadOnly: boolean }
  | { kind: "missing" }
  | { kind: "changes"; listing: MemoryChangeListing; isReadOnly: boolean };

/** The words a failed load names, per page. */
const WHAT_DID_NOT_LOAD: Record<Page["kind"], string> = {
  list: "Your memories couldn't load",
  note: "This memory couldn't load",
  changes: "The recent changes couldn't load",
};

const NEW_DRAFT: NoteDraft = { title: "", summary: "", kind: "user", body: "", why: "", how: "" };

function statusOf(error: unknown): number | null {
  return error instanceof HttpError ? error.status : null;
}

/** A failed action in words: the server's sentence for people (``user_facing_message``) as the shared contract
 *  says; else a refusal's ``detail`` (a 4xx, and the 503 of an index an agent kept writing), where the memory
 *  routes put the sentences the library wrote for people; else the shared sentence. */
function actionFailure(error: unknown, whatFailed: string): ShownFailure {
  if (!(error instanceof HttpError)) {
    return { message: `${whatFailed}. Try again.`, details: String(error), isHelpOwed: true };
  }
  if (error.failure.cause === "user_facing") return failureSentence(error.failure, whatFailed);
  const detail = nonEmptyString(error.body?.detail);
  const isWorded = error.status === HTTP_SERVICE_UNAVAILABLE || (error.status >= 400 && error.status < 500);
  if (detail !== null && isWorded) return { message: detail, details: null, isHelpOwed: false };
  return failureSentence(error.failure, whatFailed);
}

function loadFailure(error: unknown, whatFailed: string): ShownFailure {
  if (error instanceof HttpError) return failureSentence(error.failure, whatFailed, { retry: "button" });
  return { message: `${whatFailed}.`, details: String(error), isHelpOwed: true };
}

/** The note a 409 answered with: the memory as it is now. */
function currentNoteOf(error: unknown): Note | null {
  if (!(error instanceof HttpError) || error.status !== HTTP_CONFLICT) return null;
  const note = error.body?.note;
  return typeof note === "object" && note !== null ? (note as Note) : null;
}

function isSameDraft(left: NoteDraft, right: NoteDraft): boolean {
  return (Object.keys(left) as (keyof NoteDraft)[]).every((key) => left[key] === right[key]);
}

/** An open form and the draft it opened with, so leaving it asks only when something was typed. */
interface OpenForm {
  state: NoteFormState;
  baseline: NoteDraft;
}

function openForm(draft: NoteDraft, kind: string): OpenForm {
  return { state: { draft: { ...draft }, error: null, newVersion: null, originalKind: kind }, baseline: { ...draft } };
}

function isDirty(form: OpenForm | null): boolean {
  return form !== null && !isSameDraft(form.state.draft, form.baseline);
}

export class AppModel {
  page: Page;
  loaded: Loaded = { kind: "loading" };
  /** The list's search and type filter. */
  query = "";
  kind: string | null = null;
  /** The add dialog's form; null while it is closed. */
  adding: OpenForm | null = null;
  /** The memory page's editor; null while the memory is only shown. */
  editing: OpenForm | null = null;
  isConfirmingRemoval = false;
  undoConflict: UndoConflict | null = null;
  isBusy = false;
  readonly toasts: ToastQueue;
  /** What happens once the user agrees to throw typed text away; null while nothing is asked. */
  private pendingDiscard: (() => void) | null = null;
  private timer: ReturnType<typeof setTimeout> | null = null;
  private isDisposed = false;
  /** The newest load: an older one that answers later is dropped. */
  private loadCount = 0;
  private isLoading = false;
  private reported: { path: string; title: string } | null = null;

  constructor(
    pathname: string,
    private readonly host: AppHost,
    private readonly redraw: () => void,
  ) {
    this.page = pageOf(pathname);
    this.toasts = new ToastQueue(redraw);
    // The shell learns where the page is at once; a memory's title follows once it is read.
    this.reportLocation(titleOf(this.page, null));
  }

  /** Tell the shell where the page is, unless that is what it was last told. */
  private reportLocation(title: string): void {
    const path = pathOf(this.page);
    if (this.reported !== null && this.reported.path === path && this.reported.title === title) return;
    this.reported = { path, title };
    this.host.reportLocation(path, title);
  }

  async load(): Promise<void> {
    if (this.isDisposed) return;
    this.cancelTimer();
    const count = ++this.loadCount;
    const page = this.page;
    this.isLoading = true;
    try {
      const loaded = await this.read(page);
      if (count !== this.loadCount || this.isDisposed) return;
      this.loaded = loaded;
      if (loaded.kind === "note") this.followNote(loaded.note);
    } catch (error) {
      if (count !== this.loadCount || this.isDisposed) return;
      this.loaded = this.failedLoad(page, error);
    } finally {
      if (count === this.loadCount) this.isLoading = false;
    }
    this.redraw();
    this.scheduleRefresh();
  }

  private async read(page: Page): Promise<Loaded> {
    switch (page.kind) {
      case "list":
        return { kind: "list", listing: await fetchListing() };
      case "note": {
        const [note, listing] = await Promise.all([fetchNote(page.noteId), fetchListing()]);
        const row = listing.notes.find((each) => each.note_id === note.id) ?? null;
        return { kind: "note", note, row, isReadOnly: listing.is_read_only };
      }
      case "changes": {
        const [listing, memories] = await Promise.all([fetchChanges(), fetchListing()]);
        return { kind: "changes", listing, isReadOnly: memories.is_read_only };
      }
    }
  }

  /** What a failed read leaves on screen: the owner-only refusal, a memory that is gone, the data already shown
   *  (a failed re-read must not wipe what the user is looking at), or the failure. */
  private failedLoad(page: Page, error: unknown): Loaded {
    const status = statusOf(error);
    if (status === HTTP_FORBIDDEN) return { kind: "owner-only" };
    if (page.kind === "note" && status === HTTP_NOT_FOUND) return { kind: "missing" };
    const current = this.loaded;
    if (current.kind === "list" || current.kind === "note" || current.kind === "changes") {
      const failure = actionFailure(error, "Your memories couldn't be read again");
      this.toasts.show(failure.message, { isLasting: false, details: failure.details });
      return current;
    }
    return { kind: "failed", failure: loadFailure(error, WHAT_DID_NOT_LOAD[page.kind]) };
  }

  /** The page follows the memory's id (a memory written into the index becomes a note of its own, and a new title
   *  renames its file), and names the window after it. */
  private followNote(note: Note): void {
    if (this.page.kind !== "note") return;
    if (note.id !== this.page.noteId) {
      this.page = { kind: "note", noteId: note.id };
      this.host.replacePath(notePathOf(note.id));
    }
    this.reportLocation(titleOf(this.page, note.title));
  }

  /** Read again now, unless a read is under way, the page is hidden, or something is open that a re-read would
   *  disturb. */
  refreshNow(): void {
    if (this.isLoading || this.isRefreshHeld() || !this.host.isVisible()) return;
    void this.load();
  }

  /** Stop the re-reads for good: the page is leaving, or a test is done with the model. */
  dispose(): void {
    this.isDisposed = true;
    this.cancelTimer();
  }

  private cancelTimer(): void {
    if (this.timer !== null) clearTimeout(this.timer);
    this.timer = null;
  }

  private isRefreshHeld(): boolean {
    return (
      this.adding !== null ||
      this.editing !== null ||
      this.isConfirmingRemoval ||
      this.pendingDiscard !== null ||
      this.isBusy
    );
  }

  private scheduleRefresh(): void {
    this.cancelTimer();
    // Nothing more to learn: a refusal that stands, or a memory that is gone.
    if (this.isDisposed || this.loaded.kind === "owner-only" || this.loaded.kind === "missing") return;
    this.timer = setTimeout(() => {
      if (this.isRefreshHeld() || !this.host.isVisible()) this.scheduleRefresh();
      else void this.load();
    }, REFRESH_MS);
  }

  /** Run the action with the page busy; a failure it does not handle itself is a toast. */
  private async act(action: () => Promise<void>, whatFailed: string, onFailure: (error: unknown) => boolean) {
    this.isBusy = true;
    this.redraw();
    try {
      await action();
    } catch (error) {
      if (!onFailure(error)) {
        const failure = actionFailure(error, whatFailed);
        this.toasts.show(failure.message, { isLasting: false, details: failure.details });
      }
    } finally {
      this.isBusy = false;
      this.redraw();
    }
  }

  /** Whether an open form holds text that was typed and not saved. */
  hasUnsavedText(): boolean {
    return isDirty(this.editing) || isDirty(this.adding);
  }

  isAskingToDiscard(): boolean {
    return this.pendingDiscard !== null;
  }

  /** Throw the typed text away (``isDiscarded``) and go on, or keep editing. */
  answerDiscard(isDiscarded: boolean): void {
    const proceed = this.pendingDiscard;
    this.pendingDiscard = null;
    if (isDiscarded && proceed !== null) proceed();
  }

  /** Go on at once when ``form`` holds nothing typed, else once the user agrees to throw it away. */
  private unlessTyped(form: OpenForm | null, proceed: () => void): void {
    if (!isDirty(form)) proceed();
    else this.pendingDiscard = proceed;
  }

  // The list.

  setQuery(query: string): void {
    this.query = query;
  }

  setKind(kind: string | null): void {
    this.kind = kind;
  }

  clearSearch(): void {
    this.query = "";
    this.kind = null;
  }

  openAdd(): void {
    this.adding = openForm(NEW_DRAFT, NEW_DRAFT.kind);
  }

  closeAdd(): void {
    // A question already up answers for itself (Escape reaches both dialogs).
    if (this.pendingDiscard !== null) return;
    this.unlessTyped(this.adding, () => (this.adding = null));
  }

  saveAdd(): void {
    const adding = this.adding;
    if (adding === null) return;
    void this.act(
      async () => {
        await addNote(adding.state.draft);
        this.adding = null;
        await this.load();
      },
      "The memory couldn't be added",
      (error) => {
        if (statusOf(error) !== 400) return false;
        adding.state.error = actionFailure(error, "").message;
        return true;
      },
    );
  }

  // A memory.

  startEdit(): void {
    if (this.loaded.kind !== "note") return;
    this.editing = openForm(draftOf(this.loaded.note), this.loaded.note.kind);
  }

  cancelEdit(): void {
    if (this.pendingDiscard !== null) return;
    this.unlessTyped(this.editing, () => (this.editing = null));
  }

  /** The way back was pressed: it goes as a link unless the editor holds typed text, which is asked about first. */
  leave(event: MouseEvent): void {
    if (!isDirty(this.editing)) return;
    event.preventDefault();
    this.pendingDiscard = () => {
      this.editing = null;
      this.dispose();
      this.host.navigate("/");
    };
  }

  saveEdit(): void {
    const loaded = this.loaded;
    const editing = this.editing;
    if (loaded.kind !== "note" || editing === null || this.page.kind !== "note") return;
    const noteId = this.page.noteId;
    void this.act(
      async () => {
        const saved = await saveNote(noteId, loaded.note.version, editing.state.draft);
        this.editing = null;
        this.loaded = { ...loaded, note: saved };
        this.followNote(saved);
      },
      "The memory couldn't be saved",
      (error) => {
        const current = currentNoteOf(error);
        if (current !== null) {
          editing.state.newVersion = current;
          return true;
        }
        const status = statusOf(error);
        if (status === HTTP_NOT_FOUND) {
          this.editing = null;
          this.loaded = { kind: "missing" };
          return true;
        }
        if (status === 400 || status === HTTP_CONFLICT) {
          editing.state.error = actionFailure(error, "").message;
          return true;
        }
        return false;
      },
    );
  }

  /** Put the memory as it is now in the editor, in place of what was typed. */
  loadNewVersion(): void {
    const loaded = this.loaded;
    const newVersion = this.editing?.state.newVersion ?? null;
    if (loaded.kind !== "note" || newVersion === null) return;
    this.loaded = { ...loaded, note: newVersion };
    this.editing = openForm(draftOf(newVersion), newVersion.kind);
    this.followNote(newVersion);
  }

  askRemove(): void {
    this.isConfirmingRemoval = true;
  }

  /** Remove the memory once confirmed and leave for the list: a page of a memory that is gone has nothing to show. */
  answerRemove(isConfirmed: boolean): void {
    this.isConfirmingRemoval = false;
    const loaded = this.loaded;
    if (!isConfirmed || loaded.kind !== "note" || this.page.kind !== "note") return;
    const noteId = this.page.noteId;
    void this.act(
      async () => {
        await removeNote(noteId, loaded.note.version);
        this.dispose();
        this.host.navigate("/");
      },
      "The memory couldn't be removed",
      (error) => {
        const current = currentNoteOf(error);
        if (current !== null) {
          this.loaded = { ...loaded, note: current };
          this.followNote(current);
          this.toasts.show("This memory changed since it was opened. Look it over, then remove it again.");
          return true;
        }
        if (statusOf(error) !== HTTP_NOT_FOUND) return false;
        this.loaded = { kind: "missing" };
        return true;
      },
    );
  }

  // The recent changes.

  /** Undo (or restore) a change; one the memory changed since is refused with the reason, until it is forced. */
  undo(change: MemoryChangeRow, isForced: boolean): void {
    void this.act(
      async () => {
        await undoChange(change.change_id, isForced);
        this.undoConflict = null;
        await this.load();
      },
      "The change couldn't be undone",
      (error) => {
        if (statusOf(error) === HTTP_CONFLICT) {
          this.undoConflict = { changeId: change.change_id, reason: actionFailure(error, "").message };
          return true;
        }
        void this.load();
        return false;
      },
    );
  }

  keepChange(): void {
    this.undoConflict = null;
  }
}

export interface AppAttrs {
  model: AppModel;
  /** The page's connection to the shell, for a failure's remedies; null without one. */
  connection: ShellConnection | null;
}

function pageBody(model: AppModel, connection: ShellConnection | null): m.Children {
  const { loaded } = model;
  switch (loaded.kind) {
    case "loading":
      return m("p", { class: "type-body p-6 text-content-subtlest", "data-loading": "" }, "Loading.");
    case "failed":
      return m(FailureState, {
        connection,
        failure: loaded.failure,
        action: { label: "Try again", onclick: () => void model.load() },
        extra: "py-10",
      });
    case "owner-only":
      return m("div", { "data-owner-only": "" }, emptyState("py-10", OWNER_ONLY_SENTENCE));
    case "list":
      return m(ListPage, {
        listing: loaded.listing,
        query: model.query,
        kind: model.kind,
        onQuery: (query) => model.setQuery(query),
        onKind: (kind) => model.setKind(kind),
        onClearSearch: () => model.clearSearch(),
        onAdd: () => model.openAdd(),
      });
    case "note":
      return m(NotePage, {
        note: loaded.note,
        row: loaded.row,
        isReadOnly: loaded.isReadOnly,
        form: model.editing?.state ?? null,
        isBusy: model.isBusy,
        onEdit: () => model.startEdit(),
        onRemove: () => model.askRemove(),
        onLeave: (event) => model.leave(event),
        onFormChange: (draft) => {
          if (model.editing !== null) model.editing.state.draft = draft;
        },
        onSave: () => model.saveEdit(),
        onCancelEdit: () => model.cancelEdit(),
        onLoadNewVersion: () => model.loadNewVersion(),
      });
    case "missing":
      return m(MissingNote);
    case "changes":
      return m(ChangesPage, {
        listing: loaded.listing,
        isReadOnly: loaded.isReadOnly,
        isBusy: model.isBusy,
        conflict: model.undoConflict,
        onUndo: (change, isForced) => model.undo(change, isForced),
        onKeep: () => model.keepChange(),
      });
  }
}

const ADD_FORM_ID = "add-memory-form";

/** The Add dialog: the form's fields scroll inside the window, and its buttons are the dialog's own action row,
 *  so they stay on screen however short the window is. */
function addDialog(model: AppModel): m.Children {
  const adding = model.adding;
  if (adding === null) return null;
  return m(
    Modal,
    {
      title: "Add memory",
      width: 560,
      onDismiss: () => model.closeAdd(),
      onEscape: () => model.closeAdd(),
      actions: [
        m(Button, { onclick: () => model.closeAdd(), "data-cancel": "" }, "Cancel"),
        m(
          Button,
          { variant: "primary", type: "submit", form: ADD_FORM_ID, disabled: model.isBusy, "data-save": "" },
          "Add memory",
        ),
      ],
    },
    // Room for the fields' focus rings, which the scrolling box would otherwise clip.
    m(
      "div",
      { class: "-mx-1 mb-4 max-h-[calc(100svh-14rem)] overflow-y-auto px-1 py-1", "data-scrolls": "" },
      m(NoteForm, {
        form: adding.state,
        isSaving: model.isBusy,
        buttons: { formId: ADD_FORM_ID },
        onChange: (draft) => (adding.state.draft = draft),
        onSave: () => model.saveAdd(),
        onLoadNewVersion: () => undefined,
      }),
    ),
  );
}

export const App: m.Component<AppAttrs> = {
  view({ attrs: { model, connection } }) {
    const title = model.loaded.kind === "note" ? model.loaded.note.title : "";
    return [
      // The shared base style pins the body to the window with its overflow hidden, so the page scrolls here.
      m("main", { class: "h-svh overflow-y-auto", "data-scroller": "" }, pageBody(model, connection)),
      addDialog(model),
      model.isConfirmingRemoval ? m(RemoveDialog, { title, onAnswer: (yes) => model.answerRemove(yes) }) : null,
      model.isAskingToDiscard() ? m(DiscardDialog, { onAnswer: (yes) => model.answerDiscard(yes) }) : null,
      m(Toasts, {
        toasts: model.toasts.current(),
        placementClass: "fixed bottom-4",
        onDismiss: (id) => model.toasts.dismiss(id),
        closesPlainToasts: true,
      }),
    ];
  },
};

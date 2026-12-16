/**
 * The page's state: which view the path names, the latest answer for it, whether the workspace answered, the
 * graphs' spans and the longer histories behind them, the open stop details, the walk of the disk, the Stop
 * question, and the Uninstall question.
 *
 * The page refreshes every few seconds on its own, so the header says nothing while that works and only speaks up
 * when a refresh fails. It polls only while it can be seen: a hidden or minimised window asks for nothing, and
 * catches up the moment it is shown again. While a disk walk runs, the disk view refreshes faster on one timer of
 * its own, so the interval's refreshes never start a second chain.
 */

import type { StartOutcome } from "@imbue/workspace-ui/src/app_contract";

import {
  fetchApps,
  fetchDisk,
  fetchHistory,
  fetchStats,
  startDiskScan,
  stopTarget,
  type AppEntry,
  type AppsResponse,
  type DiskResponse,
  type HistorySample,
  type LongSpan,
  type Span,
  type StatsResponse,
  type StopTarget,
} from "./api";
import { STOP_WORDS, uninstallRequest } from "./format";

export type View = "overview" | "cpu" | "memory" | "disk" | "apps";
export type ChartKind = "cpu" | "memory";

export const EVERY_MS = 5000;
export const SCANNING_EVERY_MS = 1500;
/** How long a longer span's samples are reused before they are read again. */
export const LONG_HISTORY_MAX_AGE_MS = 60_000;

const VIEWS: Record<string, View> = {
  "/": "overview",
  "/cpu": "cpu",
  "/memory": "memory",
  "/disk": "disk",
  "/apps": "apps",
};
export const VIEW_TITLES: Record<Exclude<View, "overview">, string> = {
  cpu: "CPU",
  memory: "Memory",
  disk: "Disk",
  apps: "Apps",
};
export const APP_TITLE = "System Monitor";

export function viewOf(pathname: string): View {
  return VIEWS[pathname.replace(/\/+$/, "") || "/"] ?? "overview";
}

export function titleOf(view: View): string {
  return view === "overview" ? APP_TITLE : `${VIEW_TITLES[view]} · ${APP_TITLE}`;
}

/** A Stop button's question while it is up: asked, asked again because it is in use (with what it is doing), being
 * carried out, or refused (with the reason). */
export interface StopQuestion {
  target: StopTarget;
  name: string;
  phase: "asking" | "in use" | "stopping" | "failed";
  /** What it is doing, in the "in use" phase; why it was refused, in the "failed" one. */
  detail: string;
  /** Whether the stop being carried out was confirmed while in use. */
  isForced: boolean;
}

/** An Uninstall button's question while it is up: asked, or handing the removal to a chat. */
export interface UninstallQuestion {
  app: AppEntry;
  phase: "asking" | "starting";
}

/** What the model needs of the page it runs in; the tests hand it their own. */
export interface MonitorHost {
  isHidden: () => boolean;
  onVisibilityChange: (listener: () => void) => void;
  /** Start a chat with ``text`` through the shell (its launcher's primary text action); the shell tells a
   *  failure itself. */
  startWithText: (text: string) => Promise<StartOutcome>;
}

/** The page's own document, with the shell's ``startWithText`` once the page is connected to it. */
export function documentHost(startWithText: (text: string) => Promise<StartOutcome>): MonitorHost {
  return {
    isHidden: () => document.hidden,
    onVisibilityChange: (listener) => document.addEventListener("visibilitychange", listener),
    startWithText,
  };
}

export class MonitorModel {
  readonly view: View;
  stats: StatsResponse | null = null;
  disk: DiskResponse | null = null;
  apps: AppsResponse | null = null;
  isOffline = false;
  spans: Record<ChartKind, Span> = { cpu: "10m", memory: "10m" };
  /** Which stops' Details are open, by when they happened, so a refresh never closes one. */
  readonly openStops = new Set<string>();
  /** A walk asked for whose request has not come back yet. */
  isScanRequested = false;
  stopQuestion: StopQuestion | null = null;
  uninstallQuestion: UninstallQuestion | null = null;
  /** The apps a chat has been asked to remove, by name, until they leave the list. The chat may still decline, so
   *  this only says the uninstall was started; it never stands anything down. */
  readonly uninstallStarted = new Set<string>();
  private readonly longHistory: Partial<Record<LongSpan, { at: number; samples: HistorySample[] }>> = {};
  private timer: ReturnType<typeof setInterval> | null = null;
  private scanTimer: ReturnType<typeof setTimeout> | null = null;

  constructor(
    pathname: string,
    private readonly redraw: () => void,
    private readonly host: MonitorHost,
  ) {
    this.view = viewOf(pathname);
  }

  /** Start polling while the page can be seen, and follow it being hidden and shown. */
  start(): void {
    this.host.onVisibilityChange(() => (this.host.isHidden() ? this.stopPolling() : this.startPolling()));
    if (!this.host.isHidden()) this.startPolling();
  }

  startPolling(): void {
    if (this.timer !== null) return;
    this.timer = setInterval(() => void this.refresh(), EVERY_MS);
    void this.refresh();
  }

  stopPolling(): void {
    if (this.timer !== null) clearInterval(this.timer);
    if (this.scanTimer !== null) clearTimeout(this.scanTimer);
    this.timer = null;
    this.scanTimer = null;
  }

  get isPolling(): boolean {
    return this.timer !== null;
  }

  async refresh(): Promise<void> {
    let isFailing = false;
    try {
      if (this.view === "disk") {
        this.disk = await fetchDisk();
      } else if (this.view === "apps") {
        this.apps = await fetchApps();
        const listed = new Set(this.apps.apps.map((app) => app.name));
        for (const name of this.uninstallStarted) if (!listed.has(name)) this.uninstallStarted.delete(name);
      } else {
        this.stats = await fetchStats();
        await this.refreshLongHistory();
      }
    } catch {
      isFailing = true;
    }
    this.isOffline = isFailing;
    const isScanning = this.view === "disk" && this.disk?.scan.state === "scanning";
    if (isScanning && this.timer !== null && this.scanTimer === null) {
      this.scanTimer = setTimeout(() => {
        this.scanTimer = null;
        void this.refresh();
      }, SCANNING_EVERY_MS);
    }
    this.redraw();
  }

  /** The samples a graph draws: the 10-minute span rides with every reading, the longer ones come from the
   * history route. */
  samples(kind: ChartKind): HistorySample[] {
    const span = this.spans[kind];
    if (span === "10m") return this.stats?.history ?? [];
    return this.longHistory[span]?.samples ?? [];
  }

  async chooseSpan(kind: ChartKind, span: Span): Promise<void> {
    this.spans[kind] = span;
    this.redraw();
    if (span !== "10m") {
      await this.loadLongHistory(span);
      this.redraw();
    }
  }

  /** Read again the longer spans a graph shows whose samples are older than a minute. */
  private async refreshLongHistory(): Promise<void> {
    const kinds: ChartKind[] = this.view === "cpu" ? ["cpu"] : this.view === "memory" ? ["memory"] : [];
    for (const kind of kinds) {
      const span = this.spans[kind];
      if (span !== "10m") await this.loadLongHistory(span);
    }
  }

  private async loadLongHistory(span: LongSpan): Promise<void> {
    const kept = this.longHistory[span];
    if (kept !== undefined && Date.now() - kept.at <= LONG_HISTORY_MAX_AGE_MS) return;
    try {
      this.longHistory[span] = { at: Date.now(), samples: await fetchHistory(span) };
    } catch {
      // The graph keeps what it had; the next reading tries again.
    }
  }

  toggleStopDetails(at: string): void {
    if (this.openStops.has(at)) this.openStops.delete(at);
    else this.openStops.add(at);
  }

  async scanDisk(): Promise<void> {
    this.isScanRequested = true;
    this.redraw();
    try {
      await startDiskScan();
    } catch {
      // The refresh below shows the walk's state either way.
    }
    this.isScanRequested = false;
    await this.refresh();
  }

  askToStop(target: StopTarget, name: string): void {
    this.stopQuestion = { target, name, phase: "asking", detail: "", isForced: false };
  }

  dismissStop(): void {
    if (this.stopQuestion?.phase === "stopping") return;
    this.stopQuestion = null;
  }

  /** Carry out the question's stop: the next refresh shows the row gone. Something in use is asked about again, and
   * confirming that stops it anyway; a refusal stays up until dismissed. */
  async confirmStop(): Promise<void> {
    const question = this.stopQuestion;
    if (question === null || (question.phase !== "asking" && question.phase !== "in use")) return;
    question.isForced = question.phase === "in use";
    question.phase = "stopping";
    this.redraw();
    const outcome = await stopTarget(question.target, STOP_WORDS[question.target.kind].verb, question.isForced);
    if (outcome.kind !== "stopped") {
      question.phase = outcome.kind === "in use" ? "in use" : "failed";
      question.detail = outcome.detail;
      this.redraw();
      return;
    }
    this.stopQuestion = null;
    await this.refresh();
  }

  askToUninstall(app: AppEntry): void {
    this.uninstallQuestion = { app, phase: "asking" };
  }

  dismissUninstall(): void {
    if (this.uninstallQuestion?.phase === "starting") return;
    this.uninstallQuestion = null;
  }

  /** Hand the removal to a chat: the question stays up until the shell has the chat's window open, or has told why
   *  it could not. Once a chat has it, the app's row says so until the app leaves the list. */
  async confirmUninstall(): Promise<void> {
    const question = this.uninstallQuestion;
    if (question === null || question.phase !== "asking") return;
    question.phase = "starting";
    this.redraw();
    const outcome = await this.host.startWithText(uninstallRequest(question.app));
    if (outcome.isOpened) this.uninstallStarted.add(question.app.name);
    this.uninstallQuestion = null;
    this.redraw();
  }
}

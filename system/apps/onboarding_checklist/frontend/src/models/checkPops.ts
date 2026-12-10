/**
 * Which items' checks pop in: an item the page has shown not done pops its check in when the page next shows it
 * done. The items shown not done are kept for the tab's session until their pop has played to its end, so one
 * outlasts the page being loaded again: the shell reloads an open checklist as the tour ends, and the page that
 * loads then is the first to show the tour's item done. Under reduced motion no pop plays, so none ends.
 */

import type { ChecklistItem } from "./ChecklistItems";

const STORAGE_KEY = "onboarding-checklist-items-awaiting-pop";

function loadAwaitingIds(): string[] {
  try {
    const parsed: unknown = JSON.parse(window.sessionStorage.getItem(STORAGE_KEY) ?? "[]");
    return Array.isArray(parsed) ? parsed.filter((id): id is string => typeof id === "string") : [];
  } catch (error) {
    console.warn("[onboarding-checklist] could not read the items awaiting their check's pop", error);
    return [];
  }
}

function saveAwaitingIds(ids: ReadonlySet<string>): void {
  try {
    window.sessionStorage.setItem(STORAGE_KEY, JSON.stringify([...ids]));
  } catch (error) {
    // A browser that refuses storage still pops a check within one load of the page.
    console.warn("[onboarding-checklist] could not keep the items awaiting their check's pop", error);
  }
}

export class CheckPops {
  /** The items shown not done whose pop has not played to its end since: what the session keeps. */
  private readonly awaitingIds = new Set(loadAwaitingIds());
  /** The items whose pop this page played, which keep the pop's class while the page stands. */
  private readonly playedIds = new Set<string>();

  /** The page shows these items. */
  noteShown(items: readonly ChecklistItem[]): void {
    let isAwaitingChanged = false;
    for (const item of items) {
      if (item.isDone) continue;
      this.playedIds.delete(item.id);
      if (this.awaitingIds.has(item.id)) continue;
      this.awaitingIds.add(item.id);
      isAwaitingChanged = true;
    }
    if (isAwaitingChanged) saveAwaitingIds(this.awaitingIds);
  }

  isPopping(item: ChecklistItem): boolean {
    return item.isDone && (this.awaitingIds.has(item.id) || this.playedIds.has(item.id));
  }

  /** The pop of the item's check played to its end. */
  notePopPlayed(itemId: string): void {
    if (!this.awaitingIds.delete(itemId)) return;
    this.playedIds.add(itemId);
    saveAwaitingIds(this.awaitingIds);
  }
}

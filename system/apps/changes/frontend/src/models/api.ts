/**
 * The Changes app's API (system/apps/changes/src/changes_app/server.py).
 */

import { requestJson } from "@imbue/workspace-ui/src/models/http";

export interface Viewer {
  key: string;
  is_owner: boolean;
}

export interface AppRow {
  app_id: string;
  name: string;
  group: string;
  is_removed: boolean;
  newest_at: number;
  has_icon: boolean;
}

export interface Asker {
  key: string;
  label: string;
}

export interface ChangeRow {
  change_id: string;
  commit: string;
  app_id: string;
  at: number;
  text: string;
  sentence: string;
  is_hidden: boolean;
  asker: Asker;
  is_edited: boolean;
}

export interface SeenMarker {
  commit: string;
  at: number;
}

export interface ChangesListing {
  viewer: Viewer;
  apps: AppRow[];
  changes: ChangeRow[];
  seen: Record<string, SeenMarker>;
  now: number;
}

export interface CommitDetail {
  commit: string;
  short_commit: string;
  message: string;
}

export function fetchListing(): Promise<ChangesListing> {
  return requestJson<ChangesListing>("GET", "/api/changes");
}

export function fetchCommit(commit: string): Promise<CommitDetail> {
  return requestJson<CommitDetail>("GET", `/api/commits/${encodeURIComponent(commit)}`);
}

export async function saveEdit(commit: string, appId: string, text: string, show: boolean): Promise<void> {
  await requestJson<unknown>("PUT", `/api/notes/${encodeURIComponent(commit)}`, { app_id: appId, text, show });
}

export async function markSeen(appId: string): Promise<void> {
  await requestJson<unknown>("POST", "/api/seen", { app_id: appId });
}

/** Marks an app seen with a request that survives the page closing. */
export function markSeenOnClose(appId: string): void {
  const body = new Blob([JSON.stringify({ app_id: appId })], { type: "application/json" });
  navigator.sendBeacon("/api/seen", body);
}

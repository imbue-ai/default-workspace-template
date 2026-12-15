// Whether the first run's provider page is still owed to the workspace's owner, as the shell's backend said when it
// served this page (`firstRunProviderAppInDocument`) and as the chat app last said since
// (`shell:first-run-provider-step`). While it is, the shell covers the desktop with that page
// (`views/FirstRunCover.ts`), holds the onboarding checklist and the show-around tour, and tells the embedding
// Imbue Studio chrome (`minds:first-run-provider-step`), which stays in the first run's cream meanwhile and, when
// the page ends, grows the workspace's color over the window; the page comes down under that color.

import { appOrigin } from "./pageUrl";
import type { AppRecord } from "./records";

/** Where the app that owes the page serves it, under its own origin. */
export const FIRST_RUN_PROVIDERS_PATH = "/?view=first-run";

/** The meta tag the shell's backend names the owing app in as it serves this page, when the page is owed then
 *  (``FIRST_RUN_PROVIDER_APP_META_TAG`` in server.py): a JSON object of the app's name, origin label and loopback URL. */
export const FIRST_RUN_PROVIDER_APP_META_TAG = "system-interface-first-run-provider-app";

/** The app the backend found owing the page as it served this document, or null: none was owing it, the backend
 *  could not tell in time (the app then says so itself, once a window of it has loaded), or there is no document. */
export function firstRunProviderAppInDocument(): Pick<AppRecord, "name" | "label" | "url"> | null {
  if (typeof document === "undefined") return null;
  const content = document.querySelector(`meta[name="${FIRST_RUN_PROVIDER_APP_META_TAG}"]`)?.getAttribute("content");
  if (content === null || content === undefined) return null;
  let named: unknown;
  try {
    named = JSON.parse(content);
  } catch {
    return null;
  }
  if (named === null || typeof named !== "object") return null;
  const { name, label, url } = named as Record<string, unknown>;
  return typeof name === "string" && typeof label === "string" && typeof url === "string"
    ? { name, label, url }
    : null;
}

/** The origin of the app `firstRunProviderAppInDocument` finds, for a shell at `host`, or null when it finds none
 *  or the app's origin does not parse. It is the origin a frame of that app reports the step under, so the app's
 *  own report changes nothing. */
export function firstRunProviderOriginInDocument(host: string, protocol: string): string | null {
  const app = firstRunProviderAppInDocument();
  if (app === null) return null;
  try {
    return new URL(appOrigin(app, host, protocol)).origin;
  } catch {
    return null;
  }
}

// The origin of the app that said the page is owed, or null while none is.
let pendingOrigin: string | null = null;

export function isFirstRunProviderStepPending(): boolean {
  return pendingOrigin !== null;
}

/** The query parameter that tells the page which client it is framed in. The cover is no window of the desktop and
 *  gets no handshake, so this is how the page can name the client when it reports itself shown and left. */
export const FIRST_RUN_CLIENT_PARAM = "client_id";

/** The page the cover frames for ``clientId``, or null while none is owed. */
export function firstRunProvidersUrl(clientId: string): string | null {
  if (pendingOrigin === null) return null;
  return `${pendingOrigin}${FIRST_RUN_PROVIDERS_PATH}&${FIRST_RUN_CLIENT_PARAM}=${encodeURIComponent(clientId)}`;
}

/** Take an app's word for it (`origin` is that app's own); answers whether that changed anything. */
export function setFirstRunProviderStep(isPending: boolean, origin: string): boolean {
  const next = isPending ? origin : null;
  if (next === pendingOrigin) return false;
  pendingOrigin = next;
  return true;
}

/** The embedding chrome, as the step's reports reach it. */
export interface FirstRunChrome {
  report: (isPending: boolean) => void;
  /** How long after the step's end the chrome's color covers the window. */
  coverMs: number;
  schedule: (run: () => void, delayMs: number) => void;
}

// Whether the chrome said it washes the step's end (`washesFirstRunExit`), so the page waits for its color.
let isExitWashed = false;
// Whether the page is waiting out the chrome's color to come down, so a repeated end is not reported twice.
let isTakingDown = false;
// Whether the step has ended on this page. The app finishes it for good, so a window of the app that says it is
// owed after that read its state before the end: one still loading under the cover as the owner left it.
let hasEnded = false;

/** The chrome said what it does with the step's end; one listening only now hears of a page already up, unless it
 * is already coming down. */
export function noteChromeWashesExit(isWashed: boolean, chrome: FirstRunChrome): void {
  isExitWashed = isWashed;
  if (pendingOrigin !== null && !isTakingDown) chrome.report(true);
}

/** Take the chat app's word for the step (`origin` is that app's own), tell the chrome, and redraw on a change.
 *  Once the step has ended here, the cover stays down whatever is said after. */
export function applyFirstRunProviderStep(
  isPending: boolean,
  origin: string,
  chrome: FirstRunChrome,
  redraw: () => void,
): void {
  if (isPending) {
    if (!hasEnded && setFirstRunProviderStep(true, origin)) {
      chrome.report(true);
      redraw();
    }
    return;
  }
  if (pendingOrigin === null || isTakingDown) return;
  hasEnded = true;
  chrome.report(false);
  const takeDown = (): void => {
    isTakingDown = false;
    if (setFirstRunProviderStep(false, origin)) redraw();
  };
  if (isExitWashed) {
    isTakingDown = true;
    chrome.schedule(takeDown, chrome.coverMs);
  } else {
    takeDown();
  }
}

/** Forget everything heard of the step, as on a page that has only just loaded. Test-only. */
export function resetFirstRunCoverForTesting(): void {
  pendingOrigin = null;
  isExitWashed = false;
  isTakingDown = false;
  hasEnded = false;
}

/**
 * Which client this page is, settled before the page builds anything that names one.
 *
 * A client is one person's view in one browser, so the page cannot name its own: the shell does, from the browser's
 * id and who is signed in (desktop-interface contracts.md section 1). The page posts its arrival as its script
 * starts, and the answer names the client. An arrival the shell could not record (a state file it cannot write)
 * still leaves the page a client: the shell names it without recording anything, asked until it answers. Nothing
 * of the page is drawn before then, so each ask that goes unanswered is told to the caller, which says so on screen.
 */

import { ReconnectBackoff } from "@imbue/workspace-ui/src/models/backoff";

import type { ClientArrival } from "./records";

export interface BrowserRoutes {
  arriveBrowser(browserId: string): Promise<ClientArrival>;
  fetchClientOfBrowser(browserId: string): Promise<string>;
}

export interface OwnClient {
  readonly clientId: string;
  /** The page's arrival: the first call answers the one posted as the page loaded, each later one arrives again. */
  readonly arrive: () => Promise<ClientArrival>;
}

export async function settleOwnClient(
  browserId: string,
  routes: BrowserRoutes,
  wait: (delayMs: number) => Promise<void>,
  onUnanswered: () => void,
): Promise<OwnClient> {
  const posted = routes.arriveBrowser(browserId);
  let unclaimed: Promise<ClientArrival> | null = posted;
  const arrive = (): Promise<ClientArrival> => {
    const claimed = unclaimed;
    unclaimed = null;
    return claimed ?? routes.arriveBrowser(browserId);
  };
  try {
    return { clientId: (await posted).client_id, arrive };
  } catch (error) {
    console.warn("[si] the arrival failed; asking the shell which client this page is", error);
  }
  return { clientId: await clientOfBrowser(browserId, routes, wait, onUnanswered), arrive };
}

async function clientOfBrowser(
  browserId: string,
  routes: BrowserRoutes,
  wait: (delayMs: number) => Promise<void>,
  onUnanswered: () => void,
): Promise<string> {
  const backoff = new ReconnectBackoff();
  for (;;) {
    try {
      return await routes.fetchClientOfBrowser(browserId);
    } catch (error) {
      console.warn("[si] the shell did not say which client this page is; asking again", error);
      onUnanswered();
      await wait(backoff.nextDelay());
    }
  }
}

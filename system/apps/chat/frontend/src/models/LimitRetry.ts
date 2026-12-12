/**
 * A chat's usage-limit retry (``/api/chats/<id>/limit-retry``): the messages a usage limit refused, sent by the
 * chat app itself once the limit resets, whether or not a page is open then. Whether one is armed comes back on
 * the chat's snapshot (``active_agent.limit_retry``); kept here is only how this page's own request is going.
 */

import m from "mithril";
import { apiUrl } from "@imbue/workspace-ui/src/base-path";
import { describeRequestError } from "@imbue/workspace-ui/src/models/request-error";

// Keyed by the failed turn's event id.
const requestsInFlight = new Set<string>();
const requestErrors = new Map<string, string>();

export function isLimitRetryRequestInFlight(failedEventId: string): boolean {
  return requestsInFlight.has(failedEventId);
}

/** Why this page's last request to arm or call off the failure's retry failed; null when it did not. */
export function limitRetryRequestError(failedEventId: string): string | null {
  return requestErrors.get(failedEventId) ?? null;
}

async function track(failedEventId: string, request: () => Promise<unknown>): Promise<void> {
  if (requestsInFlight.has(failedEventId)) return;
  requestsInFlight.add(failedEventId);
  requestErrors.delete(failedEventId);
  m.redraw();
  try {
    await request();
  } catch (error) {
    requestErrors.set(failedEventId, describeRequestError(error));
  } finally {
    requestsInFlight.delete(failedEventId);
    m.redraw();
  }
}

/** Have the chat app send the messages the failure refused once its limit resets. */
export function armLimitRetry(chatId: string, failedEventId: string): Promise<void> {
  return track(failedEventId, () =>
    m.request({
      method: "PUT",
      url: apiUrl("/api/chats/:chatId/limit-retry"),
      params: { chatId },
      body: { failed_event_id: failedEventId },
    }),
  );
}

/** Call the chat's armed retry off. */
export function disarmLimitRetry(chatId: string, failedEventId: string): Promise<void> {
  return track(failedEventId, () =>
    m.request({ method: "DELETE", url: apiUrl("/api/chats/:chatId/limit-retry"), params: { chatId } }),
  );
}

/**
 * Exponential reconnect backoff with a cap and jitter.
 *
 * Used by the WebSocket and SSE reconnect paths so a down backend is retried
 * with growing delays instead of a fixed
 * hammering interval. Jitter spreads reconnects across clients so a backend
 * restart does not trigger a synchronized thundering herd.
 */

export const RECONNECT_BASE_MS = 1000;
export const RECONNECT_CAP_MS = 30000;
/** How long after a ``resume`` a loss still counts as the time away's. A later one is the server's or the network's,
 *  and backs off as ever. */
export const RESUME_WINDOW_MS = 10_000;
const JITTER_RATIO = 0.2;

/**
 * Delay in ms for a given 0-based consecutive-failure count: base * 2^attempt,
 * capped at RECONNECT_CAP_MS, then perturbed by +/-JITTER_RATIO. `random` is
 * injectable so tests can pin the jitter.
 */
export function computeBackoffDelay(attempt: number, random: () => number = Math.random): number {
  const exponential = RECONNECT_BASE_MS * 2 ** attempt;
  const capped = Math.min(exponential, RECONNECT_CAP_MS);
  const jitter = capped * JITTER_RATIO * (random() * 2 - 1);
  return Math.max(0, Math.round(capped + jitter));
}

/**
 * Stateful per-connection backoff. `nextDelay` returns the delay for the
 * current attempt and advances the counter; `reset` returns to the base delay
 * and should be called once a connection succeeds.
 */
export class ReconnectBackoff {
  private attempt = 0;
  private immediateUntil = 0;

  constructor(private readonly random: () => number = Math.random) {}

  nextDelay(): number {
    const isImmediate = Date.now() < this.immediateUntil;
    this.immediateUntil = 0;
    if (isImmediate) return 0;
    const delay = computeBackoffDelay(this.attempt, this.random);
    this.attempt += 1;
    return delay;
  }

  reset(): void {
    this.attempt = 0;
    this.immediateUntil = 0;
  }

  /** Start over, and let the next retry go at once if it comes soon. For a page back in sight: a phone closes a
   *  page's connections while it is away and reports the loss just after the return, which says nothing about the
   *  server. */
  resume(): void {
    this.attempt = 0;
    this.immediateUntil = Date.now() + RESUME_WINDOW_MS;
  }
}

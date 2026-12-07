/** Whether this viewer's input may flow right now, and a bounded wait for the moment it may
 *  (docs/system/specs/screen/spec.md section 14). The phone bar's Send asks before it types: a press made while the
 *  Screen is still being reached (a socket the phone's browser let die in the background, a lease another of the
 *  owner's sessions still holds) would otherwise drop its keys on the floor and say nothing. The composition in
 *  ``index.ts`` reports the state on every render; this is the gate over it. */

import type { Scheduler } from "./scheduler";

/** How long a Send waits for input to flow before it gives up and keeps its text. */
export const SEND_WAIT_MS = 5000;

export class InputReadiness {
  private isReady = false;
  private waiters: Array<(isReady: boolean) => void> = [];

  constructor(
    private readonly scheduler: Scheduler,
    private readonly timeoutMs: number,
  ) {}

  /** Whether keys sent now reach the Screen. */
  get isInputReady(): boolean {
    return this.isReady;
  }

  /** The composition says whether input may flow; everyone waiting is answered on the first yes. */
  set(isReady: boolean): void {
    this.isReady = isReady;
    if (!isReady) return;
    for (const settle of this.waiters.splice(0)) settle(true);
  }

  /** Resolves true once input may flow (at once when it may now), or false after the bound. */
  untilReady(): Promise<boolean> {
    if (this.isReady) return Promise.resolve(true);
    return new Promise((resolve) => {
      const settle = (isReady: boolean) => {
        this.scheduler.clearTimeout(timer);
        this.waiters = this.waiters.filter((waiter) => waiter !== settle);
        resolve(isReady);
      };
      const timer = this.scheduler.setTimeout(() => settle(false), this.timeoutMs);
      this.waiters.push(settle);
    });
  }
}

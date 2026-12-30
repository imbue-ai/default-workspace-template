/**
 * Calls ``onSilent`` once a connection has said nothing for as long as it was given.
 *
 * Judged on the wall clock as well as by a timer: a phone's timers stand still while it sleeps, so a page that comes
 * back into sight asks (``checkNow``) rather than waiting out what was left of the timer.
 */
export class SilenceDeadline {
  private timer: ReturnType<typeof setTimeout> | null = null;
  private dueAt = 0;

  constructor(private readonly onSilent: () => void) {}

  /** Something was heard, or asked: the next word is due within ``limitMs``. */
  expectWithin(limitMs: number): void {
    this.clear();
    this.dueAt = Date.now() + limitMs;
    this.timer = setTimeout(() => this.expire(), limitMs);
  }

  checkNow(): void {
    if (this.timer !== null && Date.now() >= this.dueAt) this.expire();
  }

  clear(): void {
    if (this.timer !== null) clearTimeout(this.timer);
    this.timer = null;
  }

  private expire(): void {
    this.clear();
    this.onSilent();
  }
}

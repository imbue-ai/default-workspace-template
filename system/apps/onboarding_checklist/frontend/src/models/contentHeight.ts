/**
 * The page's word on how tall its content is (``shell:content-height``), so the shell can fit the checklist's
 * window to its list: said once the shell has greeted the page and whenever the height changes after, never the
 * same height twice in a row, and never before there is a height to say.
 */

export class ContentHeightReporter {
  private isGreeted = false;
  private height: number | null = null;
  private lastSaid: number | null = null;

  constructor(private readonly say: (height: number) => void) {}

  /** The shell greeted the page (``shell:handshake``): a shell that greets it again is told again. */
  noteGreeted(): void {
    this.isGreeted = true;
    this.lastSaid = null;
    this.sayIfChanged();
  }

  /** The content measured ``height`` pixels. */
  noteHeight(height: number): void {
    this.height = Math.ceil(height);
    this.sayIfChanged();
  }

  private sayIfChanged(): void {
    if (!this.isGreeted || this.height === null || this.height <= 0 || this.height === this.lastSaid) return;
    this.lastSaid = this.height;
    this.say(this.height);
  }
}

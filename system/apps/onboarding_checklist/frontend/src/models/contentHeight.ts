/**
 * The page's word on how tall its content is and the width it measured that at (``shell:content-height``), so the
 * shell can fit the checklist's window to its list: said once the shell has greeted the page and whenever either
 * changes after, never the same twice in a row, and never before there is a size to say. The width lets the shell
 * tell the list changing (a new height at the same width) from the list rewrapping to a new width: only the first
 * undoes a height the user set by resizing the window.
 */

/** A size the content measured, its height rounded up to whole pixels. */
interface ContentSize {
  readonly height: number;
  readonly width: number;
}

export class ContentHeightReporter {
  private isGreeted = false;
  private measured: ContentSize | null = null;
  private lastSaid: ContentSize | null = null;

  constructor(private readonly say: (height: number, width: number) => void) {}

  /** The shell greeted the page (``shell:handshake``): a shell that greets it again is told again. */
  noteGreeted(): void {
    this.isGreeted = true;
    this.lastSaid = null;
    this.sayIfChanged();
  }

  /** The content measured ``height`` pixels tall at ``width`` pixels wide. */
  noteSize(height: number, width: number): void {
    this.measured = { height: Math.ceil(height), width };
    this.sayIfChanged();
  }

  private sayIfChanged(): void {
    const measured = this.measured;
    if (!this.isGreeted || measured === null || measured.height <= 0 || measured.width <= 0) return;
    if (measured.height === this.lastSaid?.height && measured.width === this.lastSaid.width) return;
    this.lastSaid = measured;
    this.say(measured.height, measured.width);
  }
}

/**
 * Which items the page has said it shows done, for the shell's activity log: each done item is reported the first
 * time this load of the page shows it done, whether it was done when the page loaded or turned done while the page
 * was open. A page loaded again reports its done items again, so an item that turned done while the checklist was
 * closed is reported the next time it is shown; whoever reads the log takes an item's first report.
 */

import type { ChecklistItem } from "./ChecklistItems";

export class DoneReports {
  private readonly reportedIds = new Set<string>();

  noteShown(items: readonly ChecklistItem[], report: (itemId: string) => void): void {
    for (const item of items) {
      if (!item.isDone || this.reportedIds.has(item.id)) continue;
      this.reportedIds.add(item.id);
      report(item.id);
    }
  }
}

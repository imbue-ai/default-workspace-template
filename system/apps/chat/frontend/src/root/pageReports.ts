/**
 * What the chat root's nested pages last said of one thing, yes or no, and what the root tells the shell of it.
 *
 * Some of a page's reports the shell keeps as the page's last word: whether an agent is working with it
 * (``shell:agent-working``), whether it holds the workspace's avatar out of sight (``shell:avatar-hold``). The shell
 * hears every nested page as the root, one frame, so the root keeps each page's last word itself and says one thing:
 * yes while any page it holds says yes. A page that goes away takes its word with it.
 */

export interface PageReports<Page> {
  /** What ``page`` now says. */
  note(page: Page, isYes: boolean): void;
  /** ``page`` is gone, or is a fresh page that has said nothing yet. */
  forget(page: Page): void;
  /** Whether any page's last word is yes. */
  isAnyYes(): boolean;
}

/** Reports that tell ``onChange`` each time the pages together change their answer, starting from no. */
export function makePageReports<Page>(onChange: (isAnyYes: boolean) => void): PageReports<Page> {
  const saying = new Set<Page>();
  let wasAnyYes = false;
  const tell = (): void => {
    const isAnyYes = saying.size > 0;
    if (isAnyYes === wasAnyYes) return;
    wasAnyYes = isAnyYes;
    onChange(isAnyYes);
  };
  return {
    note: (page, isYes) => {
      if (isYes) saying.add(page);
      else saying.delete(page);
      tell();
    },
    forget: (page) => {
      saying.delete(page);
      tell();
    },
    isAnyYes: () => saying.size > 0,
  };
}

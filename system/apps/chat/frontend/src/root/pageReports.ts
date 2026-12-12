/**
 * What the chat root's nested pages last said of one thing, yes or no, and what the root tells the shell of it.
 *
 * Some of a page's reports the shell keeps as the page's last word: whether an agent is working with it
 * (``shell:agent-working``), whether it holds the workspace's avatar out of sight (``shell:avatar-hold``). The shell
 * hears every nested page as the root, one frame, so the root keeps each page's last word itself and says one thing:
 * yes while any page it holds says yes. A page that goes away takes its word with it. The root's first word is told
 * whatever it says, as soon as a page has said anything, since the shell may wait to hear one.
 */

export interface PageReports<Page> {
  /** What ``page`` now says. */
  note(page: Page, isYes: boolean): void;
  /** ``page`` is gone, or is a fresh page that has said nothing yet. */
  forget(page: Page): void;
  /** What the root last told for its pages; null until a page has said anything. */
  told(): boolean | null;
}

/** Reports that tell ``onChange`` the pages' first answer once one has spoken, and then each time they together
 *  change it. */
export function makePageReports<Page>(onChange: (isAnyYes: boolean) => void): PageReports<Page> {
  const saying = new Set<Page>();
  let told: boolean | null = null;
  const tell = (): void => {
    const isAnyYes = saying.size > 0;
    if (isAnyYes === told) return;
    told = isAnyYes;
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
      if (told !== null) tell();
    },
    told: () => told,
  };
}

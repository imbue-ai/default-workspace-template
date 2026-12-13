# Long lists and scrolling

## Contents

- "Not found" is not "not there"
- Which kind of list it is
- Working a virtualized list
- Scrolling the pane you meant

## "Not found" is not "not there"

The most expensive mistake on this tool. On a **virtualized** list only the
visible rows exist in the DOM, so `find` and `snapshot` genuinely cannot see
the rest. An agent that searches, gets `No matches found`, and reports "there
are only 25 items" is wrong, and confidently so. If a list scrolls, the only
way to know what is in it is to scroll to the end.

## Which kind of list it is

Check before trusting any count:

```bash
playwright-cli -s=<name> eval "() => document.querySelectorAll('[role=row],li,tr,a').length"
playwright-cli -s=<name> mousewheel 0 800
playwright-cli -s=<name> eval "() => document.querySelectorAll('[role=row],li,tr,a').length"
```

- **Count flat, content changed**: virtualized. Rows are recycled; `find` only
  ever sees the current window. Scroll to the end.
- **Count grew**: infinite scroll. New rows are appended, usually after a
  network fetch, so give it a moment before searching again.
- **Count already large, barely moved**: an ordinary long page. One scroll to
  the bottom does it.

## Working a virtualized list

`hover` a row inside it, so the wheel lands on the right container, then
repeat `mousewheel 0 800` and `find`. Expect roughly 20 rows per 800px. **You
are at the bottom when the visible rows stop advancing between wheels, not
when `find` fails.**

```bash
playwright-cli -s=browser-1 hover e12                  # put the wheel over the list
playwright-cli -s=browser-1 mousewheel 0 800
playwright-cli -s=browser-1 find "the thing you want"  # repeat until rows stop advancing
```

## Scrolling the pane you meant

`mousewheel` scrolls at the **last mouse position, which defaults to (0,0)**,
the top-left corner. On a two-pane layout that is the sidebar, so you can
scroll and see nothing move. `hover <ref>` inside the pane you mean first. If a
scroll appears to do nothing, this is the first thing to check.

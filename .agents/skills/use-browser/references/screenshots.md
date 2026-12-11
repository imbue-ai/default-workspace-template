# When a screenshot is worth it

Take a **screenshot** only when the accessibility tree cannot answer the
question:

- the content is a **canvas, chart, map, video or PDF viewer**: there is no
  tree to read;
- the question is **visual**: is this button disabled, is the row highlighted,
  did the layout break;
- the snapshot is **empty or nonsense** but the page clearly rendered;
- you are **stuck**: two attempts failed and the text does not tell you why.

Do not screenshot to check a page loaded: the per-command snapshot already
gives its URL and title.

`playwright-cli screenshot` renders the page itself and needs no window in
front. A screenshot of the **Screen** (`uv run --no-sync screen shot`) shows
whatever is frontmost on the desktop, which is not the browser unless you
raised it: `uv run --no-sync screen windows` lists the X windows, and
`uv run --no-sync screen activate <id>` brings Chromium's to the front first.

# What a UI sketch holds

A sketch is the app's real page, shown inside the mock frame before the real
routes exist, for the user to react to the look and feel.

## Contents

- The page's files
- What the sketch's script answers
- What the page shows
- What to tell the user

## The page's files

The page is the files under `system/apps/<package>/src/<package>/assets/`.
The scaffolded `runner.py` puts them into the page and serves that directory
at `/assets/`, so you never edit `runner.py` for the page:

| File | What it is |
|---|---|
| `page.html` | The markup of the page's body |
| `page.css` | Its stylesheet |
| `page.js` | Its script, a module |
| `sketch.js` | The sketch's script: made-up data, and what each route answers from it |
| `sketch_routes.js` | What `sketch.js` answers through. Never edit it |

Anything else the page loads (an image, another module) goes beside them and
is asked for at `/assets/<file>`. A change to these files shows on the next
load, with no restart.

**The user's own data is never put beside the code.** A `sample.json` you
were handed holds their real records, and everything under the app's directory
is committed. Copy it to `data/.apps/<name>/sketch-data/sample.json`: while the
app is a sketch it is served at `/assets/sketch-data/sample.json`, and it is
deleted once the sketch comes down. The sketch's script starts loading it and
answers from it in each handler. It never waits for it at the top of the
script: the page's script does not wait for that, so its first calls would
reach the app before the sketch answers them.

```js
const sample = fetch("/assets/sketch-data/sample.json").then((response) => response.json());

answerRoutes({
  "GET /api/stories": async () => ({ stories: (await sample).stories }),
});
```

**`page.js` is written once, as the real app's.** It gets and changes data
only by calling the routes the contract names, with `fetch`, and reads only
the fields the contract names. It holds no made-up data and nothing that
knows it is a sketch. When the real routes are ready the sketch's two scripts
are deleted and this same page talks to them.

## What the sketch's script answers

`sketch.js` holds the placeholder data and answers each route the page calls,
as the contract says that route answers: the same status and the same shape.

```js
import { answerRoutes, respond } from "./sketch_routes.js";

const items = [{ id: "1", title: "Dune", done: false }];

answerRoutes({
  "GET /api/items": ({ query }) => {
    const wanted = query.get("done");
    return { items: wanted === null ? items : items.filter((item) => String(item.done) === wanted) };
  },
  "POST /api/items": ({ body }) => {
    if (!body.title?.trim()) return respond(400, { detail: "a title is needed" });
    const item = { id: String(items.length + 1), title: body.title.trim(), done: false };
    items.unshift(item);
    return respond(201, item);
  },
  "DELETE /api/items/{id}": ({ params }) => {
    const index = items.findIndex((item) => item.id === params.id);
    return index < 0 ? respond(404, { detail: "no such item" }) : items.splice(index, 1)[0];
  },
});
```

A handler is given the path's `params` (an object), the `query` (a
`URLSearchParams`, read with `query.get("<name>")`) and the request's parsed
JSON `body`. What it returns is answered with status 200, and
`respond(status, value)` answers another status.

- **Placeholder data covers the shapes the real app will show**, including an
  empty state and a busy or overflowing one. Render the `sample.json` if you
  were handed one, from its copy under the app's data directory.
- **Every kind of record the ask involves.** A kind with no real example in
  the sample is shown with a made-up one.
- **Nothing real happens.** A handler changes only the data in the page:
  nothing is fetched from outside, stored or sent.

## What the page shows

- **A page, not a picture.** Never draw the screen as an image (an SVG, a PNG,
  a generated image) in place of the page: a picture cannot be clicked, so it
  shows none of the interactions the user is judging. Only when the user asks
  for images, show them in the chat (the `show-files-in-chat` skill) and loop
  on them like any mock; once they settle on a look, build the page from it
  and show that.
- **Working or plainly not built, never half-working.** A sketch that seems to
  work but does not quite is what confuses users. Every control whose route
  the contract names works, through `sketch.js`. A control you show for
  something the contract does not hold yet is marked `data-not-built` and
  given no behaviour: the frame labels it "Not built yet" while the pointer
  rests on it, and answers a click on it by the click. Before the app is
  real, each one is wired to a route or taken off the page.
- **Readable on a phone, without a phone design.** The user may open the
  sketch on a phone. Keep the layout fluid: no fixed page width, rows that
  wrap, tables and wide content that scroll inside their own box. One
  `@media (max-width: 500px)` rule for whatever still crowds is enough; do not
  design a separate phone layout unless the user asks for one.

## What to tell the user

The frame says nothing about what is real, so the message that presents the
sketch does. It carries, in this order:

1. **What is made up and what is not built yet**: one plain sentence in the
   user's terms naming whether the content is made up or a sample of their
   real data (and how much of it), which kinds of record are made up, that
   nothing is saved yet, and which controls are not built ("Showing 20 of
   your emails as a sample; the newsletter is made up, nothing you change is
   kept yet, and archive isn't built.").
2. **The assumptions that shaped it**, three at most, worded as your choices.
3. **That the real version is being built**, in one line and in the ask's
   terms: "While you look at this, I'm building the real version; it will
   take this sketch's place when it's ready."
4. **For an app that will be held** (SKILL.md's step 6), that they stay on
   the sketch until they say to switch, and why: "It sends real email, so
   I'll keep you on the sketch until you say to switch."
5. **The one question** `fetch-process-show` handed over when it doubted the
   data's content, in plain words ("I've left out automated emails; that may
   not be what you want. Should they be in?").
6. **The buttons under the sketch**, in one line: "Looks good" when it is
   right, or tell you what to change.

A design-first sketch leaves out 3 and 4: nothing is being built behind it.
A later round says what is not real again only when that has changed.

# The contract

The contract is what the real app will serve and store, written before
anything is scaffolded. It is the worker's whole brief and what you later wire
the page to, so the two halves meet without either of you reading the other's
code.

Write it to `data/.tasks/build-app/<name>/contract.md` and pass that path to
`app_build.py start`. That file stays the whole contract: each later change is
appended to it by `app_build.py amend`.

## What it holds

- **Each route**: its method and path, what it takes, what it answers, and
  what it answers when it refuses.
- **Each record**: its fields, with the type of each and which the app fills
  in itself (an id, a timestamp).
- **Where state is stored**: what is kept and what a fresh app starts with.
  Say when a store is the user's only copy of something.
- **The defaults you chose** for what the user did not say: one user or
  several, starting empty or seeded, what is kept and for how long.
- **For fetched data**: what is fetched and from where, how each record is
  processed, the shape of `sample.json`, and that the raw payload and a
  reference to its source are kept with each record.
- **What is metered**, when the real processing calls a model or a paid API
  for each record.
- **Whether the app acts on the user's real accounts** (sends, posts,
  deletes), and through which route.

It holds nothing about the page: no layout, colors or wording. The sketch is
yours, and the worker never sees it.

## How long it is

As long as one screen. State each route and record once, exactly, and leave
out how to build them: code layout, libraries and file names are the worker's
decisions.

```markdown
# Contract: reading-list

A list of things to read, for one person, starting empty.

## Records

An item: `id` (the app's), `title` (text, required), `url` (text, optional),
`added_at` (the app's, ISO time), `done` (true or false, starts false).

## Routes

- `GET /api/items`: every item, newest first.
- `POST /api/items` with `title` and optionally `url`: adds an item and
  answers it. 400 when `title` is blank.
- `POST /api/items/{id}/done` with `done`: marks an item read or unread and
  answers it. 404 for an unknown id.
- `DELETE /api/items/{id}`: removes an item. 404 for an unknown id.

## State

The items, in one file under the app's data directory. It is the user's only
copy, so nothing ever trims it.
```

## Keeping it true

Write the contract with the sketch in mind, and draw the sketch to the
contract: a field the page shows is a field the contract names. When you find
one missing while drawing, or the user's reaction changes what is stored,
fetched or served, that is a change to the contract. Send it with
`app_build.py amend`, never by editing the file and never in a message of
your own: `amend` is what tells the worker and what the later harden pass
reads.

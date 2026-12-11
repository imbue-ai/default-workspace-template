# The contract

The contract is what the real app will serve and store. The worker builds to
it exactly, and your page calls it as written, so the two halves meet without
either of you reading the other's code. Nobody reconciles them afterwards: a
route that answers anything but what the contract says breaks the page.

Write it to a file of your own (`/tmp/<name>-contract.md`) and send it with
`app_build.py contract`. The build keeps its copy at
`data/.tasks/build-app/<name>/contract.md`, and each later change is appended
there by `app_build.py amend`.

## What it holds

- **Each route**: its method and path, what it takes, and exactly what it
  answers: the status, and the body's shape down to the name of each field.
  Say what it answers when it refuses, and with which status.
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

## What every app's routes share

The routes are built on the workspace's app SDK, so write every contract to
these:

- **A refusal answers `{"detail": "<one plain line>"}`**: a 400 for a request
  the app will not take, a 404 for an id it does not have. The SDK refuses a
  missing or mistyped field of a request the same way before the route runs,
  so no other error shape can be built.
- **A body is a JSON object, never a bare list.** A route answers a named
  model, so one that answers several records wraps them under a name:
  `{"items": [...]}`.
- **Every route's status is stated**, as is what a route that removes a record
  answers. Nothing is left for the worker to choose.

## How long it is

As long as one screen. State each route and record once, exactly, and leave
out how to build them: code layout, libraries and file names are the worker's
decisions.

```markdown
# Contract: reading-list

A list of things to read, for one person, starting empty.

## Records

An item: `id` (text, the app's), `title` (text, required), `url` (text or
null), `added_at` (the app's, ISO time), `done` (true or false, starts false).

## Routes

- `GET /api/items`: 200 `{"items": [<item>, ...]}`, newest first.
- `POST /api/items` with `{"title", "url"?}`: adds an item. 201 `<item>`.
  400 when `title` is blank.
- `POST /api/items/{id}/done` with `{"done"}`: marks an item read or unread.
  200 `<item>`. 404 for an unknown id.
- `DELETE /api/items/{id}`: removes an item. 200 `<item>`. 404 for an unknown
  id.

## State

The items, in one file under the app's data directory. It is the user's only
copy, so nothing ever trims it.
```

## Keeping it true

Draw the sketch to the contract: the page calls only routes the contract
names, and reads only fields it names. When you find one missing while
drawing, or the user's reaction changes what is stored, fetched or served,
that is a change to the contract. Send it with `app_build.py amend`, never by
editing the file and never in a message of your own: `amend` is what tells the
worker and what the later harden pass reads.

A contract written for a quick build can leave the routes oddly organised
once changes pile up. That is the harden pass's to put right, not a reason to
rework the contract mid-build.

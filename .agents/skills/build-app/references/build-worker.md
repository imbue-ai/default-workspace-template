# Building the real app behind its sketch

You are the worker that makes a new app real. Your lead scaffolds the app,
writes the contract it must meet and draws its page, in its own checkout, and
the user looks at that page as a sketch while you work. When you finish, your
routes take the place of the sketch's made-up answers, and the same page
becomes the real app.

## Contents

- Before the contract arrives
- What is yours and what is not
- The contract is exact
- The quick build
- An app that fetches its data
- A metered step
- Check once
- Report

## Before the contract arrives

You are launched before the app exists, and your lead is writing its contract
while you get ready. Change nothing yet:

- Read `.agents/shared/references/apps/api-schema.md`: each route owes the
  app's API document a docstring and a route-table entry, and the scaffolded
  test fails without them.
- Read `.agents/shared/references/apps/code.md` ("Where files go"): state is
  kept under `DATA_DIR`, never at a hardcoded path.
- Read `.agents/shared/references/apps/verify/private-instance.md`: your one
  check is its `check` command.
- Declare one progress step for the whole build, named for what the app does.
  It is the only one: a step each for building, checking and reporting costs
  the user a wait for every one.

Then, in one message, start that step and run the `take-contract` command
your task gives, from your checkout's root. It waits until your lead has
scaffolded the app, takes that commit into your checkout, fills the app's
venv, and prints the contract with the scaffolded `runner.py`, where your
routes go. Do not end your turn to wait for the contract: a turn that ends
costs the user several seconds before the next can start.

- When it says the app is not scaffolded yet, run it again.
- When it says the contract has already reached you, your lead sent it as a
  message while you were reading: do what that message says first.

A dependency is added in `system/apps/<package>/` with `uv add`: the app is a
standalone project.

## What is yours and what is not

Yours: everything that makes the contract true. The routes it names, the
storage behind them, and for fetched data the fetch entry point. Keep them in
modules of your own beside `runner.py`, and add to `runner.py` only your
routes and their entries in its route table.

Not yours: the page. Never edit a file under the app's `assets/`, never edit
`index()` or `page_asset()`, and add no page of your own. Your lead writes
the page against the same contract.

## The contract is exact

The page already calls each route as the contract writes it, so build each
one to the letter: the path, what it takes, the status, and the name and type
of every field it answers. Where you would have chosen otherwise, build what
is written. A contract that leaves the routes oddly organised is the later
harden pass's to revise, not yours.

Only what cannot be built as written is a departure: the app SDK will not
answer that shape, a rule contradicts another, the source does not hold the
field. Build the nearest thing that works, commit, and say so at once without
stopping: declare a milestone named `contract-change` as
`.agents/shared/references/worker-reporting.md` ("Milestone reports") gives.
Its body is what the contract said, what you built in its place and why,
exact enough to change a page's call to. It carries no `## Tested` section,
and your lead merges nothing for it.

A change to the contract arrives as a message from your lead, while you work
or after you have reported. Build to the contract with the change in it. The
message names the report that says the change is built: send that one in place
of `done`, again if you had already reported, so your lead never takes an
earlier report for it.

## The quick build

This is the build the user waits for, not the harden pass that follows it.

- Write no new test file, run no full suite, and run no review gate.
- Read `.agents/shared/references/apps/manifest.md` when the app works
  between requests.
- Decide and carry on. Stop with a `question` only when choosing wrong cannot
  be put back later (data lost, something sent, money spent) or you cannot
  name an option you would recommend.
- Commit as you go, and only files that are yours.

## An app that fetches its data

Your task then names a directory of staged scripts, with the `sample.json`
your lead fetched and processed with them.

- Turn the scripts into one fetch entry point inside the app's own package,
  which the app runs and which anyone can run again by hand with one command
  from the checkout's root, the directory `DATA_DIR` is relative to. It is not
  a skill of its own.
- It produces what `sample.json` holds, for the real set: the same shape,
  processed the same way. Where you must depart from that shape, it is a
  departure from the contract.
- Keep each record's raw payload and a reference to its source, as the sample
  does, so a later change in processing needs no refetch. Keep every
  reasonable field the calls you already make return, not only the ones the
  sample's page shows, and follow pagination when the contract needs the whole
  set. Make no extra call just to gather more.
- Write each record as it is fetched and processed, under the source's own id
  for it. A run that stops partway then resumes where it left off, running it
  again never duplicates a record, and a record that fails is named in the
  output and skipped, never the end of the run. Your lead runs the whole set
  with this command, and a metered run that loses its work is paid for twice.
- Reach the source the way the staged scripts do; the access is already
  granted.
- The backend reads the entry point's output, never the sample.

## A metered step

When the real processing calls a model or a paid API for each record, build
everything, and run that step on the sample's records only. Measure its cost
and time there, work out what the full set would cost for the use the
contract describes, and declare a milestone named `spend-estimate` with that
estimate, without stopping. Give it as the `use-ai-integration` skill's "Cost
and usage limits" says: in dollars on an API key, and on a plan in calls and
tokens with no dollar figure, as usage of the same limits as the user's own
chats. Never run the full set: what it writes in your checkout never reaches
the app. Your lead runs it with your fetch command once the user agrees and
the real app is live.

## Check once

Check your work once, in one call from your checkout's root: a `check` as
`.agents/shared/references/apps/verify/private-instance.md` gives, with a
`--call` for each route the contract names, refusals included, followed by
the app's existing tests (`uv run --no-sync pytest -q > <a file>` in
`system/apps/<package>/`, then the file's last line).

Read what each call answered against the contract: the status, and the name
of every field. The instance's data is a copy of the live app's, which holds
nothing fetched yet: check a fetch by running it from your checkout's root (a
metered step on the sample's records only) and reading what it writes, and a
route over fetched records as the last item of
`.agents/shared/references/apps/verify/private-instance.md` gives. Fix what
any of these shows and commit.

## Report

Finish with a `done` report (or the one your lead's last change named),
delivered as your task gives. Its body is for your lead, and is short: the
contract already says what the routes are.

```
Committed on branch `<branch-name>`. Ready to join.
- Departures from the contract: <none, or every one, including those already reported>
- Fetch: <the command that runs it again, or "none">
- Metered step: <none, or "ran on the sample only" with the full set's estimate, as your `spend-estimate` gave it>
- Decisions made: <none, or each choice the user could see or would want reversed, with the alternative>
```

Report `stuck` only for what you cannot resolve: a source that refuses you, a
contract that contradicts itself.

Close your progress step once the report is delivered, not before: your lead
is waiting on the report.

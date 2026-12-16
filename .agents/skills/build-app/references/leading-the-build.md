# Leading the build

Your side of the real build, from the moment `app_build.py launch` returns to
the moment the real app is on the user's screen. The worker's side is
`build-worker.md`, which its task has it read; assume it follows it.

`APP_BUILD` stands for
`uv run --no-sync .agents/skills/build-app/python/build_app_skill/app_build.py`
and `MOCK_FRAME` for
`uv run --no-sync .agents/skills/build-app/python/build_app_skill/mock_frame.py`.

## Contents

- The wait and the worker's names
- A change to the contract
- A redirect of the basic idea
- The worker's reports
- Going real
- Held or not
- After the swap
- A worker that is stuck or dead
- When the launch fails
- A dropped idea

## The wait and the worker's names

`launch` armed your wait for the worker's reports. Each report arrives in your
chat as a message that starts your next turn. Before you act on the first,
read `.agents/shared/references/lead-proxy.md`: it has how a report is read,
how a gate is answered, and what each exit code of the wait means. After every
report but `done` or `stuck`, arm the wait again and end the turn:

```bash
python3 system/scripts/workspace_bare_scripts/run_in_background.py --description "Build the real app" --waiter -- \
    uv run --no-sync .agents/skills/build-app/python/build_app_skill/app_build.py wait --app <name>
```

Never sleep on the worker, and never poll its reports.

The names `lead-proxy.md` asks for:

| What | Value |
|---|---|
| Worker name | `build-<name>` (after a relaunch `build-<name>-2`, and so on) |
| Worker branch | `mngr/<worker name>` |
| Task file | `data/.tasks/build-app/<name>/<worker name>/task.md` |
| Reports dir | `reports/` beside the task file |
| Gate names | `question` |
| Milestone names | `contract-change`, `spend-estimate`: notes, with nothing to merge |
| Terminal statuses | `done` (after a contract change, `done-after-change-<n>`), `stuck` |

Nothing here reaches the user as machinery: to them the real version is being
built.

## A change to the contract

A change the user asks for, or one you find while drawing, changes the
contract when it changes what the app stores, fetches or serves: a new field,
a new route, a new source, a different rule for which records belong. Colors,
fonts, wording and layout never do, and never go to the worker.

```bash
APP_BUILD amend --app <name> -m "<the change, exact enough to build from>"
```

It appends the change to the written contract, records it as a requirement
that changed after the build started, and sends it to the worker, which keeps
working. Word it as the contract is worded ("Each item also has `due`, an
optional date; `GET /api/items` answers it"), not as the user said it. Change
the page and the sketch's script to it in the same turn.

Each change names the report the worker sends once it is built,
`done-after-change-<n>`, and that report is a `done` like the first. So a
`done` that crossed with your change does not count: your wait prints it and
goes on waiting for the named one, and `go-real` refuses until that has
arrived. For a worker that had already reported, `amend` arms the wait itself.

## A redirect of the basic idea

When most of the contract is thrown away but the app is still the one its
name says (a different main screen, another way of doing the same job), write
the new contract to a file and replace the worker:

```bash
APP_BUILD relaunch --app <name> --contract <new-contract-file>
```

The old worker is destroyed and its branch kept: the new worker's task names
it as work to draw on. Draw the new sketch meanwhile. Anything smaller is an
`amend`. The old worker's armed wait ends within a minute, saying there is
nothing to act on.

When the user wants another app altogether, one the name no longer fits, it
is "A dropped idea", below, followed by a new build from the skill's step 1.

## The worker's reports

- **`contract-change`** (a milestone): the worker could not build something
  as the contract has it, and says what it built in its place. Merge nothing.
  Change the page's call and the sketch's script to it, show the round as any
  change to the sketch (after the user's yes, leaving the window finalizing),
  and arm the wait again. If what it built is wrong for the user, say so with
  `amend`. It is not news for the user: write them nothing for it unless what
  they see changed.
- **`spend-estimate`** (a milestone): the real processing is metered, and the
  worker measured it on the sample. Merge nothing. Ask the user at once, as
  one question with the estimate for the use they asked for, even while they
  are looking at the sketch. Say it as the estimate does: in dollars on an
  API key, and on a plan in calls and tokens, as usage of the same limits as
  their own chats and never as money. Ask once, and do not repeat the question
  while it waits. Until they answer, the app is held. On their yes, run the
  full set yourself once the real app is live, with the fetch command the
  worker's `done` report names, from this checkout: the worker's own checkout
  holds none of the app's data. On a no, `amend` the contract to what they
  chose.
- **`question`** (a gate): the worker cannot go on. Answer it from the chat,
  the contract or the repo, and ask the user only when they do not settle it.
- **`done`**: "Going real", below.
- **`stuck`**, or a wait that ends without a report: "A worker that is stuck
  or dead", below.

## Going real

1. Read the `done` body: every departure from the contract, the choices under
   `Decisions made:`, and a metered step's estimate. A note the worker wrote
   just before `done` may never have reached you, and `done` repeats each one.
   Change the page for a departure you have not taken in yet, and commit. An
   estimate you have not asked the user about is a `spend-estimate` arriving
   now: ask at once, and the app is held.
2. Every control the page shows does what it says: wire each one still marked
   `data-not-built` to its route, or take it off the page, and commit.
3. Swap the app in, or hold it, as "Held or not" below says.

`go-real` is the whole join: it merges the worker's build into this checkout,
deletes the sketch's two scripts, restarts the app, and checks that the page
loads on the real routes with no script error and no failed request; only
then does it delete the manifest's `internal` line, which kept the sketch off
every launcher, desktop and share surface. Do not check the app yourself
first.

When the check fails, `go-real` says what failed, the sketch is back on its
own scripts and still hidden, and the window still says the app is being
finalized. The worker's routes are now in this checkout. Fix what the check named here (the
page's call, or the route), commit, and run `go-real` again.

## Held or not

An app is **held** when it would act on the user's real accounts (send, post,
delete), or when its spend question is unanswered. Every other app is not.

- **Not held.** Swap it in at once, whether or not the user said yes and
  whether or not they asked for changes first:

  ```bash
  APP_BUILD go-real --app <name> --marker "<text on the real app's page>"
  ```

  The marker is text the page shows once it has loaded, such as a heading.
  The sketch's window shows the app being finalized for the few seconds this
  takes, then closes, and the real app opens as its own window beside the
  chat. The worker is removed.
- **Held.** Leave the worker's build where it is and tell the window:

  ```bash
  MOCK_FRAME ready-to-switch --app <name>
  ```

  The sketch stays on screen with "Ready when you are" and a "Use the real
  app" button. Tell the user it is ready and what switching means ("The real
  one is ready. It will send real email, so say when you want to switch").
  Go real when they press the button or say so in the chat. A change asked for
  meanwhile is a change to the sketch like any other: show the round
  (`MOCK_FRAME rebuilding`, then `up`), `amend` when it changes the contract,
  and run `ready-to-switch` again once the worker has reported `done` again.

When the worker's `done` arrives while you are answering the user, finish
that answer first. When it arrives before you have ended the turn that first
shows the sketch, finish framing and committing the sketch, go real in that
same turn, and end it with the message "After the swap" gives in place of the
sketch's.

## After the swap

An app that fetches its data opens with none of it: the worker's checkout held
its own copy. Before you say anything, run the fetch from this checkout with
the command on the `done` report's `Fetch:` line, refresh the app's window
(`uv run --no-sync workspace-layout refresh --app <name>`), and check that the
page shows what it fetched. A metered fetch runs on the full set only once the
user has agreed.

Do not try the real app out by adding, changing or deleting records: the
worker called every route on a copy of its own, `go-real` checked the page on
them, and what the app holds now is the user's data.

Then one message: what the app now does for real, in the user's terms; each
choice the worker listed under `Decisions made:`, with the alternative on
offer; that they can still ask for changes; and whether it looks right. Then
SKILL.md's step 7.

## A worker that is stuck or dead

A wait that ends with exit 76, 75 or 124, or a `stuck` report: read
`.agents/shared/references/lead-proxy/liveness.md` and, for a worker whose
session died, `.agents/shared/references/lead-proxy/dead-worker-recovery.md`,
and bring the worker back once as they say. If that fails, finish the build
yourself and do not ask the user:

```bash
APP_BUILD take-over --app <name>
```

It destroys the worker and merges whatever it committed into this checkout.
The user still sees the sketch, since its script goes on answering the page.
Finish the routes, the storage and the fetch here to the contract, as
`build-it-yourself.md` (beside this file, "Build it") says, commit, and go on
from "Going real".

## When the launch fails

The wait's first message is then the launcher's refusal, not a report, and
says why. Fix what it names (an uncommitted change in the checkout is
committed, never stashed), then run `APP_BUILD relaunch --app <name>`, which
launches a worker for the same contract and arms the wait. If that launch
fails too, finish the build yourself as "A worker that is stuck or dead" says.

## A dropped idea

When the user drops the idea, stop the build and discard its work, with its
task, its contract and the worker's reports. Do so even when the worker has
already reported `done`: until `go-real`, its agent and its branch are still
there.

```bash
APP_BUILD stop --app <name>
```

Then offer to remove the sketch app, and remove it without asking when it is
clear they do not want it: `MOCK_FRAME down --app <name>`, then remove the
app as the `update-app` skill says.

A wait still armed ends within a minute, saying there is nothing to act on.

# Leading the build

Your side of the real build, from the moment `app_build.py start` returns to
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
- Preparing the page early
- Joining the build
- Held or not
- After the swap
- A worker that is stuck or dead
- When the launch fails
- A dropped idea

## The wait and the worker's names

`start` armed your wait for the worker's reports. Each report arrives in your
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
| Terminal statuses | `done`, `stuck` |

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
the sketch in the same turn.

## A redirect of the basic idea

When most of the contract is thrown away but the app is still the one its
name says (a different main screen, another way of doing the same job), write
the new contract to a file and replace the worker:

```bash
APP_BUILD relaunch --app <name> --contract <new-contract-file>
```

The old worker is destroyed and its branch kept: the new worker's task names
it as work to draw on. Draw the new sketch meanwhile. Anything smaller is an
`amend`. The old worker's armed wait ends later with no report, which is not a
failure to act on.

When the user wants another app altogether, one the name no longer fits, it
is "A dropped idea", below, followed by a new build from the skill's step 1.

## The worker's reports

- **`contract-change`** (a milestone): the worker departed from the contract
  and says how. Merge nothing. Adjust the sketch to it when it shows there
  (after the user's yes, only your prepared page, leaving the window
  finalizing), and arm the wait again. If the departure is wrong for the
  user, say so with `amend`. It is not news for the user: write them nothing
  for it unless what they see changed.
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
- **`done`**: "Joining the build", below.
- **`stuck`**, or a wait that ends without a report: "A worker that is stuck
  or dead", below.

## Preparing the page early

Once the user has accepted the sketch and nothing else needs you, start on
the real page before the worker finishes:

1. Read the worker's `contract-change` notes so far (`reports/consumed/`).
2. Run `APP_BUILD side --app <name>`. It creates the app's side checkout, a
   copy of the live one on a branch of its own, and prints its path.
3. In the side checkout, wire the page to the routes as the written contract
   (`data/.tasks/build-app/<name>/contract.md`) names them, and commit there.

The running app keeps serving the sketch from the live checkout the whole
time: never wire the page there.

## Joining the build

1. Read the `done` body: its routes, every departure from the contract, the
   choices under `Decisions made:`, and a metered step's estimate. A note the
   worker wrote just before `done` may never have reached you, and `done`
   repeats each one. An estimate you have not asked the user about is a
   `spend-estimate` arriving now: ask at once, and the app is held.
2. Run `APP_BUILD side --app <name>` (again, if the checkout exists): it
   brings the side checkout up to date with the live one and merges the
   worker's build into it. If a merge stops, settle it in the side checkout,
   keeping your page and the worker's routes, commit, and run it again.
3. In the side checkout, wire the page to the real routes if you have not,
   and remove every `data-not-built` marker: a control the real app shows
   does what it says. Before you add or change a route yourself, read
   `.agents/shared/references/apps/api-schema.md`. Commit.
4. Check the joined app on a private copy, as
   `.agents/shared/references/apps/verify.md` ("From a worktree: a private
   instance") gives, with `--worktree data/.tasks/build-app/<name>/side`.
   Unlike a worker's worktree, the side checkout has no environment of its
   own: run those commands, and any check script of yours, from the
   workspace's root, never from inside it. Load the page and use what the
   user asked for: it reads its real data and every control does what it
   says. The copy is of the live app's data, so an app that fetches its data
   has none of it there yet: check it on what the copy holds, and check its
   real data after the swap. To give the copy records, add them through the
   private instance's own routes, never by writing into the live app's data.
5. Record the check: `APP_BUILD side --app <name> --checked`. A change to the
   side checkout after it needs the check and this call again.

## Held or not

An app is **held** when it would act on the user's real accounts (send, post,
delete), or when its spend question is unanswered. Every other app is not.

- **Not held.** Swap it in at once, whether or not the user said yes and
  whether or not they asked for changes first:

  ```bash
  APP_BUILD go-real --app <name> --marker "<text in the served page>"
  ```

  The marker is text in the page as the server sends it, such as its title
  or a heading in its HTML. Text a script draws after the page loads is not
  in it. The sketch's window shows the app being finalized for the few
  seconds this takes, then closes, and the real app opens as its own window
  beside the chat. The worker and the side checkout are removed.
- **Held.** Leave the real app prepared in the side checkout and tell the
  window:

  ```bash
  MOCK_FRAME ready-to-switch --app <name>
  ```

  The sketch stays on screen with "Ready when you are" and a "Use the real
  app" button. Tell the user it is ready and what switching means ("The real
  one is ready. It will send real email, so say when you want to switch").
  Go real when they press the button or say so in the chat. A change asked for
  meanwhile goes into the sketch and into the side checkout, where you build
  it yourself, the worker having finished (`amend` then only records it):
  show the round (`MOCK_FRAME rebuilding`, then `up`), run `APP_BUILD side`
  to take the sketch's commit in (keeping your wired page where they meet),
  check the side checkout again, record the check, and run `ready-to-switch`
  again. `go-real` refuses a sketch commit the side checkout lacks.

The swap happens between turns. When the worker's `done` arrives while you
are answering the user, finish that answer first.

## After the swap

An app that fetches its data opens with none of it: the worker's checkout held
its own copy. Before you say anything, run the fetch from this checkout with
the command on the `done` report's `Fetch:` line, refresh the app's window
(`uv run --no-sync workspace-layout refresh --app <name>`), and check that the
page shows what it fetched. A metered fetch runs on the full set only once the
user has agreed.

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

1. Stop the worker: `uv run --no-sync
   .agents/skills/launch-task/scripts/create_worker.py stop --name <worker
   name>`.
2. `APP_BUILD side --app <name> --with-worker` joins whatever the worker
   committed to the side checkout.
3. Finish the routes, the storage and the fetch there to the contract, as
   `build-it-yourself.md` (beside this file, "Build it") says, then go on from
   step 3 of "Joining the build".

## When the launch fails

The wait's first message is then the launcher's refusal, not a report, and
says why. Fix what it names (an uncommitted change in the checkout is
committed, never stashed), then run `APP_BUILD relaunch --app <name>`, which
launches a worker for the same contract and arms the wait. If that launch
fails too, finish the build yourself as "A worker that is stuck or dead" says,
from its step 2.

## A dropped idea

When the user drops the idea, stop the build and discard its work:

```bash
APP_BUILD stop --app <name>
```

Then offer to remove the sketch app, and remove it without asking when it is
clear they do not want it: `MOCK_FRAME down --app <name>`, then remove the
app as the `update-app` skill says.

Your armed wait ends later with no report, which is not a failure to act on.

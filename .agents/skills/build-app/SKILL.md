---
name: build-app
description: "Create a new app for the user -- a page, dashboard, or tool they can open as a window on the desktop. Use when the user asks for one, or asks to see a mockup, sketch or design of one before it is built, whether scaffolded as a new Flask app (the canonical path) or wrapping a pre-existing third-party server. For changing an existing app use update-app."
metadata:
  author: imbue
  crystallized: true
---

# How to build an app

An app is something the user opens as a window on the desktop: a supervisord
program with a manifest (`app.toml`) under `system/apps/`, rendered at its own
browser origin. The forwarder routes that origin straight to the port the app
registers; nothing proxies or rewrites its traffic. To change or remove an
existing app, use the `update-app` skill.

`APP_BUILD` stands for
`uv run --no-sync .agents/skills/build-app/python/build_app_skill/app_build.py`
and `MOCK_FRAME` for
`uv run --no-sync .agents/skills/build-app/python/build_app_skill/mock_frame.py`.

## Standing instructions

- **Building an app is a live loop.** You draw a cheap throwaway sketch and
  take the user's reactions to it while a background worker builds the real
  app, which takes the sketch's place when it is ready. Thorough testing and
  the review gates are a later harden pass's.
- **You build nothing real behind the sketch yourself.** The worker does, in
  its own checkout, to the contract you wrote, following
  `references/build-worker.md`. You own the page, which is the files under
  the app's `assets/`; the worker owns the routes, the storage and the fetch,
  in `runner.py` and modules beside it. Neither edits the other's.
- **The sketch's page is the real page.** It calls the routes the contract
  names, and a sketch-only script answers them until the real routes do. You
  write the page once.
- **A design-first ask starts no worker.** When the user explicitly asks to
  see a design before anything is built, follow "A design-first ask" below.
- **The worker is never the user's news.** To them the real version is being
  built. Never describe the worker, or anything else in the background, as a
  feature of its own, and mention nothing they did not ask for.
- **One delivery at a time.** Each further piece (a second view, a follow-up
  action, a schedule) is asked about, built, shown and confirmed on its own,
  even when the ask named several. The worker builds the first piece only.
- **Data from outside goes through `fetch-process-show` first.** If the app
  reads records from outside itself (an upload, an export, an API, a
  third-party service) and that skill did not send you here, stop and run it.
  It hands over the fetched `sample.json`, which the sketch renders, and the
  directory of staged fetch scripts, which the worker turns into the app's
  own fetch.
- **A sketch is shown only inside the mock frame**, a window titled
  "Sketch: <app>", and that window is never closed between rounds or while
  the app is finalized: `.agents/shared/references/apps/mock-frame.md` has its
  states and commands. The app itself is opened only once it is real. To the
  user it is a UI sketch: never call it a mock in chat.
- **Check, then show.** A window is on the user's screen the moment a call
  that opens one returns. Do your own checks before that call, and never tell
  the user to open a window you opened.
- **The harden pass is never yours to run.** New test files, the full suite
  and the review gates are step 8's harden worker's.
- **Never extend `system/apps/system_interface/`** to add an app: it is the
  shell. A new app is its own package under `system/apps/<package>/`.
- **Ask in the user's terms**, who may not be technical: "should this show
  your work calendar or your personal one?", never "which calendar ID?".

## Other tasks

- **Renaming an app, or pinning a window of it**:
  `.agents/shared/references/apps/manifest.md`.
- **The shared (public) URL** of an app: `references/public-url.md`.
- **The program schema and its logs**:
  `.agents/shared/references/service-processes.md`.

## A design-first ask

Steps 1 to 3 hold, with no launch and no contract, and the scaffold command
alone in place of `APP_BUILD start` (`references/scaffold-output.md`),
committed by you. Show the sketch as
step 4 does, its page calling the routes you would build, without its line
about the real version, and end the turn. Before you act on a reaction, read
`.agents/shared/references/after-a-sketch/nothing-behind-it.md`. On the yes,
run `MOCK_FRAME finalizing --app <name>`, build the real app yourself as
`references/build-it-yourself.md` says, and rejoin at step 7.

## Steps

1. Decide what blocks. *Ends the turn* only when a question blocks.
2. Choose the path and the name, and launch the build.
3. Draw the icon, write the contract, and start the app.
4. Show a sketch. *Ends the turn.*
5. Take reactions while the worker builds. *Each round ends the turn.*
6. Go real on the worker's `done`.
7. Ask whether the working app is right. *Ends the turn.*
8. Hand off to the harden pass, on the user's yes.

## Step 1: Decide what blocks

Before you start your first progress step, read
`.agents/shared/references/stopping-for-the-user.md`: it names the only
reasons to stop before the user has seen the sketch, and when to say your
assumptions. Most apps have none. Default everything else to the simplest
conventional choice and to a **single user**.

Ask a blocking question and end the turn. With none, say your assumptions in
one line, before that first step starts, and go on to step 2 in the same turn.
When `fetch-process-show` sent you here, it has said them already.

## Step 2: Choose the path and the name, and launch the build

- **Path.** Writing the routes is the default. For a pre-existing third-party
  server with its own start command (Jupyter, Grafana, an `npx`-installed
  dashboard), follow `references/wrap-existing-server.md` in place of steps 2
  to 6: it starts no worker and shows no sketch. Never scaffold a Flask app
  whose only job is to shell out to such a tool.
- **Name.** Kebab-case: lowercase letters and digits with single hyphens,
  starting with a letter, at most 32 characters. A name the workspace reserves
  or another app holds is refused.

Launch the build as soon as you have the name, before you draw or write
anything:

```bash
APP_BUILD launch --name <name> \
    [--staged-scripts <the directory fetch-process-show handed over>] \
    [--reference-branch <a branch of earlier work it handed over>]
```

It starts the worker in the background with your wait for its reports armed.
The worker is created, and reads what it needs, while you do step 3.

## Step 3: Draw the icon, write the contract, and start the app

- **Icon.** Draw one specific to what this app does, to the rules in
  `docs/system/app-icons.md`: a 216 by 216 two-layer SVG tile with one
  fill-only glyph, coloured from that doc's palette. A brand-new registration
  is refused without one.
- **Contract.** Before you write it, read `references/the-contract.md`. It is
  the routes the real app will serve and exactly what each answers, with the
  defaults you chose in step 1. The worker builds to it to the letter and
  your page calls it as written, so the two meet without either reading the
  other's code. Write it to a file of your own.

```bash
APP_BUILD start \
    --name <name> \
    --contract <contract-file> \
    --description "<one-liner>" \
    --icon-file <path-to-svg> \
    [--display-name "<what users see>"]
```

One call scaffolds the app and waits until it answers healthy, commits it,
and gives the worker the app and its contract.

`--description` is one line of at most 200 characters saying what the app is
for, in the user's terms: it is what an agent reads to decide whether the app
does what it needs. Pass `--display-name` (at most 64 characters) when the
description is too long to be the app's name. Never pick a port or write a
program file: the scaffold registers the app through `app-install`.

With GitHub sync on, follow `references/link-new-app.md`. Read
`references/scaffold-output.md` for the scaffold's other flags (`start` takes
them as they are), when you change something the scaffold wrote other than the
page, or when the scaffold, a launch or a start fails.

## Step 4: Show a sketch

Draw the app's page in its own files, under
`system/apps/<package>/src/<package>/assets/`, as the real page: it gets and
changes its data only through the routes the contract names. While the app is
a sketch, `assets/sketch.js` answers those routes from made-up data, so the
user sees a page that works in a real window. Before you first edit the page,
read `references/sketch-content.md` (the page's files, what the sketch's
script answers, and what to tell the user),
`.agents/shared/references/apps/code.md` (what every page keeps) and
`.agents/shared/references/apps/frontend-choices.md` (the design defaults). Leave `runner.py`
alone: the worker is adding its routes there.

Check the page, then frame it and open the frame beside the chat, in one call:

```bash
uv run --no-sync system/scripts/workspace_scripts/verify_app.py <name> --marker "<text on the page>" --loads-cleanly --screenshot /tmp/<name>-mock.png && MOCK_FRAME up --app <name> --open
```

The call's other forms are in `.agents/shared/references/apps/verify.md`.
**Do not test the mock yourself.** Your check ends at that call. Commit the
sketch, then end the turn with the message `references/sketch-content.md`
("What to tell the user") gives: what is made up, your assumptions, that the
real version is being built, and the buttons under the sketch ("Looks good",
or tell you what to change). The frame carries no text of its own, so the chat
is the only place the user learns what is not real.

## Step 5: Take reactions while the worker builds

The user's feedback arrives as a chat message ("Request changes" only brings
the chat forward), and so does each report from the worker. Before you act on
a reaction, read
`.agents/shared/references/after-a-sketch/being-built-behind-it.md`. Before
you act on a change to the contract, a report from the worker, a redirect of
the basic idea or a dropped idea, read `references/leading-the-build.md`.

- **A change.** Show the rebuild first, so the user never sees the sketch
  half-way through it:

  ```bash
  MOCK_FRAME rebuilding --app <name>
  ```

  Change the page, and the sketch's script where the change needs data or a
  route, so the change is *visible*. Show it again in the same turn with step
  4's check-and-frame call, without `--screenshot`, and commit. When it
  changes the contract, send it to the worker in the same turn:

  ```bash
  APP_BUILD amend --app <name> -m "<the change, exact enough to build from>"
  ```

- **A yes** before the real app is ready: run `MOCK_FRAME finalizing --app
  <name>`. Nothing else changes.
- **A report from the worker.** Before you act on the first one, read
  `.agents/shared/references/lead-proxy.md`. Handle each as
  `leading-the-build.md` says, and arm the wait again unless it was `done` or
  `stuck`.

## Step 6: Go real on the worker's `done`

The `done` report lists what the worker could not build as the contract has
it, and a metered step's estimate. Change the page for a departure you have
not taken in, wire or remove every control still marked `data-not-built`, and
commit. Then, after any answer to the user you are part-way through:

- **Not held**: swap the real app in, whether or not the user said yes.

  ```bash
  APP_BUILD go-real --app <name> --marker "<text on the real app's page>"
  ```

  One call merges the worker's build, removes the sketch's scripts, restarts
  the app, checks that its page loads cleanly on the real routes, and puts
  the real app in the sketch's place. Do not check the app yourself first.
  When the call fails, or the report names an estimate you have not asked the
  user about, read `references/leading-the-build.md` ("Going real").

- **Held**: an app that would act on the user's real accounts (send, post,
  delete), or whose spend question is unanswered, replaces its sketch only on
  the user's word. Run `MOCK_FRAME ready-to-switch --app <name>`, say it is
  ready, and go real when they press "Use the real app" or say so.

After the swap, an app that fetches its data runs its fetch first:
`references/leading-the-build.md` ("After the swap").

## Step 7: Ask whether the working app is right

Tell the user in one message what the app now does for real and that they can
still ask for changes, and ask a plain "does this look right?". They may have
walked away, so send the notification. With the app on their screen, start
its test gate last: run what `uv run --no-sync app-manifest select-tests
--diff-base <the commit before the app was scaffolded>` prints through
`system/scripts/workspace_bare_scripts/run_in_background.py`, and reply
without waiting for it.

From here a change is an ordinary change to an existing app (`update-app`).
One that changes what the app stores, fetches or serves is still recorded,
with `APP_BUILD amend`, for the harden pass.

## Step 8: Hand off to the harden pass

**The trigger is the user's explicit confirmation of the *working* app, never
your own sense that the code looks done.** A change request resets the clock.
Cosmetic tweaks, or a pivot to something else, suggest the core is settled:
still ask, but ground it ("seems like we've got the core thing settled here --
good to lock it in?"). Never hand off on silence or a timeout.

On confirmation, invoke the `crystallize-creation` skill with `type=app`. It
owns the rest. Give it the slug (the app's name) and a task body naming the
app's package path, its name and what it does, saying whether it fetches its
own data, and carrying each requirement that changed after the build started:
the `change` lines of
`data/.state/hardening/app/<package>.changed-requirements.json`, or that there
are none.

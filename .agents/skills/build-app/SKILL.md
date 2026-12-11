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

## Standing instructions

- **Building an app is a live loop**, not "scaffold, implement, ship": show
  the look and feel on a cheap throwaway mock, build to a usable state in the
  chat, and leave thorough testing and the review gates to a background
  harden pass.
- **Build nothing real before the user has reacted to the first sketch.**
  Scaffolding is cheap and reversible; a data layer or a state architecture
  is not.
- **One delivery at a time.** A confirmation approves what the user saw: each
  further piece (a second view, a follow-up action, a schedule) is built,
  shown and confirmed on its own.
- **Data from outside goes through `fetch-process-show` first.** If the app
  reads records from outside itself (an upload, an export, an API, a
  third-party service) and that skill did not send you here, stop and run it:
  an app whose ingestion was written here has no entry point anyone can re-run
  when the next batch lands. It hands over the fetched `sample.json`, which
  step 4's sketch renders.
- **A mock is shown only inside the mock frame**, a window titled "UI
  Preview · <app>" that carries no text but the user's two answers as
  buttons; what is not real yet is said in the chat (step 4). The app itself
  (`verify_app.py --open`, `workspace-layout open <name>`) is opened only once
  it is real; between the sketch coming down and then, nothing of it is on
  screen. To the user it is a UI sketch: never call it a mock in chat.
- **Check, then show.** A window is on the user's screen the moment `--open`
  or `workspace-layout open` returns. Do your own checks before that call, and
  never tell the user to open a window you opened.
- **The harden pass is never yours to run.** New test files, the full suite and
  the review gates are step 7's harden worker's.
- **Never extend `system/apps/system_interface/`** to add an app: it is the
  shell. A new app is its own package under `system/apps/<package>/`, with its
  own window and origin.
- **Ask in the user's terms**, who may not be technical: "should this show
  your work calendar or your personal one?", never "which calendar ID?".

## Other tasks

- **Renaming an app, or pinning a window of it**:
  `.agents/shared/references/apps/manifest.md`.
- **The shared (public) URL** of an app: `references/public-url.md`.
- **The program schema and its logs**:
  `.agents/shared/references/service-processes.md`.

## Steps

1. Decide what blocks. *Ends the turn* only when a question blocks.
2. Choose the path, the name and the icon. Wrapping an existing server replaces
   steps 3 to 5 with `references/wrap-existing-server.md`.
3. Scaffold the app.
4. Show a sketch. *The first one waits; each further round ends the turn.*
5. Take the sketch down and build the real app.
6. Verify, then show. *Ends the turn:* ask whether the working app is right.
7. Hand off to the harden pass, only on the user's explicit confirmation of
   the working app.

## Step 1: Decide what blocks

Before you start your first progress step, read
`.agents/shared/references/stopping-for-the-user.md`: it names the only
reasons to stop before the user has seen the sketch, and when to say your
assumptions. Most apps have none. Default everything else to the simplest
conventional choice and to a **single user**, and let it surface at the sketch
or as a later follow-up, where the user reacts to something concrete.

Ask a blocking question and end the turn. With none, say your assumptions in
one line, before that first step starts, and go on to step 2 in the same turn.
When `fetch-process-show` sent you here, it has said them already.

Record the defaults you chose: they are the architecture you build once, after
the sketch.

## Step 2: Choose the path, the name and the icon

- **Path.** Writing the routes yourself is the default: steps 3 to 5 scaffold
  a Flask app. For a pre-existing third-party server with its own start
  command (Jupyter, Grafana, an `npx`-installed dashboard), follow
  `references/wrap-existing-server.md` in place of steps 3 to 5 and rejoin at
  step 6. Never scaffold a Flask app whose only job is to shell out to such a
  tool: the forwarder already routes the app's origin to whatever URL is
  registered.
- **Name.** Kebab-case: lowercase letters and digits with single hyphens,
  starting with a letter, at most 32 characters. It seeds the hostname label of
  the app's origin, so it must not start with `host-` or `agent-` (workspace
  hostname coordinates) or be `localhost`, `auth` or `machine` (the
  workspace's machine row), nor the first label of a standalone service
  (`share`, `app`, `owner`, `vm`, `host`, `env`, `agent`, `github`), which
  would claim that service as its sidecar, nor a name the template uses
  (`system-interface`, `terminal`, `bootstrap` and the like), one another app
  or program holds, or one that differs from another app's only by a
  hyphenated suffix. The scaffolder refuses them all.
- **Icon.** Draw one specific to what this app does, to the rules in
  `docs/system/app-icons.md`: a 216 by 216 two-layer SVG tile with one
  fill-only glyph, coloured from that doc's palette. A brand-new registration
  is refused without one.

## Step 3: Scaffold the app

```bash
uv run --no-sync .agents/skills/build-app/python/build_app_skill/scaffold_flask_lib.py \
    --name <name> \
    --description "<one-liner>" \
    --icon-file <path-to-svg> \
    --start \
    [--display-name "<what users see>"]
```

`--description` is one line of at most 200 characters saying what the app is
for, in the user's terms: it is what an agent reads to decide whether the app
does what it needs. Pass `--display-name` (at most 64 characters) when the
description is too long to be the app's name. The scaffolder registers the
app through `app-install`, which picks its port and generates its program
file: never do either by hand. `--start` waits until the app answers healthy.
Then commit; with GitHub sync on, follow `references/link-new-app.md`.

`references/scaffold-output.md` has the other flags, the generated files, how
the app starts, adding a dependency and a credential. Read it when you change
something the scaffold wrote other than routes, or when the scaffolder or a
start fails.

## Step 4: Show a sketch

Serve a throwaway mock of the proposed UI as a route of the scaffolded app, so
the user reacts to the real look and feel in a real window. Before you first
edit the app's code, read `references/sketch-content.md` (what a sketch holds,
what works in it, and what to tell the user), `.agents/shared/references/apps/code.md`
(what every page keeps) and `references/frontend-choices.md` (the design
defaults).

Check the page, then frame it and open the frame beside the chat, in one call:

```bash
uv run --no-sync system/scripts/workspace_scripts/verify_app.py <name> --restart --marker "<expected-heading-or-text>" --screenshot /tmp/<name>-mock.png && uv run --no-sync .agents/skills/build-app/python/build_app_skill/mock_frame.py up --app <name> --open
```

**Do not test the mock yourself.** Your check ends at that call: driving the
page in a browser costs the speed this step exists for.

End the turn with one plain sentence on what is made up and what is not built
yet (`references/sketch-content.md`), then point at the buttons under the
sketch, in one line: they can press "Looks good, build it" when it is right, or
tell you what to change. The frame itself carries no text, so the chat is the
only place the user learns what is not real. Repeat the assumptions that shaped
the sketch, three at most, and ask the one question `fetch-process-show` handed
over when it doubted the data's content. When `fetch-process-show` sent you
here, this message is not the turn's last: its "Start the pipeline worker"
says where the message goes and what follows it.

Feedback arrives as a chat message ("Request changes" only brings the chat
forward). Before you act on any reaction, read
`.agents/shared/references/after-a-sketch.md` and do what it says. Where it
says to build the real thing, that is step 5; where it says another sketch,
that is the round below.

For another sketch round, show the rebuild first, so the user never sees the
sketch half-way through a change: the window stays up with the avatar working
in the sketch's place and "Rebuilding based on your feedback" in place of its
buttons.

```bash
uv run --no-sync .agents/skills/build-app/python/build_app_skill/mock_frame.py rebuilding --app <name>
```

Change the mock so the change is *visible*, then show it again in the same turn
with the same check-and-frame call as the first round, without `--screenshot`.
Its `up` ends the rebuild, and the window loads the new round in place; there is
no separate step. If the check fails, `up` does not run, and once your turn ends
the window says the rebuild stopped, until an `up` shows the next round. Say what
is not real again only when it has changed. The frame's other commands are in
`.agents/shared/references/apps/mock-frame.md`.

No real routes, data or state before the user's first reaction. The sketch
they reacted to, with their changes, is the source of truth for the UI's
shape.

## Step 5: Take the sketch down and build the real app

You are here on the button, an explicit yes, or a requested change that is
not one of `after-a-sketch.md`'s three exceptions; in that last case say the
line it gives for building for real, and build the change into the real app.
Take the frame down first, in its own call, so the sketch leaves the screen as
building starts:

```bash
uv run --no-sync .agents/skills/build-app/python/build_app_skill/mock_frame.py down --app <name>
```

The user sees nothing of the app again until it is real (step 6): never put it
back in a frame, or open it, while some of it works and some does not.

Replace the mock with real routes and wire in the data and state decisions
recorded in step 1. Remove every `data-not-built` marker: a control the real
app shows does what it says. The goal is a *usable* app the user can try, not a
hardened one.

- Read `.agents/shared/references/apps/api-schema.md` before adding a route:
  each owes the app's API document a docstring and a route-table entry ("The
  app describes its own API"). A visiting agent
  (`.agents/shared/references/visiting-agents.md`) learns the app from that
  document.
- `.agents/shared/references/apps/code.md` has the other rules: state under
  `DATA_DIR`, the content-security policy, a "view raw" control on derived
  data, using another app, running a skill, calling Claude.
- `.agents/shared/references/apps/manifest.md` says when an app that works
  between requests needs `stop_when_no_windows = false`, what goes in the
  app's directory, what is recorded as a reference, and how it runs.

**Real means its real data.** An app showing `sample.json` is not
done until it reads the real source (the crystallized pipeline's output, the
live API), however real its routes are. Show it in step 6 once it reads its
real data and does what the user will use it for.

## Step 6: Verify, then show

One call restarts the app, checks and renders its page, and opens its window
beside the chat:

```bash
uv run --no-sync system/scripts/workspace_scripts/verify_app.py <name> --restart --marker "<expected-heading-or-text>" --screenshot /tmp/app.png --open
```

- `.agents/shared/references/apps/verify.md` has the call's other forms (an app already on screen
  is refreshed, not opened), the manual checks, and the window commands after
  a check done another way. Always refresh after a change, so the user sees
  it.
- For a symptom in the window (stuck on the loading page, broken WebSockets),
  read `.agents/shared/references/apps/gotchas.md`.

Skip the window only for an app with no UI (a JSON API, a webhook receiver).

Then stop and hand the running app to the user: ask a plain "this generally
looks good?". With the change committed and the app on their screen, start
its test gate last: run what `uv run --no-sync app-manifest select-tests
--diff-base <the commit before the change>` prints through
`system/scripts/workspace_bare_scripts/run_in_background.py`. Reply without
waiting for it. It is not the harden pass, but the worker may never be
dispatched.

## Step 7: Hand off to the harden pass

**The trigger is the user's explicit confirmation of the *working* app, never
your own sense that the code looks done.** The sketch settled the shape; this
confirms the real behaviour, where deep changes surface, so an earlier pass
risks hardening an architecture the user is about to invalidate.

- A change request is a cheap foreground iteration (steps 5 and 6 again) that
  resets the clock. Hand off only when the reply is a confirmation.
- Cosmetic tweaks, or a pivot to a follow-up or an unrelated task, suggest the
  core is settled. Still ask, but ground it: "seems like we've got the core
  thing settled here -- good to lock it in?".
- Never hand off on silence or a timeout. The user is not blocked: they hold
  the usable app.

On confirmation, invoke the `crystallize-creation` skill with `type=app`. It
owns the rest: the tracking ticket, the task file (`creations: app:<name>`),
the harden worker, the poll, the merge on `done`, and the window refresh after
it. Give it the slug (the app's name) and a task body naming the app's package
path, its name and what it does. The app is on disk and confirmed live, so the
worker reconstructs nothing and has no gate of its own.

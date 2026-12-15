# The careful flow: changing a critical app

You are here because SKILL.md's "Route the change first" sent the change here:
it touches a critical app, or one of the three libraries the critical apps
share.
A broken build of one of these is served straight to the user as their
workspace, or as the surface they would use to fix it. That forces three
adjustments to SKILL.md's ordinary steps, and nothing else changes: the
standing instructions, the editing lease and the rule that the harden pass
waits for the user are all SKILL.md's.

## The three adjustments

**The whole change takes this flow, not just its critical part.** When the
change also touches creations that are not critical -- an ordinary app the
critical one now talks to, a skill that drives it -- edit them in the same
worktree, preview them from it, and hand them to the same harden pass, which
lands everything in the same apply (the `update-creation` skill's "One change,
one pass").
Never split the change into a careful pass and an ordinary one: neither would
test the two sides together.

1. **Code isolation.** You edit an *isolated git worktree*, never the served
   tree. A half-broken build can never reach the served app.
2. **The preview is the user's view.** For an ordinary app the user watches the
   live app and a preview is the exception; here the live app is off-limits, so
   a window of the labeled `<name>-preview` app is the normal, always-on way the
   user sees the change as you iterate. Every critical app previews, the
   terminal included.
3. **Go-live is the atomic apply, after the harden pass.** Merging is not
   enough: the change lands through the update apply (pre-flight,
   health-checked, auto-rollback), and only once a harden worker has hardened
   it. The apply keeps its rollback point, and the shell offers it back to the
   user as a notice they alone close.

The loop stays cheap: you edit the worktree, build, and refresh the preview in
place (seconds). The expensive test and review gate runs once, in a harden
worker, only after the user approves the shape.

## The hard rule

**Never edit a critical app's tree in the served checkout.** Do not run
`Edit`/`Write` on files under its `system/apps/<package>/` (or under
`system/libs/workspace_ui/`, `system/libs/workspace_voice/`, `system/libs/workspace_layout/`, `system/libs/workspace_themes/`, or `system/libs/ai_integration/`) here, and do not rebuild or restart the live app
from uncommitted edits. Every change is made in the worktree, built and
previewed there, and landed on the live tree only through the apply once the
user has approved it and the worker has hardened it. (A heal of a critical app
is the one exception, and the `heal-creation` skill says what it costs.)

## Why this shape

Caution scales with the recovery path, not the surface. The shell is the
recovery surface for a broken app; the terminal handover is the floor for a
broken shell, never something this flow leans on. Code isolation and the
auto-rollback apply keep the safety while restoring the fast loop, and the kept
rollback point with its notice gives the user the last word after go-live.

## Steps

1. On entry, take the leases and provision in the background
2. The live loop, in the worktree and its preview. *Every round ends the
   turn.*
3. On approval, hand off to a harden worker on the same branch
4. Go live: freshness-check, apply, tear down

## Step 1: On entry, take the leases and provision in the background

**Take the editing leases first**, as SKILL.md's step 2, "One editor at a
time", describes. Three differences:

- **One lease per critical app the pass touches:** `editing critical app
  <name>` for every critical app whose code it changes or whose preview it
  boots, a `--with` sibling included. A change under `system/libs/workspace_ui/`
  or `system/libs/workspace_voice/`, or to `system/package.json` /
  `system/package-lock.json`, rebuilds every frontend, so it takes
  `system_interface` and `chat`; a change under
  `system/libs/workspace_layout/` changes what the shell, the chat, and the
  terminal read each other's layout messages with, and a change under
  `system/libs/workspace_themes/` changes how all three read and serve their
  themes, so each takes `system_interface`, `chat`, and `terminal`; a change
  under `system/libs/ai_integration/` changes the model-call runners the chat
  imports at start, so it takes `chat`. Take them all or none,
  before editing any of them: check each one in `tk ready`
  (`grep -E -- "- editing critical app <name>$"`), take them in name order, and
  if any is held by another agent, release the ones you took before surfacing
  it, so two passes that need the same apps at entry never sit holding one
  each. If the pass grows to another critical app later, take that app's lease
  before touching it; if another agent holds it, surface that together with
  the leases this pass already holds, since that holder may be waiting on one
  of yours.
  Passes on different critical apps run side by side: Step 4's freshness check
  catches a pass whose files moved under it, the apply refuses to start while
  another apply is in flight, and it builds the bundles from the merged tree
  instead of installing yours when another pass changed their sources.
- **They are held for the whole pass**, not per turn: entry through go-live or
  abandonment, including the waits for the user's feedback. Release them only
  at final teardown (Step 4) or on explicit abandonment.
- **Breaking a stale one means tearing down its orphaned pass too:** its
  preview and its window, its worktree, and its worker if one exists. Run Step
  4's teardown for whatever the abandoned pass left behind. A stale lease is
  broken only on the user's call, never silently.

**Check for an open notice.** If a "recently updated" notice from an earlier
apply is still open (`GET /api/updates/pending` on the shell answers a `notice` that
is a record rather than `null`; its `apps` are the apps the banner names, or empty when
that apply changed only how the workspace starts), the previous update is
unconfirmed. Proceed, but tell the user so,
and that this pass's apply will replace that rollback point, whichever apps it
named.

**Pick a slug** `$SLUG` for the change. The branch is `mngr/update-$SLUG`; the
worktree lives at `data/.tasks/critical-live/update-$SLUG/` (gitignored, and
separate from the worker's runtime dir so it is never copied into the worker);
the worker's runtime dir is `data/.tasks/harden/update-$SLUG/`.

**Kick off provisioning in the background, then start exploring.** The one real
up-front cost is a built worktree; hide it behind the reading you were going to
do anyway. Every frontend builds at the npm workspace root, so a change to one
bundle or to the shared library rebuilds them all:

```bash
git worktree add -b "mngr/update-$SLUG" "data/.tasks/critical-live/update-$SLUG" HEAD
cd "data/.tasks/critical-live/update-$SLUG" && uv sync --all-packages --frozen \
  && uv run --no-sync app-manifest ensure-frontends
```

**If `git worktree add -b` fails because `mngr/update-$SLUG` already exists**, an
earlier pass on this slug was abandoned without teardown, or a worker still
holds the branch. Do not force past it. Look at what is on it (`git log
--oneline HEAD..mngr/update-$SLUG`) and surface the choice to the user: resume
it (`git worktree add "data/.tasks/critical-live/update-$SLUG"
"mngr/update-$SLUG"`), or pick a fresh `$SLUG`. Delete it only if the user says
so.

How rough the first previewed pass should be scales with shape-uncertainty, not
with whether it changes what the user sees: an obvious contained change (font,
color, copy) you implement directly; a redesign or a non-obvious layout starts
as a deliberately rough pass for fast signal. A critical app's preview
defaults to the real edit in the worktree, however rough, shown through the
real preview.

## Step 2: The live loop, in the worktree and its preview

Work entirely inside the worktree. Before you first edit an app's code, read
`.agents/shared/references/apps/code.md`, the rules that code keeps. The change
may owe three more things: a manifest edit when it creates something for the
app outside its own directory or changes the app's work between requests
(`.agents/shared/references/apps/manifest.md`); for an app with an
`api_schema_path`, a docstring and a route-table entry for each new or changed
route (`.agents/shared/references/apps/api-schema.md`); and, when it calls
a model, the `use-ai-integration` skill.
The build and test mechanics for a critical app are the
worker's job at harden time. In the live loop you need a clean build, not the
full gate.

SKILL.md's standing instruction, *verify before the user can see it*, holds
per round, not just for the first: the preview's window shows the rebuild in
place of the app while you edit and check, and loads the round when it is ready.
The preview reads real state (the chat preview follows
the real agents, the shell preview lists the real apps), so driving it while the
user is looking at it is driving their workspace under them; with the rebuild
showing you can drive it freely on its own port.

**First round: boot the preview, confirm it came up, then hand it over.** Boot
it first, on its own:

```bash
uv run --no-sync .agents/skills/update-app/python/update_app_skill/preview_app.py up \
    --app <name> --worktree "data/.tasks/critical-live/update-$SLUG" \
    [--with <sibling>]... [--instance-key <key>]
```

The manifest's `[preview]` table says what boots: the shell as the real desktop
over a seeded copy of the live state directory and a copied registry;
the chat as a secondary chat following the real agents and reading the real
accounts, opened on the conversation you pass as `--instance-key` (a chat id;
usually your own, `${MINDS_CHAT_ID:-$MNGR_AGENT_ID}`); the terminal as its wrapper pages on a
free port over a copy of its store, framing a pty preview it is booted with
(`--app terminal --with terminal-pty`), since the pages frame the pty the
registry names. A `workspace_ui` change previews as the shell with the chat:
`--app system_interface --with chat --instance-key "${MINDS_CHAT_ID:-$MNGR_AGENT_ID}"`, and the
preview shell's copied registry points at that secondary chat. A `workspace_layout`
change previews the same way, since the chat's ops and the shell's answers are
where its shapes cross, and so does a `workspace_themes` change, since the shell's
theme picker and the chat's pages are where a theme is read and worn. Exit 0 means it
came up healthy; on a non-zero exit, fix the build and re-run, and do not open
a window on a broken boot. It refuses to boot if another pass's preview of the
same app is up rather than hijacking it; surface that and coordinate.

An ordinary app the change also touches is previewed from the same worktree as
a sibling of the critical app's preview: add `--with <other>` to the `up`
above, and open `<other>-preview` too when it has a window of its own, so the
user tries both sides of the change together. A critical preview that reads a
copied registry (the shell's, the terminal's) then reaches the ordinary app's
preview rather than the live app; one booted on its own is not what it
reaches. The chat's preview reads the live registry, so anything it reaches
through the registry is still the live app: try that seam from the ordinary
app's own preview window, and say so when you hand the preview over. Every
preview step below -- rebuilding, refresh, rebuilt, tear down -- applies to it
as well.

Only once it is up, open its window:

```bash
uv run --no-sync workspace-layout open <name>-preview
```

**That `open` is the hand-off, not setup** (SKILL.md's standing instruction on
`workspace-layout open`). From here the pass is interactive: every round ends
by telling the user what changed and waiting. Do not drive the preview yourself
while the window is open.

What to point the user at: for the chat, the conversation the preview opened on
(the one that motivated the change, when one did; sends from the preview are
real, so a change about what happens when a message is sent can be tried for
real); for the shell, their real desktops and windows, with the previewed app in
place of the live one and every live app beside it; for the terminal, a session
the preview creates (a real tmux session).

A preview shell is the real desktop over a copy of its state: its launcher,
shortcuts, and windows all work, and a window it opens frames whatever app the
copied registry names -- a sibling booted with `--with` gets the window, and an
app that was not previewed shows the live one. Opening, placing, and closing
windows, a refresh, the interface reload, and the avatar edit the preview's own
copy or reach only its own windows, so they stay live. What a preview refuses is
the two kinds of verb whose effect lands outside that copy: stopping or starting
an app (supervisord is the live workspace's) and the update notice's confirm and
roll back.

**If the `open` was refused** (no connected client: `has no client to apply it
(HTTP 412)`), the hand-off did not happen. Drive the preview privately
(Playwright against its port) and surface a screenshot with
`show-files-in-chat`, saying plainly that they are looking at a still image
rather than the surface. Keep trying the `open`; the moment one lands, that is
the delivered preview. Approval given on a screenshot is not approval of the
live surface; name that gap when you report the pass.

**Each subsequent round: show the rebuild, refresh in place, end the rebuild.**
The preview stays up the whole pass -- same process record, same ports, same
registrations, same window. Show the rebuild first, so the user is not watching
a half-built round land: the window keeps its place, with a loading animation in
the app's place and "Rebuilding based on your feedback" in place of its
answers.

```bash
uv run --no-sync .agents/skills/update-app/python/update_app_skill/preview_app.py rebuilding --app <name>
```

Then edit, and refresh the preview in place:

- **Frontend-only round:** rebuild at the npm root.

  ```bash
  (cd "data/.tasks/critical-live/update-$SLUG/system" && npm run build)
  ```

- **Backend round:** additionally re-boot the preview's process on its existing
  ports. The re-boot syncs the worktree `--frozen`, so after changing a
  dependency run `uv lock` in the worktree first.

  ```bash
  uv run --no-sync .agents/skills/update-app/python/update_app_skill/preview_app.py refresh --app <name>
  ```

  If `refresh` exits non-zero the new build did not boot. Fix it and refresh
  again; the live app is unaffected either way, and with the rebuild showing the
  user never sees the broken round.

Check the round on the preview's own port while the rebuild still shows, then
end it, in the same turn; the window loads the round in place. That is the
round's hand-off. If your chat goes idle first, the window says the rebuild
stopped.

```bash
uv run --no-sync .agents/skills/update-app/python/update_app_skill/preview_app.py rebuilt --app <name>
```

If the user closed the window meanwhile, `workspace-layout open <name>-preview`
again.

**Commit before each surface**, so branch `HEAD` always equals what the user is
looking at:

```bash
git -C "data/.tasks/critical-live/update-$SLUG" add -A
git -C "data/.tasks/critical-live/update-$SLUG" commit -m "wip: <what this round changed>"
```

Then get the user's reaction and loop until they **explicitly confirm** the
shape: the "Looks good, apply it" button under the preview (which sends that
message to this chat), or saying so. "Request changes" there only brings this
chat forward; the feedback arrives as a message. That confirmation is the gate
to hardening; nothing heavy runs before it. Ask for it at most once per round,
and take a clear statement that the preview works or that they like it ("it
works", "amazing") as the confirmation.

**A test-only or no-surface change** skips the preview: edit the worktree,
commit, then go straight to the handoff and apply below. Code isolation still
holds; there is just no shape to preview.

The preview and its worktree **persist across turns**; if the user drifts away
and never approves, nothing is released automatically. Explicit abandonment
tears everything down (Step 4's teardown) and releases the leases.

## Step 3: On approval, hand off to a harden worker on the same branch

Once the user approves the shape, hand the branch to a harden worker that runs
the full test and review gate. This reuses the `update-creation` skill's
dispatch, with two deviations: the worker is created **at approval, on the
existing branch**, and the task frames one of two handoff shapes.

**Free the branch first.** Git forbids the same branch checked out in two
worktrees, so before creating the worker, release your hold on it:

```bash
uv run --no-sync .agents/skills/update-app/python/update_app_skill/preview_app.py down --app <name> --close-windows
git worktree remove "data/.tasks/critical-live/update-$SLUG"
```

Deliberately no `--force`: every build output in that worktree is gitignored,
so a worktree whose rounds you committed removes cleanly. If git refuses, the
worktree holds uncommitted work; commit it and retry. Never discard it: the
branch you are about to hand the worker is the only copy.

**Create the worker on the branch.** Follow the dispatch steps of
`.agents/skills/update-creation/SKILL.md` (the tracking ticket, the task file
with `operation: update` and `creations` naming every creation the change
touched -- `app:<name>` for each app, critical or not, `skill:<name>` for a
skill, `service:<package>` for a service -- the launch, and the background
poll) with these specifics:

- The task file's `diff_base` is the commit the branch forked from the served
  tree, `$(git merge-base HEAD "mngr/update-$SLUG")` run in the served tree, so
  the worker's test gate selects from exactly the branch's changes. There is no
  `## Change origin` to pick it by.
- Launch with the **branch passthrough**, so the worker checks out and extends
  the branch you built up instead of branching anew from the served HEAD:

  ```bash
  uv run --no-sync .agents/skills/launch-task/scripts/create_worker.py launch \
      --name "update-$SLUG" --template worker \
      --runtime-dir "data/.tasks/harden/update-$SLUG/" \
      --task-file "data/.tasks/harden/update-$SLUG/task.md" \
      --branch "mngr/update-$SLUG"
  ```

- **Task body: one of two handoff shapes**, named as such so the worker knows
  which:
  - *Implement for real, then harden:* the branch carries an approved but
    deliberately rough edit.
  - *Harden only:* the branch already carries the real, user-approved change;
    verify and harden it, do not re-implement it.

  There is **no `## Change origin` marker and no worker gate**: the user already
  approved the shape in your live loop. Name the apps: the worker builds every
  bundle at the npm root and reports each path. Include
  a `## Real scenario` section when a real
  conversation motivated the change, naming the motivating chat (usually your
  own, `${MINDS_CHAT_ID:-$MNGR_AGENT_ID}`) and what looked wrong, so the worker opens *that*
  conversation rather than reconstructing it from prose.

- **Terminal handling:** on `done`, go to Step 4. On `stuck` or a dead-worker
  timeout, read `.agents/shared/references/lead-proxy/worker-failure.md` and
  surface the failure to the user as that file says; do not merge or apply, and do not
  retry silently.

**Optional final preview before merge.** When the worker produced **real work
the user has not seen** (the implement-for-real shape) and the user can
actually observe what changed, boot the worker's already-built work_dir and let
them confirm the real version, with the same boot-then-open rule as the first
round:

```bash
WORK_DIR=$(mngr ls --include "name == \"update-$SLUG\"" --format json \
    | python3 -c 'import sys, json; print(json.load(sys.stdin)["agents"][0]["work_dir"])')
uv run --no-sync .agents/skills/update-app/python/update_app_skill/preview_app.py up \
    --app <name> --worktree "$WORK_DIR" [--with <sibling>]... [--instance-key <key>]
uv run --no-sync workspace-layout open <name>-preview
```

A fix whose effect the user cannot trigger on demand gives them nothing to look
at; for those, the evidence is the regression test the harden gate produced, so
say that instead of booting a preview. If the user rejects here, do not merge;
tear the preview down and decide with them whether to re-brief the worker.

## Step 4: Go live: freshness-check, apply, tear down

With the worker `done` (and any final preview approved), land the change in
four parts: the freshness check, the apply, the notice, the teardown. Your
leases from Step 1 keep other passes off the critical apps you touched, but a
pass on another critical app may have applied since you branched, and an
ordinary app in the pass holds no lease, so another chat may have changed it.

1. **Freshness check.** The branch is mergeable only if nothing the apps you
   hold leases on are built from (each one's package, the libraries they
   compile in, the npm files), no other creation in the pass, and no file the
   branch itself changes, has changed on the served branch since the worker branched (a
   change to another critical app's sources is not staleness: the apply
   rebuilds that bundle from the merged tree). The pass's footprint names
   every creation in it, computed from the worker's checkout of the branch,
   since a creation the branch added is not in the served tree yet:

   ```bash
   BASE=$(git merge-base HEAD "mngr/update-$SLUG")
   WORK_DIR=$(mngr ls --include "name == \"update-$SLUG\"" --format json \
       | python3 -c 'import sys, json; print(json.load(sys.stdin)["agents"][0]["work_dir"])')
   SCOPE="data/.tasks/harden/update-$SLUG/pass-scope.json"
   uv run --no-sync app-manifest pass-scope $(printf -- '--creation %s ' $CREATIONS) --repo-root "$WORK_DIR" \
       --out "$SCOPE" || exit 1
   jq -r '[.creations[] | .primary[], .wiring[].path, .references[].path] | unique | .[]' "$SCOPE" \
       > /tmp/update-$SLUG-paths.txt
   git diff --name-only --no-renames "$BASE" "mngr/update-$SLUG" >> /tmp/update-$SLUG-paths.txt
   git diff --name-only "$BASE" HEAD -- system/libs/workspace_ui/ system/libs/workspace_voice/ \
       system/libs/workspace_layout/ system/libs/workspace_themes/ system/libs/ai_integration/ system/package.json system/package-lock.json $(cat /tmp/update-$SLUG-paths.txt)
   ```

   Empty output means fresh: continue. Any output means the pass is stale; do
   **not** merge, and never resolve a conflicted merge yourself. Read
   `.agents/shared/references/harden-contention.md` ("Catching up a stale
   pass") and catch the pass up as it says: the worker
   merges the served `HEAD` into the branch, resolves any conflict, re-verifies
   what came in, rebuilds the bundles, and reports `done` again, which comes
   back through this check. When the catch-up changed something the user
   previewed, offer the final preview again from the worker's work_dir.

   If a "recently updated" notice has appeared since entry (another pass's
   apply), tell the user this apply will replace its rollback point, as Step 1
   does.

2. **Apply.** Run the general update apply, the same script `update-self` lands
   releases with, pointing it at the pass branch and at every app's bundle the
   user last previewed (the worker's work_dir after a final preview or a
   catch-up, otherwise your own worktree), since the apply installs them only
   as a full set. Resolve the worker's in the same invocation, since each bash
   call starts a fresh shell:

   ```bash
   WORK_DIR=$(mngr ls --include "name == \"update-$SLUG\"" --format json \
       | python3 -c 'import sys, json; print(json.load(sys.stdin)["agents"][0]["work_dir"])')
   python3 .agents/skills/update-self/scripts/update_self.py apply \
       --merge-ref "mngr/update-$SLUG" \
       --worker-bundle "system_interface=$WORK_DIR/system/apps/system_interface/imbue/system_interface/static" \
       --worker-bundle "chat=$WORK_DIR/system/apps/chat/imbue/chat/static" \
       --worker-bundle "getting_started=$WORK_DIR/system/apps/getting_started/src/getting_started/static" \
       --worker-bundle "files=$WORK_DIR/system/apps/files/static" \
       --worker-bundle "routines=$WORK_DIR/system/apps/routines/src/routines_app/static" \
       --worker-bundle "screen=$WORK_DIR/system/apps/screen/src/screen/static" \
       --worker-bundle "style_guide=$WORK_DIR/system/apps/style_guide/src/style_guide_app/static" \
       --worker-bundle "onboarding_checklist=$WORK_DIR/system/apps/onboarding_checklist/src/onboarding_checklist/static" \
       --worker-bundle "system_monitor=$WORK_DIR/system/apps/system_monitor/src/system_monitor/static" \
       --keep-rollback-point --pass-scope "data/.tasks/harden/update-$SLUG/pass-scope.json"
   ```

   `--pass-scope` is the file the freshness check wrote: the rollback point records the
   pass's other apps and services from it, and a rollback restarts the
   programs its wiring names (one with none is named in the rollback's
   outcome, for you to restart).

   That one command owns the whole go-live as one deterministic, self-healing
   motion: it merges the branch, classifies what changed, snapshots the built
   bundles and the affected environments, installs the previewed bundles (a live
   build is the fallback when a path does not resolve or was built from another
   source), pre-flights a backend change on a throwaway port, restarts the
   services agent, waits for the live shell and every critical instance app to
   *settle* healthy, refreshes every open view, and **auto-rolls-back the entire
   merge on any failure**. `--keep-rollback-point` keeps the snapshots and a
   record of what it touched afterwards, which is what the notice below offers
   back; any later apply replaces them. Read what the exit code means, and
   what to do about an apply that was interrupted, in
   `.agents/shared/references/apply-exit-codes.md`, then report it. What this
   flow adds:

   - `2` (rolled back): diagnose before retrying. The retry is a fresh pass
     off the current `HEAD`.
   - `3` (emergency): escalate immediately, with the snapshot paths the stderr
     names.
   - `1` (nothing changed): a conflicted merge is a stale pass; catch it up as
     the freshness check says.

   Only the critical apps' health gates the apply. After a `0`, check that any
   ordinary app or service in the pass works, and fix what doesn't. Then record
   what the pass covered, before any other commit:

   ```bash
   uv run --no-sync app-manifest mark-hardened $CREATIONS --operation update
   ```

3. **The notice is the user's.** After a successful apply, one banner across
   the top of the workspace names every app included in the rollback (each
   critical app the apply touched, and every other app in the pass): recently
   updated, with "Roll back" and "Everything seems good". It
   rolls all of them back together. Frontend applies include both chat and
   shell because every bundle is replaced (the shell's, the chat's, and those
   of the built-in apps that are not critical, which are named only when they
   are in the pass); an extra app restart is acceptable.
   Tell the user the banner is at the top of the workspace and what it does.
   **Never confirm or roll back on the user's behalf.** Only a person closes
   it: confirming discards the kept snapshots, rolling back restores them and
   restarts only the touched programs, and the outcome shows in the notice (and
   stays in its record, `data/.state/update-apply/last-good.json`, until they
   close it; a rollback started from the notice logs to `rollback-last.log`
   beside it). If they roll back, the branch and the worker's report are the
   retry's input.

4. **Tear down and release.** Whatever the exit code, and after a rejection
   where nothing was merged, close the preview's window and tear it down, retire the
   worker (destroy it, or stop it after a failed apply; see below), close the
   ticket, and release the leases:

   ```bash
   uv run --no-sync .agents/skills/update-app/python/update_app_skill/preview_app.py down --app <name> --close-windows
   ```

   `down` is idempotent and tears down the siblings it booted. This flow does
   not pass through `update-creation`'s own merge and go-live step, so the
   worker's teardown is yours. After a `0`, destroy it:

   ```bash
   uv run --no-sync .agents/skills/launch-task/scripts/create_worker.py destroy --name "update-$SLUG"
   ```

   After a failed apply (`1`, `2`, `3`), stop it instead
   (`create_worker.py stop --name "update-$SLUG"`) and keep it until the
   diagnosis is done. Then close the
   `update-$SLUG` ticket, remove the worktree if it still exists (again without
   `--force`), and release each lease with `tk close <lease-id> "Live edit
   hardened, applied, and torn down."`.

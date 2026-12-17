# After the apply: the report-driven remainder (SKILL.md Steps 5c and 5d)

## Contents

- Anything of the user's that is broken gets fixed, not reported
- What each finding of the report asks of you
- Escalating built-in defects

## Anything of the user's that is broken gets fixed, not reported

This holds for every update. When something of theirs does not work on the
landed tree (a user program not RUNNING after the restart, per `supervisorctl
status`, which includes each one the apply's output says it could not start
again; a user app that fails its health route; a user skill that no longer
imports; a consumer the report names that the update broke; an app the
report's **App follow-ups** name, below):

1. Say what you are fixing in one short chat line ("One of your apps didn't
   come back after the update -- fixing it now."). Nothing else changes in
   the app or in `run.json`: the pass is still in progress.
2. Dispatch a repair worker with the evidence (the program's status and the
   tail of its stderr log, the failing check's output, what the update
   changed that it touches) through the `launch-task` skill, and proxy its
   gates as `question-gates.md` does. Name
   `data/.tasks/update-self/skill-at-target/.agents/shared/references/python-packaging-migration.md`
   to it when the failure is one of that file's symptoms.
3. Finish the pass (the rest of this file, then teardown) once it is fixed,
   or once the repair worker gives up. A give-up is still recorded as
   `UPDATED`, with a `--detail` line naming what is still broken and what was
   tried, and the results message says the same in plain words.

## What each finding of the report asks of you

The worker classified provisioning findings by
`worker/provisioning-changes.md` (live-applicable or rebuild-only); read it
when a finding's class or wording is unclear.

- **`shared_runtime` live consumers.** The apply's restart has already put
  every built-in service on the merged code. What the report can still name
  is a *user-created* consumer (an app or skill of theirs reading something
  the update changed): check it, and fix any breakage as above.
- **`Dockerfile`.** Apply the live-applicable hunks the report calls out.
  Version pins live in `setup_system.sh`, already re-run; keep
  `agent_types.claude.version` in `.mngr/settings.toml` in sync. An
  image-level hunk the report marks *pending recreate* is a results-message
  caveat naming what the workspace lacks until a recreate. One marked
  *covered live* changes nothing a recreate would fix, so leave it out.
- **Rebuild-only flags.** Surface each as needing a workspace recreate,
  saying what the running workspace lacks until then. Never imply they are
  live.
- **A user-created dependent of a global-dependency bump.** The worker could
  not verify it in its worktree: check it now, and fix any breakage as above.
- **An `extra_provision_command` the update added.** Run that command live.
- **The apps the workspace built or installed.** The worker brought each
  one's generated files up to the new template in its branch
  (`worker/validation.md`, "The workspace's apps") and reported under **App
  follow-ups**, without holding the update for it, any app it could not: one
  `app-install regenerate` refused (`collision`), one `app-install check`
  found a problem in, one whose `app-install verify` (`tests_failed`) or
  suites failed. Every app from before records was converted in the branch,
  since an app it cannot convert holds the update. An app that `regenerate`
  refused still runs as it did before the update; one that failed `verify` or
  its suites runs on the files the update converted or regenerated. Dispatch
  a repair worker for each, as above, with the JSON line the worker quoted;
  it brings the app's `app.toml` in line with how the app really runs and
  regenerates it again, or fixes what the app's own checks found.

  Then, **only when GitHub sync is enabled** (`test -f
  data/system/github_sync.toml`), bring the apps' own repositories along.
  This is yours and never the worker's: linking moves the workspace's own
  branch, which a worker's worktree is not on, and it is refused there. From
  the repo root of the live workspace, after the apply:

  ```bash
  uv run --no-sync app-install list
  uv run --no-sync app-install link <name>             # each app with "state": "owned" and "is_linked": false
  uv run --no-sync app-install link <name> --refresh   # each app with "state": "owned" and "is_linked": true
  ```

  The first gives an app that was never linked its starting point and its
  private dev repository (the `github-sync` skill, "App dev repositories");
  the second moves the starting point up to now, which keeps the sync
  service quick: each time an app changes it reads everything that has
  changed in the workspace since that app's starting point. A first link
  can take minutes when it has to read the workspace's whole history
  (`is_full_clone_used` on a `linked` result says it did). `linked`,
  `refreshed` and `already_linked` are all fine. An app that answers
  `already_linked` has not changed since it was last linked and needs
  nothing: the service pushes its next change from the starting point it
  has. Nothing here undoes or holds the update. A `refused`, or an entry
  under `problems`, is handled like anything else of the user's that is
  broken: one chat line and a repair worker with the command's JSON line,
  unless it is something only the user can settle (a repository named
  `<name>-dev` already on their account, a GitHub permission that is no
  longer granted), which goes in the results message instead. With sync off
  there is nothing to do: an app is then just its directory.
- **A user app whose `app.toml` has no `stop_when_no_windows` field.** Decide
  it per `older-workspaces.md` ("Apps built before `stop_when_no_windows`").
- **Agent restarts**, after every apply that exits 0. Every running chat and
  background agent is still on what it loaded before the apply, and on the
  mngr-written files it was created with. When the report's Step 4d verdict
  is `needed` (a harness upgrade, new pi extensions, other config a harness
  loads once at start), restart all the idle ones; otherwise
  `--only-out-of-date` restarts only those whose mngr-written files the new
  mngr would rewrite (mngr says which; none when the update left mngr as it
  was). A restart keeps each conversation and, unless `upgrade_agents =
  false` in `system/config/updates.toml`, rewrites the agent's mngr-written
  files while it is down; with that switch off, `--only-out-of-date`
  restarts nothing. This chat and the update's worker are left out (this
  chat restarts last, in teardown), and so is every chat and background
  agent Step 5b paused and brought back after the update landed, which
  started on what it installed, and every chat room, whose agent runs no
  harness. It restarts the chats one at a time and waits for each to come
  back, up to about a minute per chat, so run it with a 10-minute timeout:

  ```bash
  # Step 4d verdict `needed`:
  python3 data/.tasks/update-self/skill-at-target/.agents/skills/update-self/scripts/update_self.py \
      restart-agents > data/.tasks/update-self/agent-restarts.json
  # Otherwise:
  python3 data/.tasks/update-self/skill-at-target/.agents/skills/update-self/scripts/update_self.py \
      restart-agents --only-out-of-date > data/.tasks/update-self/agent-restarts.json
  cat data/.tasks/update-self/agent-restarts.json
  ```

  Its JSON lists what it `restarted`, what it `left_running` because the chat
  app found it busy (`busy_with` says with what: working, waiting on a dialog,
  switching to another agent, receiving a message, holding queued messages,
  waiting on background work, or in a state the chat app cannot read), and
  what `failed`. `not_updated` lists the restarted chats whose files could
  not be rewritten (each runs as before, and the next update tries again),
  and `own_chat_out_of_date` says whether this chat's files would be
  rewritten (teardown). Its `agent upgrade:` lines on stderr name the agents
  mngr has no upgrade for, which are left as they are. The chat app checks
  each chat at the moment of its restart, so a chat mid-turn is left running,
  and so is one waiting on its harness's own background work (a background
  shell, a subagent), which a restart would end with no report. A restart
  does end a `run_in_background.py` command an idle chat was waiting on; the
  command's runner outlives the restart and sends the chat its report saying
  it was killed, so it can run it again. The results message names each chat
  left running or failed, says it is still on the previous version, and asks
  the user whether to interrupt and restart it (`python3
  system/scripts/message_chat.py <chat-id> --interrupt` on a yes, which
  rewrites its files the same way and says on stderr when it could not);
  beside them it names each `not_updated` chat. A non-zero exit with no JSON
  means no chat was restarted; say so in the same place.

## Escalating built-in defects

Before composing the results message, collect every finding the worker
labelled a `submit-upstream-changes` candidate, plus any other defect in
built-in code you hit this pass: a failing built-in test, a built-in test the
worker's Validation names as flaky (unless `report-built-in-issues.md`, below,
leaves it out), a step of this skill that broke and had to be worked around.
A step that broke counts whatever you believe caused it; leave it out only
when you can name the workspace's own commit that did.
Escalate them together as AGENTS.md's "Updates" section describes: read
`data/.tasks/update-self/skill-at-target/.agents/shared/references/report-built-in-issues.md`
and send one report as it says, or use `submit-upstream-changes` for a
template fix. Otherwise name each in the results message with the submission
offered.

A flaky test of a creation the workspace built is not built-in: file a
regular ticket for it (`tk create`).

Then read `results-message.md` and compose the results message.

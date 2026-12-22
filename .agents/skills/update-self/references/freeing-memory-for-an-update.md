# Freeing memory so the update can finish

An update's heaviest moments -- launching the worker, its test gate, the frontend build -- are the
ones the memory guard sheds first. When that happens, this pass frees memory itself rather than
stopping to ask, within the licence below. This file is the one home of that licence.

## Contents

- The licence
- Read the memory the guard acts on, not the container's
- How far a scheduled pass may go
- Stop the program, never the windows
- Putting it back

## The licence

The update is the user's request, so it carries their licence to clear the way for it. On your own
judgment of what this pass needs, with no confirmation and no preflight script, you may:

- stop other chats and background agents, idle or running, through `run-status stop-chats` (Step
  5b, and earlier with `--agent <name>` when memory runs short), which records each so the end of
  the pass starts it again with a note, except one that was idle when paused for memory: it
  stays stopped, and its next message starts it. The main chat is the exception: the chat app starts it
  again as soon as it stops, so `stop-chats --agent` refuses it, and Step 5b only interrupts it;
- stop the browser and the user apps no window is showing, and on a **scheduled** pass any user
  app at all, windows or not (the command below lists them; a browser stops through
  the browser service, an app through `run-status stop-apps`, which records it so `resume-apps`
  starts it again);
- prune the worktrees of workers that are gone (`git worktree list`, then `git worktree remove`
  one whose agent `mngr list` no longer shows, never the `update-self` worker's), apply snapshots
  under `data/.state/update-apply/snapshots/` that no `marker.json`, `emergency.json` or
  `last-good.json` beside them names, and tool caches (`uv cache prune`, `npm cache clean
  --force`);
- commit a dirty tree as one work-in-progress commit (SKILL.md Step 1, and Step 5b).

Do what the pass needs and no more, and name every one of these actions in the results message
with its undo (`references/results-message.md`, "What the pass did on the user's behalf").

This licence is this pass's alone. Every other flow offers the candidates to the user and stops
only what they approve (the `free-workspace-memory` skill).

## Read the memory the guard acts on, not the container's

```bash
python3 system/services/oom_priority/bin/workspace_memory.py list --stoppable
```

If the workspace has no `system/services/oom_priority/bin/workspace_memory.py`, list what can be
stopped as `older-workspaces.md` ("A workspace without `workspace_memory.py`") says instead.

This is the workspace's own memory tool, never the target release's: the tool reads what the
running workspace wrote. Its first line is the free memory **earlyoom decides on**: the headroom
file the workspace publishes for `--host-meminfo` while it is fresh, else `/proc/meminfo`, and it
names which it read. Under a memory cap those two disagree, and the container's own
`/proc/meminfo` is the optimistic one -- it has read three times the real headroom on a capped
workspace. `free -m` reads that optimistic file, so do not decide anything from it, and never tell
the worker to rerun on a figure that came from it: the gate will be shed again and the round is
wasted.

The same line says how much of that free memory is left before the guard starts stopping
processes, which it does at a share of the total, not at zero: 1 GiB free on a 6.4 GiB
workspace is about 400 MiB of room. That room is what a heavy step can use, so judge by it.

A second line, when there is one, says what the guard stopped in the last hour. Below that are
three groups: what can be stopped with nothing leaving the screen (chats and background agents with
nothing in progress, a chat's code helpers, apps and browsers no window shows), then the apps and
browsers a window shows, then what is in use, which stops only with `--force` because stopping it
interrupts work in progress. Each group lists its chats and background agents first, unused the
longest first, then the rest largest first. A row has its KIND, the NAME its stop takes, and its
memory: roughly what stopping it frees. After the groups, a table headed "Also holding memory, not
offered above" names the largest rows that cannot be stopped (the main chat, a service, a critical
app): it says what is using the memory, and none of its rows is a candidate on any pass. A line
starting `unknown:` means rows of that kind may be missing, and a `note:` line says why. Unknown is
not "nothing there", but stop only what is listed. Read the free memory again after each round.

## How far a scheduled pass may go

**Every pass** may stop what the licence names: chats and background agents, the browser, and the
user apps no window is showing. The main chat is not among them: the chat app starts it again as
soon as it stops, so it is never listed. A busy chat or background agent, which the listing puts in
its in-use group, stops only through `run-status stop-chats`, which starts it again with a note at
the end of the pass. Nothing else in the in-use group is yours to stop on any pass, and this pass
never passes `--force`: what is in use is someone's work in progress.

**A scheduled pass** may stop **any** `app` row of the listing's groups, in either of the first two.
The groups are the boundary, and they are drawn so that every app in them can be brought back:
they hold no critical app (the shell, the chat and the terminal are what the workspace is reached and
talked to through), nothing sharing a critical app's program, nothing internal, and nothing without
a supervisord program to start again. The one `app` row that is not yours is the Screen's (NAME
`screen`): stopping it ends the browser and every other program running on the Screen, which nothing
puts back.
Nothing outside the groups is yours to stop -- not a service, not the shell, not the user's data.

Tell the two apart by who started the pass (before the Step 2a handoff, run the workspace's own
`.agents/skills/update-self/scripts/update_self.py` instead of the staged copy):

```bash
python3 data/.tasks/update-self/skill-at-target/.agents/skills/update-self/scripts/update_self.py \
    run-status started-by
```

`scheduled` is the broader licence. `immediate` and `unknown` are the narrow one, which is also
where a pressed "Update now" lands: the user is at the screen and an app going dark under them is a
surprise, so a windowed app is still theirs to approve.

Stop as little as the pass needs. Take the candidates largest first, re-read the free memory, and
stop when there is room -- a scheduled licence is not a reason to clear the workspace.

An app whose row reads `keeps running when none does` may be one that does work between requests
(a poller, a scheduled refresh, a job that outlives its window; the `build-app` skill sets the field
that way on purpose). It is still yours to stop, but prefer the others first, and say in the
results message that it was down for the update.

## Stop the program, never the windows

```bash
python3 data/.tasks/update-self/skill-at-target/.agents/skills/update-self/scripts/update_self.py \
    run-status stop-apps <program> <program> ...
```

The programs are the NAME of the listing's `app` rows. Do **not** quit an app through the shell,
which closes its windows.

A stopped program leaves its windows where they are. The shell parks the app's port and answers that
window "Starting <app>" if its page reloads -- and that connection wakes the app again
(`system_interface/shell/app_lifecycle.py`). So an app someone is actually looking at comes straight
back, which is the right behaviour and also why the headroom has to be read again rather than
assumed. On a pass nobody is watching nothing reloads and the app stays down.

If a window did get closed -- by this pass, or by an app that tore its own down -- open it again at
the end (`uv run --no-sync workspace-layout open <app>`), because nothing else will.

## Putting it back

Run this before you compose the results message, whatever the outcome:

```bash
python3 data/.tasks/update-self/skill-at-target/.agents/skills/update-self/scripts/update_self.py \
    run-status resume-apps
```

It starts every app the record names and drops each one as it comes up, so it is safe to re-run and
a no-op when nothing was stopped or a landed apply got there first. An app it cannot start stays on
the record, and the next pass carries it over, unless the update removed its program.

A browser is not a program, so no ending brings one back: the browser service restores a stopped
browser as stopped, with its tabs, and its next window is what starts it
(`system/apps/screen/README.md`). Leave it for that window, or start it yourself with `POST
/browsers/<name>/start` on the service.

Then name every app and browser in the results message with what it was and where it now stands
(`references/results-message.md`), the same way the paused chats are named. An app you could not
start again is a caveat, not a silence.

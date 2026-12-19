# Leading a harden pass overnight

You are the fourth lead of the harden pass, beside the `crystallize-creation`,
`update-creation` and `heal-creation` skills. You lead through one of the
first two, with the differences this file gives: nobody is there to ask, and
nobody approves the result. `harden-lead.md`, `harden-contention.md` and
`lead-proxy.md` below are the three files under `.agents/shared/references/`
that your `SKILL.md` names.

## Contents

- Which skill leads the pass
- Before you launch
- The task file
- Launch, record, and wait
- Answering the worker
- When the worker reports done
- When a pass does not finish
- A worker that stopped
- Resuming a pass from an earlier night
- A pass that holds a critical app
- Another chat's pass on the same creation

## Which skill leads the pass

`caretaker next-pass` prints JSON with two members: `reason`, and `next`, which
is the pass to start or null when none may start now. The pass has its
`creations` (each with its `creation` name, `state`, `is_built_in`,
`is_critical` and `uncommitted_paths`) and its `diff_base`. `$CREATIONS` is
every `creation` in it, space-separated.

- **An app in the pass is still a sketch** (`uv run --no-sync
  .agents/skills/build-app/python/build_app_skill/mock_frame.py status --app
  <name>` prints `framed`): its real version is still being built, or waits on
  the user's word, and `build-app` hands it to a harden pass once it is real.
  Lead no pass on it. Record it as one you are not leading, so `next-pass`
  moves on, and say nothing of it in the summary:

  ```bash
  uv run --no-sync caretaker pass $SLUG failed $(printf -- '--creation %s ' $CREATIONS) --worker build-<name>
  ```

  The real app taking the sketch's place changes it, so a later night offers
  it again.
- **One app or service the workspace built that was never hardened** (the
  pass is that one creation, `UNMARKED`, not built-in): the
  `crystallize-creation` skill, entered as `build-app` enters it for an app the
  user confirmed live. Its go-ahead is the user's yes to you.
- **Anything else** (a creation changed since its marker, a skill, something
  the template came with, several creations in one pass): the
  `update-creation` skill, with the **committed** origin. Its rule to confirm
  the change with the user first does not hold for you: after a night, what is
  running is what the user accepted.
- **A pass with `is_critical` on any creation**: read "A pass that holds a
  critical app" below before anything else.

Follow that skill's steps, with what the sections below change. `$SLUG` (or
`$NAME`) is the creation's own name for a pass of one, otherwise a short
kebab-case name for the group.

## Before you launch

The lead's single-flight check comes first, as the skill says. What it finds
is handled as "Another chat's pass on the same creation" below says.

Then commit unsaved work, since the worker is created from what is committed
and the launcher refuses a tree with unsaved changes:

1. The pass's own: every path in its creations' `uncommitted_paths`, unchanged,
   in one commit of their own ("Save unsaved work in <creation>").
2. Anything else unsaved in the tree, in a second commit, as `harden-lead.md`
   ("Launching the worker") says. Never stash it and never hide it from git.

## The task file

Write it as the skill says, with three things of your own:

- **`diff_base`** is the pass's `diff_base` from `next-pass`, not the one the
  skill derives: the marker's commit for a changed creation, the template the
  workspace is on for something built-in, and the commit before the creation
  first appeared for one never hardened. The commits you made in "Before you
  launch" are after it, so the worker sees them.
- **The change**, for an update pass: you were in none of the chats that made
  it, so describe it from the commits (`git log <diff_base>..HEAD -- <the
  creation's directory>`), and capture them as the skill's Step 2 does. Say in
  the anchors section that there are none, because the work was done in other
  chats and the commits are the ground truth.
- **This section**, in the body:

  ```markdown
  ## Unattended lead
  The lead of this pass is the workspace's nightly Caretaker, working while
  the user is away. Nobody answers a question before morning. Decide what you
  can, take the option you would recommend, and name each choice on your
  `done` report's `Decisions made:` line. Ask only about what cannot be
  undone.
  ```

## Launch, record, and wait

Launch as the skill says, then record the pass before you arm the poll:

```bash
uv run --no-sync caretaker pass $SLUG started $(printf -- '--creation %s ' $CREATIONS) --worker <operation>-$SLUG
```

Arm the poll as the skill says and end your turn. Do not go on to another
pass: `next-pass` hands out one at a time.

## Answering the worker

Read `lead-proxy.md` ("Deciding: answer gate yourself vs. escalate") before
the first report. Where it says to ask the user, you answer instead:

- A `question`, or an outline's question: pick the option you would recommend
  and reply with it. Keep a note of each; `summary.md` says which reach the
  summary.
- A design that changes what the user sees or what the creation does, which an
  update pass with the committed origin should not raise: reply that the pass
  only verifies what is there, and changes nothing the user would notice.
- A cost the user would pay (a metered pipeline, a paid API): reply not to
  spend it, and to finish without that part.

A **milestone** asks nothing. Merge it as `lead-proxy.md` says for one, after
the checks before a merge, and re-arm the poll, but tell the user nothing
then: what it brought goes in the night's summary with the rest.

The one thing you do not answer is a choice that cannot be undone. Reply that
the worker should finish without it and name it on `Decisions made:`, and ask
the user in your summary.

## When the worker reports done

Take the skill's own step for `done`, in its order: the checks before a merge
(`harden-contention.md`, "Before merge: lease, freshness, conflicts"), the
merge and the worker's destruction (`lead-proxy.md`, "Terminal status: act and
stop polling"), and the go-live by type (`harden-lead.md`, "Merge, then go
live by type"), which ends by marking the creations hardened. Then:

```bash
uv run --no-sync caretaker pass $SLUG done
```

Three things differ for you:

- **A stale pass** goes back to its worker to catch up, as the checks say.
  That is part of this pass, however late it runs.
- **An editing lease another chat holds** on a creation in the pass, at this
  merge or a milestone's, is not waited out: this replaces `lead-proxy.md`'s
  wait. The other chat adapts to what changed, as it would to any merge. Wait
  only while its agent is in a turn at that very moment (`tk show <id>` names
  the holder). A chat only waiting on its own worker is between turns, and is
  not waited for:

  ```bash
  uv run --no-sync caretaker in-turn <holder>
  ```

  - `IN_TURN`: ask again in about a minute.
  - `NOT_IN_TURN`: commit what is unsaved in the pass's creations, as "Before
    you launch" says, and run the freshness check again: if that commit
    changed them, the pass is stale and goes back to its worker first. Leave
    the lease itself alone; it stays the other chat's.
  - `UNKNOWN`, or anything else: nothing can say whether the other chat is
    editing, so do not merge tonight. Leave the pass in flight and say in the
    summary that its change goes in next night; the next check resumes it
    ("Resuming a pass from an earlier night").
- **A held merge** (`harden-lead.md`, "Before a merge: records the user
  already has") would remove records the user has. That cannot be undone, so
  it is theirs: stop the worker (`uv run --no-sync
  .agents/skills/launch-task/scripts/create_worker.py stop --name <worker>`),
  record the pass as failed (below), and ask in the summary, in one line saying
  what would go.

Do not tell the user anything yet: what changed goes in the night's summary.
Keep the `done` report's `User will notice:` and `Decisions made:` lines for
it. Then run `caretaker next-pass` again.

## When a pass does not finish

A pass ends unfinished when its worker reports `stuck`, when the failure flow
of `.agents/shared/references/lead-proxy/worker-failure.md` stops it, or when
one of the cases above stops it. Where that flow says to tell the user and let
them decide, the telling is your summary. Then:

```bash
uv run --no-sync caretaker pass $SLUG failed
```

It records where each creation stood. The pass is not started again until one
of them changes, or the user asks you to try again. `no-update-needed` is not
a failure: there was nothing to merge, so mark the creations hardened yourself
(`uv run --no-sync app-manifest mark-hardened $CREATIONS --operation update`)
and record the pass as `done`.

## A worker that stopped

A poll that comes back without a report (`lead-proxy.md`, "Polling for the
next report") usually means the worker was stopped from outside, not that it
failed: its tests were stopped for memory, or an update that landed overnight
stopped it mid-turn. Bring it back and carry on, the same night:

- Follow `lead-proxy.md` for the exit code, and
  `.agents/shared/references/lead-proxy/dead-worker-recovery.md` for a worker
  that is stopped. Where they say to free memory with the user, do only what
  the `free-workspace-memory` skill allows without asking, and stop nothing of
  the user's.
- A worker whose test run was stopped for memory is told, in the reply that
  brings it back, to run its tests in smaller parts.
- A worker that was stopped twice for memory is not revived a third time: the
  pass does not finish tonight ("When a pass does not finish").

The Caretaker and the workspace's update never work at the same time. The
check waits for the night's update to finish before it wakes you, and
`caretaker next-pass` starts no pass while an update runs or waits on the
user. An update the user starts while a pass runs may stop its worker: bring it
back as above.

## Resuming a pass from an earlier night

The briefing's `passes_to_resume` are passes a run of yours started and did
not finish: that run was interrupted, the workspace restarted, or the night's
run ended while the worker was still going. Each has its `slug`, `creations`
and `worker_name`. The pass is resumed, never started over.

First make sure it is still in flight: `caretaker next-pass` names the passes
in flight in its `reason`. One it does not name was finished by an earlier run
after the check wrote the briefing (that run's summary told the user): leave it
alone, and leave it out of yours. When the `reason` says the workspace's update
is running or waiting on the user, leave the pass in flight: the next night's
check resumes it. Otherwise:

1. Its task file is `data/.tasks/harden/<worker_name>/task.md`, and its ticket
   is the one whose description names the worker.
2. Read `.agents/shared/references/harden-contention/takeover.md` and take the
   pass over as it says: read what the worker last said, act on it, and arm
   the poll. Every run is a new agent under your chat's name, so the ticket
   usually reads as yours already: then skip its `tk assign` and note, but
   still label the worker as yours, since its `lead_agent_id` names an earlier
   run's agent. The run that started you also stopped the earlier runs'
   workers, so the worker is usually stopped: the takeover's reply, or
   `continue`, brings it back.
3. From there it is your pass: everything above holds.

If the worker is gone (no agent has its name), there is nothing to resume:
record the pass as failed, and it is started fresh once its creations change
or the user asks. If its branch holds commits, the failed pass's line in the
summary (`summary.md`, "Overnight") adds that the work done so far is kept.

## A pass that holds a critical app

A critical app (the shell, the chat, the terminal, or an app whose manifest
says so) is listed only when a change to it is live and unhardened. Its
hardened result never lands by a plain merge: it lands through the update
apply, which keeps a rollback point.

Use the `update-app` skill's careful flow for a critical app, entered where
the change is already made and live: its handoff to the harden pass, then its
go-live through the apply. Skip its preview and every question it would put to
the user. The careful flow marks the creations hardened after its apply; you
record the pass with `caretaker pass` as for any other.

After the apply, the workspace shows the user a notice offering to roll the
change back. It is theirs to answer: never confirm it or roll back for them.
Say in the summary that it is there and what it does.

An apply that fails or rolls back ends the pass unfinished: record it as
failed and say what happened.

## Another chat's pass on the same creation

The single-flight check (`harden-contention.md`, "Before dispatch: one pass
per creation (single-flight)") may come upon a pass another chat has in flight
on one of your creations:

- **Live** (its lead is running): leave it alone. Leave the note that
  reference describes on its ticket, then record the pass as one you are not
  leading, so `next-pass` moves on to the next:

  ```bash
  uv run --no-sync caretaker pass $SLUG failed $(printf -- '--creation %s ' $CREATIONS) --worker <their worker's name>
  ```

  Their merge marks the creation hardened. It is not a failure to report: say
  nothing of it in the summary.
- **Orphaned** (its lead is gone, its worker is not): take it over as
  `takeover.md` says, record it with `caretaker pass <slug> started` under its
  own worker's name, and lead it to its end.
- **Abandoned** (both gone): supersede it as
  `.agents/shared/references/harden-contention/supersede.md` says, and
  dispatch your own.

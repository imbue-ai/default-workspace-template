# Asking the machine for the release's software (SKILL.md Step 3a)

Run this once `$REF` is settled by the ceiling re-check, and before anything
else in the pass: nothing of the release has reached the workspace yet. A
release names the version of the doorway (the machine's software that serves
this workspace's gateway) it was released with, and a machine that updates
itself has to run that version before the workspace takes the release:

```bash
python3 data/.tasks/update-self/skill-at-target/.agents/skills/update-self/scripts/update_self.py \
    update-machine --ref "$REF"
```

It reads the version from `$REF`'s own `system/config/doorway.toml`, asks the
machine through the gateway, and waits for the machine's update to end. Where
there is nothing to ask it returns at once. An update of the machine stops
this workspace's requests to connected services for a few seconds while the
doorway restarts, and the command waits at most a minute for the machine to
answer and ten more for its update to end. Run it in the foreground with the
longest time limit your harness gives a command. If the harness cuts it off
before it prints a result, run it again: the machine's update goes on without
it, and the command reads the machine first, so it waits for the update under
way and starts no second one.

**Exit 0 means the pass goes on**, and the one line it prints says why: the
release names no version, the workspace's machine does not update itself (the
user's own computer, an older machine), the machine already runs the version
or a later one, or the machine updated to it. Keep the line for the results
message only when it says the machine updated (`results-message.md`, "The
machine's software it had updated").

**A non-zero exit ends the pass here.** The machine did not take the version,
or could not be asked, and the workspace must not take the release without
it. The command has already recorded the run's `STUCK` verdict with the
reason, so record no other, and do not run it again in this pass: each run
asks the machine to install again. Its `error:` text is that reason, with the
end of the machine's log below it. Follow `apply-outcomes.md`, "The machine
did not take its update".

An `error:` line saying `$REF` names no commit is the one exception: nothing
was asked or recorded, and it is handled as a Step 2 error
(`version-ceiling.md`, "When no target resolves").

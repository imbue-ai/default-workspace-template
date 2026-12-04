# Resuming after `stuck`

When the user overrides a `stuck` verdict, read
`data/.tasks/update-self/skill-at-target/.agents/shared/references/lead-proxy.md`
("Resuming after the user overrides a failure") and resume the same pass with
the same worker as it says. This pass's preconditions, re-taken before the
`reply`, each `tk` call as its own command:

1. The `updating workspace` lease, exactly as SKILL.md Step 1 takes it.
2. The run record, and the target the task file carries:

   ```bash
   python3 data/.tasks/update-self/skill-at-target/.agents/skills/update-self/scripts/update_self.py \
       run-status start
   REF=$(sed -n 's/^target_ref: //p' data/.tasks/update-self/task.md)
   ```

3. The history bridge, with SKILL.md Step 3a's two commands (the forced tag fetch,
   then `bridge-history --ref "$REF"`).

After the `reply`, `run-status delegate update-self` before the `await` poll,
as `launching-the-worker.md` (section 5) does.

A pass that ended because the workspace's machine did not take its update is
not resumed this way: its retry is a new pass from SKILL.md Step 1
(`apply-outcomes.md`, "The machine did not take its update").

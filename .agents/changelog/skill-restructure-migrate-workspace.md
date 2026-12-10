`migrate-workspace` is restructured: SKILL.md is the lead's checklist, the worker has a guide of its own, and each step's detail is in a reference the step names. The skill passes every skill check, so its `awaiting-restructure` exemption is gone.

- **SKILL.md is 12 KB** (was 40 KB): standing instructions, the step list, then each step in a few lines. The preconditions, the inventory, the dispatch, the verification and the close-out each moved to a reference.

- **The description names `update-self` as the skill for moving this workspace to a newer release in place**, so that request no longer matches a migration.

- **The worker follows `references/worker.md`**, not a step of the lead's file. Its chat-recreation reference is `references/worker/agent-recreation.md`. What the data copy leaves behind, with the reason for each, is `references/data-left-behind.md`, which the lead's summary reads too.

- **The task file names the source workspace** (`source_workspace_id`), so a worker whose SSH grant lapses can broker the session again itself.

- **The preconditions run `detect-layout` before the source's backup**, whose command needs the repo root it reports. Step 4 reads the cached answer.

- **The worker guide carries the rules the worker used to get from the lead's file**: an empty or partial scan result is a question, of the source's tracked files only what the baseline diff lists comes over, and a shared source is read as data. The lead's `decisions.md` names the source and says when it is shared.

- **The workspace permission request is the `imbue-studio` skill's**: the skill names the verbs and the target and no longer carries its own copy of the request body.

- **After the checks, the lead offers to lay the old workspace's desktops out again**, rebuilding each desktop and its windows through the desktop itself rather than copying the old desktop files, which name browsers and chats that do not exist here.

- **The lead lands the worker's branch with `update_self.py apply`**, the apply `update-self` lands releases with, where it used to `git merge` and run `supervisorctl reread && supervisorctl update`. A migration that ported edits into the chat app or the shell left the old server process and the old built page running. The apply rebuilds what the branch touched, restarts the workspace's services, checks the critical apps' health, and reverts the merge if any of that fails. Step 8 says what to do on each of its failure exits.

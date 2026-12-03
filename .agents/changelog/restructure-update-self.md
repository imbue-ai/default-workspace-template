`update-self` is restructured: SKILL.md is the lead's checklist, and each step's detail is in a reference the step names. No command of the update changed, apart from one teardown step that is gone and three things the worker does: its environment gate checks the workspace's own packages on a clean pull too, it reruns a failing test without the merge before it holds a `done` back for it, and it cleans its worktree before it reports `done`.

- **SKILL.md is 13.6 KB** (was 61.6 KB): standing instructions, a numbered step list with one entry per step, then each step in a few lines. Step 3a's ask of the machine (`references/asking-the-machine.md`), the launch, the question gates, the audit, the apply, the report-driven remainder and teardown each moved to a reference. The step headings are unchanged, so a lead arriving from an older release still enters at "Step 3".

- **`references/older-workspaces.md`** (new) holds what the lead does differently on a workspace older than some release, and `references/worker/older-workspaces.md` what the worker does. The step that meets such a difference states the test for it, as something the agent can observe and not a version, and points at its section in one line. Each section ends with a `CLEANUP:` line. What holds on every pass because older launchers and older copies of Steps 1-2 exist stays in `references/handoff-contract.md`, which now lists what can go as the floor rises. `heal-shallow-history.md` is folded into them.

- **Teardown no longer tears down a preview of a critical app.** No pass of this skill has stood one up since minds-v0.4.3, and the `<name>-preview` it looked for is the `update-app` skill's careful flow's, which is that flow's to tear down.

- **The worker guide is a core plus rare-path references**: `references/worker.md` (was `update-self-worker.md`), and the files only the worker follows in `references/worker/`. Conflict triage, the impact analysis, the provisioning classes, the validation items, the review gates, the `done` report and the catch-up each have a file there, and the worker's task file tells it to re-read the guide after a compaction.

- **The impact analysis covers every name an update retires.** `update_self.py retired-names --base <ref> --target <ref>` (new) lists removed `[project.scripts]` commands and removed or renamed skill directories as JSON. The worker also reads the template's and mngr's changelog entries for removed flags, environment variables, ports and routes, and searches the user's creations for each name. A use with a stated replacement is rewritten in its branch; any other hit is reported.

- **One home each** for the ceiling's rules, what the pass does on each exit of the apply (what an exit means for any caller is the shared `apply-exit-codes.md`, read from its staged copy, and each exit's section names the part of it to read first), and the licence to stop chats and apps.

- **A read every run needs is an instruction at its step**, ahead of the action ("Read `references/auditing-the-report.md` and check the report against it"), not a citation ("per", "as ... says"). A reference that takes over part of the work names the file to read itself, not the step of another file that names it.

- **The skill-exemption commit is not an edit of the worker's.** The worker commits what `validate_skill.py --stamp` wrote, alone, as `Record skill-check exemptions`. That commit selects no suite, and does not end the clean-pull skip of the review gates. The commits of the worker's `app-install` steps are edits: an app they change gets its suites and boot, and the review gates run.

- **The environment gate checks the workspace's own packages on a clean pull.** The worker runs `user_packages.py check --lock` whenever the merge changed a `pyproject.toml` or `uv.lock`, merged or pulled in, and relocks a package the update left stale. The gate ran only when a manifest or lockfile was in the merged set, so a release that moved a shared library or the mngr pin left every app the workspace built with a stale lock until a later test caught it.

- **A test that fails without the merge does not hold an update back.** The worker reruns a failing test on the workspace before the update and on the release alone. One that fails the same way on either is reported as pre-existing, with the tree it fails on, which the lead's audit checks, and the worker still reports `done`. Any other failing test holds `done` back; one the worker believes the merge did not cause is a `question`, which the lead answers from the worker's evidence, and in doubt the failure holds. The guide said never to report `done` while a suite failed, and named no path for a test that fails on the workspace's machine whatever is merged.

- **A `done` report is delivered once, from a clean worktree.** The worker commits or discards whatever `git status --porcelain` prints before it copies the report, and leaves its branch and the report alone afterwards until the lead writes back.

- **Description.** It is in the third person and no longer states the default target release, which its standing instructions carry.

- **Fixed**: the catch-up's "all three" frontend bundles (there are eight), and a browser README path that does not exist.

- **Taking over a pass whose holder is gone.** Step 1 says which names the shared takeover steps mean for an update pass: the open `update-self` ticket, the `update-self` worker, a lease closed like one of the chat's own, and Steps 4 and 5 for what the worker last reported.

`update-self` keeps an exemption for the `contents` check only, which it fails through two shared files. It links no file inside another skill: the review gates, the page-driving rules and the packaging migration guide it sends the worker to are shared references, named by their staged paths.

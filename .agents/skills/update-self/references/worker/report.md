# Worker: the body of a `done` report (the worker guide's Step 6)

The body gives the lead everything for its audit, the apply, and the results
message. The lead sends back a report that lacks a section it needs, or
either of the two rule records under Validation.

## The sections

- **Catch-up**, first, only on a `done` that answers a catch-up or a retry
  (`worker/catch-up.md`).
- **What's new**: a digest of Step 5's file, release by release, and any
  `note`.
- **Conflicts**: each one and its resolution. For any side-pick, or claim
  that the kept side subsumes the other, list what the discarded side changed
  and where each change ended up, from the base-diff accounting of your
  conflict triage.
- **Merged vs pulled-in**: which change classes reconciled and which came in
  clean.
- **Merge work per web surface**: "none" or "nontrivial" (with a sentence on
  what was reconciled) for the shell and each user app or service with a web surface. The lead
  attaches the rollback offer to each nontrivial one.
- **Customization survival**: each touched creation classified per Step 4b,
  with evidence paths for anything not plainly intact, and the scope-file
  evidence for the manifest apps: which carried local content and which the
  update reached. Each line of an old program file `migrate
  --replace-program-files` dropped (its `notes`) goes here.
- **Built frontend bundles**: when you built them, every entry below with
  your work_dir's absolute path filled in; omit the section when you did not
  build. The lead passes each entry to the apply as a `--worker-bundle`, and
  the apply installs your builds only when every app's is there.
  - `system_interface=<your work_dir>/system/apps/system_interface/imbue/system_interface/static`
  - `chat=<your work_dir>/system/apps/chat/imbue/chat/static`
  - `getting_started=<your work_dir>/system/apps/getting_started/src/getting_started/static`
  - `files=<your work_dir>/system/apps/files/static`
  - `routines=<your work_dir>/system/apps/routines/src/routines_app/static`
  - `screen=<your work_dir>/system/apps/screen/src/screen/static`
  - `style_guide=<your work_dir>/system/apps/style_guide/src/style_guide_app/static`
  - `onboarding_checklist=<your work_dir>/system/apps/onboarding_checklist/src/onboarding_checklist/static`
  - `system_monitor=<your work_dir>/system/apps/system_monitor/src/system_monitor/static`
- **Impact analysis**: what you checked and how; the retired names you
  enumerated and what each search found; each use you rewrote to a stated
  replacement; each hit you report instead; and any user-created app or skill
  depending on a changed file. When the Step 4a rule skipped the analysis:
  the footprint evidence (`has_local_footprint: false` and the `local_only`
  paths) and what the routine check found.
- **Dockerfile split** (if it merged): each hunk live-applicable or
  image-level. Version pins live in `setup_system.sh`, so a pin bump is a
  provisioner change, not a Dockerfile hunk. Mark each image-level hunk by
  whether a fresh image would give the user anything the applied workspace
  lacks:
  - **covered live**: nothing. Its effect already reaches the running
    container another way (the merged tree the image only copies in, an
    installer `setup_system.sh` runs from the repo on the apply's re-run, a
    removed install that nothing in the merged tree runs any more), or it
    only shapes the build itself (a layer-cache `COPY`). Say which.
  - **pending recreate**: something. A base `FROM` change, a package or
    build-time path nothing outside the image build provides. Say what the
    running workspace lacks, or still has, until a recreate.
- **Provisioning changes** and **global-dependency bumps** (if any), per
  `worker/provisioning-changes.md`: each classified live-applicable (naming
  the in-branch mirror edits you made) or rebuild-only, with the version
  delta. A user-created dependent of a pin bump is "applied live, unverified
  in the worktree; the lead checks it after the apply", with what your
  research turned up. Only a change whose absence would break the running
  workspace is a `stuck` report.
- **App follow-ups** (if any): each app Step 4b's "The workspace's apps"
  could not bring up to the new template, with the command's JSON line. The
  lead hands each to a repair worker once the update has landed.
- **Agent restarts**: the 4d verdict, `needed` or `not needed`, with
  `agent-restart-verdict`'s output and any changed file you judged beyond it,
  and, when needed, one plain line naming what the restart picks up (for
  example "Claude Code 2.1.300" or "new pi command guards"); the lead passes
  that line to the restart. Add any change that reaches only newly created
  agents.
- **Validation**:
  - **Which branch of the 4b scope rule applied, with its evidence**: each
    item's condition and whether it held; on a clean pull with no footprint,
    that only the environment gate's user-package check (when its condition
    held), the skill-exemption stamp and the workspace's apps ran, and why.
  - The stamp's output lines, and the sha of its commit when it made one.
  - The workspace's apps: each `app-install` command's JSON line (and a
    `migrate`'s `--dry-run` output), and the sha of each commit they made.
  - The suites, boots and Playwright that did run, all passing apart from an
    app's suites reported under **App follow-ups** and a pre-existing
    failure.
  - Any test that failed and then passed when rerun alone, here or after a 4c
    commit, as flaky.
  - Each failing test's attribution: caused by the update, or pre-existing,
    with the tree it also fails on and why it fails there, or with the lead's
    answer to your `question` about it and the evidence that answer rests on.
  - **Which branch of the 4c rule applied, with its evidence**: the
    clean-pull skip's three conditions, or the gate run's kept and reverted
    fix commits (or "gate ran clean").
  - Any validation gap, called out honestly.

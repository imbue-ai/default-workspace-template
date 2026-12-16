# Older workspaces, for the worker: what differs, and when each difference can go

Your worktree is a checkout of a workspace whose own tree, launcher and
installed tools are whatever release it is still on, while the guide you
follow is the target release's. Each section here is what to do about one
difference such a workspace shows. The step that found the difference sent
you to its section, and nothing else in your guide carries such text.

Each item's `CLEANUP:` line names what to remove, and the floor at which that
can go: the floor is the oldest release a workspace updates from in one pass.
Its value, and the release at which every item goes, are in the lead's
`references/older-workspaces.md`.

## Contents

- A shallow clone
- Cron entries from before routines
- Apps from before the app model
- Apps from before app records
- Python from before the packaged layout
- A user app on the Screen's ports

## A shallow clone

A workspace made from a pool host baked before the full-history bake fix
carries a `--depth 1` clone, in which `git log` dead-ends at a parentless
graft commit and "what changed since the fork point" has no answer. The fetch
completes the history. The marker is repo-wide state in the common dir, which
your worktree shares, so the call heals the whole workspace, and it is a
no-op when the lead's already did. A clone whose boundary predates the
template's history rewrite stays shallow after the fetch: the lead's bridge
is what gives it a merge base, and nothing more is asked of you.

CLEANUP: remove this section once no supported workspace predates the bake
fix (the fetch itself goes with `older-workspaces.md`'s CLEANUP).

## Cron entries from before routines

From minds-v0.9.0 a scheduled task is a routine, a tracked
`system/routines/<id>.toml`. `routines migrate-cron` moved the cron drop-ins
of older workspaces across, but may have left one in place. Those live under
the gitignored `data/.state/cron.d`, so git shows none of them and your
worktree holds none (the launcher syncs only this pass's
`data/.tasks/update-self/` into it). So the worker guide's Step 4a lists the
lead's copy on every pass, `$LEAD_WORK_DIR/data/.state/cron.d`, and greps any
entry it holds for every retired name and every deleted or renamed path, as
it greps the routines. Without `LEAD_WORK_DIR` it lists the main worktree of
this same repo, since a directory you cannot read answers exactly like a
workspace with no such entry. A hit is a user-created consumer, and the
impact analysis runs in full.

CLEANUP: remove this section and the cron listing in the worker guide's Step
4a and in `worker/impact-analysis.md` once no supported workspace holds a
cron drop-in (a floor of minds-v0.9.0, and a fleet check for leftovers).

## Apps from before the app model

From minds-v0.5.1 an app has an `app.toml` and the `app-manifest` library
computes its footprint. An app directory with no `app.toml` has no footprint
the library can compute. Its directory is its footprint: read `git diff` over
it by hand for the two ranges `footprint-ranges` names.

CLEANUP: remove this section, and its pointer in `worker/impact-analysis.md`,
once no supported workspace holds an app without a manifest (a floor of
minds-v0.5.1, and a fleet check).

## Apps from before app records

Each app item 1 of `worker/validation.md` ("The workspace's apps") names is
converted in your branch, and the update does not land until it is.

**An app with no `app.toml`** predates manifests. Write one first, at
`system/apps/<package>/app.toml`, as the `build-app` skill does when it wraps
an existing server: `name` is the one its program file registers it under
(`--name`), `display_name` what the user sees, `icon` the file `--icon-file`
names (relative to the app's directory), `program` the program file's
`[program:<name>]`, and `priority` the band its `oom_tag_service.py` gives.
Then convert it as below.

**Convert it**, dry run first, whose output goes in your report:

```bash
uv run --no-sync app-install migrate <package> --dry-run
uv run --no-sync app-install migrate <package>
```

`migrated` moved the app's routines into its directory, wrote its record
(listing what the app's manifest named under `[[references]]`, skills
included), and replaced its program file with the generated one; commit what
it changed, the manifest you wrote included (`update-self: convert the <name>
app`).

`unconverted` changed nothing and lists why under `problems`. A program file
the generated one would change is brought in line from the manifest, never by
editing the program file. Read the old file against the generated one, and
take each thing it does that the generated one does not:

- **Something the app needs to run.** Declare it in the app's `app.toml`:
  `[run]` for its command (`command`, one word: the program alone), its
  arguments (`args`) and its environment (`env`), `[[services]]` for a
  background program, `[[secrets]]` for a secret file it runs under.
  `{port:main}` is the app's port wherever it appears. A `[run]` table
  replaces the default start, which passed the port as
  `<PACKAGE_UPPER>_PORT`, so one with an `env` passes it too:
  `<PACKAGE_UPPER>_PORT = "{port:main}"` beside the variables the old file
  set.
- **Something only an app from before records could say**, which the
  generated file's own setting replaces: a `startretries` of its own, the
  `forward_port.py --name/--icon-file` registration of an app from before
  manifests, `autostart=false` on an app the user turned off. An app the user
  turned off comes back running on demand: set `stop_when_no_windows = true`
  in its manifest, so the shell stops it while no window shows it, and move
  any work it must finish after its window closes into a routine the app
  declares (the `manage-routines` skill) rather than keep it running.

Then convert it again. When what still differs is only the second kind, pass
`--replace-program-files`: the old file is replaced, and each of its lines the
generated one drops is one of the outcome's `notes`. It still refuses to drop
an `environment=` line or a `[program:]` section, which belong in the
manifest. Name each dropped line under the report's **Customization
survival**, in the user's terms ("Apartment Hunt was switched off; it now runs
while its window is open"). An app you cannot bring in line holds the update,
as `worker/validation.md` says.

CLEANUP: remove this section and item 1 of `worker/validation.md`'s "The
workspace's apps" once the floor reaches the first release whose pass
carries this item: every workspace has then been through one.

## Python from before the packaged layout

minds-v0.10.0 moved every skill's Python into a package, made each user app,
service and lib a standalone uv project, and changed how commands are launched. The rules
themselves are in
`data/.tasks/update-self/skill-at-target/.agents/shared/references/running-python.md`
and
`data/.tasks/update-self/skill-at-target/.agents/shared/references/spec-summary.md`
("Packaging"). A workspace updating across that release has files of the
user's in the old layout, and
`data/.tasks/update-self/skill-at-target/.agents/shared/references/python-packaging-migration.md`
is the guide to converting them:

- **A user package that is not standalone yet**
  (`system/test_user_packages_are_standalone.py` names it) is converted with
  `user-package-migration`'s `migrate`, after its `--dry-run`, whose output
  goes in your report, per that guide ("A user app, service or lib").
  Each converted package then gets your suites, and an app or service its
  isolated boot, from its own venv.
- **A failure in your environment gate or suites** on the workspace's
  own skills, apps, services or docs that the update's changelog ties to a
  changed rule is fixed by following that guide. Examples: a user skill's PEP
  723 script that `system/test_entry_point_import_cost.py` cannot import, a
  user service whose program line runs under `uv run`, a type error in a
  user skill or app.

CLEANUP: this section, the `user-package-migration` command, the item that
names them in `worker/validation.md` and the sentence naming them in the
worker guide's Step 4b go when
`user_package_migration.py`'s own marker says that module can. The guide is a shared file other skills read, so
it goes when the last of them stops naming it.

## A user app on the Screen's ports

Those are the Screen's service and neko ports, which older scaffolds could
hand out, breaking the Screen. Move the app to a free port in your branch
(its program line's `--url` and its runner's `PORT` default), and name the
move under **Impact analysis**.

CLEANUP: remove this section and its pointer in `worker/impact-analysis.md`
once the floor reaches the first release whose pass carries this item: every
workspace has then been through one.

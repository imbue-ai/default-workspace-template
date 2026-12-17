# Migrating a workspace's own Python to the packaged-scripts layout

The release that moved every skill's Python into a package in the skill's
`python/` project (and moved one-off commands to `uv run --no-sync`) changes rules the workspace's own
creations were written under. Built-in code arrives already converted; this
reference is for what the *user's* skills, services and docs need when the
update's checks fail on them. The rules themselves are in
`data/.tasks/update-self/skill-at-target/.agents/shared/references/running-python.md` and
`data/.tasks/update-self/skill-at-target/.agents/shared/references/spec-summary.md` ("Packaging").

## Contents

- A skill that came from elsewhere
- What fails, and where to fix it
- A user skill with scripts
- A user app, service or lib
- A package another backend builds
- A user service
- Commands in the user's docs
- Launches and import-path edits in the user's code
- Type errors in the user's skills and apps

## A skill that came from elsewhere

The checks cover every skill in `.agents/skills/` except the ones
`.agents/third-party-skills.toml` lists and the ones an installed app carries
(an app whose record under `system/config/apps/` says `origin = "installed"`).
So when a check fails on a skill,
first decide whether this workspace made it:

- **Its history**: `git log --format='%h %ad %s' --date=short -- .agents/skills/<name>`.
  A skill written here usually arrives in a commit saying it was made, and
  changes in later ones; one installed or copied in arrives whole, often in a
  commit naming where it came from.
- **Its files**: a `skills-lock.json` entry naming it, a LICENSE, a
  `metadata.author` naming someone else, or a README pointing at an upstream
  repository mean it came from elsewhere.
- **The chat that added it**, when those leave it open: find it by the adding
  commit's time with the `find-transcripts` skill, and read whether the agent
  wrote the skill or fetched it.

Came from elsewhere: add it under `[skills]` in `.agents/third-party-skills.toml`
with where it came from (`<name> = "<URL, or how it arrived>"`) and leave the
skill untouched; the checks then skip it. Made here: fix it by the sections
below. Still open after all three: treat it as made here. Fixing a third
party's skill by mistake leaves a copy that has drifted from its source, which
you can see, while listing one of the user's by mistake leaves it unchecked
without a sign.

## What fails, and where to fix it

How each failure shows up during the update (for one on a skill, decide first,
above, whether the skill is the user's):

| Symptom | Section |
|---|---|
| `system/test_entry_point_import_cost.py` cannot import a user skill's script (a PEP 723 dependency missing from the root venv) | [A user skill with scripts](#a-user-skill-with-scripts) |
| `uv lock --check` / `uv sync` fails: "Workspace member `.agents/skills/<name>/python` is missing a `pyproject.toml`", or `system/test_meta_ratchets.py::test_every_skill_python_dir_has_a_pyproject` fails | [A packaged skill](#a-packaged-skill), step 1 |
| `system/test_user_packages_are_standalone.py` fails on a package under `system/apps`, `system/services` or `system/libs` | [A user app, service or lib](#a-user-app-service-or-lib) |
| `system/test_packages_build_with_uv.py` names a user skill, app, service or lib, or `validate_skill.py` says a skill "builds with" another backend | [A package another backend builds](#a-package-another-backend-builds) |
| `system/test_python_launch_rules.py::test_no_supervisord_program_runs_under_uv_run` names a user drop-in | [A user service](#a-user-service) |
| `test_no_one_off_runs_a_user_packages_command_from_the_root_venv` names a user file | [A user app, service or lib](#a-user-app-service-or-lib), step 4 |
| `test_no_plain_uv_run_in_agent_facing_files`, `test_python3_invocations_name_bare_entry_points` or `test_uv_run_invocations_name_scripts_that_exist` names a user file | [Commands in the user's docs](#commands-in-the-users-docs) |
| `system/test_entry_point_import_cost.py` names a user skill's entry | [A packaged skill](#a-packaged-skill), last step |
| `test_prevent_loading_modules_by_file_path` fails and lists a user file | [A packaged skill](#a-packaged-skill), step 2 |
| `test_prevent_sys_path_edits`, `test_sys_path_edits_only_add_a_bare_search_path` or `test_prevent_running_the_workspaces_own_code_as_a_process` fails and lists a user file | [Launches and import-path edits in the user's code](#launches-and-import-path-edits-in-the-users-code) |
| `system/test_no_type_errors.py` reports errors in a user skill or script, or a user app's own `test_no_type_errors` fails | [Type errors in the user's skills and apps](#type-errors-in-the-users-skills-and-apps) |

## A user skill with scripts

First decide which layout the skill takes. Its Python's imports decide, the
same rule `running-python.md` states for built-in code:

- **One script, standard library only** (its PEP 723 header lists no
  dependencies, or it has none, and it imports nothing else of the skill's or the
  workspace's): make it a bare skill, below.
- **Anything else** (a dependency, or more than one module besides a test): the
  `python/` project, the numbered steps after that.

Both layouts end by validating the skill. That step is there for its packaging:
when the validator reports a skill check instead (`size`, `reachability`,
`depth`, `paths`, `contents` or `boundary`), or an exemption that has gone stale, run
`uv run --no-sync .agents/shared/scripts/agents_shared/validate_skill.py --stamp`,
which records what the skill fails as an exemption in its frontmatter, and
validate again. Never restructure the user's skill to pass one.

### A bare skill

1. Rename the script to `scripts/<name_with_underscores>.py` (`<name>` with
   hyphens turned to underscores; a `run.py` becomes this) and its test, if it
   has one, to `scripts/<name_with_underscores>_test.py`, importing the script
   by that name. Delete the PEP 723 header and any `sys.path` edit.
2. Point the skill's SKILL.md, its routines' commands and every other caller at
   `python3 .agents/skills/<name>/scripts/<name_with_underscores>.py`.
3. `uv run --no-sync .agents/shared/scripts/agents_shared/validate_skill.py .agents/skills/<name>`
   must print `ok`, and the skill's test must pass
   (`uv run --no-sync pytest .agents/skills/<name>/scripts`).

### A packaged skill

For a skill with Python in `.agents/skills/<name>/scripts/` (package name
`<name_with_underscores>_skill`: `<name>` with hyphens turned to underscores,
plus `_skill`; a skill whose `scripts/` holds only shell scripts needs none of this):

1. Create `.agents/skills/<name>/python/pyproject.toml` in the shape
   `spec-summary.md` ("Packaging") shows: project `<name>-skill`, uv's build
   backend, `module-root = ""`. Its `dependencies` are the
   union of the scripts' PEP 723 `# /// script` headers; delete those headers.
2. Move every module into `python/<name_with_underscores>_skill/` (with an empty
   `__init__.py`), tests included. A script keeps its own
   `if __name__ == "__main__":` block and now runs by its new path: point the
   skill's SKILL.md, its routines' commands and every other caller in the
   workspace at that path. Only where a caller cannot be changed, leave a thin
   entry file at the old path in `scripts/` that imports the module from the
   package and calls it under `if __name__ == "__main__":`, with a docstring
   saying what still runs that path.
   Change sibling imports (`import helpers`) to package imports
   (`from <name_with_underscores>_skill import helpers`), and delete any `sys.path` edit that
   existed to make them work. A test that loads its module from a file
   (`importlib.util.spec_from_file_location`, `runpy.run_path`) imports it from
   the package instead. A path computed from `__file__` in a moved module is now
   one directory deeper.
3. `uv lock`, then `uv sync --all-packages`. A dependency that cannot
   co-resolve with the workspace fails here; pick a compatible version (the
   skill shares the workspace's lock now), and say so in the report.
4. `uv run --no-sync .agents/shared/scripts/agents_shared/validate_skill.py .agents/skills/<name>`
   must print `ok`, and the skill's tests must pass by path.
5. If the import-cost test names the entry, move the heavy import into the
   function that uses it; code whose signatures name that library's types goes
   in a module of its own, imported inside the subcommands that need it.

## A user app, service or lib

Every Python package the user's agents made under `system/apps`,
`system/services` or `system/libs` is now its own uv project: its own
`pyproject.toml`, `uv.lock` and `.venv`, outside the root workspace, whose
`members` now names only the built-in packages
(`data/.tasks/update-self/skill-at-target/.agents/shared/references/running-python.md`, "User packages are standalone
projects"). Until one is converted it has no lock of its own, its program runs
it from the root venv, and `system/test_user_packages_are_standalone.py` names
what is missing. The migration command converts it and keeps it on the versions
it runs today:

1. **Dry run, and put its output in your report.** For each package the test
   names:

   ```bash
   uv run --no-sync user-package-migration migrate system/<kind>/<package> --dry-run
   ```

   It lists what it would change: the sources that become editable path
   sources, the dev dependency its tests get (and, when they type-check it,
   `ty` at the root's pin and a `[tool.ty]` table, so the check covers its own
   directory), its removal from the root `pyproject.toml`, and the program line
   and documents it rewrites.
2. **Migrate it**, seeding its lock from the shared lock it ran on before the
   merge (`<rollback point>` is the commit the workspace was on before this
   update's merge):

   ```bash
   git show <rollback point>:uv.lock > /var/tmp/pre-merge.uv.lock
   uv run --no-sync user-package-migration migrate system/<kind>/<package> --shared-lock /var/tmp/pre-merge.uv.lock
   ```

   It locks the package (holding any package the root pins from git to the
   root's pin), relocks the root, and links and syncs the package's venv.
   Migrate a user lib before the packages that use it: the command refuses a
   package whose user lib is not converted yet, and names the lib.
3. **Fix what it could not, if it is mechanical.** The usual one is an import
   the package never declared, which it got from the shared venv: the program
   fails to start with `ModuleNotFoundError`, or its suite fails to import.
   Declare it at the version the shared lock had (`uv add '<package>==<version>'`
   in the package's directory, the version from `/var/tmp/pre-merge.uv.lock`),
   and run its checks again. Anything that is not mechanical is a question for
   your lead, or for the user when you are working in their chat.
4. **Its commands, run from elsewhere.** The command rewrites
   `uv run --no-sync <command>` to
   `uv run --no-sync --project system/<kind>/<package> <command>` in tracked
   agent-facing files. Do the same by hand in the user's scheduled jobs
   (`data/.state/cron.d/*`, which no check scans), then reinstall each one live.
5. **Check it like any changed package:** its own suite from its directory
   (`uv run --no-sync pytest`), and an isolated boot for an app or service
   (`serve_isolated_instance.py up ... --project system/<kind>/<package>`).

If a shared library it uses or the mngr pin moves later, its lock goes stale
(`uv lock --check` fails in the standalone test); relock it with the same
command's `relock system/<kind>/<package>`. When it takes another user
package by path, use `relock --all`, which relocks every user package,
libraries before the packages that take them.

Never add a user package to the root `members` to make it run again: that puts
it back on the shared lock, which is what this change takes it off.

## A package another backend builds

uv builds a package itself, in milliseconds, when the package's build backend
is uv's own. With any other backend (hatchling, in a package made before this
rule) uv starts a build process for it in every new checkout, so each one
slows every worker's launch and every update. The conversion is an edit to the
package's `pyproject.toml` and nothing else; its lock does not change.

1. **Replace its `[build-system]` table** and delete every `[tool.hatch...]`
   table:

   ```toml
   [build-system]
   requires = ["uv_build>=0.10,<1"]
   build-backend = "uv_build"
   ```

2. **Say where its code is, when that is not `src/<project name>/`** (the
   project's name with `-` turned to `_`):
   - a skill's `python/` project keeps its package beside `pyproject.toml`:

     ```toml
     [tool.uv.build-backend]
     module-root = ""
     ```

   - an app, service or lib the scaffold made keeps it in `src/<package>/`,
     named for the project: add nothing;
   - a package directory not named for the project: `module-name = "<package>"`
     in the same table, or a list when the project holds several.
3. **Sync it and run its checks.** A skill: `uv sync --all-packages --frozen`
   at the repo root, then its suite. A user app, service or lib:
   `uv sync --locked` in its directory, then its suite from there
   (`uv run --no-sync pytest`). Commit the `pyproject.toml`.

Extra files a `[tool.hatch...]` table told the build to ship (ones git
ignores, say) need nothing in their place: the package is installed in place,
so they are served from its own directory. A package whose build
does more than name its code (a build hook, a `force-include`, compiled code)
is not a `pyproject.toml` edit: uv's backend builds pure Python from one
directory. Say what its build does and ask your lead, or the user when you are
working in their chat, before you change it.

A skill or app that came from elsewhere keeps the backend it came with; the
check leaves out the skills `.agents/third-party-skills.toml` lists and the
apps the workspace installed.

## A user service

A user service is a user package like any other
([A user app, service or lib](#a-user-app-service-or-lib)). Its
program line ends up in the standalone form, keeping whatever OOM tag and other
`bash -c` steps it had:

```ini
command=python3 system/services/oom_priority/bin/oom_tag_service.py user bash -c "python3 system/scripts/workspace_bare_scripts/venv_links.py ensure-project system/services/<package> && uv sync --locked --project system/services/<package> && exec system/services/<package>/.venv/bin/<name>"
```

The migration command writes it from a line that runs `uv run <name>` as well as from a
`.venv/bin/<name>` one. After the apply the program picks it up on its next
restart.

## Commands in the user's docs

In the user's own SKILL.md files, references, prompts and scripts, and in the
command each scheduled job's line in `data/.state/cron.d/*` runs (untracked, so no
check sees it; after editing one, re-install it live with
`install -m 0644 data/.state/cron.d/<job> /etc/cron.d/<job>`):

- a plain `uv run X` becomes `uv run --no-sync X` (keep `uv run --no-project`
  as it is);
- `python3 <path>.py` for a script that is not one of the bare entry points the
  check accepts becomes `uv run --no-sync <path>.py`;
- a path to a built-in script that now runs from its module becomes the
  module's path, keeping the interpreter the script's tier calls for: a skill's
  `scripts/<name>.py` is `python/<skill_name>_skill/<name>.py` (for example
  `python3 .agents/skills/notify-user/python/notify_user_skill/notify_user.py`;
  `notify_user.py`, `request_secret.py` and `resolve_template_base.py` are
  bare and run under `python3`, the rest under
  `uv run --no-sync`), a
  shared one is under `.agents/shared/scripts/agents_shared/`, and
  `run_in_background.py`, `tool_env.py` and `list_mngr_plugins.py`, which sat
  directly under `system/scripts/`, are under
  `system/scripts/workspace_bare_scripts/`;
- `from claude_p import ...` run from the root venv becomes
  `from ai_integration.harnesses.claude.runner import ...` (a copy of `claude_p.py`
  inside the user's own app is theirs and stays as it is).

## Launches and import-path edits in the user's code

`system/test_python_launch_rules.py` fails on two things anywhere in the tree,
the user's code included: a place that runs one of the workspace's own scripts,
modules or commands as a process, and an edit to the import path, each unless a
marker names why it has to stay. So any unmarked site in the user's skills,
apps, services, libs or shell scripts fails it. That is the point: the user's
code is held to the same rule as the template's, and this update is when it
gets there.

Fix each site the user's code adds, during the update, by restructuring it --
not by editing the test, which is a local edit to a built-in file that every
later update has to reconcile. The goal is code that imports what it uses;
passing the test is how you know you got there, not the goal itself. You may
change the caller, the code it reaches for, and their `pyproject.toml` files,
even though they are not what the update came to change. The failure message
lists every site. The common ones:

- **A user skill's script puts its own directory on `sys.path` to import a
  sibling module**: package the skill and import the sibling from the package
  ([A packaged skill](#a-packaged-skill), step 2), or, for one standard-library
  script, make it [a bare skill](#a-bare-skill).
- **An app runs the root venv's interpreter, or a file of its own package,
  because its own project lacks a package** (an app shelling out to a
  Playwright script because its venv has no Playwright): declare the package
  in the app's `pyproject.toml` (`uv add` in its directory) and import the
  module.
- **An app runs a skill's script to get its result** (several apps each
  running a skill's `run.py` with a timeout): add the skill's `python/` project
  to the app as an editable path source and call its functions. A deadline over
  network calls that each have a timeout goes in as an argument, checked
  between calls.
- **A shell script runs `python3` with `PYTHONPATH` pointing at a package's
  source**, and often a test re-creates that run: give the package a console
  script if it has none, run it from a venv that installs it
  (`uv run --no-sync --project <package> <command>`, or from the venv of the
  app whose script it is, with the package as an editable path dependency), and
  delete the test's `PYTHONPATH`.

A site that one of the reasons in `data/.tasks/update-self/skill-at-target/.agents/shared/references/running-python.md`
("When a launch or an import-path edit has to stay") really applies to -- a
wrapper that hands secrets to the program it runs, say -- keeps its process with
the marker that section shows. Name every marker you add, and every site you
restructured, in your report. A restructure that would change what the user
sees an app or skill do is a question for your lead (or the user), like a type
error whose fix does.

## Type errors in the user's skills and apps

The root project now type-checks `.agents/`, `system/scripts/` and the root-level
tests (`uv run --no-sync ty check` from the repo root), so a user skill's scripts are
checked for the first time; a user app is checked by its own `test_no_type_errors`.

Fix these during the update, in the user's skills and apps alike, rather than
handing them back: the update brought the check, so the update fixes what it
finds. The exception is an error whose only fix changes behavior the user can
see -- what a skill or command does or prints, or what an app shows or accepts.
Leave that code as it is and raise it with your lead (or the user) as a
customization the update cannot keep, naming the error, the behavior change the
fix needs, and the options.

Fix each error in the code: narrow an `X | None` with a
check that fails loudly where `None` cannot happen, give a dict the key type its
callers use, correct a wrong annotation. Don't silence a rule with an ignore
comment unless the code is correct and ty cannot express it, and say so in the
report when you do. A skill's own dependency that ty cannot resolve is missing from
its `python/pyproject.toml` (see the first section).

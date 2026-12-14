# Your workspace

This folder is your agent's home: everything it knows, everything it builds,
and the machinery that keeps it running.

## Creations

Broadly, in Imbue Studio you make "creations". These can be "code" (apps, skills, and
the services behind them) or "data" (documents, images, notes).

Imbue Studio makes this easier by defining some conventions for the common things
you'll want to make:

1. an "app" - something you can open as a tab and interact with
2. a "skill" - teaches your agent how to do work you care about. A skill that
   is automatically run on a schedule is called an "automation": a routine
   (see `routines/` and the Routines app; the nightly Caretaker is the
   built-in example)
3. some "data" - documents, images, notes, or data created by your apps and
   skills
4. some "customizations" - changes to any of the above. Everything in Imbue Studio
   can be modified by you!

## What's here

- `apps/` - Everything you can open as a tab: the built-in apps (chat, the
  terminal, Files, the browser, System Monitor) and the apps your agent builds for you. (A shortcut
  to `system/apps/`.)
- `skills/` - Everything your agent knows how to do: the built-in skills and
  the ones it has learned for you. (A shortcut to `.agents/skills/`.)
- `routines/` - Everything that runs on a schedule, one file each; the
  Routines app shows them. (A shortcut to `system/routines/`.)
- `data/` - Your workspace's data: documents and project folders, files
  you've uploaded, your agent's memories, and each app's stored data.
- `docs/` - Guides to this workspace: what it is, how it works, and a history
  of where it came from.
- `system/` - The machinery that runs the workspace: the apps themselves,
  background services, scripts, and configuration. You can look around (every
  folder has a README), and your agent maintains it for you.

A few housekeeping files live alongside them:

- `README.md` - This file.
- `AGENTS.md` - The standing instructions your agent follows. `CLAUDE.md`
  loads it and adds a few Claude-only notes.
- `CHANGELOG.md` and `UNABRIDGED_CHANGELOG.md` - What each release of the
  workspace changed, in summary and in full.
- `pyproject.toml` and `uv.lock` - The Python project definition; the tooling
  requires them at the top level.

## Where things are kept safe

The workspace is a git repository: code and configuration changes are
committed as your agent works. Everything under `data/` is deliberately kept
out of git (it can be large, personal, or both) and is protected by the
workspace's continuous encrypted backup instead, along with the rest of the
workspace. See `docs/` for details.
